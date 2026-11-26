"""
Business-intelligence layer: KPIs, automatic insights, forecast and narrative text.

Everything in here is computed from the data – there are no hard-coded results.
The same functions power the dashboard (also on *filtered* data) and the PDF report.

Narrative strings contain light ``<b>`` markup and are consumed by ReportLab
``Paragraph`` objects and the web UI, so every dynamic name is HTML-escaped (``esc``).
"""
from __future__ import annotations

from html import escape as esc

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

from .utils import complete_months, money, monthly_summary, number, partial_months, pct, plural, safe_div


# ═══════════════════════════════════════════════════════════════════════════
# KPIs
# ═══════════════════════════════════════════════════════════════════════════
def revenue_growth(df: pd.DataFrame) -> float | None:
    """Revenue of the second half of the period vs. the first half (robust to partial months)."""
    first_day, last_day = df["InvoiceDate"].min(), df["InvoiceDate"].max()
    if (last_day - first_day).days < 14:
        return None
    mid = first_day + (last_day - first_day) / 2
    first = df.loc[df["InvoiceDate"] < mid, "TotalPrice"].sum()
    second = df.loc[df["InvoiceDate"] >= mid, "TotalPrice"].sum()
    return float((second - first) / first * 100) if first > 0 else None


def trend_label(growth: float | None) -> str:
    if growth is None:
        return "Not enough history"
    return "Growing" if growth > 5 else "Declining" if growth < -5 else "Stable"


def compute_kpis(df: pd.DataFrame, vip_ids: set[str] | None = None) -> dict:
    """Headline KPIs for any (filtered or unfiltered) DataFrame."""
    revenue = float(df["TotalPrice"].sum())
    orders = int(df["InvoiceNo"].nunique())
    customers = int(df["CustomerID"].nunique())
    units = float(df["Quantity"].sum())
    orders_per_customer = df.groupby("CustomerID")["InvoiceNo"].nunique()
    vip = int(df["CustomerID"].drop_duplicates().isin(vip_ids).sum()) if vip_ids else 0
    growth = revenue_growth(df)
    return {
        "total_revenue": revenue,
        "total_customers": customers,
        "total_orders": orders,
        "total_products": int(df["Product"].nunique()),
        "avg_order_value": safe_div(revenue, orders),
        "avg_revenue_per_customer": safe_div(revenue, customers),
        "units_sold": units,
        "vip_customers": vip,
        "customer_retention": float((orders_per_customer >= 2).mean() * 100) if customers else 0.0,
        "avg_basket_units": safe_div(units, orders),
        "avg_basket_items": float(df.groupby("InvoiceNo")["Product"].nunique().mean()) if orders else 0.0,
        "revenue_growth": growth,
        "trend": trend_label(growth),
        "rows": int(len(df)),
    }


# ═══════════════════════════════════════════════════════════════════════════
# FORECAST  (used by the chart, the insights and the PDF)
# ═══════════════════════════════════════════════════════════════════════════
def compute_forecast(df: pd.DataFrame, horizon: int = 3) -> dict | None:
    """Linear-trend revenue forecast over complete months; ``None`` if history is too short."""
    monthly = complete_months(df, monthly_summary(df))      # incomplete edge months would bias the trend line
    if len(monthly) < 4:
        return None
    y = monthly["Revenue"].to_numpy(dtype=float)
    t = np.arange(len(y)).reshape(-1, 1)
    model = LinearRegression().fit(t, y)
    fitted = model.predict(t)
    sigma = float(np.std(y - fitted, ddof=2)) if len(y) > 2 else 0.0
    future_t = np.arange(len(y), len(y) + horizon).reshape(-1, 1)
    pred = np.maximum(model.predict(future_t), 0)
    months = [monthly.index[-1] + pd.DateOffset(months=i + 1) for i in range(horizon)]
    return {
        "history_x": monthly.index, "history_y": y, "fitted": fitted,
        "future_x": months, "future_y": pred, "band": 1.96 * sigma,
        "slope": float(model.coef_[0]), "next_month": float(pred[0]),
    }


# ═══════════════════════════════════════════════════════════════════════════
# INSIGHTS
# ═══════════════════════════════════════════════════════════════════════════
def _card(key: str, title: str, value: str, detail: str, icon: str, tone: str) -> dict:
    return {"key": key, "title": title, "value": value, "detail": detail, "icon": icon, "tone": tone}


def _purchase_behaviour(df: pd.DataFrame) -> dict:
    orders = df.drop_duplicates(["CustomerID", "InvoiceNo"])
    per_customer = orders.groupby("CustomerID").size()
    gaps = (orders.sort_values("InvoiceDate").groupby("CustomerID")["InvoiceDate"].diff()
            .dt.total_seconds().div(86400).dropna())
    gaps = gaps[gaps > 0]
    weekday = df.groupby(df["InvoiceDate"].dt.day_name())["TotalPrice"].sum()
    return {
        "avg_orders_per_customer": float(per_customer.mean()),
        "repeat_rate": float((per_customer >= 2).mean() * 100),
        "one_time_rate": float((per_customer == 1).mean() * 100),
        "median_days_between_orders": float(gaps.median()) if len(gaps) else None,
        "peak_weekday": weekday.idxmax() if len(weekday) else None,
    }


def _quality_summary(meta: dict) -> dict:
    original, final = meta.get("original_rows", 0), meta.get("final_rows", 0)
    retained = safe_div(final, original) * 100
    label = "Excellent" if retained >= 95 else "Good" if retained >= 85 else "Fair" if retained >= 70 else "Needs attention"
    return {
        "retained_pct": retained, "label": label,
        "text": (f"{label}: {number(final)} of {number(original)} rows ({pct(retained)}) were retained after removing "
                 f"{number(meta.get('duplicates_removed', 0))} duplicates, "
                 f"{number(meta.get('missing_key_rows_removed', 0))} rows with missing key fields and "
                 f"{number(meta.get('invalid_rows_removed', 0))} invalid rows (cancellations, zero or negative values). "
                 f"{number(meta.get('missing_values', 0))} missing cells were detected in the raw file."),
    }


def generate_insights(df: pd.DataFrame, kpis: dict, meta: dict | None = None) -> dict:
    """Return ``{"cards": [...], "details": {...}}`` – cards feed the UI, details feed the PDF."""
    revenue = kpis["total_revenue"]
    monthly = monthly_summary(df)
    complete = complete_months(df, monthly)                 # partial first / last months are not comparable
    best_month, worst_month = complete["Revenue"].idxmax(), complete["Revenue"].idxmin()

    products = df.groupby("Product").agg(Revenue=("TotalPrice", "sum"), Units=("Quantity", "sum"),
                                         Orders=("InvoiceNo", "nunique")).sort_values("Revenue", ascending=False)
    top_product = products.index[0]
    most_purchased = products["Units"].idxmax()
    countries = df.groupby("Country").agg(Revenue=("TotalPrice", "sum"), Orders=("InvoiceNo", "nunique"),
                                          Customers=("CustomerID", "nunique")).sort_values("Revenue", ascending=False)
    categories = df.groupby("Category").agg(Revenue=("TotalPrice", "sum"), Units=("Quantity", "sum")) \
        .sort_values("Revenue", ascending=False)
    customers = df.groupby("CustomerID").agg(Revenue=("TotalPrice", "sum"), Orders=("InvoiceNo", "nunique"),
                                             Units=("Quantity", "sum")).sort_values("Revenue", ascending=False)
    most_active = customers["Orders"].idxmax()
    order_values = df.groupby("InvoiceNo")["TotalPrice"].sum()
    behaviour = _purchase_behaviour(df)
    growth = kpis["revenue_growth"]

    share = lambda v: safe_div(v, revenue) * 100  # noqa: E731

    cards = [
        _card("best_month", "Highest Revenue Month", best_month.strftime("%b %Y"),
              f"{money(monthly.loc[best_month, 'Revenue'])} · {pct(share(monthly.loc[best_month, 'Revenue']))} of revenue",
              "calendar-check", "purple"),
        _card("worst_month", "Lowest Revenue Month", worst_month.strftime("%b %Y"),
              f"{money(complete.loc[worst_month, 'Revenue'])} · {pct(share(complete.loc[worst_month, 'Revenue']))} of revenue",
              "calendar-x", "grey"),
        _card("top_product", "Top Selling Product", top_product,
              f"{money(products.loc[top_product, 'Revenue'])} revenue · {number(products.loc[top_product, 'Units'])} units",
              "trophy", "amber"),
        _card("most_purchased", "Most Purchased Product", most_purchased,
              f"{number(products.loc[most_purchased, 'Units'])} units in {number(products.loc[most_purchased, 'Orders'])} orders",
              "bag-check", "blue"),
        _card("top_country", "Best Performing Country", countries.index[0],
              f"{money(countries.iloc[0]['Revenue'])} · {pct(share(countries.iloc[0]['Revenue']))} of revenue",
              "globe2", "cyan"),
        _card("top_category", "Top Product Category", categories.index[0],
              f"{money(categories.iloc[0]['Revenue'])} · {pct(share(categories.iloc[0]['Revenue']))} of revenue",
              "grid-1x2", "pink"),
        _card("most_active", "Most Active Customer", f"Customer {most_active}",
              f"{number(customers.loc[most_active, 'Orders'])} orders · {money(customers.loc[most_active, 'Revenue'])} spent",
              "person-check", "green"),
        _card("aov", "Average Order Value", money(kpis["avg_order_value"]),
              f"{kpis['avg_basket_units']:.1f} units · {kpis['avg_basket_items']:.1f} distinct products per basket",
              "receipt", "blue"),
        _card("growth", "Revenue Growth", pct(growth, signed=True) if growth is not None else "n/a",
              f"Second half vs first half of the period · {kpis['trend']}",
              "graph-up-arrow" if (growth or 0) >= 0 else "graph-down-arrow",
              "green" if (growth or 0) >= 0 else "red"),
        _card("max_order", "Highest Order Value", money(order_values.max()),
              f"Order {order_values.idxmax()} · median order {money(order_values.median())}",
              "cash-stack", "amber"),
        _card("behaviour", "Customer Purchase Behaviour", f"{behaviour['repeat_rate']:.0f}% repeat buyers",
              (f"{behaviour['avg_orders_per_customer']:.1f} orders per customer"
               + (f" · reorder every ~{behaviour['median_days_between_orders']:.0f} days"
                  if behaviour["median_days_between_orders"] else "")),
              "arrow-repeat", "purple"),
        _card("basket", "Average Basket Size", f"{kpis['avg_basket_units']:.1f} units",
              f"{kpis['avg_basket_items']:.1f} distinct products per order", "basket3", "cyan"),
    ]

    def table(frame: pd.DataFrame, label: str, n: int = 5) -> list[dict]:
        top = frame.head(n).reset_index()
        top = top.rename(columns={top.columns[0]: label})
        top["Share"] = (top["Revenue"] / revenue * 100).round(1) if revenue else 0.0
        return top.round(2).to_dict("records")

    details = {
        "top_products": table(products, "Product"),
        "top_customers": table(customers, "Customer"),
        "top_countries": table(countries, "Country"),
        "top_categories": table(categories, "Category"),
        "monthly": [{"Month": idx.strftime("%b %Y"), "Revenue": round(float(r.Revenue), 2), "Orders": int(r.Orders),
                     "Customers": int(r.Customers), "Units": int(r.Units)} for idx, r in monthly.iterrows()],
        "behaviour": behaviour,
        "highest_order_value": float(order_values.max()),
        "median_order_value": float(order_values.median()),
        "best_month": best_month.strftime("%B %Y"), "best_month_revenue": float(monthly.loc[best_month, "Revenue"]),
        "worst_month": worst_month.strftime("%B %Y"), "worst_month_revenue": float(complete.loc[worst_month, "Revenue"]),
        "top_product": top_product, "top_product_revenue": float(products.loc[top_product, "Revenue"]),
        "most_purchased": most_purchased, "most_purchased_units": float(products.loc[most_purchased, "Units"]),
        "top_country": countries.index[0], "top_country_share": share(countries.iloc[0]["Revenue"]),
        "top_category": categories.index[0], "top_category_share": share(categories.iloc[0]["Revenue"]),
        "most_active_customer": str(most_active), "most_active_orders": int(customers.loc[most_active, "Orders"]),
        "top_decile_share": share(customers["Revenue"].head(max(1, int(len(customers) * 0.1))).sum()),
        "countries_count": int(len(countries)), "months_count": int(len(monthly)),
        "partial_months": dict(zip(("first", "last"), partial_months(df))),
    }
    forecast = compute_forecast(df)
    if forecast:
        details["forecast_next_month"] = forecast["next_month"]
    if meta:
        details["quality"] = _quality_summary(meta)
    return {"cards": cards, "details": details}


# ═══════════════════════════════════════════════════════════════════════════
# NARRATIVE (executive summary & conclusion) – rule-based text generation
# ═══════════════════════════════════════════════════════════════════════════
def _health(kpis: dict, seg_stats: list[dict]) -> tuple[str, str]:
    """(label, reason) describing overall business health."""
    score, notes = 0, []
    growth = kpis.get("revenue_growth")
    if growth is not None:
        score += 1 if growth > 5 else -1 if growth < -5 else 0
        notes.append(f"revenue is {kpis['trend'].lower()}")
    retention = kpis["customer_retention"]
    score += 1 if retention >= 40 else -1 if retention < 20 else 0
    notes.append(f"{retention:.0f}% of customers buy again")
    risk = sum(s["CustomerShare"] for s in seg_stats if s["Segment"] in ("At Risk Customers", "Lost Customers"))
    if risk >= 50:
        score -= 1
        notes.append(f"{risk:.0f}% of customers are at risk or lost")
    label = "Strong" if score >= 2 else "Stable" if score >= 0 else "Needs Attention"
    return label, "; ".join(notes)


def build_executive_summary(meta: dict, kpis: dict, details: dict, seg_summary: dict, seg_stats: list[dict],
                            rec_pool: list[dict]) -> dict:
    """AI-style executive summary written in business language from the computed facts."""
    health, health_reason = _health(kpis, seg_stats)
    growth = kpis["revenue_growth"]
    fc = details.get("forecast_next_month")
    vip = next((s for s in seg_stats if s["Segment"] == "VIP Customers"), None)
    beh = details["behaviour"]

    paras = [
        (f"<b>Dataset overview.</b> This report analyses <b>{esc(meta['filename'])}</b>, a {meta['format'].upper()} file with "
         f"{number(meta['final_rows'])} validated transaction lines from {number(kpis['total_customers'])} customers in "
         f"{plural(details['countries_count'], 'market')}, spanning {meta['date_min'][:10]} to {meta['date_max'][:10]} "
         f"({plural(details['months_count'], 'month')})."),
        (f"<b>Revenue performance.</b> The business generated <b>{money(kpis['total_revenue'])}</b> from "
         f"{number(kpis['total_orders'])} orders, an average order value of {money(kpis['avg_order_value'])} and "
         f"{money(kpis['avg_revenue_per_customer'])} per customer. {details['best_month']} was the strongest month "
         f"({money(details['best_month_revenue'])}); {details['worst_month']} was the weakest "
         f"({money(details['worst_month_revenue'])})."),
        (f"<b>Sales trend and growth.</b> " + (
            f"Revenue in the second half of the period was {abs(growth):.1f}% {'higher' if growth >= 0 else 'lower'} than "
            f"in the first half, so the overall trend is <b>{kpis['trend'].lower()}</b>."
            if growth is not None else "The period is too short to measure a reliable growth trend.")
         + (f" A linear-trend forecast projects roughly {money(fc)} for the next month." if fc else "")),
        (f"<b>Customer behaviour.</b> {beh['repeat_rate']:.0f}% of customers purchased more than once, placing "
         f"{beh['avg_orders_per_customer']:.1f} orders on average"
         + (f" and reordering about every {beh['median_days_between_orders']:.0f} days" if beh["median_days_between_orders"] else "")
         + f". K-Means on RFM scores grouped customers into {plural(seg_summary['k'], 'segment')}"
         + (f"; {number(vip['Customers'])} VIP customers ({vip['CustomerShare']:.0f}% of the base) generate "
            f"{vip['RevenueShare']:.0f}% of revenue." if vip else ".")),
        (f"<b>Most valuable insights.</b> <b>{esc(details['top_product'])}</b> is the top revenue product, "
         f"<b>{esc(details['top_category'])}</b> is the leading category ({details['top_category_share']:.0f}% of revenue) and "
         f"<b>{esc(details['top_country'])}</b> is the strongest market ({details['top_country_share']:.0f}% of revenue)."
         + (f" The recommendation engine highlights <b>{esc(rec_pool[0]['product'])}</b> as the best cross-sell candidate."
            if rec_pool else "")),
    ]
    return {"paragraphs": paras, "health": health, "health_reason": health_reason}


def build_conclusion(meta: dict, kpis: dict, details: dict, seg_stats: list[dict], rec: dict) -> dict:
    """Business conclusion with data-driven recommendations and growth opportunities."""
    health, reason = _health(kpis, seg_stats)
    growth = kpis["revenue_growth"]
    by_seg = {s["Segment"]: s for s in seg_stats}
    at_risk = sum(s["CustomerShare"] for s in seg_stats if s["Segment"] in ("At Risk Customers", "Lost Customers"))
    fbt = rec.get("frequently_bought") or []
    leaders = rec.get("leaders") or {}
    beh = details["behaviour"]

    recommendations: list[str] = []
    if growth is not None and growth < -5:
        recommendations.append("Reverse the revenue decline with targeted promotions and a review of pricing and assortment.")
    elif growth is not None:
        recommendations.append("Sustain current momentum by reinvesting in the channels and products that drive repeat orders.")
    if kpis["customer_retention"] < 35:
        recommendations.append(f"Only {kpis['customer_retention']:.0f}% of customers return – introduce post-purchase "
                               "email flows and a loyalty programme to lift repeat purchases.")
    if at_risk >= 25:
        recommendations.append(f"{at_risk:.0f}% of customers are at risk or lost – run a win-back campaign with "
                               "personalised, time-limited offers.")
    if "VIP Customers" in by_seg and by_seg["VIP Customers"]["RevenueShare"] >= 40:
        recommendations.append(f"VIP customers drive {by_seg['VIP Customers']['RevenueShare']:.0f}% of revenue – protect "
                               "them with premium service, early access and dedicated account care.")
    if details["top_country_share"] >= 70:
        recommendations.append(f"{esc(details['top_country'])} accounts for {details['top_country_share']:.0f}% of revenue – "
                               "reduce concentration risk by investing in the next-best markets.")
    if fbt:
        recommendations.append(f"Bundle “{esc(fbt[0]['a'])}” with “{esc(fbt[0]['b'])}” – the pair appears together in "
                               f"{number(fbt[0]['orders'])} orders.")
    if leaders.get("trending"):
        recommendations.append(f"Increase stock and visibility of trending product “{esc(leaders['trending'][0])}”.")
    recommendations.append(f"Plan inventory and marketing ahead of {details['best_month'].split()[0]}, historically the peak month.")

    opportunities = [
        f"Cross-sell using the recommendation engine, starting with “{esc(rec['pool'][0]['product'])}”." if rec.get("pool") else
        "Introduce product recommendations to increase basket size.",
        f"Grow average order value (currently {money(kpis['avg_order_value'])}) with free-shipping thresholds and bundles.",
        f"Convert the {beh['one_time_rate']:.0f}% one-time buyers into repeat customers with a second-purchase incentive.",
    ]
    if details.get("forecast_next_month"):
        opportunities.append(f"Use the revenue forecast (about {money(details['forecast_next_month'])} next month) for "
                             "capacity and budget planning.")
    if details["countries_count"] > 1:
        opportunities.append("Expand marketing in high-potential secondary markets identified in the country analysis.")

    return {
        "health": health,
        "business_performance": (f"Overall business health is rated <b>{health}</b> ({reason}). The dataset covers "
                                 f"{number(kpis['total_orders'])} orders and {money(kpis['total_revenue'])} of revenue."),
        "customer_behaviour": (f"The customer base of {number(kpis['total_customers'])} shows {beh['repeat_rate']:.0f}% repeat "
                               f"buyers and {beh['one_time_rate']:.0f}% one-time buyers. Peak trading happens on "
                               f"{beh['peak_weekday']}s."),
        "revenue_performance": (f"Revenue is {kpis['trend'].lower()}"
                                + (f" ({pct(growth, signed=True)} second half vs first half)" if growth is not None else "")
                                + f"; the top decile of customers contributes {details['top_decile_share']:.0f}% of revenue."),
        "product_performance": (f"{esc(details['top_product'])} leads on revenue while {esc(details['most_purchased'])} leads on units. "
                                f"The {esc(details['top_category'])} category contributes {details['top_category_share']:.0f}% of revenue."),
        "recommendations": recommendations,
        "opportunities": opportunities,
    }
