"""Shared fixtures for the DataPulse test-suite.

The suite never needs a MongoDB server: ``mongomock`` provides an in-memory database with the same API.
A synthetic but realistic order history is generated deterministically, so every run sees identical data.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analytics.preprocess import preprocess  # noqa: E402

CATALOGUE = [
    ("Ceramic Mug", "Kitchen"), ("Glass Tea Light Set", "Home Decor"), ("Tea Towel Set", "Kitchen"),
    ("Scented Soy Candle", "Home Decor"), ("Garden Trowel", "Garden"), ("Terracotta Plant Pot", "Garden"),
    ("Canvas Tote Bag", "Gifts & Accessories"), ("Greeting Card Bundle", "Gifts & Accessories"),
    ("Wooden Photo Frame", "Home Decor"), ("Cotton Cushion Cover", "Home Decor"),
    ("Hanging Bird Feeder", "Garden"), ("Enamel Mug", "Kitchen"),
    ("Gift Wrap Roll Set", "Gifts & Accessories"), ("Silk Scarf Floral", "Gifts & Accessories"),
    ("Storage Jar Trio", "Kitchen"), ("Watering Can", "Garden"),
]
COUNTRIES = ["United Kingdom", "Germany", "France", "Spain"]


def make_orders(n_customers: int = 90, seed: int = 7) -> pd.DataFrame:
    """Raw order lines in the shape of a typical e-commerce export (mixed behaviour, 12 months)."""
    rng = np.random.default_rng(seed)
    rows: list[dict] = []
    invoice = 600000
    start = pd.Timestamp("2024-01-01")
    for c in range(n_customers):
        cid = 12000 + c
        # a few "whales" order a lot and recently, a few churned early, the rest are in between
        tier = c % 9
        n_orders = 14 if tier == 0 else 1 if tier in (7, 8) else int(rng.integers(2, 6))
        last_day = 120 if tier in (7, 8) else 360
        country = COUNTRIES[c % len(COUNTRIES)] if c % 5 else COUNTRIES[0]
        favourites = rng.choice(len(CATALOGUE), size=5, replace=False)
        for _ in range(n_orders):
            invoice += 1
            day = int(rng.integers(0, last_day))
            when = start + pd.Timedelta(days=day, hours=int(rng.integers(8, 20)))
            for item in rng.choice(favourites, size=int(rng.integers(1, 4)), replace=False):
                name, category = CATALOGUE[item]
                rows.append({
                    "InvoiceNo": f"INV{invoice}", "StockCode": f"SKU{1000 + item}", "Description": name,
                    "Category": category, "Quantity": int(rng.integers(1, 8)),
                    "UnitPrice": round(float(2 + (item % 7) * 1.35), 2),
                    "InvoiceDate": when.strftime("%Y-%m-%d %H:%M:%S"), "CustomerID": float(cid),
                    "Country": country,
                })
    return pd.DataFrame(rows)


@pytest.fixture(scope="session")
def raw_orders() -> pd.DataFrame:
    return make_orders()


@pytest.fixture(scope="session")
def clean_orders(raw_orders) -> pd.DataFrame:
    return preprocess(raw_orders).df


@pytest.fixture(scope="session")
def orders_csv(tmp_path_factory, raw_orders) -> Path:
    path = tmp_path_factory.mktemp("data") / "orders.csv"
    raw_orders.to_csv(path, index=False)
    return path


# ── Flask application on an in-memory database ──────────────────────────────
@pytest.fixture(scope="session")
def app(tmp_path_factory):
    from app import create_app

    base = tmp_path_factory.mktemp("datapulse")
    application = create_app({
        "TESTING": True,
        "USE_MONGOMOCK": True,
        "UPLOAD_FOLDER": base / "uploads",
        "OUTPUT_FOLDER": base / "output",
        "SECRET_KEY": "test",
    })
    yield application


AJAX = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture()
def client(app):
    return app.test_client()


def wait_for_job(client, job_id: str, timeout: float = 90.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").get_json()
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.2)
    raise AssertionError(f"job {job_id} did not finish within {timeout}s")


@pytest.fixture(scope="session")
def loaded(app, orders_csv):
    """Upload the synthetic dataset once and wait for the full pipeline (shared by the route tests)."""
    client = app.test_client()
    with open(orders_csv, "rb") as handle:
        response = client.post("/upload", data={"file": (handle, "orders.csv")}, headers=AJAX,
                               content_type="multipart/form-data")
    assert response.status_code == 202, response.get_data(as_text=True)
    payload = response.get_json()
    job = wait_for_job(client, payload["job_id"])
    assert job["status"] == "done", job
    return payload
