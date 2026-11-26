"""Small, dependency-free helpers shared across the analytics package."""
from __future__ import annotations

import datetime as dt
import math
import threading
from typing import Any

import numpy as np
import pandas as pd


def to_native(obj: Any) -> Any:
    """Recursively convert numpy / pandas objects into JSON- and BSON-safe Python types."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return {str(k): to_native(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_native(v) for v in obj]
    if isinstance(obj, (pd.Timestamp, dt.datetime)):
        return None if pd.isna(obj) else obj.isoformat()
    if isinstance(obj, (dt.date,)):
        return obj.isoformat()
    if isinstance(obj, pd.Period):
        return str(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return None if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(obj, np.ndarray):
        return [to_native(v) for v in obj.tolist()]
    if isinstance(obj, pd.DataFrame):
        return to_native(obj.to_dict("records"))
    if isinstance(obj, pd.Series):
        return to_native(obj.to_dict())
    if obj is pd.NaT:
        return None
    return obj


def human_bytes(num: float) -> str:
    """12345678 -> '11.8 MB'."""
    num = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(num) < 1024.0 or unit == "GB":
            return f"{num:,.0f} {unit}" if unit == "B" else f"{num:,.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} GB"


def money(value: float | None, symbol: str = "") -> str:
    """Format a currency value compactly: 1234567 -> '1.23M'."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    v = float(value)
    a = abs(v)
    if a >= 1e9:
        s = f"{v / 1e9:,.2f}B"
    elif a >= 1e6:
        s = f"{v / 1e6:,.2f}M"
    elif a >= 1e4:
        s = f"{v / 1e3:,.1f}K"
    else:
        s = f"{v:,.2f}"
    return f"{symbol}{s}"


def number(value: float | int | None) -> str:
    """Thousands separated integer."""
    if value is None:
        return "–"
    return f"{int(round(float(value))):,}"


def pct(value: float | None, digits: int = 1, signed: bool = False) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    return f"{value:+.{digits}f}%" if signed else f"{value:.{digits}f}%"


def shorten(text: str, width: int = 30) -> str:
    """Truncate long labels for chart axes (full text stays in the hover)."""
    text = str(text)
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def safe_div(a: float, b: float, default: float = 0.0) -> float:
    return float(a) / float(b) if b else default


# ── time-series helpers shared by charts and insights ───────────────────────
def monthly_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Revenue / orders / customers / units per calendar month (index = month start)."""
    return (df.groupby("InvoiceMonth")
            .agg(Revenue=("TotalPrice", "sum"), Orders=("InvoiceNo", "nunique"),
                 Customers=("CustomerID", "nunique"), Units=("Quantity", "sum"))
            .sort_index())


def is_last_month_partial(df: pd.DataFrame) -> bool:
    """True when the data stops well before the end of its final month (partial month)."""
    last = df["InvoiceDate"].max()
    month_end = (last + pd.offsets.MonthEnd(0)).normalize()
    return (month_end - last.normalize()).days > 3


def partial_months(df: pd.DataFrame) -> tuple[bool, bool]:
    """(first_month_is_partial, last_month_is_partial) – data that starts / stops mid-month."""
    first = df["InvoiceDate"].min()
    first_partial = (first.normalize() - first.replace(day=1).normalize()).days > 3
    return bool(first_partial), bool(is_last_month_partial(df))


def complete_months(df: pd.DataFrame, monthly: pd.DataFrame) -> pd.DataFrame:
    """Monthly table without incomplete edge months (falls back to all months for very short data)."""
    first_partial, last_partial = partial_months(df)
    start, end = (1 if first_partial else 0), (len(monthly) - 1 if last_partial else len(monthly))
    trimmed = monthly.iloc[start:end]
    return trimmed if len(trimmed) >= 2 else monthly


def plural(n: float, word: str) -> str:
    """plural(1, 'market') -> '1 market'; plural(10, 'market') -> '10 markets'."""
    return f"{int(round(float(n))):,} {word}{'' if int(round(float(n))) == 1 else 's'}"


KALEIDO_LOCK = threading.Lock()      # Plotly static export (Kaleido) must not run concurrently
