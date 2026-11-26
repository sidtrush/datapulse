"""DataPulse Flask application: pages, upload, background jobs, exports and the JSON API."""
from __future__ import annotations

import atexit
import datetime as dt
import functools
import gzip
import hashlib
import html
import io
import json
import logging
import os
import re
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import plotly.io as pio
import plotly.offline
from flask import (Blueprint, Flask, Response, abort, current_app, g, jsonify, render_template, request, send_file,
                   url_for)
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge
from werkzeug.utils import secure_filename

from analytics import pipeline
from analytics.preprocess import DISPLAY_COLUMNS, apply_filters
from analytics.storage import DataStore, StorageUnavailable
from analytics.theme import REASON_COLORS, SEGMENT_COLORS, to_light_theme
from analytics.utils import KALEIDO_LOCK, money, number, pct, to_native
from analytics.visualization import CHART_TITLES
from config import Config

try:  # pymongo is a hard dependency, but keep the import local so that a broken install gives a clear page
    from pymongo.errors import PyMongoError
except ImportError:  # pragma: no cover
    PyMongoError = StorageUnavailable  # type: ignore[assignment,misc]

log = logging.getLogger("datapulse")
bp = Blueprint("main", __name__)

CHART_SCOPES = ("dashboard", "segmentation", "recommendations")
TALL_CHARTS = {"rfm_scatter", "rec_network"}
EXPORT_FORMATS = {"csv", "xlsx", "json"}


# ═══════════════════════════════════════════════════════════════════════════
# helpers
# ═══════════════════════════════════════════════════════════════════════════
def svc() -> SimpleNamespace:
    return current_app.extensions["datapulse"]


def wants_json() -> bool:
    return request.path.startswith(("/api/", "/upload")) or request.headers.get("X-Requested-With") == "XMLHttpRequest"


def json_error(message: str, status: int = 400, **extra: Any) -> Response:
    resp = jsonify({"error": message, "code": status, **extra})
    resp.status_code = status
    return resp


def active_dataset() -> dict | None:
    """The dataset every page shows (cached for the duration of one request)."""
    if "active_dataset" not in g:
        g.active_dataset = svc().store.get_active_dataset()
    return g.active_dataset


def require_dataset() -> dict:
    ds = active_dataset()
    if ds is None:
        abort(404, description="No dataset has been uploaded yet. Upload a CSV, XLSX or JSON file to get started.")
    return ds


def json_with_charts(payload: dict, charts: dict[str, str] | None = None) -> Response:
    """JSON response that embeds Plotly figures *without* re-parsing them (they are stored as JSON strings)."""
    body = json.dumps(to_native(payload))
    if charts is not None:
        raw = ",".join(f"{json.dumps(key)}:{fig}" for key, fig in charts.items())
        body = f'{body[:-1]}{"," if len(body) > 2 else ""}"charts":{{{raw}}}}}'
    resp = Response(body, mimetype="application/json")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def safe_stem(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem).strip("._")[:60] or "dataset"


def parse_filters(raw: str | dict | None) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            abort(400, description="The filters parameter is not valid JSON.")
    return pipeline.clean_filters(raw if isinstance(raw, dict) else {})


def requested_format(default: str = "csv") -> str:
    fmt = (request.args.get("format") or default).lower()
    if fmt not in EXPORT_FORMATS:
        abort(400, description=f"Unsupported export format '{fmt}'. Use csv, xlsx or json.")
    return fmt


def tabular_response(sheets: dict[str, pd.DataFrame], fmt: str, base_name: str, json_payload: Any = None) -> Response:
    """Download of one or more tables as CSV (first sheet), XLSX (all sheets) or JSON."""
    stamp = dt.datetime.now().strftime("%Y%m%d")
    filename = f"{base_name}_{stamp}.{fmt}"
    if fmt == "json":
        body = json_payload if json_payload is not None else {name: frame.to_dict("records") for name, frame in sheets.items()}
        data = json.dumps(to_native(body), indent=2, ensure_ascii=False).encode("utf-8")
        mimetype = "application/json"
    elif fmt == "xlsx":
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            for name, frame in sheets.items():
                frame.to_excel(writer, sheet_name=name[:31], index=False)
                sheet = writer.sheets[name[:31]]
                for idx, column in enumerate(frame.columns, 1):          # readable column widths
                    width = min(60, max(len(str(column)), *(len(str(v)) for v in frame[column].head(200))) + 2) if len(frame) else 14
                    sheet.column_dimensions[sheet.cell(row=1, column=idx).column_letter].width = width
                sheet.freeze_panes = "A2"
        data, mimetype = buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        first = next(iter(sheets.values()))
        data, mimetype = first.to_csv(index=False).encode("utf-8-sig"), "text/csv"       # BOM: Excel opens UTF-8 correctly
    return send_file(io.BytesIO(data), mimetype=mimetype, as_attachment=True, download_name=filename)


@functools.lru_cache(maxsize=1)
def _plotly_bundle() -> tuple[bytes, bytes, str]:
    """plotly.js shipped with the installed ``plotly`` package (always matches the figures we generate)."""
    raw = plotly.offline.get_plotlyjs().encode("utf-8")
    return raw, gzip.compress(raw, 6), hashlib.md5(raw).hexdigest()


def report_file(ds: dict) -> Path:
    return svc().store.dataset_dir(ds["id"]) / "report.pdf"


def report_summary(ds: dict) -> dict:
    """Public view of ``dataset.report`` (never leaks server paths)."""
    rep = ds.get("report") or {"status": "none"}
    out = {"status": rep.get("status", "none"), "job_id": rep.get("job_id"), "error": rep.get("error")}
    if rep.get("status") == "ready" and report_file(ds).exists():
        version = re.sub(r"\D", "", rep.get("generated_at", "")) or "0"
        out.update(pages=rep.get("pages"), size_human=rep.get("size_human"), generated_at=rep.get("generated_at"),
                   generation_seconds=rep.get("generation_seconds"), warnings=rep.get("warnings", []),
                   preview_url=url_for("main.report_preview", v=version),
                   download_url=url_for("main.report_download"), print_url=url_for("main.report_print", v=version))
    elif rep.get("status") == "ready":
        out["status"] = "none"                              # file was deleted from disk – it must be generated again
    return out


def dataset_card(ds: dict | None) -> dict | None:
    """Small, template-friendly summary of a dataset document."""
    if not ds:
        return None
    meta = ds.get("meta") or {}
    return {"id": ds["id"], "filename": ds.get("filename", ""), "format": (ds.get("format") or "").upper(),
            "uploaded_at": ds.get("uploaded_at"), "status": ds.get("status"), "active": bool(ds.get("active")),
            "rows": meta.get("final_rows"), "columns": meta.get("original_columns"),
            "date_min": (meta.get("date_min") or "")[:10], "date_max": (meta.get("date_max") or "")[:10]}


# ═══════════════════════════════════════════════════════════════════════════
# pages
# ═══════════════════════════════════════════════════════════════════════════
@bp.get("/")
def dashboard():
    ds = active_dataset()
    ctx: dict[str, Any] = {"page": "dashboard", "title": "Dashboard", "ds": ds}
    if ds:
        ctx.update(meta=ds["meta"], filter_options=svc().store.get_result(ds["id"], "filter_options", {}),
                   preview_size=svc().cfg["PREVIEW_PAGE_SIZE"], report=report_summary(ds))
    return render_template("index.html", **ctx)


@bp.get("/segmentation")
def segmentation():
    ds = active_dataset()
    ctx: dict[str, Any] = {"page": "segmentation", "title": "Customer Segmentation", "ds": ds}
    if ds:
        seg = svc().store.get_result(ds["id"], "segmentation", {})
        stats = seg.get("stats", [])
        ctx.update(summary=seg.get("summary", {}), stats=stats, segment_colors=SEGMENT_COLORS,
                   segments=[s["Segment"] for s in stats])
    return render_template("segmentation.html", **ctx)


@bp.get("/recommendations")
def recommendations():
    ds = active_dataset()
    ctx: dict[str, Any] = {"page": "recommendations", "title": "Product Recommendations", "ds": ds}
    if ds:
        rec = svc().store.get_result(ds["id"], "recommendations", {})
        page_size = svc().cfg["RECOMMENDATION_PAGE_SIZE"]
        pool = rec.get("pool", [])
        ctx.update(first_items=[public_recommendation(p) for p in pool[:page_size]], pool_size=len(pool),
                   page_size=page_size, fbt=(rec.get("frequently_bought") or [])[:8], stats=rec.get("stats", {}),
                   reasons=list(REASON_COLORS.items()))
    return render_template("recommendations.html", **ctx)


def public_recommendation(item: dict) -> dict:
    """What the browser may see of a recommendation: name, category and the human-readable reason.

    Similarity scores are deliberately never exposed – neither here, nor in the UI, exports or PDF.
    """
    return {"rank": item["rank"], "product": item["product"], "category": item.get("category", ""),
            "reason": item["reason"], "detail": item.get("detail", ""), "color": REASON_COLORS.get(item["reason"], "#7C3AED")}


# ═══════════════════════════════════════════════════════════════════════════
# upload + background jobs
# ═══════════════════════════════════════════════════════════════════════════
@bp.post("/upload")
def upload():
    s = svc()
    s.store.ensure()
    file = request.files.get("file")
    if file is None or not file.filename:
        return json_error("Choose a CSV, XLSX or JSON file to upload.", 400)

    original = Path(file.filename.replace("\\", "/")).name
    ext = Path(original).suffix.lower().lstrip(".")
    if ext not in s.cfg["ALLOWED_EXTENSIONS"]:
        return json_error(f"'{original}' is not a supported file type. Upload a CSV, XLSX or JSON file.", 415)

    safe = secure_filename(original) or f"dataset.{ext}"
    destination = Path(s.cfg["UPLOAD_FOLDER"]) / f"{uuid.uuid4().hex[:10]}_{safe}"
    file.save(destination)
    if destination.stat().st_size == 0:
        destination.unlink(missing_ok=True)
        return json_error("The uploaded file is empty.", 400)

    job = pipeline.submit_upload(s.store, s.cfg, s.executor, destination, original)
    return jsonify({**job, "stages": [stage for stage, _ in pipeline.STAGES], "filename": original}), 202


@bp.get("/api/jobs/<job_id>")
def api_job(job_id: str):
    job = svc().store.get_job(job_id)
    if job is None:
        return json_error("This job no longer exists.", 404)
    return jsonify({"id": job["id"], "kind": job.get("kind"), "status": job.get("status"), "stage": job.get("stage"),
                    "progress": job.get("progress", 0), "error": job.get("error"), "redirect": job.get("redirect"),
                    "dataset_id": job.get("dataset_id")})


@bp.get("/api/datasets")
def api_datasets():
    items = [dataset_card(d) for d in svc().store.list_datasets(limit=8)]
    return jsonify({"datasets": items})


@bp.post("/api/datasets/<dataset_id>/activate")
def api_activate(dataset_id: str):
    store = svc().store
    ds = store.get_dataset(dataset_id)
    if not ds or ds.get("status") != "ready":
        return json_error("Only a dataset that finished processing can be opened.", 404)
    store.set_active(dataset_id)
    return jsonify({"ok": True, "redirect": url_for("main.dashboard")})


# ═══════════════════════════════════════════════════════════════════════════
# data APIs (read stored results)
# ═══════════════════════════════════════════════════════════════════════════
@bp.route("/api/dashboard", methods=["GET", "POST"])
def api_dashboard():
    ds = require_dataset()
    filters = (request.get_json(silent=True) or {}).get("filters") if request.method == "POST" else None
    payload = dict(pipeline.get_dashboard_payload(svc().store, ds["id"], filters))     # copy: the filter cache is shared
    charts = payload.pop("charts", None)
    payload["chart_titles"] = {k: CHART_TITLES[k] for k in (charts or {}) if k in CHART_TITLES}
    return json_with_charts(payload, charts)


@bp.get("/api/charts/<scope>")
def api_charts(scope: str):
    if scope not in CHART_SCOPES:
        return json_error("Unknown chart group.", 404)
    ds = require_dataset()
    charts = svc().store.get_charts(ds["id"], scope)
    return json_with_charts({"titles": {k: CHART_TITLES.get(k, k) for k in charts}}, charts)


@bp.get("/api/customers")
def api_customers():
    ds = require_dataset()
    query = request.args.get("q", "")[:60]
    return jsonify({"customers": pipeline.search_customers(svc().store, ds["id"], query)})


@bp.get("/api/preview")
def api_preview():
    ds = require_dataset()
    per_page = min(max(request.args.get("per_page", svc().cfg["PREVIEW_PAGE_SIZE"], type=int), 5), 100)
    data = pipeline.preview_page(svc().store, ds["id"], request.args.get("page", 1, type=int), per_page,
                                 request.args.get("q", "")[:80])
    return jsonify(data)


@bp.get("/api/segments/customers")
def api_segment_customers():
    ds = require_dataset()
    segment = request.args.get("segment") or None
    limit = min(max(request.args.get("limit", 25, type=int), 1), 200)
    frame = svc().store.get_customer_segments(ds["id"], segment=segment, limit=limit)
    columns = [c for c in ("CustomerID", "Segment", "Recency", "Frequency", "Monetary", "AvgOrderValue") if c in frame.columns]
    rows = frame[columns].round(2).values.tolist() if not frame.empty else []
    return jsonify({"columns": columns, "rows": to_native(rows), "segment": segment})


@bp.get("/api/recommendations")
def api_recommendations():
    """Next batch of recommendations from the stored, ordered pool ("Generate More Recommendations")."""
    ds = require_dataset()
    size = svc().cfg["RECOMMENDATION_PAGE_SIZE"]
    offset = max(request.args.get("offset", 0, type=int), 0)
    pool = (svc().store.get_result(ds["id"], "recommendations", {}) or {}).get("pool", [])
    chunk = pool[offset: offset + size]
    return jsonify({"items": [public_recommendation(p) for p in chunk], "offset": offset,
                    "next_offset": offset + len(chunk), "total": len(pool),
                    "has_more": offset + len(chunk) < len(pool)})


# ═══════════════════════════════════════════════════════════════════════════
# exports
# ═══════════════════════════════════════════════════════════════════════════
@bp.get("/export/insights")
def export_insights():
    ds = require_dataset()
    stored = svc().store.get_result(ds["id"], "insights", {})
    kpi_labels = [("total_revenue", "Total revenue"), ("total_customers", "Total customers"), ("total_orders", "Total orders"),
                  ("total_products", "Total products"), ("avg_order_value", "Average order value"),
                  ("avg_revenue_per_customer", "Average revenue per customer"), ("units_sold", "Units sold"),
                  ("vip_customers", "VIP customers"), ("customer_retention", "Customer retention (%)")]
    rows = [{"Section": "KPI", "Item": label, "Value": round(stored["kpis"][key], 2), "Detail": ""} for key, label in kpi_labels]
    rows += [{"Section": "Insight", "Item": c["title"], "Value": c["value"], "Detail": c["detail"]} for c in stored["cards"]]
    payload = {"dataset": ds["filename"], "kpis": stored["kpis"], "insights": stored["cards"],
               "executive_summary": (svc().store.get_result(ds["id"], "narrative", {}) or {}).get("executive_summary")}
    return tabular_response({"Insights": pd.DataFrame(rows)}, requested_format(), "datapulse_insights", payload)


@bp.get("/export/recommendations")
def export_recommendations():
    ds = require_dataset()
    rec = svc().store.get_result(ds["id"], "recommendations", {})
    pool = pd.DataFrame([{"Rank": p["rank"], "Product": p["product"], "Category": p["category"], "Reason": p["reason"],
                          "Explanation": p["detail"]} for p in rec.get("pool", [])])
    fbt = pd.DataFrame([{"Product": p["a"], "Often bought with": p["b"], "Orders together": p["orders"]}
                        for p in rec.get("frequently_bought", [])])
    payload = {"dataset": ds["filename"], "recommendations": pool.to_dict("records"), "frequently_bought_together": fbt.to_dict("records")}
    return tabular_response({"Recommendations": pool, "Frequently bought together": fbt}, requested_format(),
                            "datapulse_recommendations", payload)


@bp.get("/export/segments")
def export_segments():
    ds = require_dataset()
    frame = svc().store.get_customer_segments(ds["id"], segment=request.args.get("segment") or None)
    return tabular_response({"Customer segments": frame.round(2)}, requested_format(), "datapulse_customer_segments")


@bp.get("/export/dataset")
def export_dataset():
    ds = require_dataset()
    filters = parse_filters(request.args.get("filters"))
    fmt = requested_format()
    frame = apply_filters(svc().store.get_dataframe(ds["id"]), filters)[DISPLAY_COLUMNS]
    if frame.empty:
        abort(400, description="No records match the selected filters, so there is nothing to export.")
    if fmt == "xlsx" and len(frame) > 1_000_000:
        abort(400, description="The result has more rows than an Excel sheet can hold. Export it as CSV instead.")
    out = frame.copy()
    out["InvoiceDate"] = out["InvoiceDate"].dt.strftime("%Y-%m-%d %H:%M:%S")
    sheets = {"Dataset": out}
    if fmt == "xlsx":
        applied = [{"Filter": k, "Value": ", ".join(map(str, v)) if isinstance(v, list) else v} for k, v in filters.items()]
        sheets["Applied filters"] = pd.DataFrame(applied or [{"Filter": "None", "Value": "All records"}])
    return tabular_response(sheets, fmt, f"datapulse_{safe_stem(ds['filename'])}{'_filtered' if filters else ''}",
                            json_payload=out.to_dict("records"))


@bp.get("/export/charts")
def export_charts():
    """All charts of a page as a ZIP of high-resolution PNGs (Kaleido) or one interactive HTML file."""
    ds = require_dataset()
    scope = request.args.get("scope", "dashboard")
    if scope not in CHART_SCOPES:
        abort(400, description="Unknown chart group.")
    fmt = request.args.get("format", "png").lower()
    if fmt not in ("png", "html"):
        abort(400, description="Charts can be exported as png or html.")
    store = svc().store
    if scope == "dashboard":
        filters = parse_filters(request.args.get("filters"))
        payload = pipeline.get_dashboard_payload(store, ds["id"], filters)
        if payload.get("empty"):
            abort(400, description="No records match the selected filters, so there are no charts to export.")
        charts = payload["charts"]
    else:
        charts = store.get_charts(ds["id"], scope)
    if not charts:
        abort(404, description="No charts are stored for this page yet.")

    stem = f"datapulse_{scope}_charts"
    if fmt == "html":
        cards, first = [], True
        for key, fig_json in charts.items():
            fig = pio.from_json(fig_json)
            fig.update_layout(height=520, autosize=True)
            fragment = pio.to_html(fig, full_html=False, include_plotlyjs=True if first else False,
                                   config={"responsive": True, "displaylogo": False})
            first = False
            cards.append(f'<section><h2>{CHART_TITLES.get(key, key)}</h2>{fragment}</section>')
        page = ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<title>DataPulse – {scope} charts</title><style>body{{margin:0;padding:28px;background:#0B1026;color:#E8ECFF;"
                "font-family:system-ui,Segoe UI,sans-serif}h1{margin:0 0 4px}p{color:#9AA5CE;margin:0 0 22px}"
                "section{background:#121A3A;border:1px solid #232E63;border-radius:16px;padding:16px 18px;margin-bottom:20px}"
                "h2{font-size:1rem;margin:0 0 8px}</style></head><body>"
                f"<h1>DataPulse</h1><p>{html.escape(ds['filename'])} – exported {dt.datetime.now():%d %b %Y, %H:%M}</p>"
                + "".join(cards) + "</body></html>")
        return send_file(io.BytesIO(page.encode("utf-8")), mimetype="text/html", as_attachment=True, download_name=f"{stem}.html")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for index, (key, fig_json) in enumerate(charts.items(), 1):
            width, height = (1200, 760) if key in TALL_CHARTS else (1200, 600)
            fig = to_light_theme(pio.from_json(fig_json), title=CHART_TITLES.get(key), font_size=14)
            with KALEIDO_LOCK:
                image = fig.to_image(format="png", width=width, height=height, scale=2)
            archive.writestr(f"{index:02d}_{key}.png", image)
    buffer.seek(0)
    return send_file(buffer, mimetype="application/zip", as_attachment=True, download_name=f"{stem}.zip")


# ═══════════════════════════════════════════════════════════════════════════
# PDF analytics report
# ═══════════════════════════════════════════════════════════════════════════
@bp.post("/api/report/generate")
def api_report_generate():
    """Start a background build (or return the finished report immediately unless ``force`` is set)."""
    s = svc()
    ds = require_dataset()
    force = bool((request.get_json(silent=True) or {}).get("force"))
    summary = report_summary(ds)
    if summary["status"] == "ready" and not force:
        return jsonify(summary)
    job_id = pipeline.queue_report(s.store, s.cfg, s.executor, ds["id"])
    return jsonify({"status": "queued", "job_id": job_id}), 202


@bp.get("/api/report/status")
def api_report_status():
    ds = require_dataset()
    summary = report_summary(ds)
    job = svc().store.get_job(summary["job_id"]) if summary.get("job_id") else None
    if job and summary["status"] in ("queued", "generating"):
        summary.update(stage=job.get("stage"), progress=job.get("progress", 0))
    return jsonify(summary)


def _pdf_response(as_attachment: bool) -> Response:
    ds = require_dataset()
    path = report_file(ds)
    if not path.exists():
        abort(404, description="The report has not been generated yet. Use Export Analytics Report to create it.")
    name = f"DataPulse_Analytics_Report_{safe_stem(ds['filename'])}_{dt.datetime.now():%Y%m%d}.pdf"
    resp = send_file(path, mimetype="application/pdf", as_attachment=as_attachment, download_name=name, conditional=True,
                     max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.get("/report/preview")
def report_preview():
    return _pdf_response(as_attachment=False)


@bp.get("/report/download")
def report_download():
    return _pdf_response(as_attachment=True)


@bp.get("/report/print")
def report_print():
    """Stand-alone print view: shows the PDF and opens the browser's print dialog."""
    ds = require_dataset()
    if not report_file(ds).exists():
        abort(404, description="The report has not been generated yet. Use Export Analytics Report to create it.")
    return render_template("report_print.html", title="Print analytics report", ds=ds,
                           pdf_url=url_for("main.report_preview", v=request.args.get("v", "0")))


@bp.get("/vendor/plotly.min.js")
def plotly_js():
    """Serve plotly.js from the installed Python package: no CDN needed, version always matches the figures."""
    raw, packed, etag = _plotly_bundle()
    use_gzip = "gzip" in request.headers.get("Accept-Encoding", "")
    resp = Response(packed if use_gzip else raw, mimetype="application/javascript")
    if use_gzip:
        resp.headers["Content-Encoding"] = "gzip"
    resp.headers["Vary"] = "Accept-Encoding"
    resp.headers["Cache-Control"] = "public, max-age=2592000, immutable"
    resp.set_etag(etag)
    return resp.make_conditional(request)


@bp.get("/health")
def health():
    store = svc().store
    ok = store.available or store.connect()
    return jsonify({"status": "ok" if ok else "degraded", "mongodb": "connected" if ok else "unreachable",
                    "error": None if ok else store.error, "version": current_app.config["APP_VERSION"]}), (200 if ok else 503)


# ═══════════════════════════════════════════════════════════════════════════
# application factory
# ═══════════════════════════════════════════════════════════════════════════
def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__, static_folder="static", template_folder="templates")
    app.config.from_object(Config)
    app.config.update(overrides or {})
    for key in ("UPLOAD_FOLDER", "OUTPUT_FOLDER"):
        app.config[key] = Path(app.config[key])
        app.config[key].mkdir(parents=True, exist_ok=True)
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0 if app.debug else 3600

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    store = DataStore(app.config["MONGO_URI"], app.config["MONGO_DB_NAME"], app.config["OUTPUT_FOLDER"],
                      timeout_ms=app.config["MONGO_TIMEOUT_MS"], use_mock=app.config["USE_MONGOMOCK"],
                      batch_size=app.config["MONGO_INSERT_BATCH"])
    executor = ThreadPoolExecutor(max_workers=int(os.environ.get("DATAPULSE_WORKERS", "2")), thread_name_prefix="datapulse")
    atexit.register(executor.shutdown, wait=False, cancel_futures=True)
    app.extensions["datapulse"] = SimpleNamespace(store=store, executor=executor, cfg=app.config)
    app.register_blueprint(bp)

    # ── template helpers ─────────────────────────────────────────────────
    @app.template_filter("money")
    def _money(value: float) -> str:
        return money(value)

    @app.template_filter("number")
    def _number(value: float) -> str:
        return number(value)

    @app.template_filter("pct")
    def _pct(value: float) -> str:
        return pct(value)

    @app.template_filter("nice_date")
    def _nice_date(value: str | None) -> str:
        try:
            return dt.datetime.fromisoformat(str(value)).astimezone().strftime("%d %b %Y, %H:%M")
        except (TypeError, ValueError):
            return "-"

    @app.context_processor
    def inject_globals() -> dict:
        def asset(path: str) -> str:              # cache-busting static URLs (file mtime)
            file = Path(app.static_folder) / path
            version = int(file.stat().st_mtime) if file.exists() else 0
            return url_for("static", filename=path, v=version)

        current = None
        recent: list = []
        try:
            if store.available:
                current = dataset_card(active_dataset())
                recent = [dataset_card(d) for d in store.list_datasets(limit=5)]
        except Exception:  # noqa: BLE001 – the layout must render even when MongoDB is down
            current = None
        return {"asset": asset, "app_name": app.config["APP_NAME"], "app_tagline": app.config["APP_TAGLINE"],
                "app_subtitle": app.config["APP_SUBTITLE"], "app_version": app.config["APP_VERSION"],
                "copyright": app.config["COPYRIGHT"], "current": current, "recent_datasets": recent,
                "chart_titles": CHART_TITLES, "pipeline_stages": [stage for stage, _ in pipeline.STAGES],
                "max_upload_mb": int(app.config["MAX_CONTENT_LENGTH"] / (1024 * 1024)),
                "allowed_extensions": sorted(app.config["ALLOWED_EXTENSIONS"])}

    # ── request guards ───────────────────────────────────────────────────
    @app.before_request
    def require_xhr_for_writes():
        """State-changing calls must come from our own JavaScript (custom header => no cross-site form posts)."""
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.headers.get("X-Requested-With") != "XMLHttpRequest":
            return json_error("This request must be sent from the DataPulse application.", 400)
        return None

    @app.after_request
    def security_headers(resp: Response) -> Response:
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")          # the PDF preview iframe is same-origin
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    # ── error handling ───────────────────────────────────────────────────
    def error_view(status: int, title: str, message: str, hint: str = "") -> Response | tuple:
        if wants_json():
            return json_error(message, status)
        return render_template("error.html", status=status, error_title=title, message=message, hint=hint, page="error",
                               title=title), status

    @app.errorhandler(StorageUnavailable)
    @app.errorhandler(PyMongoError)
    def storage_down(exc: Exception):
        log.error("MongoDB unavailable: %s", exc)
        return error_view(503, "MongoDB is not reachable",
                          "DataPulse keeps all processed data in MongoDB, and the database did not respond.",
                          f"Start MongoDB (for example `mongod`, or `docker run -d -p 27017:27017 mongo`), check MONGO_URI "
                          f"(currently {app.config['MONGO_URI']}) and reload this page.")

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_exc: Exception):
        return error_view(413, "File is too large", f"The file exceeds the {int(app.config['MAX_CONTENT_LENGTH'] / 1048576)} MB upload limit.",
                          "Split the dataset or raise MAX_UPLOAD_MB in the environment.")

    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException):
        titles = {400: "Request not accepted", 404: "Nothing here yet", 405: "Method not allowed"}
        return error_view(exc.code or 500, titles.get(exc.code or 500, exc.name), exc.description or exc.name)

    @app.errorhandler(Exception)
    def unexpected(exc: Exception):
        log.exception("Unhandled error on %s", request.path)
        return error_view(500, "Something went wrong", "An unexpected error occurred while handling your request.",
                          "The details were written to the server log.")

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")),
                    debug=os.environ.get("FLASK_DEBUG", "0") == "1", use_reloader=False, threaded=True)
