"""
DataPulse – central configuration.

All tunables live here so that no module contains magic numbers or
environment-specific values.  Values can be overridden with environment
variables (or a local ``.env`` file).
"""
from __future__ import annotations

import os
from pathlib import Path

try:  # optional dependency – .env support
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

BASE_DIR = Path(__file__).resolve().parent


class Config:
    # ── Flask ────────────────────────────────────────────────
    SECRET_KEY = os.environ.get("SECRET_KEY", "datapulse-dev-secret-change-me")
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_MB", "100")) * 1024 * 1024
    JSON_SORT_KEYS = False

    # ── Folders ──────────────────────────────────────────────
    UPLOAD_FOLDER = BASE_DIR / "uploads"
    OUTPUT_FOLDER = BASE_DIR / "output"
    ALLOWED_EXTENSIONS = {"csv", "xlsx", "json"}

    # ── MongoDB ──────────────────────────────────────────────
    MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017")
    MONGO_DB_NAME = os.environ.get("MONGO_DB_NAME", "datapulse")
    MONGO_TIMEOUT_MS = int(os.environ.get("MONGO_TIMEOUT_MS", "4000"))
    USE_MONGOMOCK = os.environ.get("DATAPULSE_USE_MONGOMOCK", "0") == "1"
    MONGO_INSERT_BATCH = 5000

    # ── Branding ─────────────────────────────────────────────
    APP_NAME = "DataPulse"
    APP_TAGLINE = "Transforming Raw Data into Actionable Insights"
    APP_SUBTITLE = "Dynamic E-commerce Analytics & Recommendation Platform"
    APP_VERSION = "1.0.0"
    COPYRIGHT = "© 2026 DataPulse"

    # ── Analytics tunables ───────────────────────────────────
    MIN_VALID_ROWS = 10               # a dataset with fewer clean rows is rejected
    PREVIEW_PAGE_SIZE = 10
    KMEANS_MIN_K = 3                  # business-interpretable range of segments
    KMEANS_MAX_K = 5
    KMEANS_SILHOUETTE_TOLERANCE = 0.03
    SCATTER_MAX_POINTS = 4000         # keeps the Plotly scatter responsive
    RECOMMENDATION_POOL_SIZE = 100    # ordered list served by "Generate More"
    RECOMMENDATION_PAGE_SIZE = 5
    RECOMMENDER_MAX_PRODUCTS = 1500   # top-N products enter the similarity matrix
    FILTER_CACHE_SIZE = 64
