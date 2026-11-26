"""
Product recommendation engine (item-based collaborative filtering).

How it works
------------
1. A sparse *product × customer* matrix is built from purchase history
   (weight = 1 + ln(number of distinct orders in which the customer bought the product)).
2. **Cosine similarity** between product vectors gives the product-to-product
   affinity matrix (never shown to the user – it only drives ranking & diversity).
3. A *product × product* co-occurrence matrix from order baskets finds items that are
   frequently bought together.
4. Every product receives five behavioural signals (percentile ranks):

       affinity  – strength of its cosine neighbourhood        -> "Frequently purchased together"
       repeat    – share of its buyers that are repeat customers -> "Popular among repeat customers"
       demand    – units sold                                    -> "High demand product"
       momentum  – recent vs. previous period unit growth        -> "Trending product"
       favourite – share of buyers who re-buy it                 -> "Customer favourite"

   The weighted blend is the relevance score; the strongest signal is the
   human-readable *recommendation reason*.
5. The final ordered pool is produced with Maximal Marginal Relevance (MMR), using
   cosine similarity as the redundancy penalty, so the list is not flooded by
   near-identical products.  The UI reveals it five at a time ("Generate More").
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.metrics.pairwise import cosine_similarity

REASON_AFFINITY = "Frequently purchased together"
REASON_REPEAT = "Popular among repeat customers"
REASON_DEMAND = "High demand product"
REASON_MOMENTUM = "Trending product"
REASON_FAVOURITE = "Customer favourite"

SIGNAL_REASON = {"affinity": REASON_AFFINITY, "repeat": REASON_REPEAT, "demand": REASON_DEMAND,
                 "momentum": REASON_MOMENTUM, "favourite": REASON_FAVOURITE}
SIGNAL_WEIGHT = {"affinity": 0.30, "repeat": 0.20, "demand": 0.20, "momentum": 0.15, "favourite": 0.15}

MMR_LAMBDA = 0.75          # relevance vs. diversity trade-off
MMR_CANDIDATES = 300       # candidate window for MMR
NETWORK_SEEDS = 12         # recommended products that anchor the network graph
NETWORK_MAX_NODES = 40


@dataclass
class RecommendationResult:
    pool: list[dict] = field(default_factory=list)               # ordered recommendations (no similarity scores)
    frequently_bought: list[dict] = field(default_factory=list)  # [{a, b, orders}]
    leaders: dict = field(default_factory=dict)                  # top products per behavioural signal
    category_distribution: dict = field(default_factory=dict)
    network: dict = field(default_factory=dict)                  # nodes / edges for the graph chart
    stats: dict = field(default_factory=dict)


def _pct_rank(values: np.ndarray) -> np.ndarray:
    return pd.Series(values).rank(pct=True, method="average").to_numpy()


def _top_pairs(co: np.ndarray, limit: int) -> list[tuple[int, int, int]]:
    """Strongest (i, j, count) pairs from the upper triangle of a co-occurrence matrix."""
    n = co.shape[0]
    if n < 2 or co.max() <= 0:
        return []
    iu = np.triu_indices(n, k=1)
    vals = co[iu]
    take = min(limit, len(vals))
    idx = np.argpartition(-vals, take - 1)[:take]
    idx = idx[np.argsort(-vals[idx])]
    return [(int(iu[0][i]), int(iu[1][i]), int(vals[i])) for i in idx if vals[i] > 0]


def _mmr_order(score: np.ndarray, sim: np.ndarray, k: int) -> list[int]:
    """Maximal-Marginal-Relevance ordering using cosine similarity as redundancy penalty."""
    candidates = list(np.argsort(-score)[:MMR_CANDIDATES])
    selected: list[int] = []
    while candidates and len(selected) < k:
        if not selected:
            pick = candidates[0]
        else:
            redundancy = sim[np.ix_(candidates, selected)].max(axis=1)
            mmr = MMR_LAMBDA * score[candidates] - (1 - MMR_LAMBDA) * redundancy
            pick = candidates[int(np.argmax(mmr))]
        selected.append(int(pick))
        candidates.remove(pick)
    return selected


def _spring_layout(n: int, edges: list[tuple[int, int]], iterations: int = 300, seed: int = 11) -> np.ndarray:
    """
    Small Fruchterman-Reingold layout (keeps the dependency list to the requested stack).

    A weak *gravity* term pulls every node towards the centre so that disconnected
    components stay on the canvas, and the result is rescaled into [-1, 1] and
    relaxed once more so that no two nodes overlap.
    """
    if n == 0:
        return np.zeros((0, 2))
    rng = np.random.default_rng(seed)
    angle = np.linspace(0, 2 * np.pi, n, endpoint=False) + rng.uniform(-0.2, 0.2, n)
    pos = np.column_stack([np.cos(angle), np.sin(angle)]) * rng.uniform(0.5, 1.0, (n, 1))
    k = 1.15 / np.sqrt(max(n, 1)) * 1.6          # ideal edge length
    temp = 0.20
    for _ in range(iterations):
        delta = pos[:, None, :] - pos[None, :, :]
        dist = np.maximum(np.linalg.norm(delta, axis=2), 1e-3)
        np.fill_diagonal(dist, np.inf)
        disp = (delta / dist[..., None] * (k ** 2 / dist)[..., None]).sum(axis=1)   # repulsion
        for a, b in edges:                                                           # attraction
            d = pos[a] - pos[b]
            length = max(float(np.linalg.norm(d)), 1e-6)
            force = d / length * (length ** 2 / k)
            disp[a] -= force
            disp[b] += force
        disp -= pos * 1.1                                                            # gravity
        length = np.maximum(np.linalg.norm(disp, axis=1), 1e-6)
        pos += disp / length[:, None] * np.minimum(length, temp)[:, None]
        temp = max(temp * 0.985, 0.004)
    # rescale to [-1, 1] on both axes, then push overlapping nodes apart
    pos -= pos.mean(axis=0)
    pos /= np.maximum(np.abs(pos).max(axis=0), 1e-6)
    min_gap = 0.34
    for _ in range(200):
        moved = False
        for i in range(n):
            for j in range(i + 1, n):
                d = pos[i] - pos[j]
                dist = float(np.linalg.norm(d))
                if dist < min_gap:
                    push = (d / max(dist, 1e-6) if dist > 1e-6 else rng.normal(size=2)) * (min_gap - dist) / 2
                    pos[i] += push
                    pos[j] -= push
                    moved = True
        if not moved:
            break
    pos /= np.maximum(np.abs(pos).max(axis=0), 1e-6)
    return pos


def build_recommendations(df: pd.DataFrame, max_products: int = 1500, pool_size: int = 100) -> RecommendationResult:
    """Run the full recommendation pipeline on a cleaned DataFrame."""
    prod = df.groupby("Product").agg(Units=("Quantity", "sum"), Revenue=("TotalPrice", "sum"),
                                     Customers=("CustomerID", "nunique"), Orders=("InvoiceNo", "nunique"))
    prod["Category"] = df.drop_duplicates("Product").set_index("Product")["Category"].reindex(prod.index)
    prod = prod.sort_values(["Customers", "Revenue"], ascending=False).head(max_products)
    n = len(prod)
    if n < 2:
        return RecommendationResult(stats={"products_considered": n})

    products = prod.index.to_list()
    pidx = {p: i for i, p in enumerate(products)}
    sub = df[df["Product"].isin(pidx)]
    prod_codes = sub["Product"].map(pidx).to_numpy()
    cust_codes, cust_uni = pd.factorize(sub["CustomerID"])
    order_codes, order_uni = pd.factorize(sub["InvoiceNo"])

    # ── product × customer matrix  &  cosine similarity ─────────────────
    pair_orders = sub.groupby([prod_codes, cust_codes])["InvoiceNo"].nunique()
    rows = pair_orders.index.get_level_values(0).to_numpy()
    cols = pair_orders.index.get_level_values(1).to_numpy()
    counts = pair_orders.to_numpy(dtype=float)
    matrix = sparse.csr_matrix((1.0 + np.log(counts), (rows, cols)), shape=(n, len(cust_uni)))
    sim = cosine_similarity(matrix, dense_output=True)
    np.fill_diagonal(sim, 0.0)

    # ── product co-occurrence from baskets ──────────────────────────────
    basket = sparse.csr_matrix((np.ones(len(sub)), (order_codes, prod_codes)), shape=(len(order_uni), n))
    basket.data = np.ones_like(basket.data)
    co = (basket.T @ basket).toarray()
    np.fill_diagonal(co, 0)

    # ── behavioural signals ─────────────────────────────────────────────
    topk = max(1, min(5, n - 1))
    affinity = np.sort(sim, axis=1)[:, -topk:].mean(axis=1)

    # repeat customer = customer with 2+ distinct orders anywhere in the dataset
    orders_per_customer = df.groupby("CustomerID")["InvoiceNo"].nunique().reindex(cust_uni).fillna(0).to_numpy()
    is_repeat = (orders_per_customer >= 2).astype(float)
    buyers = np.maximum(np.bincount(rows, minlength=n), 1)
    repeat_rate = np.bincount(rows, weights=is_repeat[cols], minlength=n) / buyers
    rebuy_rate = np.bincount(rows, weights=(counts >= 2).astype(float), minlength=n) / buyers

    dmax, dmin = sub["InvoiceDate"].max(), sub["InvoiceDate"].min()
    span_days = (dmax - dmin).days
    if span_days >= 28:
        window = pd.Timedelta(days=span_days * 0.25)
        recent = sub[sub["InvoiceDate"] > dmax - window].groupby("Product")["Quantity"].sum()
        prior = sub[(sub["InvoiceDate"] > dmax - 2 * window) & (sub["InvoiceDate"] <= dmax - window)] \
            .groupby("Product")["Quantity"].sum()
        recent = recent.reindex(products).fillna(0).to_numpy(dtype=float)
        prior = prior.reindex(products).fillna(0).to_numpy(dtype=float)
        growth = (recent - prior) / (recent + prior + 1.0)
        momentum = _pct_rank(growth)
    else:
        momentum = np.full(n, 0.5)

    signals = {
        "affinity": _pct_rank(affinity),
        "repeat": _pct_rank(repeat_rate),
        "demand": _pct_rank(prod["Units"].to_numpy(dtype=float)),
        "momentum": momentum,
        "favourite": _pct_rank(rebuy_rate + 1e-6 * prod["Customers"].to_numpy(dtype=float)),
    }
    names = list(signals)
    stacked = np.vstack([signals[s] for s in names])                   # (5, n)
    weights = np.array([SIGNAL_WEIGHT[s] for s in names])[:, None]
    score = (stacked * weights).sum(axis=0)

    partner_idx = co.argmax(axis=1)
    has_partner = co[np.arange(n), partner_idx] > 0

    # reason = strongest signal (weights break ties); "together" needs a real co-purchase partner
    reason_signal = []
    for i in range(n):
        order = np.argsort(-(stacked[:, i] + 0.1 * weights[:, 0]))
        pick = next((names[j] for j in order if names[j] != "affinity" or has_partner[i]), names[order[0]])
        reason_signal.append(pick)

    # ── ordered, diversified pool ───────────────────────────────────────
    ordered = _mmr_order(score, sim, min(pool_size, n))
    blurbs = {
        "affinity": lambda i: (f"Shoppers who buy this regularly add {products[partner_idx[i]]} to the same basket."
                               if has_partner[i] else "Shares a strong purchase pattern with other best sellers."),
        "repeat": lambda i: "Bought again and again by loyal, repeat customers.",
        "demand": lambda i: "One of the fastest-moving products by units sold.",
        "momentum": lambda i: "Demand is accelerating compared with the previous period.",
        "favourite": lambda i: "Customers come back to purchase this product again and again.",
    }
    pool = []
    for rank, i in enumerate(ordered, start=1):
        sig = reason_signal[i]
        pool.append({
            "rank": rank, "product": products[i], "category": prod["Category"].iat[i],
            "reason": SIGNAL_REASON[sig], "detail": blurbs[sig](i),
            "partner": products[partner_idx[i]] if has_partner[i] else None,
            "units": int(prod["Units"].iat[i]), "customers": int(prod["Customers"].iat[i]),
            "revenue": round(float(prod["Revenue"].iat[i]), 2),
        })

    # ── frequently bought together / leaders / category mix ─────────────
    fbt = [{"a": products[i], "b": products[j], "orders": c} for i, j, c in _top_pairs(co, 10)]
    leaders = {
        "trending": [products[i] for i in np.argsort(-signals["momentum"], kind="stable")[:5]],
        "favourite": [products[i] for i in np.argsort(-signals["favourite"], kind="stable")[:5]],
        "popular": prod.sort_values("Units", ascending=False).head(5).index.to_list(),
        "repeat": [products[i] for i in np.argsort(-signals["repeat"], kind="stable")[:5]],
    }
    cat_dist = pd.Series([p["category"] for p in pool]).value_counts().to_dict()

    # ── network graph: top recommendations + their closest cosine neighbours ──
    seeds = ordered[:NETWORK_SEEDS]
    node_ids: list[int] = list(seeds)
    edges: set[tuple[int, int]] = set()
    for i in seeds:
        for j in np.argsort(-sim[i])[:3]:
            if sim[i, j] <= 0:
                continue
            if j not in node_ids and len(node_ids) < NETWORK_MAX_NODES:
                node_ids.append(int(j))
            if j in node_ids:
                edges.add((node_ids.index(i), node_ids.index(int(j))))
    positions = _spring_layout(len(node_ids), sorted(edges))
    reason_by_idx = {i: SIGNAL_REASON[reason_signal[i]] for i in range(n)}
    degree = np.zeros(len(node_ids))
    for a, b in edges:
        degree[a] += 1
        degree[b] += 1
    network = {
        "nodes": [{"name": products[i], "category": prod["Category"].iat[i], "reason": reason_by_idx[i],
                   "recommended": i in seeds, "x": float(positions[k][0]), "y": float(positions[k][1]),
                   "degree": int(degree[k])} for k, i in enumerate(node_ids)],
        "edges": [[int(a), int(b)] for a, b in sorted(edges)],
    }

    return RecommendationResult(
        pool=pool, frequently_bought=fbt, leaders=leaders, category_distribution=cat_dist, network=network,
        stats={"products_considered": int(n), "customers": int(len(cust_uni)), "orders": int(len(order_uni)),
               "pool_size": len(pool)})
