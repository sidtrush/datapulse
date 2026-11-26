"""Loading, column detection and cleaning."""
from __future__ import annotations

import json

import pandas as pd
import pytest

from analytics.preprocess import (DISPLAY_COLUMNS, DatasetValidationError, apply_filters, build_filter_options,
                                  detect_columns, load_dataset, preprocess)


def test_detects_common_header_variants():
    df = pd.DataFrame(columns=["Order ID", "Cust ID", "Product Name", "Qty", "Price", "Order Date", "Country"])
    mapping = detect_columns(df)
    assert mapping["CustomerID"] == "Cust ID"
    assert mapping["InvoiceNo"] == "Order ID"
    assert mapping["Product"] == "Product Name"
    assert mapping["Quantity"] == "Qty"


def test_cleans_a_full_dataset(raw_orders):
    result = preprocess(raw_orders)
    df, report = result.df, result.report
    assert list(df.columns[:len(DISPLAY_COLUMNS)]) == DISPLAY_COLUMNS
    assert report["final_rows"] == len(df) > 0
    assert report["original_rows"] == len(raw_orders)
    assert (df["Quantity"] > 0).all() and (df["UnitPrice"] > 0).all()
    assert df["InvoiceDate"].is_monotonic_increasing
    # float customer ids such as 12000.0 are normalised to '12000'
    assert not df["CustomerID"].str.contains(r"\.").any()
    assert pd.api.types.is_datetime64_any_dtype(df["InvoiceDate"])


def test_total_price_is_quantity_times_unit_price(clean_orders):
    expected = (clean_orders["Quantity"] * clean_orders["UnitPrice"]).round(2)
    assert (clean_orders["TotalPrice"].round(2) - expected).abs().max() < 0.011


def test_duplicates_missing_values_and_cancellations_are_handled(raw_orders):
    dirty = pd.concat([raw_orders, raw_orders.iloc[:5]], ignore_index=True)          # 5 exact duplicates
    dirty.loc[20, "Description"] = ""                                                # missing product
    dirty.loc[21, "CustomerID"] = None                                               # missing customer
    cancelled = raw_orders.iloc[[10]].copy()
    cancelled["InvoiceNo"] = "C999999"
    cancelled["Quantity"] = -3
    dirty = pd.concat([dirty, cancelled], ignore_index=True)

    report = preprocess(dirty).report
    assert report["duplicates_removed"] >= 5
    assert report["missing_values"] >= 2
    assert report["missing_key_rows_removed"] >= 2
    assert report["invalid_rows_removed"] >= 1           # the negative-quantity cancellation


def test_total_price_only_datasets_get_a_derived_unit_price():
    raw = pd.DataFrame({
        "Customer": ["a", "b", "a", "c"] * 5, "Order": [f"o{i}" for i in range(20)],
        "Product": ["Mug", "Plate", "Mug", "Bowl"] * 5, "Quantity": [2, 1, 4, 5] * 5,
        "Revenue": [10.0, 4.0, 20.0, 25.0] * 5, "Date": pd.date_range("2024-01-01", periods=20).astype(str),
    })
    result = preprocess(raw)
    assert "UnitPrice" in result.report["derived"]
    assert result.df["UnitPrice"].iloc[0] == pytest.approx(5.0)


def test_missing_required_columns_gives_a_clear_error():
    with pytest.raises(DatasetValidationError) as caught:
        preprocess(pd.DataFrame({"foo": [1, 2, 3], "bar": [4, 5, 6]}))
    assert "column" in str(caught.value).lower()


def test_too_few_valid_rows_is_rejected(raw_orders):
    with pytest.raises(DatasetValidationError):
        preprocess(raw_orders.head(4))


# ── file formats ────────────────────────────────────────────────────────────
def test_csv_xlsx_and_json_load_identically(tmp_path, raw_orders):
    sample = raw_orders.head(60)
    csv, xlsx, js = tmp_path / "a.csv", tmp_path / "a.xlsx", tmp_path / "a.json"
    sample.to_csv(csv, index=False)
    sample.to_excel(xlsx, index=False)
    js.write_text(json.dumps(sample.to_dict("records")))
    frames = [preprocess(load_dataset(p)).df for p in (csv, xlsx, js)]
    assert all(len(f) == len(frames[0]) for f in frames)
    assert all(abs(f["TotalPrice"].sum() - frames[0]["TotalPrice"].sum()) < 0.01 for f in frames)


def test_json_lines_and_wrapped_records(tmp_path, raw_orders):
    sample = raw_orders.head(30)
    lines = tmp_path / "lines.json"
    lines.write_text("\n".join(json.dumps(r) for r in sample.to_dict("records")))
    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(json.dumps({"orders": sample.to_dict("records")}))
    assert len(load_dataset(lines)) == len(sample) == len(load_dataset(wrapped))


def test_semicolon_separated_csv_is_sniffed(tmp_path, raw_orders):
    path = tmp_path / "semi.csv"
    raw_orders.head(40).to_csv(path, index=False, sep=";")
    assert load_dataset(path).shape[1] == raw_orders.shape[1]


def test_unsupported_and_corrupt_files(tmp_path):
    bad = tmp_path / "broken.xlsx"
    bad.write_bytes(b"this is not a workbook")
    with pytest.raises(DatasetValidationError):
        load_dataset(bad)
    with pytest.raises(DatasetValidationError):
        load_dataset(tmp_path / "notes.txt")


# ── filters ─────────────────────────────────────────────────────────────────
def test_filter_options_describe_the_data(clean_orders):
    options = build_filter_options(clean_orders)
    assert set(options["countries"]) == set(clean_orders["Country"])
    assert options["customer_count"] == clean_orders["CustomerID"].nunique()
    assert options["date_min"] <= options["date_max"]


def test_each_filter_narrows_the_data(clean_orders):
    country = clean_orders["Country"].iloc[0]
    assert set(apply_filters(clean_orders, {"countries": [country]})["Country"]) == {country}
    category = clean_orders["Category"].iloc[0]
    assert set(apply_filters(clean_orders, {"categories": [category]})["Category"]) == {category}
    window = apply_filters(clean_orders, {"date_from": "2024-03-01", "date_to": "2024-03-31"})
    assert window["InvoiceDate"].between("2024-03-01", "2024-04-01").all() and len(window) > 0
    customer = clean_orders["CustomerID"].iloc[0]
    assert set(apply_filters(clean_orders, {"customer": [customer]})["CustomerID"]) == {customer}
    big = apply_filters(clean_orders, {"revenue_min": 20, "quantity_max": 3})
    assert (big["TotalPrice"] >= 20).all() and (big["Quantity"] <= 3).all()


def test_filters_combine_and_empty_filters_change_nothing(clean_orders):
    assert apply_filters(clean_orders, {}) is clean_orders
    assert len(apply_filters(clean_orders, {"countries": ["Atlantis"]})) == 0
