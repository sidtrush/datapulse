"""
Interactive Plotly figure factory (no Matplotlib, no static images).

Every function takes plain DataFrames / dicts and returns a ``plotly.graph_objects.Figure``
(or ``None`` when the data cannot support that chart).  Figures are serialised to JSON
and rendered client-side by plotly.js, so users get zoom, pan, hover, download and
responsive resizing out of the box.
"""
from __future__ import annotations

import calendar

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from .insights import compute_forecast
from .theme import (AMBER, BLUE, CYAN, HEATMAP_DARK, NAVY_800, PURPLE, PURPLE_LIGHT, REASON_COLORS,
                    SEGMENT_COLORS, TEXT_MUTED, WHITE, style_figure)
from .utils import monthly_summary, partial_months, shorten

CHART_TITLES = {
    # dashboard
    "monthly_revenue": "Monthly Revenue Trend",
    "top_products": "Top Selling Products",
    "sales_by_country": "Sales by Country",
    "revenue_distribution": "Revenue Distribution",
    "category_distribution": "Category Distribution",
    "top_customers": "Top Customers",
    "orders_per_month": "Orders per Month",
    "customer_trend": "Customer Purchase Trend",
    "revenue_heatmap": "Revenue Heatmap",
    "revenue_forecast": "Revenue Forecast",
    "customer_distribution": "Customer Distribution",
    # segmentation
    "rfm_scatter": "Customer Segments (RFM Scatter)",
    "cluster_distribution": "Cluster Distribution",
    "revenue_by_cluster": "Revenue by Cluster",
    "customers_by_cluster": "Customer Count by Cluster",
    "rfm_radar": "RFM Radar Chart",
    "segment_funnel": "Customer Value Funnel",
    "k_selection": "Cluster Quality (Silhouette Score)",
    # recommendations
    "rec_network": "Recommendation Network",
    "rec_fbt": "Frequently Bought Together",
    "rec_top": "Top Recommended Products",
    "rec_categories": "Recommendation Category Distribution",
}

_HOVER_MONEY = "%{y:,.2f}"
_LABEL_POSITIONS = ["top center", "bottom center"]


# ── small helpers ───────────────────────────────────────────────────────────
def _empty_figure(message: str, height: int = 320) -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=message, showarrow=False, font=dict(size=14, color=TEXT_MUTED), xref="paper", yref="paper",
                       x=0.5, y=0.5)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return style_figure(fig, height=height, legend=False)


def _hbar(labels: list[str], values, hover: list[str], height: int = 360, scale=None, label_width: int = 30) -> go.Figure:
    """Horizontal bar chart with numeric positions (robust against duplicate shortened labels)."""
    n = len(labels)
    positions = list(range(n))
    fig = go.Figure(go.Bar(
        x=list(values), y=positions, orientation="h", text=None,
        marker=dict(color=list(values), colorscale=scale or [[0, BLUE], [1, PURPLE]], line=dict(width=0)),
        customdata=hover, hovertemplate="%{customdata}<extra></extra>"))
    fig.update_yaxes(tickmode="array", tickvals=positions, ticktext=[shorten(l, label_width) for l in labels],
                     automargin=True, showgrid=False)
    fig.update_xaxes(showgrid=True)
    return style_figure(fig, height=height, legend=False, margin=dict(l=10, r=24, t=16, b=44))


def _donut(labels, values, colors=None, height: int = 360, center_text: str = "") -> go.Figure:
    fig = go.Figure(go.Pie(
        labels=labels, values=values, hole=0.58, sort=False, textinfo="percent", textfont=dict(color=WHITE, size=12),
        marker=dict(colors=colors, line=dict(color=NAVY_800, width=2)),
        hovertemplate="<b>%{label}</b><br>%{value:,.0f} (%{percent})<extra></extra>"))
    if center_text:
        fig.add_annotation(text=center_text, showarrow=False, font=dict(size=15, color=WHITE), x=0.5, y=0.5)
    return style_figure(fig, height=height, margin=dict(l=10, r=10, t=10, b=10))


def _partial_mask(df: pd.DataFrame, monthly: pd.DataFrame) -> np.ndarray:
    """True for incomplete first / last months (they are drawn hollow and dotted, not as a real drop)."""
    mask = np.zeros(len(monthly), dtype=bool)
    if len(monthly) > 2:
        first, last = partial_months(df)
        mask[0], mask[-1] = first, last
    return mask


def _partial_overlay(fig: go.Figure, x: list, y: np.ndarray, partial: np.ndarray, color: str, label: str,
                     fmt: str = "%{y:,.2f}", size: int = 9, legend: bool = False) -> None:
    """Dotted bridge + hollow marker for incomplete months (solid trace has gaps there)."""
    idx = np.flatnonzero(partial)
    if not len(idx):
        return
    bx, by = [], []
    for i in idx:
        j = i + 1 if i == 0 else i - 1
        bx += [x[j], x[i], None]
        by += [float(y[j]), float(y[i]), None]
    fig.add_trace(go.Scatter(x=bx, y=by, mode="lines", line=dict(color=color, width=2, dash="dot"), hoverinfo="skip",
                             showlegend=False))
    fig.add_trace(go.Scatter(
        x=[x[i] for i in idx], y=[float(y[i]) for i in idx], mode="markers", name="Partial month", showlegend=legend,
        marker=dict(size=size, symbol="circle-open", color=color, line=dict(width=2, color=color)),
        hovertemplate="<b>%{x|%B %Y}</b><br>" + label + ": " + fmt + "<br><i>Partial month - incomplete data</i><extra></extra>"))


# ═══════════════════════════════════════════════════════════════════════════
# DASHBOARD CHARTS
# ═══════════════════════════════════════════════════════════════════════════
def monthly_revenue_trend(df: pd.DataFrame) -> go.Figure:
    m = monthly_summary(df)
    partial = _partial_mask(df, m)
    x, y = list(m.index), m["Revenue"].to_numpy(dtype=float)
    fig = go.Figure(go.Scatter(
        x=x, y=np.where(partial, np.nan, y), mode="lines+markers", name="Revenue", connectgaps=False,
        line=dict(color=PURPLE, width=3, shape="spline", smoothing=0.7),
        marker=dict(size=8, color=PURPLE_LIGHT, line=dict(color=NAVY_800, width=2)),
        fill="tozeroy", fillcolor="rgba(124,58,237,0.16)",
        hovertemplate="<b>%{x|%B %Y}</b><br>Revenue: " + _HOVER_MONEY + "<extra></extra>"))
    _partial_overlay(fig, x, y, partial, PURPLE_LIGHT, "Revenue")
    fig.update_xaxes(tickformat="%b %Y")
    fig.update_yaxes(title="Revenue", rangemode="tozero")
    return style_figure(fig, legend=False)


def top_products(df: pd.DataFrame, n: int = 10) -> go.Figure:
    g = df.groupby("Product").agg(Revenue=("TotalPrice", "sum"), Units=("Quantity", "sum")).nlargest(n, "Revenue")
    g = g.sort_values("Revenue")
    hover = [f"<b>{p}</b><br>Revenue: {r.Revenue:,.2f}<br>Units sold: {r.Units:,.0f}" for p, r in g.iterrows()]
    return _hbar(g.index.tolist(), g["Revenue"], hover, label_width=32)


def sales_by_country(df: pd.DataFrame, n: int = 12) -> go.Figure:
    g = df.groupby("Country").agg(Revenue=("TotalPrice", "sum"), Orders=("InvoiceNo", "nunique"),
                                  Customers=("CustomerID", "nunique")).nlargest(n, "Revenue").sort_values("Revenue")
    hover = [f"<b>{c}</b><br>Revenue: {r.Revenue:,.2f}<br>Orders: {r.Orders:,.0f}<br>Customers: {r.Customers:,.0f}"
             for c, r in g.iterrows()]
    return _hbar(g.index.tolist(), g["Revenue"], hover, scale=[[0, "#1D4ED8"], [1, CYAN]])


def revenue_distribution(df: pd.DataFrame) -> go.Figure:
    orders = df.groupby("InvoiceNo")["TotalPrice"].sum()
    clipped = orders[orders <= orders.quantile(0.99)]
    fig = go.Figure(go.Histogram(
        x=clipped, nbinsx=40, marker=dict(color=PURPLE, line=dict(color=NAVY_800, width=1)), opacity=0.92,
        hovertemplate="Order value: %{x}<br>Orders: %{y:,}<extra></extra>"))
    fig.add_vline(x=float(orders.median()), line=dict(color=CYAN, dash="dash", width=2),
                  annotation_text=f"Median {orders.median():,.0f}", annotation_font_color=CYAN,
                  annotation_position="top right")
    fig.update_xaxes(title="Order value (top 1% clipped)")
    fig.update_yaxes(title="Number of orders")
    return style_figure(fig, legend=False)


def category_distribution(df: pd.DataFrame, top_n: int = 8) -> go.Figure:
    g = df.groupby("Category")["TotalPrice"].sum().sort_values(ascending=False)
    if len(g) > top_n:
        g = pd.concat([g.head(top_n), pd.Series({"Other": g.iloc[top_n:].sum()})])
    return _donut(g.index.tolist(), g.values, center_text=f"{len(g)}<br>categories")


def top_customers(df: pd.DataFrame, n: int = 10) -> go.Figure:
    g = df.groupby("CustomerID").agg(Revenue=("TotalPrice", "sum"), Orders=("InvoiceNo", "nunique"),
                                     Units=("Quantity", "sum")).nlargest(n, "Revenue").sort_values("Revenue")
    hover = [f"<b>Customer {c}</b><br>Revenue: {r.Revenue:,.2f}<br>Orders: {r.Orders:,.0f}<br>Units: {r.Units:,.0f}"
             for c, r in g.iterrows()]
    return _hbar([f"Customer {c}" for c in g.index], g["Revenue"], hover, scale=[[0, PURPLE], [1, "#F472B6"]])


def orders_per_month(df: pd.DataFrame) -> go.Figure:
    m = monthly_summary(df)
    partial = _partial_mask(df, m)
    fig = go.Figure(go.Bar(
        x=m.index, y=m["Orders"], marker=dict(color=m["Orders"], colorscale=[[0, BLUE], [1, CYAN]], line=dict(width=0),
                                              opacity=[0.4 if p else 1 for p in partial]),
        customdata=[" (partial month)" if p else "" for p in partial],
        hovertemplate="<b>%{x|%B %Y}%{customdata}</b><br>Orders: %{y:,}<extra></extra>"))
    fig.update_xaxes(tickformat="%b %Y")
    fig.update_yaxes(title="Orders")
    return style_figure(fig, legend=False)


def customer_purchase_trend(df: pd.DataFrame) -> go.Figure:
    m = monthly_summary(df)
    partial = _partial_mask(df, m)
    first_month = df.groupby("CustomerID")["InvoiceMonth"].min()
    new = first_month.value_counts().reindex(m.index, fill_value=0)
    returning = (m["Customers"] - new).clip(lower=0)
    x = list(m.index)
    fig = go.Figure()
    series = (("Active customers", m["Customers"], PURPLE), ("New customers", new, CYAN),
              ("Returning customers", returning, AMBER))
    for n, (name, values, color) in enumerate(series):
        y = values.to_numpy(dtype=float)
        fig.add_trace(go.Scatter(x=x, y=np.where(partial, np.nan, y), name=name, mode="lines+markers", connectgaps=False,
                                 line=dict(color=color, width=2.5, shape="spline", smoothing=0.6), marker=dict(size=6),
                                 hovertemplate="<b>%{x|%B %Y}</b><br>" + name + ": %{y:,}<extra></extra>"))
        _partial_overlay(fig, x, y, partial, color, name, fmt="%{y:,}", size=8, legend=(n == 0))
    fig.update_xaxes(tickformat="%b %Y")
    fig.update_yaxes(title="Customers")
    return style_figure(fig)


def revenue_heatmap(df: pd.DataFrame) -> go.Figure:
    dates = df["InvoiceDate"]
    days = list(calendar.day_abbr)
    work = df.assign(_wd=dates.dt.dayofweek)
    if dates.dt.hour.nunique() > 1:      # timestamps available → weekday × hour of day
        work["_x"] = dates.dt.hour
        xlabel, xs_fmt = "Hour of day", lambda v: f"{int(v):02d}:00"
    else:                                # dates only → weekday × month of year
        work["_x"] = dates.dt.month
        xlabel, xs_fmt = "Month", lambda v: calendar.month_abbr[int(v)]
    pivot = (work.pivot_table(index="_wd", columns="_x", values="TotalPrice", aggfunc="sum", fill_value=0)
             .reindex(index=range(7), fill_value=0))
    fig = go.Figure(go.Heatmap(
        z=pivot.values, x=[xs_fmt(c) for c in pivot.columns], y=days, colorscale=HEATMAP_DARK, xgap=2, ygap=2,
        colorbar=dict(thickness=10, tickfont=dict(color=TEXT_MUTED), outlinewidth=0),
        hovertemplate="<b>%{y} · %{x}</b><br>Revenue: %{z:,.2f}<extra></extra>"))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(title=xlabel, showgrid=False)
    return style_figure(fig, legend=False)


def revenue_forecast(df: pd.DataFrame) -> go.Figure | None:
    fc = compute_forecast(df)
    if fc is None:
        return None
    fx, fy, band = fc["future_x"], fc["future_y"], fc["band"]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=list(fx), y=list(fy + band), mode="lines", line=dict(width=0), showlegend=False,
                             hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=list(fx), y=list(np.maximum(fy - band, 0)), mode="lines", line=dict(width=0),
                             fill="tonexty", fillcolor="rgba(34,211,238,0.16)", name="95% range", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=fc["history_x"], y=fc["history_y"], name="Actual revenue", mode="lines+markers",
                             line=dict(color=PURPLE, width=3), marker=dict(size=7),
                             hovertemplate="<b>%{x|%B %Y}</b><br>Actual: %{y:,.2f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=fc["history_x"], y=fc["fitted"], name="Trend", mode="lines",
                             line=dict(color="#94A3B8", width=1.5, dash="dot"), hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=[fc["history_x"][-1]] + list(fx), y=[fc["history_y"][-1]] + list(fy), name="Forecast",
                             mode="lines+markers", line=dict(color=CYAN, width=3, dash="dash"), marker=dict(size=8),
                             hovertemplate="<b>%{x|%B %Y}</b><br>Forecast: %{y:,.2f}<extra></extra>"))
    fig.update_xaxes(tickformat="%b %Y")
    fig.update_yaxes(title="Revenue", rangemode="tozero")
    return style_figure(fig)


def customer_distribution(df: pd.DataFrame) -> go.Figure:
    orders = df.groupby("CustomerID")["InvoiceNo"].nunique()
    bins = [0, 1, 2, 5, 10, 20, np.inf]
    labels = ["1 order", "2 orders", "3–5 orders", "6–10 orders", "11–20 orders", "21+ orders"]
    counts = pd.cut(orders, bins=bins, labels=labels).value_counts().reindex(labels, fill_value=0)
    share = counts / max(counts.sum(), 1) * 100
    fig = go.Figure(go.Bar(
        x=labels, y=counts.values, text=[f"{s:.0f}%" for s in share], textposition="outside", cliponaxis=False,
        textfont=dict(color=TEXT_MUTED), marker=dict(color=counts.values, colorscale=[[0, BLUE], [1, PURPLE]]),
        hovertemplate="<b>%{x}</b><br>Customers: %{y:,}<extra></extra>"))
    fig.update_yaxes(title="Customers")
    return style_figure(fig, legend=False)


def build_dashboard_charts(df: pd.DataFrame) -> dict[str, go.Figure]:
    """All dashboard figures for a (filtered or unfiltered) DataFrame, in display order."""
    figures = {
        "monthly_revenue": monthly_revenue_trend(df),
        "top_products": top_products(df),
        "sales_by_country": sales_by_country(df),
        "revenue_distribution": revenue_distribution(df),
        "category_distribution": category_distribution(df),
        "top_customers": top_customers(df),
        "orders_per_month": orders_per_month(df),
        "customer_trend": customer_purchase_trend(df),
        "revenue_heatmap": revenue_heatmap(df),
        "revenue_forecast": revenue_forecast(df),
        "customer_distribution": customer_distribution(df),
    }
    return {k: v for k, v in figures.items() if v is not None}


# ═══════════════════════════════════════════════════════════════════════════
# SEGMENTATION CHARTS
# ═══════════════════════════════════════════════════════════════════════════
def _segment_color(name: str) -> str:
    return SEGMENT_COLORS.get(name, PURPLE)


def rfm_scatter(rfm: pd.DataFrame, max_points: int = 4000) -> go.Figure:
    """One WebGL trace per segment; large datasets are stratified-sampled to keep the chart fast."""
    fig = go.Figure()
    f_max = max(float(rfm["Frequency"].max()), 1.0)
    for seg, grp in rfm.groupby("Segment", sort=False):
        n = min(len(grp), max(100, round(max_points * len(grp) / len(rfm))))
        grp = grp.sample(n=n, random_state=42) if len(grp) > n else grp
        sizes = 6 + 12 * np.sqrt(grp["Frequency"].to_numpy(dtype=float) / f_max)
        fig.add_trace(go.Scattergl(
            x=grp["Recency"], y=grp["Monetary"], mode="markers", name=f"{seg} ({len(rfm[rfm['Segment'] == seg]):,})",
            marker=dict(size=sizes, color=_segment_color(seg), opacity=0.75, line=dict(width=0.5, color=NAVY_800)),
            customdata=np.column_stack([grp["CustomerID"].astype(str), grp["Frequency"], grp["AvgOrderValue"]]),
            hovertemplate=("<b>Customer %{customdata[0]}</b><br>" + seg + "<br>Recency: %{x} days<br>"
                           "Frequency: %{customdata[1]} orders<br>Monetary: %{y:,.2f}<br>"
                           "Avg order: %{customdata[2]}<extra></extra>")))
    fig.update_xaxes(title="Recency (days since last purchase)")
    fig.update_yaxes(title="Monetary value (log scale)", type="log")
    return style_figure(fig, height=480)


def cluster_distribution(stats: pd.DataFrame) -> go.Figure:
    return _donut(stats["Segment"], stats["Customers"], [_segment_color(s) for s in stats["Segment"]],
                  center_text=f"{int(stats['Customers'].sum()):,}<br>customers")


def revenue_by_cluster(stats: pd.DataFrame) -> go.Figure:
    fig = go.Figure(go.Bar(
        x=stats["Segment"], y=stats["TotalRevenue"], marker=dict(color=[_segment_color(s) for s in stats["Segment"]]),
        text=[f"{v:.0f}%" for v in stats["RevenueShare"]], textposition="outside", cliponaxis=False, textfont=dict(color=TEXT_MUTED),
        hovertemplate="<b>%{x}</b><br>Revenue: %{y:,.2f}<extra></extra>"))
    fig.update_yaxes(title="Revenue")
    return style_figure(fig, legend=False)


def customers_by_cluster(stats: pd.DataFrame) -> go.Figure:
    fig = go.Figure(go.Bar(
        x=stats["Segment"], y=stats["Customers"], marker=dict(color=[_segment_color(s) for s in stats["Segment"]]),
        text=[f"{v:.0f}%" for v in stats["CustomerShare"]], textposition="outside", cliponaxis=False, textfont=dict(color=TEXT_MUTED),
        hovertemplate="<b>%{x}</b><br>Customers: %{y:,}<extra></extra>"))
    fig.update_yaxes(title="Customers")
    return style_figure(fig, legend=False)


def rfm_radar(stats: pd.DataFrame) -> go.Figure:
    """Min-max normalised cluster averages; recency is inverted so that 'outward = better'."""
    def norm(col: pd.Series, invert: bool = False) -> np.ndarray:
        lo, hi = float(col.min()), float(col.max())
        out = np.full(len(col), 0.5) if hi == lo else (col.to_numpy(dtype=float) - lo) / (hi - lo)
        return 1 - out if invert and hi != lo else out

    scores = np.column_stack([norm(stats["AvgRecency"], invert=True), norm(stats["AvgFrequency"]),
                              norm(stats["AvgMonetary"])])
    axes = ["Recency", "Frequency", "Monetary"]       # recency is inverted: outer = more recent
    fig = go.Figure()
    for i, seg in enumerate(stats["Segment"]):
        vals = list(scores[i]) + [scores[i][0]]
        fig.add_trace(go.Scatterpolar(
            r=vals, theta=axes + [axes[0]], name=seg, fill="toself", opacity=0.55,
            line=dict(color=_segment_color(seg), width=2.5), fillcolor=_segment_color(seg),
            hovertemplate=f"<b>{seg}</b><br>%{{theta}}: %{{r:.2f}}<extra></extra>"))
    fig.update_layout(polar=dict(
        bgcolor="rgba(0,0,0,0)",
        radialaxis=dict(range=[0, 1], showticklabels=False, gridcolor="rgba(154,165,206,0.2)", linecolor="rgba(154,165,206,0.2)"),
        angularaxis=dict(gridcolor="rgba(154,165,206,0.2)", linecolor="rgba(154,165,206,0.2)", tickfont=dict(color=TEXT_MUTED))))
    return style_figure(fig, height=420, margin=dict(l=60, r=60, t=40, b=30))


def segment_funnel(rfm: pd.DataFrame) -> go.Figure:
    """Customer value funnel: all → repeat → loyal+VIP → VIP (each stage is a subset of the previous)."""
    repeat = rfm["Frequency"] >= 2
    stages = [("All customers", len(rfm)), ("Repeat customers (2+ orders)", int(repeat.sum()))]
    present = set(rfm["Segment"])
    if present & {"VIP Customers", "Loyal Customers"}:
        stages.append(("Loyal & VIP customers", int((repeat & rfm["Segment"].isin(["VIP Customers", "Loyal Customers"])).sum())))
    if "VIP Customers" in present:
        stages.append(("VIP customers", int((repeat & (rfm["Segment"] == "VIP Customers")).sum())))
    fig = go.Figure(go.Funnel(
        y=[s[0] for s in stages], x=[s[1] for s in stages], textinfo="value+percent initial",
        textfont=dict(color=WHITE), marker=dict(color=[BLUE, PURPLE, PURPLE_LIGHT, AMBER][:len(stages)]),
        connector=dict(line=dict(color="rgba(154,165,206,0.3)")),
        hovertemplate="<b>%{y}</b><br>Customers: %{x:,}<extra></extra>"))
    return style_figure(fig, height=360, legend=False, margin=dict(l=10, r=10, t=10, b=10))


def k_selection_chart(k_scores: list[dict], chosen_k: int) -> go.Figure | None:
    if not k_scores:
        return None
    ks = [s["k"] for s in k_scores]
    sil = [s["silhouette"] for s in k_scores]
    fig = go.Figure(go.Scatter(
        x=ks, y=sil, mode="lines+markers", line=dict(color=PURPLE_LIGHT, width=3),
        marker=dict(size=[16 if k == chosen_k else 9 for k in ks], color=[AMBER if k == chosen_k else PURPLE for k in ks],
                    line=dict(color=NAVY_800, width=2)),
        hovertemplate="k = %{x}<br>Silhouette: %{y:.3f}<extra></extra>"))
    fig.update_xaxes(title="Number of clusters (k)", dtick=1)
    fig.update_yaxes(title="Silhouette score")
    return style_figure(fig, height=300, legend=False)


def build_segmentation_charts(rfm: pd.DataFrame, stats: pd.DataFrame, summary: dict,
                              max_points: int = 4000) -> dict[str, go.Figure]:
    figures = {
        "rfm_scatter": rfm_scatter(rfm, max_points),
        "cluster_distribution": cluster_distribution(stats),
        "revenue_by_cluster": revenue_by_cluster(stats),
        "customers_by_cluster": customers_by_cluster(stats),
        "rfm_radar": rfm_radar(stats),
        "segment_funnel": segment_funnel(rfm),
        "k_selection": k_selection_chart(summary["k_scores"], summary["k"]),
    }
    return {k: v for k, v in figures.items() if v is not None}


# ═══════════════════════════════════════════════════════════════════════════
# RECOMMENDATION CHARTS  (similarity scores are intentionally never displayed)
# ═══════════════════════════════════════════════════════════════════════════
def recommendation_network(network: dict) -> go.Figure | None:
    nodes, edges = network.get("nodes", []), network.get("edges", [])
    if len(nodes) < 2:
        return None
    ex, ey = [], []
    for a, b in edges:
        ex += [nodes[a]["x"], nodes[b]["x"], None]
        ey += [nodes[a]["y"], nodes[b]["y"], None]
    fig = go.Figure(go.Scatter(x=ex, y=ey, mode="lines", hoverinfo="skip", showlegend=False,
                               line=dict(width=1.2, color="rgba(167,139,250,0.35)")))
    for reason in REASON_COLORS:
        group = [n for n in nodes if n["reason"] == reason]
        if not group:
            continue
        fig.add_trace(go.Scatter(
            x=[n["x"] for n in group], y=[n["y"] for n in group], mode="markers+text", name=reason,
            text=[shorten(n["name"], 22) if n["recommended"] else "" for n in group],
            textposition=[_LABEL_POSITIONS[nodes.index(n) % len(_LABEL_POSITIONS)] for n in group],
            textfont=dict(size=10, color=TEXT_MUTED),
            marker=dict(size=[18 + 2 * min(n["degree"], 5) if n["recommended"] else 10 for n in group] if False else [20 + 3 * min(n["degree"], 6) if n["recommended"] else 11 for n in group],
                        color=REASON_COLORS[reason], line=dict(color=WHITE, width=1.5),
                        opacity=[1 if n["recommended"] else 0.7 for n in group]),
            customdata=[[n["name"], n["category"], "Recommended" if n["recommended"] else "Related product"] for n in group],
            hovertemplate="<b>%{customdata[0]}</b><br>Category: %{customdata[1]}<br>" + reason +
                          "<br>%{customdata[2]}<extra></extra>"))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.update_xaxes(range=[-1.45, 1.45])
    fig.update_yaxes(range=[-1.3, 1.3])
    return style_figure(fig, height=520, margin=dict(l=10, r=10, t=30, b=10))


def frequently_bought_together(pairs: list[dict]) -> go.Figure | None:
    if not pairs:
        return None
    pairs = sorted(pairs, key=lambda p: p["orders"])
    labels = [f"{shorten(p['a'], 22)} + {shorten(p['b'], 22)}" for p in pairs]
    hover = [f"<b>{p['a']}</b><br>+ <b>{p['b']}</b><br>Bought together in {p['orders']:,} orders" for p in pairs]
    return _hbar(labels, [p["orders"] for p in pairs], hover, label_width=48, scale=[[0, PURPLE], [1, CYAN]])


def top_recommended(pool: list[dict], n: int = 10) -> go.Figure | None:
    top = pool[:n]
    if not top:
        return None
    fig = go.Figure()
    count = len(top)
    for reason, color in REASON_COLORS.items():
        idx = [i for i, p in enumerate(top) if p["reason"] == reason]
        if not idx:
            continue
        fig.add_trace(go.Bar(
            x=[top[i]["customers"] for i in idx], y=[count - 1 - i for i in idx], orientation="h", name=reason, width=0.7,
            marker=dict(color=color), customdata=[[top[i]["product"], top[i]["category"]] for i in idx],
            hovertemplate="<b>%{customdata[0]}</b><br>Category: %{customdata[1]}<br>" + reason +
                          "<br>Customers who bought it: %{x:,}<extra></extra>"))
    fig.update_yaxes(tickmode="array", tickvals=list(range(count)),
                     ticktext=[shorten(p["product"], 30) for p in reversed(top)], automargin=True, showgrid=False)
    fig.update_xaxes(title="Customers who bought the product")
    fig.update_layout(barmode="overlay")
    return style_figure(fig, height=420, margin=dict(l=10, r=24, t=40, b=44))


def recommendation_categories(distribution: dict) -> go.Figure | None:
    if not distribution:
        return None
    labels = list(distribution)
    return _donut(labels, [distribution[k] for k in labels], height=360, center_text=f"{len(labels)}<br>categories")


def build_recommendation_charts(rec) -> dict[str, go.Figure]:
    figures = {
        "rec_network": recommendation_network(rec.network),
        "rec_fbt": frequently_bought_together(rec.frequently_bought),
        "rec_top": top_recommended(rec.pool),
        "rec_categories": recommendation_categories(rec.category_distribution),
    }
    return {k: v for k, v in figures.items() if v is not None}


# ── serialisation ───────────────────────────────────────────────────────────
def figures_to_json(figures: dict[str, go.Figure]) -> dict[str, str]:
    """Figure objects -> JSON strings (what is stored in MongoDB and sent to plotly.js)."""
    return {key: fig.to_json() for key, fig in figures.items()}
