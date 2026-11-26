"""
DataPulse – Business Intelligence report (PDF) generator.

Everything in the report is read from the results stored after the upload (MongoDB +
cleaned DataFrame) – no value is hard-coded, so every dataset gets its own report.
Charts are the *same Plotly figures* as on the dashboard, converted to a light theme
and rendered at high resolution (Kaleido), then placed with ReportLab.

Public entry point: :func:`generate_report`.
"""
from __future__ import annotations

import datetime as dt
import logging
import shutil
import tempfile
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pandas as pd
import plotly.io as pio
from reportlab.lib.units import mm
from reportlab.platypus import (CondPageBreak, KeepTogether, NextPageTemplate, PageBreak, Paragraph, Spacer, Table,
                                TableStyle)

from . import theme as T
from .preprocess import DISPLAY_COLUMNS
from .report_components import (CONTENT_W, GREY_700, LINE, ReportDoc, SectionTitle, KpiCard, HealthBadge, HexColor, ROW_ALT,
                                build_styles, card_grid, card_width, chart_card, data_table, esc, insight_card, kv_table,
                                make_toc, rich)
from .theme import to_light_theme
from .utils import KALEIDO_LOCK, human_bytes, money, number, partial_months, pct, plural
from .visualization import CHART_TITLES

log = logging.getLogger(__name__)

# ── chart layout in the PDF: groups of 1 (full width) or 2 (side by side) ──────────
GALLERY = [("monthly_revenue",), ("orders_per_month",), ("top_products",), ("sales_by_country",),
           ("revenue_distribution", "category_distribution"), ("top_customers",), ("customer_trend",),
           ("customer_distribution",), ("revenue_heatmap",), ("revenue_forecast",)]
SEGMENT_GALLERY = [("rfm_scatter",), ("cluster_distribution", "revenue_by_cluster"), ("rfm_radar", "segment_funnel"),
                   ("customers_by_cluster", "k_selection")]
RECOMMENDATION_GALLERY = [("rec_network",), ("rec_fbt",), ("rec_top",)]
HALF_ONLY = {"rec_categories"}                                       # shown next to the "reasons" legend

PX_FULL, PX_TALL, PX_HALF = (820, 350), (820, 520), (540, 400)      # logical px; exported at 3x for print
TALL = {"rfm_scatter", "rec_network"}

SEGMENT_ORDER = ["VIP Customers", "Loyal Customers", "Regular Customers", "At Risk Customers", "Lost Customers"]

REASON_TEXT = {
    "Frequently purchased together": "Regularly added to the same basket as other products.",
    "Popular among repeat customers": "Bought mostly by customers who come back for more than one order.",
    "High demand product": "Among the fastest-moving products by units sold.",
    "Trending product": "Demand is accelerating compared with the previous period.",
    "Customer favourite": "Customers buy it again and again.",
}

INSIGHT_TITLES = {"Best Performing Country": "Highest Revenue Country", "Top Product Category": "Highest Revenue Category",
                  "Revenue Growth": "Revenue Growth Trend"}

Progress = Callable[[str, int], None]


# ═══════════════════════════════════════════════════════════════════════════
# small formatting helpers
# ═══════════════════════════════════════════════════════════════════════════
def big(v: float) -> str:
    v = float(v)
    return money(v) if abs(v) >= 1e7 else (f"{v:,.0f}" if abs(v) >= 1000 else f"{v:,.2f}")


def f2(v: float) -> str:
    return f"{float(v):,.2f}"


def _parse_iso(value: str | None) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


# ═══════════════════════════════════════════════════════════════════════════
# 1. GATHER DATA  (stored results only)
# ═══════════════════════════════════════════════════════════════════════════
def load_report_data(store, dataset_id: str, cfg: Any) -> SimpleNamespace:
    ds = store.get_dataset(dataset_id)
    if not ds or ds.get("status") != "ready":
        raise RuntimeError("The dataset is not ready – the report can only be generated after processing finishes.")
    insights = store.get_result(dataset_id, "insights")
    narrative = store.get_result(dataset_id, "narrative")
    seg = store.get_result(dataset_id, "segmentation")
    rec = store.get_result(dataset_id, "recommendations")
    if not all((insights, narrative, seg, rec)):
        raise RuntimeError("Stored analytics results are incomplete – please upload the dataset again.")
    chart_json: dict[str, str] = {}
    for scope in ("dashboard", "segmentation", "recommendations"):
        chart_json.update(store.get_charts(dataset_id, scope))
    return SimpleNamespace(
        ds=ds, meta=ds["meta"], kpis=insights["kpis"], cards=insights["cards"], details=insights["details"],
        narr=narrative, seg_summary=seg["summary"], seg_stats=seg["stats"], rec=rec,
        df=store.get_dataframe(dataset_id), top_customers_rfm=store.get_customer_segments(dataset_id, limit=10),
        chart_json=chart_json, cfg=cfg, generated=dt.datetime.now().astimezone(), pngs={}, warnings=[])


# ═══════════════════════════════════════════════════════════════════════════
# 2. RENDER CHARTS (Plotly -> light theme -> high-resolution PNG)
# ═══════════════════════════════════════════════════════════════════════════
def _chart_size(key: str, half: bool) -> tuple[int, int]:
    return PX_HALF if half else (PX_TALL if key in TALL else PX_FULL)


def render_charts(d: SimpleNamespace, tmpdir: Path, progress: Progress) -> None:
    half_keys = set(HALF_ONLY)
    for group in GALLERY + SEGMENT_GALLERY + RECOMMENDATION_GALLERY:
        if len(group) == 2:
            half_keys.update(group)
    keys = [k for k in CHART_TITLES if k in d.chart_json]
    for i, key in enumerate(keys):
        progress(f"Rendering chart: {CHART_TITLES[key]}", 12 + int(56 * i / max(len(keys), 1)))
        w, h = _chart_size(key, key in half_keys)
        path = tmpdir / f"{key}.png"
        try:
            fig = to_light_theme(pio.from_json(d.chart_json[key]), font_size=14 if key in half_keys else 13)
            with KALEIDO_LOCK:
                fig.write_image(str(path), format="png", width=w, height=h, scale=3)   # 3x = print quality
            d.pngs[key] = (str(path), w, h)
        except Exception as exc:  # noqa: BLE001 – one broken chart must not abort the whole report
            log.warning("Chart %s could not be rendered: %s", key, exc)
            d.warnings.append(f"Chart '{CHART_TITLES[key]}' could not be rendered ({exc.__class__.__name__}).")


def build_captions(d: SimpleNamespace) -> dict[str, str]:
    det, seg, k = d.details, d.seg_summary, d.kpis
    by_seg = {s["Segment"]: s for s in d.seg_stats}
    vip = by_seg.get("VIP Customers")
    sil = seg.get("silhouette")
    ks = [s["k"] for s in seg.get("k_scores", [])]
    pm = det.get("partial_months", {})
    partial_note = " Hollow markers / pale bars show months with incomplete data." if (pm.get("first") or pm.get("last")) else ""
    return {
        "monthly_revenue": (f"Revenue peaked in {det['best_month']} ({money(det['best_month_revenue'])}); the weakest complete "
                            f"month was {det['worst_month']}." + partial_note),
        "orders_per_month": "Number of distinct orders placed in each calendar month." + partial_note,
        "top_products": f"{det['top_product']} leads on revenue with {money(det['top_product_revenue'])}.",
        "sales_by_country": f"{det['top_country']} generates {det['top_country_share']:.0f}% of revenue across {plural(det['countries_count'], 'market')}.",
        "revenue_distribution": f"Median order value is {money(det['median_order_value'])}; the largest single order is {money(det['highest_order_value'])}.",
        "category_distribution": f"{det['top_category']} contributes {det['top_category_share']:.0f}% of revenue.",
        "top_customers": f"The top 10% of customers contribute {det['top_decile_share']:.0f}% of total revenue.",
        "customer_trend": "Active, new and returning customers in each month." + partial_note,
        "customer_distribution": f"{det['behaviour']['one_time_rate']:.0f}% of customers ordered once; {det['behaviour']['repeat_rate']:.0f}% are repeat buyers.",
        "revenue_heatmap": "Revenue by weekday and time period - darker cells indicate higher revenue.",
        "revenue_forecast": (f"Linear-trend projection with a 95% range; next month is projected at about {money(det['forecast_next_month'])}."
                             if det.get("forecast_next_month") else "Linear-trend projection with a 95% range."),
        "rfm_scatter": "Each dot is one customer; bubble size reflects order frequency and the monetary axis is logarithmic.",
        "cluster_distribution": f"{number(seg['customers'])} customers divided into {plural(seg['k'], 'segment')}.",
        "revenue_by_cluster": (f"VIP customers generate {vip['RevenueShare']:.0f}% of revenue from {vip['CustomerShare']:.0f}% of customers."
                               if vip else "Share of revenue generated by each segment."),
        "customers_by_cluster": "Number and share of customers in each segment.",
        "rfm_radar": "Normalised RFM profile per segment; recency is inverted so that outward means more recent.",
        "segment_funnel": "From all customers to repeat buyers, loyal / VIP customers and VIP customers.",
        "k_selection": (f"K-Means was evaluated for k = {min(ks)} to {max(ks)}; k = {seg['k']} was selected"
                        + (f" (silhouette {sil:.2f})." if sil is not None else ".")) if ks else "Cluster quality by number of clusters.",
        "rec_network": "Large nodes are the top recommended products, small nodes their closest related products; colour shows the reason.",
        "rec_fbt": "Product pairs that appear together in the largest number of orders.",
        "rec_top": "Top recommended products by the number of customers who bought them.",
        "rec_categories": "Category mix of the recommendation pool.",
    }


# ═══════════════════════════════════════════════════════════════════════════
# 3. STORY: one function per section
# ═══════════════════════════════════════════════════════════════════════════
def _p(text, style) -> Paragraph:
    return Paragraph(esc(text), style)


def _chart_group(keys: tuple, d: SimpleNamespace, caps: dict, S: dict):
    present = [k for k in keys if k in d.pngs]
    if not present:
        return None
    if len(present) == 1 and len(keys) == 1:
        path, w, h = d.pngs[present[0]]
        card = chart_card(path, w, h, CONTENT_W, CHART_TITLES[present[0]], caps.get(present[0], ""), S)
        return KeepTogether([card, Spacer(1, 4 * mm)])
    cw = card_width(2)
    cards = [chart_card(d.pngs[k][0], d.pngs[k][1], d.pngs[k][2], cw, CHART_TITLES[k], caps.get(k, ""), S)
             for k in present]
    return KeepTogether([card_grid(cards, 2)])


def _gallery(groups, d, caps, S) -> list:
    return [g for g in (_chart_group(keys, d, caps, S) for keys in groups) if g is not None]


def sec_executive(d, S) -> list:
    ex = d.narr["executive_summary"]
    flow = [SectionTitle(1, "Executive Summary", "doc"), HealthBadge(ex["health"], ex["health_reason"], CONTENT_W),
            Spacer(1, 4 * mm)]
    flow += [Paragraph(rich(text), S["lead"]) for text in ex["paragraphs"]]
    return flow


def sec_kpis(d, S) -> list:
    k, det = d.kpis, d.details
    cw = card_width(3)
    vip_share = (k["vip_customers"] / k["total_customers"] * 100) if k["total_customers"] else 0
    cards = [
        KpiCard("Total Revenue", big(k["total_revenue"]), f"across {plural(det['months_count'], 'month')}", "revenue", cw),
        KpiCard("Total Customers", number(k["total_customers"]), f"{number(d.seg_summary['repeat_customers'])} repeat buyers", "people", cw),
        KpiCard("Total Orders", number(k["total_orders"]), f"{k['avg_basket_items']:.1f} products per order", "receipt", cw),
        KpiCard("Total Products", number(k["total_products"]), f"{plural(det['countries_count'], 'market')} served", "box", cw),
        KpiCard("Average Order Value", f2(k["avg_order_value"]), f"{k['avg_basket_units']:.1f} units per order", "chart", cw),
        KpiCard("Average Revenue Per Customer", f2(k["avg_revenue_per_customer"]), "revenue to date", "wallet", cw),
        KpiCard("Units Sold", number(k["units_sold"]), f"{number(k['rows'])} transaction lines", "units", cw),
        KpiCard("VIP Customers", number(k["vip_customers"]), f"{vip_share:.0f}% of the customer base", "star", cw),
        KpiCard("Customer Retention", pct(k["customer_retention"]), "customers with 2+ orders", "loop", cw),
    ]
    return [SectionTitle(2, "KPI Summary", "chart"),
            _p("Customer retention is the share of customers who placed two or more orders. VIP customers are the "
               "top segment found by K-Means clustering on recency, frequency and monetary value. All KPIs are "
               "calculated on the cleaned dataset.", S["note"]),
            Spacer(1, 2.5 * mm), card_grid(cards, 3)]


def sec_dataset(d, S) -> list:
    m, ds = d.meta, d.ds
    uploaded = _parse_iso(ds.get("uploaded_at"))
    up_text = uploaded.astimezone().strftime("%d %B %Y, %H:%M %Z") if uploaded else str(ds.get("uploaded_at", "-"))
    pairs = [
        ("Uploaded Filename", ds["filename"]), ("File Type", f"{m['format'].upper()} file"), ("Upload Date", up_text),
        ("Rows (raw file)", number(m["original_rows"])), ("Rows (after cleaning)", number(m["final_rows"])),
        ("Columns", f"{m['original_columns']} in file, {m['final_columns']} analysed"),
        ("Missing Values", f"{number(m['missing_values'])} cells"), ("Duplicate Rows Removed", number(m["duplicates_removed"])),
        ("Memory Usage", m["memory_usage_human"]), ("Dataset Size", m["file_size_human"]),
        ("Processing Time", f"{m.get('processing_time_seconds', 0):.1f} seconds"),
        ("Period Covered", f"{m['date_min'][:10]} to {m['date_max'][:10]}"),
    ]
    flow = [SectionTitle(3, "Dataset Overview", "table"), kv_table(pairs, S), _p("Data cleaning summary", S["h2"])]
    rows = [["Duplicate rows removed", number(m["duplicates_removed"])],
            ["Rows with missing key fields removed (customer, product, date, invoice)", number(m["missing_key_rows_removed"])],
            ["Invalid rows removed (cancellations, zero / negative values, service lines)", number(m["invalid_rows_removed"])],
            ["Rows retained for analysis", f"{number(m['final_rows'])}  ({pct(d.details['quality']['retained_pct'])})"]]
    flow.append(data_table(["Step", "Rows"], rows, [CONTENT_W * 0.78, CONTENT_W * 0.22], S, right_cols=(1,)))
    flow.append(_p("Column mapping", S["h2"]))
    cmap, derived = m.get("column_map", {}), set(m.get("derived", []))
    rows = [[col, (cmap[col] if col in cmap and col not in derived else "derived by DataPulse"),
             "Detected" if col in cmap and col not in derived else "Derived"] for col in DISPLAY_COLUMNS]
    flow.append(data_table(["Analysis field", "Source column in your file", "Status"], rows,
                           [CONTENT_W * 0.28, CONTENT_W * 0.5, CONTENT_W * 0.22], S))
    for w in m.get("warnings", []):
        flow.append(Spacer(1, 2 * mm))
        flow.append(_p(w, S["note"]))
    return flow


def sec_insights(d, S) -> list:
    det = d.details
    cw = card_width(2)
    cards = [insight_card(INSIGHT_TITLES.get(c["title"], c["title"]), c["value"], c["detail"], c["tone"], cw, S)
             for c in d.cards]
    flow = [SectionTitle(4, "Business Insights", "spark"), card_grid(cards, 2)]
    flow.append(_p("Top 5 Products", S["h2"]))
    flow.append(data_table(["#", "Product", "Revenue", "Units", "Share"],
                           [[i, r["Product"], f2(r["Revenue"]), number(r["Units"]), pct(r["Share"])]
                            for i, r in enumerate(det["top_products"], 1)],
                           [8 * mm, 78 * mm, 32 * mm, 28 * mm, 28 * mm], S, right_cols=(2, 3, 4)))
    flow.append(_p("Top 5 Customers", S["h2"]))
    flow.append(data_table(["#", "Customer", "Revenue", "Orders", "Share"],
                           [[i, f"Customer {r['Customer']}", f2(r["Revenue"]), number(r["Orders"]), pct(r["Share"])]
                            for i, r in enumerate(det["top_customers"], 1)],
                           [8 * mm, 78 * mm, 32 * mm, 28 * mm, 28 * mm], S, right_cols=(2, 3, 4)))
    flow.append(_p("Top Countries", S["h2"]))
    flow.append(data_table(["#", "Country", "Revenue", "Orders", "Customers", "Share"],
                           [[i, r["Country"], f2(r["Revenue"]), number(r["Orders"]), number(r["Customers"]), pct(r["Share"])]
                            for i, r in enumerate(det["top_countries"], 1)],
                           [8 * mm, 56 * mm, 30 * mm, 26 * mm, 26 * mm, 28 * mm], S, right_cols=(2, 3, 4, 5)))
    q = det.get("quality")
    if q:
        tone = {"Excellent": "#10B981", "Good": "#3B82F6", "Fair": "#F59E0B"}.get(q["label"], "#EF4444")
        box = Table([[_p("Dataset Quality Summary", S["card_title"])], [Paragraph(rich(esc(q["text"])), S["card_detail"])]],
                    colWidths=[CONTENT_W])
        box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), HexColor("#FAFAFF")), ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                                 ("LINEBEFORE", (0, 0), (0, -1), 3, HexColor(tone)), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                                 ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        flow += [Spacer(1, 4 * mm), KeepTogether([box])]
    return flow


def sec_revenue(d, S) -> list:
    k, det, df = d.kpis, d.details, d.df
    g = k["revenue_growth"]
    text = (f"{big(k['total_revenue'])} of revenue was generated from {number(k['total_orders'])} orders across "
            f"{plural(det['months_count'], 'month')}, an average of {f2(k['avg_order_value'])} per order. ")
    text += (f"Revenue in the second half of the period was {abs(g):.1f}% {'higher' if g >= 0 else 'lower'} than in the first half "
             f"({k['trend'].lower()}). " if g is not None else "")
    text += (f"{det['best_month']} was the strongest month ({f2(det['best_month_revenue'])}) and {det['worst_month']} the weakest "
             f"complete month ({f2(det['worst_month_revenue'])}).")
    if det.get("forecast_next_month"):
        text += f" A linear-trend forecast projects about {f2(det['forecast_next_month'])} for the next month."
    flow = [SectionTitle(5, "Revenue Analytics", "revenue"), _p(text, S["body"]), _p("Monthly performance", S["h2"])]
    monthly = det["monthly"]
    first_partial, last_partial = partial_months(df)
    rows, prev, last_idx = [], None, len(monthly) - 1
    for i, r in enumerate(monthly):
        partial = (i == 0 and first_partial) or (i == last_idx and last_partial and last_idx > 0)
        comparable = prev is not None and not partial and not (i == 1 and first_partial)
        change = pct((r["Revenue"] - prev) / prev * 100, 1, signed=True) if comparable and prev else "-"
        rows.append([f"{r['Month']} *" if partial else r["Month"], f2(r["Revenue"]), number(r["Orders"]),
                     number(r["Customers"]), number(r["Units"]), change])
        prev = r["Revenue"]
    shown = rows[-24:]
    flow.append(data_table(["Month", "Revenue", "Orders", "Customers", "Units", "Change vs. previous month"], shown,
                           [28 * mm, 32 * mm, 24 * mm, 26 * mm, 24 * mm, 40 * mm], S, right_cols=(1, 2, 3, 4, 5)))
    notes = []
    if len(rows) > 24:
        notes.append(f"Showing the latest 24 of {len(rows)} months.")
    if any(row[0].endswith("*") for row in shown):
        notes.append("* Incomplete month (the data starts or ends part-way through it); it is excluded from best / weakest "
                     "month, trend and forecast calculations and its change is not comparable with full months.")
    if notes:
        flow.append(_p(" ".join(notes), S["note"]))
    flow.append(_p("Revenue by country", S["h2"]))
    c = (df.groupby("Country").agg(Revenue=("TotalPrice", "sum"), Orders=("InvoiceNo", "nunique"),
                                   Customers=("CustomerID", "nunique")).sort_values("Revenue", ascending=False).head(10))
    total = df["TotalPrice"].sum()
    flow.append(data_table(["Country", "Revenue", "Share", "Orders", "Customers"],
                           [[idx, f2(r.Revenue), pct(r.Revenue / total * 100), number(r.Orders), number(r.Customers)]
                            for idx, r in c.iterrows()], [52 * mm, 34 * mm, 24 * mm, 32 * mm, 32 * mm], S,
                           right_cols=(1, 2, 3, 4)))
    return flow


def sec_customers(d, S) -> list:
    k, det, df = d.kpis, d.details, d.df
    b = det["behaviour"]
    pairs = [("Customers analysed", number(k["total_customers"])),
             ("Repeat buyers", f"{b['repeat_rate']:.1f}%  ({number(d.seg_summary['repeat_customers'])} customers)"),
             ("One-time buyers", f"{b['one_time_rate']:.1f}%"),
             ("Average orders per customer", f"{b['avg_orders_per_customer']:.2f}"),
             ("Typical time between orders", f"{b['median_days_between_orders']:.0f} days (median)" if b["median_days_between_orders"] else "n/a"),
             ("Peak trading weekday", str(b["peak_weekday"])),
             ("Average revenue per customer", f2(k["avg_revenue_per_customer"])),
             ("Revenue from the top 10% of customers", f"{det['top_decile_share']:.1f}%")]
    flow = [SectionTitle(6, "Customer Analytics", "people"), kv_table(pairs, S), _p("Order frequency", S["h2"])]
    per = df.groupby("CustomerID").agg(Orders=("InvoiceNo", "nunique"), Revenue=("TotalPrice", "sum"))
    labels = ["1 order", "2 orders", "3-5 orders", "6-10 orders", "11-20 orders", "21+ orders"]
    per["Band"] = pd.cut(per["Orders"], bins=[0, 1, 2, 5, 10, 20, float("inf")], labels=labels)
    band = per.groupby("Band", observed=False).agg(Customers=("Orders", "size"), Revenue=("Revenue", "sum")).reindex(labels)
    flow.append(data_table(["Orders per customer", "Customers", "Share of customers", "Revenue", "Share of revenue"],
                           [[idx, number(r.Customers), pct(r.Customers / len(per) * 100), f2(r.Revenue),
                             pct(r.Revenue / per["Revenue"].sum() * 100)] for idx, r in band.iterrows()],
                           [38 * mm, 28 * mm, 34 * mm, 38 * mm, 36 * mm], S, right_cols=(1, 2, 3, 4)))
    flow.append(_p("Top 10 customers by revenue", S["h2"]))
    top = d.top_customers_rfm
    rows = [[i, f"Customer {r.CustomerID}", r.Segment, number(r.Recency), number(r.Frequency), f2(r.Monetary), f2(r.AvgOrderValue)]
            for i, r in enumerate(top.itertuples(), 1)]
    flow.append(data_table(["#", "Customer", "Segment", "Recency (days)", "Orders", "Revenue", "Avg order"], rows,
                           [8 * mm, 32 * mm, 34 * mm, 26 * mm, 18 * mm, 28 * mm, 28 * mm], S, right_cols=(3, 4, 5, 6)))
    return flow


def sec_products(d, S) -> list:
    k, det, df = d.kpis, d.details, d.df
    total = df["TotalPrice"].sum()
    flow = [SectionTitle(7, "Product Analytics", "box"),
            _p(f"{number(k['total_products'])} products were sold. {det['top_product']} is the top revenue product "
               f"({f2(det['top_product_revenue'])}) while {det['most_purchased']} sold the most units "
               f"({number(det['most_purchased_units'])}). {det['top_category']} is the leading category with "
               f"{det['top_category_share']:.0f}% of revenue.", S["body"]),
            _p("Top 10 products", S["h2"])]
    prod = df.groupby("Product").agg(Revenue=("TotalPrice", "sum"), Units=("Quantity", "sum"), Orders=("InvoiceNo", "nunique"),
                                     Customers=("CustomerID", "nunique")).sort_values("Revenue", ascending=False).head(10)
    cat_of = df.drop_duplicates("Product").set_index("Product")["Category"]
    flow.append(data_table(["#", "Product", "Category", "Revenue", "Share", "Units", "Customers"],
                           [[i, idx, cat_of.get(idx, ""), f2(r.Revenue), pct(r.Revenue / total * 100), number(r.Units), number(r.Customers)]
                            for i, (idx, r) in enumerate(prod.iterrows(), 1)],
                           [7 * mm, 50 * mm, 29 * mm, 26 * mm, 17 * mm, 18 * mm, 27 * mm], S, right_cols=(3, 4, 5, 6)))
    flow.append(_p("Category performance", S["h2"]))
    cat = df.groupby("Category").agg(Revenue=("TotalPrice", "sum"), Units=("Quantity", "sum"),
                                     Products=("Product", "nunique")).sort_values("Revenue", ascending=False).head(12)
    flow.append(data_table(["Category", "Revenue", "Share", "Units", "Products"],
                           [[idx, f2(r.Revenue), pct(r.Revenue / total * 100), number(r.Units), number(r.Products)]
                            for idx, r in cat.iterrows()], [58 * mm, 36 * mm, 26 * mm, 28 * mm, 26 * mm], S,
                           right_cols=(1, 2, 3, 4)))
    return flow


def _segment_hex(name: str) -> HexColor:
    return HexColor(T.SEGMENT_COLORS.get(name, T.PURPLE))


def sec_segmentation(d, S, caps) -> list:
    sm, stats = d.seg_summary, d.seg_stats
    by_seg = {s["Segment"]: s for s in stats}
    ks = [s["k"] for s in sm.get("k_scores", [])]
    flow = [SectionTitle(8, "Customer Segmentation", "cluster"),
            _p("Customers were scored with RFM analysis - how recently they bought (Recency), how often they order "
               "(Frequency) and how much they spend (Monetary) - and grouped with K-Means clustering. The number of "
               "clusters was chosen automatically and each cluster was labelled by ranking its average RFM profile.", S["body"]),
            _p("RFM and K-Means summary", S["h2"])]
    pairs = [("Customers analysed", number(sm["customers"])), ("RFM reference date", sm["snapshot_date"]),
             ("Features", "Recency, Frequency, Monetary (log-transformed and standardised)"),
             ("Clusters selected (k)", str(sm["k"])),
             ("Selection method", (f"Silhouette score compared for k = {min(ks)} to {max(ks)}" if ks else "Too few customers to compare k")),
             ("Silhouette score (selected model)", f"{sm['silhouette']:.3f}" if sm.get("silhouette") is not None else "n/a"),
             ("Repeat customers (2+ orders)", number(sm["repeat_customers"]))]
    flow.append(kv_table(pairs, S))
    flow.append(_p("Segment counts", S["h2"]))
    rows = []
    for name in SEGMENT_ORDER:
        s = by_seg.get(name)
        rows.append([name, number(s["Customers"]) if s else "0", pct(s["CustomerShare"]) if s else "-",
                     pct(s["RevenueShare"]) if s else "-", "" if s else "Not formed for this dataset"])
    flow.append(data_table(["Segment", "Customers", "Share of customers", "Share of revenue", "Note"], rows,
                           [40 * mm, 26 * mm, 34 * mm, 32 * mm, 42 * mm], S, right_cols=(1, 2, 3), bold_first_col=True))
    flow.append(_p("Cluster statistics", S["h2"]))
    flow.append(data_table(["Segment", "Customers", "Avg recency (days)", "Avg orders", "Avg revenue", "Avg order value", "Revenue"],
                           [[s["Segment"], number(s["Customers"]), f"{s['AvgRecency']:.0f}", f"{s['AvgFrequency']:.1f}",
                             f2(s["AvgMonetary"]), f2(s["AvgOrderValue"]), f2(s["TotalRevenue"])] for s in stats],
                           [34 * mm, 22 * mm, 27 * mm, 20 * mm, 24 * mm, 24 * mm, 23 * mm], S, right_cols=(1, 2, 3, 4, 5, 6),
                           bold_first_col=True))
    flow.append(_p("Cluster descriptions", S["h2"]))
    for s in stats:
        t = Table([[_p(s["Segment"], S["legend_name"])],
                   [_p(s["Description"], S["card_detail"])],
                   [_p(f"{number(s['Customers'])} customers ({s['CustomerShare']:.0f}%)  |  {s['RevenueShare']:.0f}% of revenue  |  "
                       f"last purchase about {s['AvgRecency']:.0f} days ago  |  {s['AvgFrequency']:.1f} orders on average", S["caption"])]],
                  colWidths=[CONTENT_W])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), HexColor("#FAFAFF")), ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                               ("LINEBEFORE", (0, 0), (0, -1), 3.4, _segment_hex(s["Segment"])), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                               ("TOPPADDING", (0, 0), (-1, 0), 6), ("BOTTOMPADDING", (0, -1), (-1, -1), 6)]))
        flow += [KeepTogether([t]), Spacer(1, 2.2 * mm)]
    flow.append(_p("Segmentation charts", S["h2"]))
    flow += _gallery(SEGMENT_GALLERY, d, caps, S)
    return flow


def _list_table(title: str, names: list[str], width: float, S) -> Table:
    return data_table([title], [[f"{i}.  {n}"] for i, n in enumerate(names, 1)] or [["-"]], [width], S)


def _reason_legend(d, width: float, S) -> Table:
    counts = Counter(p["reason"] for p in d.rec["pool"])
    rows = [[_p("Recommendation reasons", S["chart_title"]), ""]]
    for reason, color in T.REASON_COLORS.items():
        rows.append(["", Table([[_p(reason, S["legend_name"])], [_p(REASON_TEXT[reason] + f"  ({counts.get(reason, 0)} products)", S["caption"])]],
                               colWidths=[width - 24])])
    t = Table(rows, colWidths=[8, width - 8])
    st = [("BOX", (0, 0), (-1, -1), 0.6, LINE), ("BACKGROUND", (0, 0), (-1, 0), HexColor("#F3F0FF")), ("SPAN", (0, 0), (-1, 0)),
          ("TOPPADDING", (0, 0), (-1, 0), 5), ("BOTTOMPADDING", (0, 0), (-1, 0), 5), ("LEFTPADDING", (0, 0), (-1, 0), 5),
          ("VALIGN", (0, 1), (-1, -1), "MIDDLE"), ("LEFTPADDING", (1, 1), (1, -1), 8), ("TOPPADDING", (0, 1), (-1, -1), 4),
          ("BOTTOMPADDING", (0, 1), (-1, -1), 4), ("LINEBELOW", (0, 1), (-1, -2), 0.4, LINE)]
    for i, color in enumerate(T.REASON_COLORS.values(), 1):
        st.append(("BACKGROUND", (0, i), (0, i), HexColor(color)))
    t.setStyle(TableStyle(st))
    return t


def sec_recommendations(d, S, caps) -> list:
    rec, pool = d.rec, d.rec["pool"]
    flow = [SectionTitle(9, "Product Recommendations", "spark"),
            _p(f"Recommendations combine item-based collaborative filtering (cosine similarity between product purchase patterns), "
               f"basket co-occurrence and behavioural signals such as repeat purchasing, demand and momentum. "
               f"{number(rec['stats'].get('products_considered', 0))} products were evaluated across "
               f"{number(rec['stats'].get('orders', 0))} orders; the strongest signal becomes the recommendation reason.", S["body"]),
            _p("Top recommended products", S["h2"])]
    rows = [[p["rank"], p["product"], p["category"], p["reason"], p["detail"]] for p in pool[:10]]
    flow.append(data_table(["#", "Product", "Category", "Reason", "Why it is recommended"], rows,
                           [7 * mm, 38 * mm, 25 * mm, 36 * mm, 68 * mm], S))
    fbt = rec.get("frequently_bought") or []
    if fbt:
        flow.append(_p("Frequently bought together", S["h2"]))
        flow.append(data_table(["Product", "Often bought with", "Orders together"],
                               [[p["a"], p["b"], number(p["orders"])] for p in fbt[:8]],
                               [68 * mm, 68 * mm, 38 * mm], S, right_cols=(2,)))
    lead = rec.get("leaders", {})
    cw = card_width(2)
    lists = [_list_table("Trending products", lead.get("trending", []), cw, S),
             _list_table("Customer favourite products", lead.get("favourite", []), cw, S),
             _list_table("Popular products", lead.get("popular", []), cw, S),
             _list_table("Popular among repeat customers", lead.get("repeat", []), cw, S)]
    flow += [_p("Product leaders", S["h2"]), KeepTogether([card_grid(lists, 2)]), _p("Recommendation charts", S["h2"])]
    flow += _gallery(RECOMMENDATION_GALLERY, d, caps, S)
    if "rec_categories" in d.pngs:
        path, w, h = d.pngs["rec_categories"]
        pair = [chart_card(path, w, h, cw, CHART_TITLES["rec_categories"], caps.get("rec_categories", ""), S),
                _reason_legend(d, cw, S)]
        flow.append(KeepTogether([card_grid(pair, 2)]))
    else:
        flow.append(_reason_legend(d, CONTENT_W, S))
    return flow


def sec_charts(d, S, caps) -> list:
    flow = [SectionTitle(10, "Interactive Charts", "trend"),
            _p("Every visualisation below is rendered from the same interactive Plotly figures that power the live "
               "dashboard, exported at print resolution.", S["body"])]
    flow += _gallery(GALLERY, d, caps, S)
    for w in d.warnings:
        flow.append(_p(w, S["note"]))
    return flow


def sec_preview(d, S) -> list:
    df = d.df[DISPLAY_COLUMNS]
    head = df.head(10)
    flow = [SectionTitle(11, "Dataset Preview", "table"), _p("First 10 rows of the cleaned dataset", S["h2"])]
    rows = [[r.InvoiceNo, r.StockCode, r.Product, r.Category, number(r.Quantity), f2(r.UnitPrice), f2(r.TotalPrice),
             r.InvoiceDate.strftime("%Y-%m-%d %H:%M"), r.CustomerID, r.Country] for r in head.itertuples()]
    flow.append(data_table(["Invoice", "Stock code", "Product", "Category", "Qty", "Unit price", "Total", "Date", "Customer", "Country"],
                           rows, [16 * mm, 16 * mm, 31 * mm, 19 * mm, 8 * mm, 12 * mm, 12 * mm, 25 * mm, 16 * mm, 19 * mm], S,
                           right_cols=(4, 5, 6), small=True))
    flow.append(_p("Column names and data types", S["h2"]))
    info = []
    for col in DISPLAY_COLUMNS:
        s = df[col]
        info.append([col, str(s.dtype), number(s.notna().sum()), number(s.nunique()), str(s.iloc[0])[:28]])
    flow.append(data_table(["Column", "Data type", "Non-null values", "Unique values", "Example"], info,
                           [32 * mm, 30 * mm, 32 * mm, 30 * mm, 50 * mm], S, right_cols=(2, 3)))
    flow.append(_p("Summary statistics", S["h2"]))
    desc = df[["Quantity", "UnitPrice", "TotalPrice"]].describe()
    labels = {"count": "Count", "mean": "Mean", "std": "Std. deviation", "min": "Minimum", "25%": "25th percentile",
              "50%": "Median", "75%": "75th percentile", "max": "Maximum"}
    rows = [[labels[i], number(desc.loc[i, "Quantity"]) if i == "count" else f2(desc.loc[i, "Quantity"]),
             number(desc.loc[i, "UnitPrice"]) if i == "count" else f2(desc.loc[i, "UnitPrice"]),
             number(desc.loc[i, "TotalPrice"]) if i == "count" else f2(desc.loc[i, "TotalPrice"])] for i in labels]
    flow.append(data_table(["Statistic", "Quantity", "Unit price", "Total price"], rows,
                           [54 * mm, 40 * mm, 40 * mm, 40 * mm], S, right_cols=(1, 2, 3)))
    return flow


def _bullets(items: list[str], S) -> list:
    return [Paragraph(rich(text), S["bullet"], bulletText="•") for text in items]


def sec_conclusion(d, S) -> list:
    c = d.narr["conclusion"]
    flow = [SectionTitle(12, "Conclusion", "flag")]
    for title, key in (("Business performance", "business_performance"), ("Customer behaviour", "customer_behaviour"),
                       ("Revenue performance", "revenue_performance"), ("Product performance", "product_performance")):
        flow += [_p(title, S["h3"]), Paragraph(rich(c[key]), S["body"])]
    flow += [_p("Recommendations for improving the business", S["h2"])] + _bullets(c["recommendations"], S)
    flow += [_p("Future growth opportunities", S["h2"])] + _bullets(c["opportunities"], S)
    flow += [Spacer(1, 3 * mm), _p(f"This report was generated automatically by {T.BRAND_NAME} from the uploaded dataset "
                                   f"'{d.ds['filename']}'. All figures are calculated from the data; none are pre-defined.", S["note"])]
    return flow


# ═══════════════════════════════════════════════════════════════════════════
# 4. ASSEMBLE + BUILD
# ═══════════════════════════════════════════════════════════════════════════
def build_context(d: SimpleNamespace) -> dict:
    g, m, cfg = d.generated, d.meta, d.cfg
    facts = [("Generated date", g.strftime("%d %B %Y")), ("Generated time", g.strftime("%H:%M:%S %Z").strip()),
             ("Uploaded dataset", d.ds["filename"]), ("Dataset format", f"{m['format'].upper()} file"),
             ("Number of records", number(m["final_rows"])), ("Number of columns", str(m["original_columns"])),
             ("Period covered", f"{m['date_min'][:10]}  to  {m['date_max'][:10]}"),
             ("Project version", f"{T.BRAND_NAME} v{cfg.get('APP_VERSION', '1.0.0')}")]
    return {"cover_facts": facts, "stack": ["Python", "Flask", "Plotly", "MongoDB", "Scikit-Learn"],
            "generated_stamp": g.strftime("%d %b %Y, %H:%M %Z").strip(), "copyright": cfg.get("COPYRIGHT", "© 2026 DataPulse"),
            "version": cfg.get("APP_VERSION", "1.0.0"),
            "pdf_title": f"{T.BRAND_NAME} - Business Intelligence Analytics Report",
            "pdf_subject": f"Analytics report for {d.ds['filename']}"}


def _soften_headings(story: list, S: dict) -> list:
    """Keep every sub-heading with the start of what follows without chaining it to a whole long table.

    ReportLab's ``keepWithNext`` glues a heading to the *entire* next flowable; for a table that is longer than the
    space left on the page this leaves a large gap.  Short blocks are kept together explicitly, long tables only need
    some room for the heading plus a few rows.
    """
    out: list = []
    i = 0
    while i < len(story):
        f = story[i]
        if isinstance(f, Paragraph) and f.style.name == "h2" and i + 1 < len(story):
            heading, nxt = Paragraph(f.text, S["h2_free"]), story[i + 1]
            rows = len(getattr(nxt, "_cellvalues", ()) or ())
            if isinstance(nxt, Table) and rows > 14:
                out += [CondPageBreak(48 * mm), heading, nxt]
            else:
                # NB: a KeepTogether reports an "infinite" height, so a nested one would always force a page break
                out.append(KeepTogether([heading] + (list(nxt._content) if isinstance(nxt, KeepTogether) else [nxt])))
            i += 2
            continue
        out.append(f)
        i += 1
    return out


def build_story(d: SimpleNamespace, S: dict, caps: dict) -> list:
    toc = make_toc(S)
    story: list = [Spacer(1, 1), NextPageTemplate("Body"), PageBreak(),
                   Paragraph("Table of Contents", S["toc_title"]),
                   _p("Select an entry to jump to that section.", S["small"]), Spacer(1, 6 * mm), toc, PageBreak()]
    story += sec_executive(d, S)
    story += [CondPageBreak(105 * mm)] + sec_kpis(d, S)
    story += [CondPageBreak(95 * mm)] + sec_dataset(d, S)
    story += [PageBreak()] + sec_insights(d, S)
    story += [CondPageBreak(110 * mm)] + sec_revenue(d, S)
    story += [CondPageBreak(110 * mm)] + sec_customers(d, S)
    story += [CondPageBreak(110 * mm)] + sec_products(d, S)
    story += [PageBreak()] + sec_segmentation(d, S, caps)
    story += [PageBreak()] + sec_recommendations(d, S, caps)
    story += [PageBreak()] + sec_charts(d, S, caps)
    story += [PageBreak()] + sec_preview(d, S)
    story += [CondPageBreak(120 * mm)] + sec_conclusion(d, S)
    return _soften_headings(story, S)


def generate_report(store, dataset_id: str, cfg: Any, progress: Progress | None = None) -> dict:
    """Build the PDF for a dataset and return its metadata (stored on the dataset document)."""
    progress = progress or (lambda stage, pct_: None)
    started = time.perf_counter()
    progress("Collecting analytics results", 8)
    d = load_report_data(store, dataset_id, cfg)

    out_dir = store.dataset_dir(dataset_id)
    final_path, tmp_pdf = out_dir / "report.pdf", out_dir / "report.building.pdf"
    tmpdir = Path(tempfile.mkdtemp(prefix="datapulse_charts_"))
    try:
        render_charts(d, tmpdir, progress)
        progress("Composing report pages", 72)
        S = build_styles()
        caps = build_captions(d)
        doc = ReportDoc(str(tmp_pdf), build_context(d))
        story = build_story(d, S, caps)
        progress("Building PDF (table of contents, bookmarks, page numbers)", 85)
        doc.multiBuild(story)
        pages = doc._seen_pages
        tmp_pdf.replace(final_path)                       # atomic swap: readers never see a half-written file
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        tmp_pdf.unlink(missing_ok=True)

    info = {"file": "report.pdf", "size_bytes": final_path.stat().st_size, "size_human": human_bytes(final_path.stat().st_size),
            "pages": pages, "generated_at": d.generated.isoformat(timespec="seconds"),
            "generation_seconds": round(time.perf_counter() - started, 2), "warnings": d.warnings,
            "charts_rendered": len(d.pngs)}
    progress("Finalising report", 98)
    log.info("Report for %s: %d pages, %s, %.1fs", dataset_id, pages, info["size_human"], info["generation_seconds"])
    return info
