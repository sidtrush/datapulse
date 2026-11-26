"""
Service layer: orchestrates the whole DataPulse workflow.

Upload  ->  validate  ->  preprocess  ->  store  ->  segmentation  ->  recommendations
        ->  charts  ->  insights  ->  mark dataset active  ->  (background) PDF report

All heavy computation lives here and runs **once, right after upload**, inside a
background thread.  Progress is written to MongoDB (``jobs`` collection) so that the
browser can poll it from any worker process.  Dashboard pages afterwards only *read*
the stored results; only user-driven filter changes trigger (cheap) re-aggregation.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import visualization as viz
from .insights import build_conclusion, build_executive_summary, compute_kpis, generate_insights
from .preprocess import DISPLAY_COLUMNS, DatasetValidationError, apply_filters, build_filter_options, load_dataset, preprocess
from .recommendation import build_recommendations
from .segmentation import run_segmentation
from .storage import DataStore

log = logging.getLogger(__name__)

STAGES = [
    ("Validating dataset", 5),
    ("Cleaning & preprocessing data", 18),
    ("Storing processed data in MongoDB", 34),
    ("Running RFM + K-Means segmentation", 50),
    ("Building product recommendations", 64),
    ("Generating interactive charts", 78),
    ("Generating business insights", 90),
    ("Finalising dashboard", 97),
]


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


# ═══════════════════════════════════════════════════════════════════════════
# UPLOAD PIPELINE
# ═══════════════════════════════════════════════════════════════════════════
def submit_upload(store: DataStore, cfg: Any, executor: ThreadPoolExecutor, saved_path: Path,
                  original_name: str) -> dict:
    """Register a saved upload and start processing it in the background."""
    dataset_id, job_id = new_id(), new_id()
    store.create_dataset({
        "_id": dataset_id, "filename": original_name, "stored_path": str(saved_path),
        "format": saved_path.suffix.lower().lstrip("."), "file_size": saved_path.stat().st_size,
        "uploaded_at": _now(), "status": "processing", "active": False,
        "meta": {}, "kpis": {}, "report": {"status": "none"}, "error": None,
    })
    store.create_job(job_id, "upload", dataset_id)
    executor.submit(_run_upload_pipeline, store, cfg, executor, dataset_id, job_id)
    return {"dataset_id": dataset_id, "job_id": job_id}


def _run_upload_pipeline(store: DataStore, cfg: Any, executor: ThreadPoolExecutor, dataset_id: str, job_id: str) -> None:
    started = time.perf_counter()

    def step(i: int) -> None:
        stage, progress = STAGES[i]
        store.update_job(job_id, status="running", stage=stage, progress=progress)
        log.info("[%s] %s", dataset_id, stage)

    try:
        ds = store.get_dataset(dataset_id)
        path = Path(ds["stored_path"])

        step(0)
        raw = load_dataset(path)

        step(1)
        result = preprocess(raw, path.stat().st_size)
        df = result.df
        meta = dict(result.report, filename=ds["filename"], format=ds["format"],
                    uploaded_at=ds["uploaded_at"], dataset_id=dataset_id)

        step(2)
        store.save_cleaned_records(dataset_id, df)
        store.save_result(dataset_id, "filter_options", build_filter_options(df))

        step(3)
        seg = run_segmentation(df, cfg["KMEANS_MIN_K"], cfg["KMEANS_MAX_K"], cfg["KMEANS_SILHOUETTE_TOLERANCE"])
        store.save_customer_segments(dataset_id, seg.rfm)
        summary = dict(seg.summary)
        store.save_result(dataset_id, "vip_ids", summary.pop("vip_ids"))
        stats_records = seg.stats.to_dict("records")
        store.save_result(dataset_id, "segmentation", {"summary": summary, "stats": stats_records})

        step(4)
        rec = build_recommendations(df, cfg["RECOMMENDER_MAX_PRODUCTS"], cfg["RECOMMENDATION_POOL_SIZE"])
        rec_payload = {"pool": rec.pool, "frequently_bought": rec.frequently_bought, "leaders": rec.leaders,
                       "category_distribution": rec.category_distribution, "stats": rec.stats}
        store.save_result(dataset_id, "recommendations", rec_payload)

        step(5)
        store.save_charts(dataset_id, "dashboard", viz.figures_to_json(viz.build_dashboard_charts(df)))
        store.save_charts(dataset_id, "segmentation", viz.figures_to_json(
            viz.build_segmentation_charts(seg.rfm, seg.stats, summary, cfg["SCATTER_MAX_POINTS"])))
        store.save_charts(dataset_id, "recommendations", viz.figures_to_json(viz.build_recommendation_charts(rec)))

        step(6)
        vip_ids = set(seg.summary["vip_ids"])
        kpis = compute_kpis(df, vip_ids)
        insights = generate_insights(df, kpis, meta)
        processing_time = round(time.perf_counter() - started, 2)
        meta["processing_time_seconds"] = processing_time
        store.save_result(dataset_id, "insights", {"kpis": kpis, "cards": insights["cards"],
                                                   "details": insights["details"]})
        store.save_result(dataset_id, "narrative", {
            "executive_summary": build_executive_summary(meta, kpis, insights["details"], summary, stats_records, rec.pool),
            "conclusion": build_conclusion(meta, kpis, insights["details"], stats_records, rec_payload),
        })

        step(7)
        store.update_dataset(dataset_id, meta=meta, kpis=kpis, status="ready", error=None,
                             processing_time=processing_time)
        store.set_active(dataset_id)
        store.update_job(job_id, status="done", stage="Dashboard ready", progress=100, redirect="/")
        log.info("[%s] pipeline finished in %.2fs", dataset_id, processing_time)

        queue_report(store, cfg, executor, dataset_id)        # regenerate the PDF for this dataset

    except DatasetValidationError as exc:                    # user-facing problem with the file
        _fail(store, dataset_id, job_id, str(exc))
    except Exception as exc:  # noqa: BLE001
        log.exception("Pipeline failed for dataset %s", dataset_id)
        _fail(store, dataset_id, job_id, f"Processing failed unexpectedly: {exc}")


def _fail(store: DataStore, dataset_id: str, job_id: str, message: str) -> None:
    store.update_dataset(dataset_id, status="failed", error=message)
    store.update_job(job_id, status="failed", stage="Failed", error=message)


# ═══════════════════════════════════════════════════════════════════════════
# REPORT JOBS
# ═══════════════════════════════════════════════════════════════════════════
def _job_is_live(store: DataStore, job_id: str | None, max_age_seconds: int = 900) -> bool:
    """True while a queued / running job is younger than ``max_age_seconds`` (guards against jobs lost in a crash)."""
    job = store.get_job(job_id) if job_id else None
    if not job or job.get("status") not in ("queued", "running"):
        return False
    created = job.get("created_at")
    if created is None:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=dt.timezone.utc)
    return (dt.datetime.now(dt.timezone.utc) - created).total_seconds() < max_age_seconds


def queue_report(store: DataStore, cfg: Any, executor: ThreadPoolExecutor, dataset_id: str) -> str:
    """Start PDF generation for a dataset (or join the run that is already in progress) and return the job id."""
    report = (store.get_dataset(dataset_id) or {}).get("report", {})
    if report.get("status") in ("queued", "generating") and _job_is_live(store, report.get("job_id")):
        return report["job_id"]                      # two clicks must never run two builds into the same file
    job_id = new_id()
    store.create_job(job_id, "report", dataset_id)
    store.update_dataset(dataset_id, report={"status": "queued", "job_id": job_id})
    executor.submit(_run_report_job, store, cfg, dataset_id, job_id)
    return job_id


def _run_report_job(store: DataStore, cfg: Any, dataset_id: str, job_id: str) -> None:
    from .report import generate_report  # imported lazily: ReportLab / Kaleido are only needed here

    def progress(stage: str, pct: int) -> None:
        store.update_job(job_id, status="running", stage=stage, progress=pct)

    try:
        store.update_dataset(dataset_id, report={"status": "generating", "job_id": job_id})
        progress("Preparing report", 5)
        info = generate_report(store, dataset_id, cfg, progress)
        store.update_dataset(dataset_id, report={**info, "status": "ready", "job_id": job_id})
        store.update_job(job_id, status="done", stage="Report ready", progress=100)
    except Exception as exc:  # noqa: BLE001
        log.exception("Report generation failed for dataset %s", dataset_id)
        store.update_dataset(dataset_id, report={"status": "failed", "error": str(exc), "job_id": job_id})
        store.update_job(job_id, status="failed", stage="Failed", error=str(exc))


# ═══════════════════════════════════════════════════════════════════════════
# DASHBOARD SERVICE (stored results  +  cached filter re-aggregation)
# ═══════════════════════════════════════════════════════════════════════════
class _LRU:
    """Tiny thread-safe LRU cache for filtered dashboard payloads."""

    def __init__(self, size: int):
        self.size, self._data, self._lock = size, OrderedDict(), threading.Lock()

    def get(self, key: Any) -> Any:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                return self._data[key]
        return None

    def set(self, key: Any, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            while len(self._data) > self.size:
                self._data.popitem(last=False)


_filter_cache = _LRU(64)


def clean_filters(raw: dict | None) -> dict:
    """Normalise the filter payload coming from the browser; empty values are dropped."""
    out: dict = {}
    raw = raw or {}
    for key in ("date_from", "date_to"):
        if raw.get(key):
            out[key] = str(raw[key])[:10]
    for key in ("countries", "categories"):
        values = [str(v) for v in (raw.get(key) or []) if str(v).strip()]
        if values:
            out[key] = sorted(values)
    customer = raw.get("customer")
    if customer:
        values = [c.strip() for c in (customer if isinstance(customer, list) else str(customer).split(",")) if c.strip()]
        if values:
            out["customer"] = values
    for key in ("revenue_min", "revenue_max", "quantity_min", "quantity_max"):
        try:
            if raw.get(key) not in (None, ""):
                out[key] = float(raw[key])
        except (TypeError, ValueError):
            continue
    return out


def get_dashboard_payload(store: DataStore, dataset_id: str, filters: dict | None) -> dict:
    """
    Unfiltered  -> pre-generated KPIs / insights / charts straight from MongoDB (no computation).
    Filtered    -> light-weight aggregation on the cached DataFrame (results are LRU-cached).
    """
    filters = clean_filters(filters)
    if not filters:
        stored = store.get_result(dataset_id, "insights")
        return {"filtered": False, "empty": False, "kpis": stored["kpis"], "insights": stored["cards"],
                "charts": store.get_charts(dataset_id, "dashboard"), "rows": stored["kpis"]["rows"]}

    key = (dataset_id, json.dumps(filters, sort_keys=True))
    cached = _filter_cache.get(key)
    if cached is not None:
        return cached

    df = apply_filters(store.get_dataframe(dataset_id), filters)
    if df.empty:
        return {"filtered": True, "empty": True, "rows": 0, "message": "No records match the selected filters."}
    kpis = compute_kpis(df, set(store.get_result(dataset_id, "vip_ids", [])))
    payload = {"filtered": True, "empty": False, "kpis": kpis, "insights": generate_insights(df, kpis)["cards"],
               "charts": viz.figures_to_json(viz.build_dashboard_charts(df)), "rows": int(len(df))}
    _filter_cache.set(key, payload)
    return payload


def search_customers(store: DataStore, dataset_id: str, query: str, limit: int = 15) -> list[str]:
    """Type-ahead for the customer filter."""
    ids = store.get_dataframe(dataset_id)["CustomerID"].drop_duplicates()
    query = query.strip().lower()
    hits = ids[ids.str.lower().str.contains(query, regex=False)] if query else ids
    return hits.head(limit).tolist()


def preview_page(store: DataStore, dataset_id: str, page: int, per_page: int, query: str) -> dict:
    """Server-side search + pagination for the dataset preview table."""
    df = store.get_dataframe(dataset_id)[DISPLAY_COLUMNS]
    if query.strip():
        q = query.strip()
        mask = None
        for col in ("InvoiceNo", "StockCode", "Product", "Category", "CustomerID", "Country"):
            hit = df[col].str.contains(q, case=False, regex=False, na=False)
            mask = hit if mask is None else (mask | hit)
        df = df[mask]
    total = int(len(df))
    pages = max(1, -(-total // per_page))
    page = min(max(1, page), pages)
    chunk = df.iloc[(page - 1) * per_page: page * per_page].copy()
    chunk["InvoiceDate"] = chunk["InvoiceDate"].dt.strftime("%Y-%m-%d %H:%M")
    chunk["UnitPrice"] = chunk["UnitPrice"].round(2)
    chunk["TotalPrice"] = chunk["TotalPrice"].round(2)
    return {"columns": DISPLAY_COLUMNS, "rows": chunk.values.tolist(), "page": page, "pages": pages, "total": total}
