"""
Generate a realistic synthetic e-commerce dataset (CSV / XLSX / JSON) for demos & tests.

    python sample_data/generate_sample_data.py --rows 20000 --format csv
"""
from __future__ import annotations

import argparse
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

CATALOG = {
    "Home Decor": ["Hanging Heart Lantern", "Vintage Brass Candle Holder", "Ceramic Flower Vase", "Wooden Photo Frame",
                   "Scented Soy Candle", "Woven Wall Basket", "Glass Tea Light Set", "Linen Cushion Cover"],
    "Kitchen": ["Enamel Mug Set", "Bamboo Chopping Board", "Retro Biscuit Tin", "Glass Storage Jar", "Cotton Apron",
                "Stainless Cake Server", "Ceramic Teapot", "Spice Rack Organiser"],
    "Stationery": ["Hardback Notebook", "Gel Pen Rainbow Pack", "Washi Tape Collection", "Leather Journal",
                   "Desk Organiser Tray", "Sticky Note Cube", "Fountain Pen Gift Set", "Wall Planner 2024"],
    "Toys & Games": ["Wooden Puzzle Box", "Retro Spinning Top", "Jumbo Playing Cards", "Pirate Treasure Chest",
                     "Kids Tea Party Set", "Building Block Tin", "Wind-Up Robot", "Farmyard Dominoes"],
    "Garden": ["Hanging Bird Feeder", "Terracotta Plant Pot", "Garden Kneeling Pad", "Solar Lantern String",
               "Herb Growing Kit", "Galvanised Watering Can", "Wicker Picnic Basket", "Flower Seed Tin"],
    "Gifts & Accessories": ["Silk Scarf Floral", "Canvas Tote Bag", "Leather Card Holder", "Birthstone Bracelet",
                            "Travel Wash Bag", "Gift Wrap Roll Set", "Greeting Card Bundle", "Keyring Charm Set"],
}
COUNTRIES = ["United Kingdom"] * 12 + ["Germany"] * 2 + ["France"] * 2 + ["Netherlands", "Spain", "Ireland", "Australia",
                                                                          "Norway", "Italy", "Belgium"]


def generate(rows: int, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    products = [(c, p, round(float(rng.uniform(1.2, 28)), 2)) for c, items in CATALOG.items() for p in items]
    n_customers = max(150, rows // 40)
    cust_ids = rng.integers(12000, 18999, size=n_customers)
    cust_activity = rng.pareto(1.6, n_customers) + 0.2          # heavy-tailed: few very active customers
    cust_country = rng.choice(COUNTRIES, n_customers)
    # affinity: each customer prefers one category (gives the recommender real structure)
    cust_pref = rng.choice(list(CATALOG), n_customers)

    start = pd.Timestamp("2023-01-02")
    n_orders = rows // 6
    order_cust = rng.choice(n_customers, n_orders, p=cust_activity / cust_activity.sum())
    # mild growth + Q4 seasonality
    day = np.clip((rng.beta(2.2, 1.4, n_orders) * 640).astype(int), 0, 640)
    order_dates = start + pd.to_timedelta(day, unit="D") + pd.to_timedelta(rng.integers(8, 19, n_orders), unit="h")

    out = []
    for i in range(n_orders):
        c = order_cust[i]
        lines = int(np.clip(rng.poisson(5), 1, 14))
        for _ in range(lines):
            pool = [p for p in products if p[0] == cust_pref[c]] if rng.random() < 0.6 else products
            cat, name, price = pool[rng.integers(len(pool))]
            out.append((f"INV{500000 + i}", f"SKU{zlib.crc32(name.encode()) % 90000 + 10000}", name, cat,
                        int(np.clip(rng.geometric(0.35), 1, 24)), price, order_dates[i],
                        int(cust_ids[c]), cust_country[c]))
    df = pd.DataFrame(out, columns=["InvoiceNo", "StockCode", "Description", "Category", "Quantity",
                                    "UnitPrice", "InvoiceDate", "CustomerID", "Country"])
    # inject realistic dirt: duplicates, missing customers, cancellations, zero prices
    dirt = df.sample(frac=0.01, random_state=seed)
    df = pd.concat([df, dirt], ignore_index=True)
    df.loc[df.sample(frac=0.02, random_state=1).index, "CustomerID"] = np.nan
    df.loc[df.sample(frac=0.01, random_state=2).index, "Quantity"] *= -1
    df.loc[df.sample(frac=0.005, random_state=3).index, "UnitPrice"] = 0
    return df.sample(frac=1, random_state=seed).reset_index(drop=True).head(rows + len(dirt))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=20000)
    ap.add_argument("--format", choices=["csv", "xlsx", "json"], default="csv")
    ap.add_argument("--out", default=str(Path(__file__).parent))
    args = ap.parse_args()
    data = generate(args.rows)
    target = Path(args.out) / f"sample_ecommerce_{args.rows}.{args.format}"
    if args.format == "csv":
        data.to_csv(target, index=False)
    elif args.format == "xlsx":
        data.to_excel(target, index=False)
    else:
        data.to_json(target, orient="records", date_format="iso")
    print(f"Wrote {len(data):,} rows -> {target}")
