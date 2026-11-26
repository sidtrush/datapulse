"""
Dataset loading, validation and cleaning.

Pipeline
--------
1. ``load_dataset``      – read CSV / XLSX / JSON into a DataFrame
2. ``detect_columns``    – map arbitrary column names to the canonical schema
3. ``preprocess``        – remove duplicates, handle missing values, drop invalid
                           rows, convert dates, create ``TotalPrice`` when needed

Canonical schema of the cleaned DataFrame
-----------------------------------------
InvoiceNo · StockCode · Product · Category · Quantity · UnitPrice · TotalPrice ·
InvoiceDate · CustomerID · Country   (+ the helper column ``InvoiceMonth``)
"""
from __future__ import annotations

import io
import json
import re
import warnings
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .utils import human_bytes

# Columns shown to users / exported (InvoiceMonth is an internal helper column).
DISPLAY_COLUMNS = ["InvoiceNo", "StockCode", "Product", "Category", "Quantity", "UnitPrice",
                   "TotalPrice", "InvoiceDate", "CustomerID", "Country"]
ALL_COLUMNS = DISPLAY_COLUMNS + ["InvoiceMonth"]

# Canonical column -> accepted header names (normalised: lower-case, alphanumerics only).
# The order inside each list is the priority used when several headers match.
COLUMN_ALIASES: dict[str, list[str]] = {
    "CustomerID": ["customerid", "custid", "customerno", "customernumber", "clientid", "userid",
                   "buyerid", "accountid", "customer", "user", "client"],
    "InvoiceNo": ["invoiceno", "invoicenumber", "invoiceid", "invoice", "orderid", "orderno",
                  "ordernumber", "transactionid", "transaction", "order", "receiptno", "receipt"],
    "StockCode": ["stockcode", "productid", "productcode", "sku", "itemid", "itemcode", "stock", "asin"],
    "Product": ["description", "productname", "product", "itemname", "itemdescription",
                "productdescription", "item", "title", "name"],
    "Category": ["category", "productcategory", "categoryname", "maincategory", "department",
                 "productline", "producttype", "subcategory"],
    "Quantity": ["quantity", "qty", "unitssold", "quantityordered", "orderquantity", "units"],
    "UnitPrice": ["unitprice", "priceperunit", "priceeach", "unitcost", "sellingprice", "saleprice",
                  "itemprice", "price"],
    "TotalPrice": ["totalprice", "totalamount", "linetotal", "lineamount", "totalsales", "salesamount",
                   "revenue", "sales", "total", "subtotal"],
    "InvoiceDate": ["invoicedate", "orderdate", "transactiondate", "purchasedate", "saledate",
                    "invoicedatetime", "orderdatetime", "datetime", "timestamp", "date", "createdat"],
    "Country": ["country", "countryname", "shipcountry", "nation", "market"],
}

# Non-product service lines that would distort product analytics.
SERVICE_LINES = {"postage", "manual", "discount", "bank charges", "amazon fee", "carriage",
                 "dotcom postage", "cruk commission", "adjust bad debt", "samples", "shipping"}

_CATEGORY_STOPWORDS = set("""
the and for with set pack box of in on to from white red blue green pink black yellow silver gold
purple orange brown grey gray ivory cream large small medium mini assorted design designs new old
style colour color pair two three four six twelve piece pieces ltd inch cm mm size
""".split())


class DatasetValidationError(ValueError):
    """The uploaded dataset cannot be analysed (message is shown to the user)."""


@dataclass
class PreprocessResult:
    df: pd.DataFrame
    report: dict = field(default_factory=dict)


# ═══════════════════════════════════════════════════════════════════════════
# 1. LOADING
# ═══════════════════════════════════════════════════════════════════════════
def load_dataset(path: str | Path) -> pd.DataFrame:
    """Read a CSV / XLSX / JSON file into a DataFrame."""
    path = Path(path)
    ext = path.suffix.lower().lstrip(".")
    try:
        if ext == "csv":
            return _read_csv(path)
        if ext == "xlsx":
            return pd.read_excel(path, engine="openpyxl")
        if ext == "json":
            return _read_json(path)
    except DatasetValidationError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise DatasetValidationError(f"The {ext.upper()} file could not be read: {exc}") from exc
    raise DatasetValidationError(f"Unsupported file type '.{ext}'. Upload a CSV, XLSX or JSON file.")


def _read_csv(path: Path) -> pd.DataFrame:
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            df = pd.read_csv(path, encoding=encoding, low_memory=False)
            if df.shape[1] == 1 and re.search(r"[;\t|]", str(df.columns[0])):
                df = pd.read_csv(path, encoding=encoding, sep=None, engine="python")  # sniff delimiter
            return df
        except UnicodeDecodeError as exc:
            last_error = exc
    raise DatasetValidationError(f"Unable to decode the CSV file: {last_error}")


def _read_json(path: Path) -> pd.DataFrame:
    text = path.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return pd.read_json(io.StringIO(text), lines=True)  # JSON Lines
    if isinstance(data, list):
        return pd.json_normalize(data)
    if isinstance(data, dict):
        for key in ("data", "records", "rows", "items", "orders", "transactions", "sales"):
            if isinstance(data.get(key), list):
                return pd.json_normalize(data[key])
        if data and all(isinstance(v, (list, dict)) for v in data.values()):
            try:
                return pd.DataFrame(data)  # column-oriented JSON
            except ValueError:
                pass
        return pd.json_normalize(data)
    raise DatasetValidationError("The JSON file must contain a list of records or a column-oriented object.")


# ═══════════════════════════════════════════════════════════════════════════
# 2. COLUMN DETECTION & VALIDATION
# ═══════════════════════════════════════════════════════════════════════════
def _norm(name: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def detect_columns(df: pd.DataFrame) -> dict[str, str]:
    """Return {canonical_name: original_header} using the alias table."""
    normalised = {col: _norm(col) for col in df.columns}
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            match = next((c for c, n in normalised.items() if n == alias and c not in used), None)
            if match is not None:
                mapping[canonical] = match
                used.add(match)
                break
    return mapping


def validate_columns(df: pd.DataFrame, mapping: dict[str, str]) -> None:
    """Raise ``DatasetValidationError`` with an actionable message if the schema is unusable."""
    if df is None or df.empty:
        raise DatasetValidationError("The dataset is empty.")
    if df.shape[1] < 3:
        raise DatasetValidationError("The dataset needs at least 3 columns (customer, product, date + price).")
    missing = []
    if "CustomerID" not in mapping:
        missing.append("a customer identifier (e.g. CustomerID)")
    if "Product" not in mapping:
        missing.append("a product name (e.g. Description, ProductName)")
    if "InvoiceDate" not in mapping:
        missing.append("an order date (e.g. InvoiceDate, OrderDate)")
    if "UnitPrice" not in mapping and "TotalPrice" not in mapping:
        missing.append("a price or revenue column (e.g. UnitPrice, Sales)")
    if missing:
        found = ", ".join(map(str, df.columns[:12]))
        raise DatasetValidationError(
            "Required columns not found: " + "; ".join(missing) + f". Columns detected in your file: {found}")


# ═══════════════════════════════════════════════════════════════════════════
# 3. CLEANING HELPERS
# ═══════════════════════════════════════════════════════════════════════════
def _is_text(series: pd.Series) -> bool:
    return pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)


def _blank_to_na(series: pd.Series) -> pd.Series:
    """Strip whitespace and turn empty strings into missing values."""
    stripped = series.astype("string").str.strip()
    return stripped.mask(stripped == "")


def _to_numeric(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce").astype("float64")
    cleaned = series.astype("string").str.replace(r"[^0-9.\-]", "", regex=True)
    return pd.to_numeric(cleaned, errors="coerce").astype("float64")


def _parse_dates(series: pd.Series) -> pd.Series:
    """Robust date conversion; falls back to mixed-format parsing when inference fails."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        parsed = pd.to_datetime(series, errors="coerce")
        if parsed.isna().mean() > 0.3 and _is_text(series):
            parsed = pd.to_datetime(series, errors="coerce", format="mixed")
    if getattr(parsed.dt, "tz", None) is not None:
        parsed = parsed.dt.tz_localize(None)
    return parsed


def _normalise_id(series: pd.Series) -> pd.Series:
    """17850.0 -> '17850'; strings are trimmed.  Result dtype: object (python str / NaN)."""
    if pd.api.types.is_numeric_dtype(series):
        num = pd.to_numeric(series, errors="coerce")
        if (num.dropna() % 1 == 0).all():
            out = num.astype("Int64").astype("string")
        else:
            out = num.astype("string")
    else:
        out = _blank_to_na(series).str.replace(r"\.0$", "", regex=True)
    return out.astype(object).where(out.notna(), np.nan)


def _smart_title(series: pd.Series) -> pd.Series:
    """'WHITE HANGING HEART' -> 'White Hanging Heart' (mixed-case names are untouched)."""
    s = series.astype("string").str.replace(r"\s+", " ", regex=True).str.strip()
    upper = s.str.isupper().fillna(False)
    return s.mask(upper, s.str.title()).astype(object)


def _derive_category(products: pd.Series) -> pd.Series:
    """
    Fallback when the dataset has no category column: group products by the most
    widely shared keyword in their names and keep the 10 largest groups.
    """
    names = pd.Series(products.dropna().unique())
    token_lists = names.str.lower().str.findall(r"[a-z]{3,}")
    doc_freq = Counter(t for toks in token_lists for t in set(toks) if t not in _CATEGORY_STOPWORDS)
    chosen: dict[str, str | None] = {}
    for name, toks in zip(names, token_lists):
        candidates = [t for t in set(toks) if t in doc_freq]
        chosen[name] = max(candidates, key=lambda t: (doc_freq[t], t)) if candidates else None
    keep = {t for t, _ in Counter(v for v in chosen.values() if v).most_common(10)}
    labels = {n: (t.title() if t in keep else "Other") for n, t in chosen.items()}
    return products.map(labels).fillna("Other")


# ═══════════════════════════════════════════════════════════════════════════
# 4. MAIN ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════
def preprocess(raw: pd.DataFrame, file_size_bytes: int = 0) -> PreprocessResult:
    """Clean a raw dataset and return the canonical DataFrame plus a quality report."""
    raw = raw.copy()
    raw.columns = [str(c).strip() for c in raw.columns]
    mapping = detect_columns(raw)
    validate_columns(raw, mapping)

    report: dict = {
        "original_rows": int(raw.shape[0]),
        "original_columns": int(raw.shape[1]),
        "memory_usage_bytes": int(raw.memory_usage(deep=True).sum()),
        "file_size_bytes": int(file_size_bytes),
        "column_map": {k: str(v) for k, v in mapping.items()},
        "derived": [],
        "warnings": [],
    }
    report["memory_usage_human"] = human_bytes(report["memory_usage_bytes"])
    report["file_size_human"] = human_bytes(file_size_bytes)

    # ── missing values are counted on the raw data (blank strings count as missing) ──
    for col in raw.columns:
        if _is_text(raw[col]):
            raw[col] = _blank_to_na(raw[col])
    report["missing_values"] = int(raw.isna().sum().sum())

    # ── drop empty rows & exact duplicates ──────────────────────────────
    raw = raw.dropna(how="all")
    before = len(raw)
    raw = raw.drop_duplicates()
    report["duplicates_removed"] = int(before - len(raw))

    # ── build the canonical frame ───────────────────────────────────────
    df = pd.DataFrame(index=raw.index)
    df["CustomerID"] = _normalise_id(raw[mapping["CustomerID"]])
    df["Product"] = _smart_title(raw[mapping["Product"]])
    df["InvoiceDate"] = _parse_dates(raw[mapping["InvoiceDate"]])
    df["StockCode"] = (_normalise_id(raw[mapping["StockCode"]]).fillna(df["Product"])
                       if "StockCode" in mapping else df["Product"])
    if "Country" in mapping:
        df["Country"] = _smart_title(raw[mapping["Country"]]).fillna("Unknown")
    else:
        df["Country"] = pd.Series("Unknown", index=raw.index, dtype=object)

    if "Quantity" in mapping:
        df["Quantity"] = _to_numeric(raw[mapping["Quantity"]])
    else:
        df["Quantity"] = 1.0
        report["derived"].append("Quantity")
        report["warnings"].append("No quantity column found – every line item was assumed to be 1 unit.")

    unit = _to_numeric(raw[mapping["UnitPrice"]]) if "UnitPrice" in mapping else None
    total = _to_numeric(raw[mapping["TotalPrice"]]) if "TotalPrice" in mapping else None
    if unit is not None:
        df["UnitPrice"] = unit
        if total is None:
            total = df["Quantity"] * unit                       # TotalPrice = Quantity × UnitPrice
            report["derived"].append("TotalPrice")
        else:
            total = total.fillna(df["Quantity"] * unit)
    else:
        total = total.astype("float64")
        df["UnitPrice"] = total / df["Quantity"].where(df["Quantity"] != 0)
        report["derived"].append("UnitPrice")
    df["TotalPrice"] = total

    # ── categories / invoice numbers ────────────────────────────────────
    if "Category" in mapping:
        df["Category"] = _smart_title(raw[mapping["Category"]]).fillna("Uncategorized")
    else:
        df["Category"] = _derive_category(df["Product"])
        report["derived"].append("Category")
        report["warnings"].append("No category column found – categories were derived from product names.")
    if "InvoiceNo" in mapping:
        df["InvoiceNo"] = _normalise_id(raw[mapping["InvoiceNo"]])
    else:
        df["InvoiceNo"] = pd.Series(np.nan, index=df.index, dtype=object)
        report["derived"].append("InvoiceNo")
    missing_invoice = df["InvoiceNo"].isna() & df["CustomerID"].notna() & df["InvoiceDate"].notna()
    if missing_invoice.any():                                   # one order = one customer on one day
        synthetic = "ORD-" + df["CustomerID"].astype(str) + "-" + df["InvoiceDate"].dt.strftime("%Y%m%d")
        df.loc[missing_invoice, "InvoiceNo"] = synthetic[missing_invoice]

    # ── remove invalid rows ─────────────────────────────────────────────
    n0 = len(df)
    key_ok = df[["CustomerID", "Product", "InvoiceDate", "InvoiceNo"]].notna().all(axis=1)
    numeric_ok = np.isfinite(df[["Quantity", "UnitPrice", "TotalPrice"]]).all(axis=1)
    df = df[key_ok & numeric_ok]
    report["missing_key_rows_removed"] = int(n0 - len(df))

    n1 = len(df)
    positive = (df["Quantity"] > 0) & (df["UnitPrice"] > 0) & (df["TotalPrice"] > 0)
    service = df["Product"].str.lower().isin(SERVICE_LINES)
    df = df[positive & ~service]
    report["invalid_rows_removed"] = int(n1 - len(df))        # cancellations, zero / negative values, service lines

    if len(df) < 10:
        raise DatasetValidationError(
            f"Only {len(df)} valid rows remain after cleaning (need at least 10). "
            "Check that quantities, prices and dates are present and valid.")

    # ── finalise ────────────────────────────────────────────────────────
    df["InvoiceMonth"] = df["InvoiceDate"].dt.to_period("M").dt.to_timestamp()
    for col in ("InvoiceNo", "StockCode", "Product", "Category", "CustomerID", "Country"):
        df[col] = df[col].astype(str).astype(object)
    if (df["Quantity"] % 1 == 0).all():
        df["Quantity"] = df["Quantity"].astype("int64")
    df = df[ALL_COLUMNS].sort_values("InvoiceDate", kind="mergesort").reset_index(drop=True)

    report.update(
        final_rows=int(len(df)),
        final_columns=len(DISPLAY_COLUMNS),
        rows_removed_total=int(report["original_rows"] - len(df)),
        date_min=df["InvoiceDate"].min().isoformat(),
        date_max=df["InvoiceDate"].max().isoformat(),
    )
    return PreprocessResult(df=df, report=report)


# ═══════════════════════════════════════════════════════════════════════════
# 5. FILTERING (used by the dashboard's global filters)
# ═══════════════════════════════════════════════════════════════════════════
def build_filter_options(df: pd.DataFrame) -> dict:
    """Pre-compute the ranges / choices shown in the filter panel (stored at upload time)."""
    by_country = df.groupby("Country")["TotalPrice"].sum().sort_values(ascending=False)
    by_category = df.groupby("Category")["TotalPrice"].sum().sort_values(ascending=False)
    return {
        "date_min": df["InvoiceDate"].min().strftime("%Y-%m-%d"),
        "date_max": df["InvoiceDate"].max().strftime("%Y-%m-%d"),
        "countries": by_country.index.tolist(),
        "categories": by_category.index.tolist(),
        "revenue_min": float(df["TotalPrice"].min()),
        "revenue_max": float(df["TotalPrice"].max()),
        "quantity_min": float(df["Quantity"].min()),
        "quantity_max": float(df["Quantity"].max()),
        "customer_count": int(df["CustomerID"].nunique()),
    }


def apply_filters(df: pd.DataFrame, filters: dict | None) -> pd.DataFrame:
    """Apply the dashboard filters.  Unknown / empty keys are ignored."""
    if not filters:
        return df
    mask = pd.Series(True, index=df.index)
    if filters.get("date_from"):
        mask &= df["InvoiceDate"] >= pd.to_datetime(filters["date_from"])
    if filters.get("date_to"):
        mask &= df["InvoiceDate"] < pd.to_datetime(filters["date_to"]) + pd.Timedelta(days=1)
    if filters.get("countries"):
        mask &= df["Country"].isin(filters["countries"])
    if filters.get("categories"):
        mask &= df["Category"].isin(filters["categories"])
    if filters.get("customer"):
        customers = filters["customer"] if isinstance(filters["customer"], list) else [filters["customer"]]
        mask &= df["CustomerID"].isin([str(c).strip() for c in customers])
    for key, column in (("revenue", "TotalPrice"), ("quantity", "Quantity")):
        lo, hi = filters.get(f"{key}_min"), filters.get(f"{key}_max")
        if lo not in (None, ""):
            mask &= df[column] >= float(lo)
        if hi not in (None, ""):
            mask &= df[column] <= float(hi)
    return df[mask]
