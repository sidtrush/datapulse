"""Segmentation, recommendations, insights and the Plotly figures."""
from __future__ import annotations

import json

import pandas as pd
import pytest

from analytics import visualization as viz
from analytics.insights import compute_forecast, compute_kpis, generate_insights, revenue_growth
from analytics.recommendation import build_recommendations
from analytics.segmentation import SEGMENT_LADDERS, compute_rfm, run_segmentation
from analytics.utils import complete_months, partial_months


# ── RFM + K-Means ────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def seg(clean_orders):
    return run_segmentation(clean_orders)


def test_rfm_has_one_row_per_customer(clean_orders):
    rfm = compute_rfm(clean_orders)
    assert len(rfm) == clean_orders["CustomerID"].nunique()
    assert (rfm["Recency"] >= 0).all() and (rfm["Frequency"] >= 1).all()
    assert rfm["Monetary"].sum() == pytest.approx(clean_orders["TotalPrice"].sum(), abs=1.0)


def test_k_is_chosen_automatically_within_the_business_range(seg):
    assert 3 <= seg.summary["k"] <= 5
    assert [s["k"] for s in seg.summary["k_scores"]] == list(range(3, 3 + len(seg.summary["k_scores"])))
    assert seg.rfm["Cluster"].nunique() == seg.summary["k"]


def test_segments_use_the_business_labels_best_to_worst(seg):
    ladder = SEGMENT_LADDERS[seg.summary["k"]]
    assert set(seg.rfm["Segment"]) <= set(ladder)
    assert seg.stats["Segment"].tolist() == [s for s in ladder if s in set(seg.rfm["Segment"])]
    revenue = seg.stats.set_index("Segment")["AvgMonetary"]
    assert revenue.iloc[0] >= revenue.iloc[-1]                      # VIP spend ≥ weakest segment spend
    assert seg.stats["CustomerShare"].sum() == pytest.approx(100, abs=0.5)
    assert seg.stats["RevenueShare"].sum() == pytest.approx(100, abs=0.5)


def test_vip_ids_match_the_vip_segment(seg):
    vip = set(seg.rfm.loc[seg.rfm["Segment"] == "VIP Customers", "CustomerID"])
    assert set(seg.summary["vip_ids"]) == vip and seg.summary["vip_count"] == len(vip)


def test_segmentation_is_deterministic(clean_orders, seg):
    again = run_segmentation(clean_orders)
    pd.testing.assert_frame_equal(seg.rfm.reset_index(drop=True), again.rfm.reset_index(drop=True))


def test_tiny_customer_base_does_not_crash(clean_orders):
    few = clean_orders[clean_orders["CustomerID"].isin(clean_orders["CustomerID"].unique()[:3])]
    result = run_segmentation(few)
    assert len(result.rfm) == 3 and result.summary["k"] >= 1


# ── recommendations ──────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def rec(clean_orders):
    return build_recommendations(clean_orders, pool_size=12)


def test_pool_is_ordered_unique_and_explained(rec):
    assert 5 < len(rec.pool) <= 12
    assert [p["rank"] for p in rec.pool] == list(range(1, len(rec.pool) + 1))
    assert len({p["product"] for p in rec.pool}) == len(rec.pool)
    reasons = {"Frequently purchased together", "Popular among repeat customers", "High demand product",
               "Trending product", "Customer favourite"}
    assert all(p["reason"] in reasons and p["detail"] for p in rec.pool)


def test_no_similarity_scores_are_stored_anywhere(rec):
    def keys(node):
        if isinstance(node, dict):
            for key, value in node.items():
                yield str(key).lower()
                yield from keys(value)
        elif isinstance(node, (list, tuple)):
            for value in node:
                yield from keys(value)

    stored = {"pool": rec.pool, "fbt": rec.frequently_bought, "leaders": rec.leaders, "stats": rec.stats,
              "network": rec.network, "categories": rec.category_distribution}
    forbidden = ("score", "similarity", "cosine")
    assert not [k for k in keys(stored) if any(word in k for word in forbidden)]


def test_frequently_bought_together_and_category_mix(rec, clean_orders):
    assert rec.frequently_bought and all(p["a"] != p["b"] and p["orders"] >= 1 for p in rec.frequently_bought)
    assert set(rec.category_distribution) <= set(clean_orders["Category"])
    assert sum(rec.category_distribution.values()) == len(rec.pool)


def test_network_edges_reference_existing_nodes(rec):
    count = len(rec.network["nodes"])
    assert count and all(0 <= a < count and 0 <= b < count and a != b for a, b in rec.network["edges"])


def test_single_product_catalogue_returns_an_empty_result(clean_orders):
    one = clean_orders[clean_orders["Product"] == clean_orders["Product"].iloc[0]]
    assert build_recommendations(one).pool == []


# ── KPIs & insights ──────────────────────────────────────────────────────────
def test_kpis_match_the_data(clean_orders, seg):
    kpis = compute_kpis(clean_orders, set(seg.summary["vip_ids"]))
    assert kpis["total_revenue"] == pytest.approx(clean_orders["TotalPrice"].sum(), rel=1e-6)
    assert kpis["total_customers"] == clean_orders["CustomerID"].nunique()
    assert kpis["total_orders"] == clean_orders["InvoiceNo"].nunique()
    assert kpis["total_products"] == clean_orders["Product"].nunique()
    assert kpis["avg_order_value"] == pytest.approx(kpis["total_revenue"] / kpis["total_orders"], rel=1e-6)
    assert kpis["rows"] == len(clean_orders)
    assert kpis["vip_customers"] == seg.summary["vip_count"]


def test_insight_cards_are_complete(clean_orders, seg):
    kpis = compute_kpis(clean_orders, set(seg.summary["vip_ids"]))
    insights = generate_insights(clean_orders, kpis, {"missing_values": 3, "duplicates_removed": 2})
    assert len(insights["cards"]) >= 6
    for card in insights["cards"]:
        assert card["title"] and card["value"] and card["detail"] and card["icon"] and card["tone"]


def test_forecast_and_growth_ignore_incomplete_months(clean_orders):
    monthly = clean_orders.groupby("InvoiceMonth")["TotalPrice"].sum()
    partial = partial_months(clean_orders)
    assert set(complete_months(clean_orders, monthly.to_frame("rev")).index).isdisjoint(set(partial))
    forecast = compute_forecast(clean_orders)
    assert forecast is None or len(forecast["future_y"]) == 3
    growth = revenue_growth(clean_orders)
    assert growth is None or isinstance(growth, float)


# ── charts ───────────────────────────────────────────────────────────────────
def test_every_dashboard_chart_is_interactive_plotly_json(clean_orders):
    charts = viz.figures_to_json(viz.build_dashboard_charts(clean_orders))
    assert len(charts) >= 8
    for key, payload in charts.items():
        figure = json.loads(payload)
        assert figure["data"], key
        assert "layout" in figure


def test_segmentation_and_recommendation_charts(clean_orders, seg, rec):
    summary = {k: v for k, v in seg.summary.items() if k != "vip_ids"}
    seg_charts = viz.build_segmentation_charts(seg.rfm, seg.stats, summary, 4000)
    for expected in ("rfm_scatter", "cluster_distribution", "revenue_by_cluster", "customers_by_cluster", "rfm_radar"):
        assert expected in seg_charts, expected
    rec_charts = viz.build_recommendation_charts(rec)
    assert {"rec_network", "rec_fbt", "rec_top", "rec_categories"} <= set(rec_charts)


def test_matplotlib_is_not_used_anywhere():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1]
    offenders = []
    for path in list(root.glob("*.py")) + list((root / "analytics").glob("*.py")):
        if re.search(r"^\s*(import|from)\s+matplotlib", path.read_text(encoding="utf-8"), re.M):
            offenders.append(path.name)
    assert not offenders
