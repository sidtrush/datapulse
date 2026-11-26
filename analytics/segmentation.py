"""
Customer segmentation – RFM analysis + K-Means clustering.

Steps
-----
1. RFM features per customer
      Recency   – days since the last purchase (relative to the dataset's last day + 1)
      Frequency – number of distinct orders
      Monetary  – total revenue
2. log1p transform + standardisation (RFM is heavily right-skewed)
3. Automatic choice of *k*: K-Means is evaluated for k in [KMEANS_MIN_K, KMEANS_MAX_K]
   and scored with the silhouette coefficient.  Among all k whose score is within a
   small tolerance of the best one, the largest k is used (finer, more actionable
   segments at virtually no loss of cluster quality).
4. Clusters are ranked by a composite RFM score of their centroids and mapped to
   business labels: VIP · Loyal · Regular · At Risk · Lost customers.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

RANDOM_STATE = 42
RFM_FEATURES = ["Recency", "Frequency", "Monetary"]

# Best → worst.  The ladder used depends on how many clusters K-Means found.
SEGMENT_LADDERS: dict[int, list[str]] = {
    1: ["Regular Customers"],
    2: ["Loyal Customers", "At Risk Customers"],
    3: ["VIP Customers", "Regular Customers", "At Risk Customers"],
    4: ["VIP Customers", "Loyal Customers", "Regular Customers", "At Risk Customers"],
    5: ["VIP Customers", "Loyal Customers", "Regular Customers", "At Risk Customers", "Lost Customers"],
}

SEGMENT_DESCRIPTIONS = {
    "VIP Customers": "Bought very recently, order most often and generate the largest share of revenue. "
                     "Protect them with premium service, early access and personal outreach.",
    "Loyal Customers": "Purchase regularly with healthy spend. Reward loyalty and encourage "
                       "larger baskets through bundles and cross-selling.",
    "Regular Customers": "Average recency, frequency and spend. The biggest opportunity is moving them "
                         "into the loyal tier with targeted offers and reminders.",
    "At Risk Customers": "Used to buy but have gone quiet for a while. Launch win-back campaigns "
                         "(personalised emails, limited-time discounts) before they churn.",
    "Lost Customers": "Have not purchased for a long time and rarely ordered. Re-engage with low-cost "
                      "campaigns and collect feedback; do not over-invest.",
}


@dataclass
class SegmentationResult:
    rfm: pd.DataFrame          # one row per customer incl. Cluster & Segment
    stats: pd.DataFrame        # one row per segment (best → worst)
    summary: dict              # JSON-serialisable facts used by the UI, insights and PDF


def compute_rfm(df: pd.DataFrame) -> pd.DataFrame:
    """RFM table (one row per customer)."""
    snapshot = df["InvoiceDate"].max().normalize() + pd.Timedelta(days=1)
    grouped = df.groupby("CustomerID")
    rfm = pd.DataFrame({
        "Recency": (snapshot - grouped["InvoiceDate"].max()).dt.days.astype(int),
        "Frequency": grouped["InvoiceNo"].nunique().astype(int),
        "Monetary": grouped["TotalPrice"].sum().round(2),
    }).reset_index()
    rfm["AvgOrderValue"] = (rfm["Monetary"] / rfm["Frequency"].clip(lower=1)).round(2)
    return rfm


def _choose_k(x_scaled: np.ndarray, k_min: int, k_max: int, tolerance: float) -> tuple[int, list[dict]]:
    """Evaluate K-Means for each candidate k and pick the best (see module docstring)."""
    n = len(x_scaled)
    max_k = min(k_max, n - 1)
    if max_k < 2:
        return 1, []
    scores: list[dict] = []
    for k in range(min(k_min, max_k), max_k + 1):
        model = KMeans(n_clusters=k, n_init=10, random_state=RANDOM_STATE).fit(x_scaled)
        if len(set(model.labels_)) < 2:
            continue
        sil = silhouette_score(x_scaled, model.labels_, sample_size=min(n, 5000), random_state=RANDOM_STATE)
        scores.append({"k": k, "silhouette": round(float(sil), 4), "inertia": round(float(model.inertia_), 2)})
    if not scores:
        return 1, []
    best = max(s["silhouette"] for s in scores)
    chosen = max(s["k"] for s in scores if s["silhouette"] >= best - tolerance)
    return chosen, scores


def run_segmentation(df: pd.DataFrame, k_min: int = 3, k_max: int = 5, tolerance: float = 0.03) -> SegmentationResult:
    """Full RFM + K-Means pipeline."""
    rfm = compute_rfm(df)
    n = len(rfm)

    x = np.log1p(rfm[RFM_FEATURES].to_numpy(dtype=float))
    x_scaled = StandardScaler().fit_transform(x)

    k, k_scores = _choose_k(x_scaled, k_min, k_max, tolerance)
    if k == 1:
        rfm["Cluster"] = 0
        centroids = np.zeros((1, 3))
        sil_final = None
    else:
        model = KMeans(n_clusters=k, n_init=20, random_state=RANDOM_STATE).fit(x_scaled)
        rfm["Cluster"] = model.labels_
        centroids = model.cluster_centers_
        sil_final = next((s["silhouette"] for s in k_scores if s["k"] == k), None)

    # Rank clusters: recent (low R), frequent and high-spending clusters score highest.
    composite = -centroids[:, 0] + centroids[:, 1] + centroids[:, 2]
    ranking = np.argsort(-composite)                       # best cluster first
    ladder = SEGMENT_LADDERS[k]
    label_of = {int(cluster): ladder[pos] for pos, cluster in enumerate(ranking)}
    rfm["Segment"] = rfm["Cluster"].map(label_of)

    # ── statistics per segment ──────────────────────────────────────────
    total_revenue = float(rfm["Monetary"].sum())
    stats = (rfm.groupby("Segment")
             .agg(Customers=("CustomerID", "count"), AvgRecency=("Recency", "mean"),
                  AvgFrequency=("Frequency", "mean"), AvgMonetary=("Monetary", "mean"),
                  TotalRevenue=("Monetary", "sum"), AvgOrderValue=("AvgOrderValue", "mean"))
             .reindex(ladder).dropna(how="all").reset_index())
    stats["CustomerShare"] = (stats["Customers"] / n * 100).round(1)
    stats["RevenueShare"] = (stats["TotalRevenue"] / total_revenue * 100).round(1) if total_revenue else 0.0
    for col in ("AvgRecency", "AvgFrequency", "AvgMonetary", "TotalRevenue", "AvgOrderValue"):
        stats[col] = stats[col].round(2)
    stats["Description"] = stats["Segment"].map(SEGMENT_DESCRIPTIONS)

    top_customers = {
        seg: grp.nlargest(5, "Monetary")[["CustomerID", "Recency", "Frequency", "Monetary"]].to_dict("records")
        for seg, grp in rfm.groupby("Segment")
    }
    vip = rfm.loc[rfm["Segment"] == "VIP Customers", "CustomerID"]

    summary = {
        "customers": int(n),
        "k": int(k),
        "silhouette": sil_final,
        "k_scores": k_scores,
        "segment_order": stats["Segment"].tolist(),
        "snapshot_date": (df["InvoiceDate"].max().normalize() + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
        "vip_count": int(len(vip)),
        "vip_ids": vip.astype(str).tolist(),
        "top_customers": top_customers,
        "repeat_customers": int((rfm["Frequency"] >= 2).sum()),
        "features": RFM_FEATURES,
    }
    cols = ["CustomerID", "Recency", "Frequency", "Monetary", "AvgOrderValue", "Cluster", "Segment"]
    return SegmentationResult(rfm=rfm[cols], stats=stats, summary=summary)
