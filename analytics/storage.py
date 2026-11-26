"""
MongoDB persistence layer (repository pattern).

Collections
-----------
datasets           one document per upload (metadata, KPIs, status, report info)
cleaned_records    the preprocessed rows (system of record for the cleaned data)
customer_segments  one document per customer with RFM values and segment label
charts             pre-generated Plotly figures (JSON) per dataset / page
results            JSON payloads: kpis, insights, segmentation, recommendations …
jobs               progress of background jobs (upload pipeline, report generation)

Heavy computation happens once, right after upload.  Pages only *read* from
these collections, so a page refresh never triggers recomputation.
A small in-process LRU cache + an on-disk pickle keep the cleaned DataFrame
available for fast, filter-driven aggregation without re-reading MongoDB.
"""
from __future__ import annotations

import datetime as dt
import logging
import shutil
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .utils import to_native

log = logging.getLogger(__name__)

DATETIME_COLUMNS = ("InvoiceDate", "InvoiceMonth")


class StorageUnavailable(RuntimeError):
    """Raised when MongoDB cannot be reached."""


class DataStore:
    def __init__(self, uri: str, db_name: str, output_dir: Path, timeout_ms: int = 4000,
                 use_mock: bool = False, batch_size: int = 5000, cache_size: int = 3):
        self.uri, self.db_name = uri, db_name
        self.output_dir = Path(output_dir)
        self.timeout_ms, self.use_mock, self.batch = timeout_ms, use_mock, batch_size
        self.available, self.error = False, ""
        self.client, self.db = None, None
        self._cache: OrderedDict[str, pd.DataFrame] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.RLock()
        self.connect()

    # ── connection ───────────────────────────────────────────────────────
    def connect(self) -> bool:
        """(Re)connect to MongoDB.  Never raises; sets ``available``/``error``."""
        try:
            if self.use_mock:
                import mongomock  # dev / test only

                if self.client is None:
                    self.client = mongomock.MongoClient()
            else:
                from pymongo import MongoClient

                self.client = MongoClient(self.uri, serverSelectionTimeoutMS=self.timeout_ms)
                self.client.admin.command("ping")
            self.db = self.client[self.db_name]
            self._ensure_indexes()
            self.available, self.error = True, ""
            log.info("MongoDB connected (%s / %s)%s", self.uri, self.db_name, " [mock]" if self.use_mock else "")
        except Exception as exc:  # noqa: BLE001 – we want to report *any* failure
            self.available, self.error = False, str(exc)
            log.error("MongoDB connection failed: %s", exc)
        return self.available

    def ensure(self) -> None:
        if not self.available and not self.connect():
            raise StorageUnavailable(self.error or "MongoDB is not reachable")

    def _ensure_indexes(self) -> None:
        db = self.db
        db.datasets.create_index([("uploaded_at", -1)])
        db.cleaned_records.create_index([("dataset_id", 1), ("_r", 1)])
        db.customer_segments.create_index([("dataset_id", 1), ("Segment", 1)])
        db.charts.create_index([("dataset_id", 1), ("scope", 1), ("key", 1)])
        db.results.create_index([("dataset_id", 1), ("kind", 1)], unique=True)
        db.jobs.create_index([("created_at", -1)])

    # ── paths ────────────────────────────────────────────────────────────
    def dataset_dir(self, dataset_id: str) -> Path:
        path = self.output_dir / dataset_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ── datasets ─────────────────────────────────────────────────────────
    @staticmethod
    def _public(doc: dict | None) -> dict | None:
        if doc is None:
            return None
        doc = dict(doc)
        doc["id"] = doc.pop("_id")
        return doc

    def create_dataset(self, doc: dict) -> None:
        self.ensure()
        self.db.datasets.insert_one(doc)

    def update_dataset(self, dataset_id: str, **fields: Any) -> None:
        self.ensure()
        self.db.datasets.update_one({"_id": dataset_id}, {"$set": to_native(fields)})

    def get_dataset(self, dataset_id: str) -> dict | None:
        self.ensure()
        return self._public(self.db.datasets.find_one({"_id": dataset_id}))

    def get_active_dataset(self) -> dict | None:
        """The dataset every page currently displays (latest successful upload)."""
        self.ensure()
        doc = self.db.datasets.find_one({"active": True, "status": "ready"})
        if doc is None:
            docs = list(self.db.datasets.find({"status": "ready"}).sort("uploaded_at", -1).limit(1))
            doc = docs[0] if docs else None
        return self._public(doc)

    def set_active(self, dataset_id: str) -> None:
        self.ensure()
        self.db.datasets.update_many({}, {"$set": {"active": False}})
        self.db.datasets.update_one({"_id": dataset_id}, {"$set": {"active": True}})

    def list_datasets(self, limit: int = 8) -> list[dict]:
        self.ensure()
        cur = self.db.datasets.find({}).sort("uploaded_at", -1).limit(limit)
        return [self._public(d) for d in cur]

    def delete_dataset(self, dataset_id: str) -> None:
        """Remove a dataset and everything derived from it (DB documents + files)."""
        self.ensure()
        for name in ("cleaned_records", "customer_segments", "charts", "results"):
            self.db[name].delete_many({"dataset_id": dataset_id})
        self.db.datasets.delete_one({"_id": dataset_id})
        with self._lock:
            self._cache.pop(dataset_id, None)
        shutil.rmtree(self.output_dir / dataset_id, ignore_errors=True)

    # ── cleaned records / DataFrame cache ───────────────────────────────
    def save_cleaned_records(self, dataset_id: str, df: pd.DataFrame) -> None:
        """Persist the cleaned rows in MongoDB (batched) and on disk (fast reload)."""
        self.ensure()
        coll = self.db.cleaned_records
        coll.delete_many({"dataset_id": dataset_id})
        for start in range(0, len(df), self.batch):
            records = df.iloc[start:start + self.batch].to_dict("records")
            for i, rec in enumerate(records):
                rec["dataset_id"], rec["_r"] = dataset_id, start + i
                for key, val in rec.items():
                    if isinstance(val, pd.Timestamp):
                        rec[key] = val.to_pydatetime()
                    elif isinstance(val, np.generic):
                        rec[key] = val.item()
            coll.insert_many(records, ordered=False)
        df.to_pickle(self.dataset_dir(dataset_id) / "cleaned.pkl")
        with self._lock:
            self._cache[dataset_id] = df
            self._trim_cache()

    def get_dataframe(self, dataset_id: str) -> pd.DataFrame:
        """Cleaned DataFrame: memory cache → disk pickle → MongoDB."""
        with self._lock:
            if dataset_id in self._cache:
                self._cache.move_to_end(dataset_id)
                return self._cache[dataset_id]
        pkl = self.output_dir / dataset_id / "cleaned.pkl"
        if pkl.exists():
            df = pd.read_pickle(pkl)
        else:
            self.ensure()
            cur = self.db.cleaned_records.find({"dataset_id": dataset_id}, {"dataset_id": 0}).sort("_r", 1)
            df = pd.DataFrame(list(cur))
            if df.empty:
                raise KeyError(f"No cleaned records stored for dataset {dataset_id}")
            df = df.drop(columns=["_id", "_r"], errors="ignore")
            for col in DATETIME_COLUMNS:
                if col in df.columns:
                    df[col] = pd.to_datetime(df[col])
        with self._lock:
            self._cache[dataset_id] = df
            self._trim_cache()
        return df

    def _trim_cache(self) -> None:
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)

    # ── customer segments ───────────────────────────────────────────────
    def save_customer_segments(self, dataset_id: str, rfm: pd.DataFrame) -> None:
        self.ensure()
        coll = self.db.customer_segments
        coll.delete_many({"dataset_id": dataset_id})
        for start in range(0, len(rfm), self.batch):
            docs = to_native(rfm.iloc[start:start + self.batch].to_dict("records"))
            for doc in docs:
                doc["dataset_id"] = dataset_id
            coll.insert_many(docs, ordered=False)

    def get_customer_segments(self, dataset_id: str, segment: str | None = None, limit: int = 0) -> pd.DataFrame:
        self.ensure()
        query: dict = {"dataset_id": dataset_id}
        if segment:
            query["Segment"] = segment
        cur = self.db.customer_segments.find(query, {"_id": 0, "dataset_id": 0}).sort("Monetary", -1)
        if limit:
            cur = cur.limit(limit)
        return pd.DataFrame(list(cur))

    # ── charts ───────────────────────────────────────────────────────────
    def save_charts(self, dataset_id: str, scope: str, charts: dict[str, str]) -> None:
        """Store Plotly figures as JSON strings, keyed per page scope."""
        self.ensure()
        self.db.charts.delete_many({"dataset_id": dataset_id, "scope": scope})
        docs = [{"dataset_id": dataset_id, "scope": scope, "key": key, "figure": fig_json, "order": i}
                for i, (key, fig_json) in enumerate(charts.items())]
        if docs:
            self.db.charts.insert_many(docs)

    def get_charts(self, dataset_id: str, scope: str) -> dict[str, str]:
        self.ensure()
        cur = self.db.charts.find({"dataset_id": dataset_id, "scope": scope}).sort("order", 1)
        return {d["key"]: d["figure"] for d in cur}

    # ── JSON results ─────────────────────────────────────────────────────
    def save_result(self, dataset_id: str, kind: str, payload: Any) -> None:
        self.ensure()
        self.db.results.replace_one({"dataset_id": dataset_id, "kind": kind},
                                    {"dataset_id": dataset_id, "kind": kind, "payload": to_native(payload),
                                     "created_at": dt.datetime.now(dt.timezone.utc)}, upsert=True)

    def get_result(self, dataset_id: str, kind: str, default: Any = None) -> Any:
        self.ensure()
        doc = self.db.results.find_one({"dataset_id": dataset_id, "kind": kind})
        return doc["payload"] if doc else default

    # ── jobs ─────────────────────────────────────────────────────────────
    def create_job(self, job_id: str, kind: str, dataset_id: str | None = None) -> None:
        self.ensure()
        self.db.jobs.insert_one({"_id": job_id, "kind": kind, "dataset_id": dataset_id, "status": "queued",
                                 "stage": "Queued", "progress": 0, "error": None,
                                 "created_at": dt.datetime.now(dt.timezone.utc)})

    def update_job(self, job_id: str, **fields: Any) -> None:
        self.ensure()
        self.db.jobs.update_one({"_id": job_id}, {"$set": to_native(fields)})

    def get_job(self, job_id: str) -> dict | None:
        self.ensure()
        return self._public(self.db.jobs.find_one({"_id": job_id}))
