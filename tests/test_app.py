"""HTTP layer: upload pipeline, pages, JSON APIs, exports and security behaviour."""
from __future__ import annotations

import io
import json
import zipfile

import pandas as pd
import pytest

from app import create_app
from conftest import AJAX, wait_for_job


def post_file(client, name: str, content: bytes, headers=AJAX):
    return client.post("/upload", data={"file": (io.BytesIO(content), name)}, headers=headers,
                       content_type="multipart/form-data")


def isolated_app(tmp_path, **overrides):
    return create_app({"TESTING": True, "USE_MONGOMOCK": True, "UPLOAD_FOLDER": tmp_path / "up",
                       "OUTPUT_FOLDER": tmp_path / "out", **overrides})


# ═══ empty state & health ═══════════════════════════════════════════════════════
def test_pages_show_the_empty_state_before_any_upload(tmp_path):
    client = isolated_app(tmp_path).test_client()
    for url in ("/", "/segmentation", "/recommendations"):
        response = client.get(url)
        assert response.status_code == 200, url
        assert "Upload a dataset" in response.get_data(as_text=True)
    assert client.get("/api/dashboard", headers=AJAX).status_code == 404


def test_health_endpoint(client):
    body = client.get("/health").get_json()
    assert body["status"] == "ok" and body["mongodb"] == "connected"


# ═══ upload validation & security ═══════════════════════════════════════════════
def test_upload_requires_the_ajax_header(client):
    response = post_file(client, "a.csv", b"x,y\n1,2\n", headers={})
    assert response.status_code == 400


def test_upload_rejects_unsupported_extensions(client):
    response = post_file(client, "malware.exe", b"MZ")
    assert response.status_code == 415
    assert "CSV, XLSX or JSON" in response.get_json()["error"]


def test_upload_rejects_missing_and_empty_files(client):
    assert client.post("/upload", data={}, headers=AJAX).status_code == 400
    assert post_file(client, "empty.csv", b"").status_code == 400


def test_upload_with_wrong_columns_fails_with_a_readable_message(client):
    response = post_file(client, "wrong.csv", b"foo,bar\n1,2\n3,4\n")
    assert response.status_code == 202
    job = wait_for_job(client, response.get_json()["job_id"])
    assert job["status"] == "failed" and job["error"]
    assert "Traceback" not in job["error"]


def test_path_traversal_in_the_filename_is_neutralised(app, client):
    response = post_file(client, "../../etc/passwd.csv", b"foo,bar\n1,2\n")
    assert response.status_code == 202
    saved = [p for p in app.config["UPLOAD_FOLDER"].iterdir() if p.name.endswith("passwd.csv")]
    assert saved and all(p.parent == app.config["UPLOAD_FOLDER"] for p in saved)
    wait_for_job(client, response.get_json()["job_id"])


def test_oversized_uploads_are_refused_with_json(tmp_path):
    client = isolated_app(tmp_path, MAX_CONTENT_LENGTH=2048).test_client()
    response = post_file(client, "big.csv", b"a,b\n" + b"1,2\n" * 5000)
    assert response.status_code == 413
    assert "error" in response.get_json()


def test_security_headers_are_present(client):
    headers = client.get("/health").headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "SAMEORIGIN"


def test_unknown_api_route_returns_json_404(client):
    response = client.get("/api/nope", headers=AJAX)
    assert response.status_code == 404 and "error" in response.get_json()


# ═══ the automatic pipeline ════════════════════════════════════════════════════
def test_upload_runs_the_whole_pipeline(client, loaded):
    assert len(loaded["stages"]) == 8 and loaded["filename"] == "orders.csv"
    job = client.get(f"/api/jobs/{loaded['job_id']}").get_json()
    assert job["status"] == "done" and job["progress"] == 100 and job["redirect"] == "/"
    datasets = client.get("/api/datasets").get_json()["datasets"]
    current = next(d for d in datasets if d["id"] == loaded["dataset_id"])
    assert current["active"] and current["status"] == "ready" and current["rows"] > 0


def test_unknown_job_is_a_404(client):
    assert client.get("/api/jobs/doesnotexist").status_code == 404


def test_activating_an_unknown_dataset_is_rejected(client, loaded):
    assert client.post("/api/datasets/unknown/activate", headers=AJAX).status_code == 404
    ok = client.post(f"/api/datasets/{loaded['dataset_id']}/activate", headers=AJAX)
    assert ok.status_code == 200 and ok.get_json()["redirect"] == "/"


# ═══ pages ═════════════════════════════════════════════════════════════════════
def test_dashboard_page_has_every_required_element(client, loaded):
    html = client.get("/").get_data(as_text=True)
    for needle in ('id="kpiGrid"', 'id="insightGrid"', 'id="filterForm"', 'id="previewTable"', 'id="previewSearch"',
                   'id="dateFrom"', 'id="countriesLabel"', 'id="categoriesLabel"', 'id="customerInput"', 'id="qtyMin"',
                   "Export Analytics Report", "orders.csv", "Duplicates removed", "Missing values", "File size",
                   "Dataset preview", "Upload dataset"):
        assert needle.lower() in html.lower(), needle
    assert html.count("data-chart=") >= 8
    assert "matplotlib" not in html.lower() and "<img" not in html.lower().replace("<img src=\"/static/img", "")


def test_kpi_cards_cover_every_required_metric(client):
    script = client.get("/static/js/dashboard.js").get_data(as_text=True)
    for label in ("Total revenue", "Customers", "Orders", "Products", "Average order value", "VIP"):
        assert f'label: "{label}' in script, label


def test_segmentation_page(client, loaded):
    html = client.get("/segmentation").get_data(as_text=True)
    assert "VIP Customers" in html and html.count("data-chart=") >= 5
    assert "silhouette" in html.lower()


def test_recommendations_page_shows_five_cards_and_no_scores(client, loaded):
    html = client.get("/recommendations").get_data(as_text=True)
    assert html.count('class="card dp-rec"') == 5
    assert "Generate More Recommendations" in html
    assert "similarity score" not in html.lower() and "score" not in html.lower().replace("scoring", "")


# ═══ dashboard API ════════════════════════════════════════════════════════════
def test_unfiltered_dashboard_payload(client, loaded):
    data = client.get("/api/dashboard", headers=AJAX).get_json()
    assert data["filtered"] is False and data["rows"] > 0
    assert len(data["charts"]) >= 8 and len(data["insights"]) >= 6
    assert all("data" in fig for fig in data["charts"].values())


def test_filtered_dashboard_updates_kpis_and_charts(client, loaded):
    full = client.get("/api/dashboard", headers=AJAX).get_json()
    options = client.get("/").get_data(as_text=True)
    country = "Germany"
    assert country in options
    filtered = client.post("/api/dashboard", json={"filters": {"countries": [country]}}, headers=AJAX).get_json()
    assert filtered["filtered"] is True and not filtered["empty"]
    assert 0 < filtered["rows"] < full["rows"]
    assert filtered["kpis"]["total_revenue"] < full["kpis"]["total_revenue"]
    assert len(filtered["charts"]) == len(full["charts"])


def test_filter_with_no_matches_is_reported_not_crashed(client, loaded):
    data = client.post("/api/dashboard", json={"filters": {"countries": ["Atlantis"]}}, headers=AJAX).get_json()
    assert data["empty"] is True and data["message"]


def test_combined_filters(client, loaded):
    filters = {"date_from": "2024-02-01", "date_to": "2024-09-30", "categories": ["Kitchen", "Garden"],
               "revenue_min": 5, "quantity_max": 6}
    data = client.post("/api/dashboard", json={"filters": filters}, headers=AJAX).get_json()
    assert data["filtered"] is True


def test_chart_scopes(client, loaded):
    assert client.get("/api/charts/nope", headers=AJAX).status_code == 404
    for scope, minimum in (("dashboard", 8), ("segmentation", 5), ("recommendations", 4)):
        data = client.get(f"/api/charts/{scope}", headers=AJAX).get_json()
        assert len(data["charts"]) >= minimum and set(data["titles"]) == set(data["charts"])


def test_customer_typeahead_preview_and_pagination(client, loaded):
    ids = client.get("/api/customers?q=1200", headers=AJAX).get_json()["customers"]
    assert ids and all("1200" in i for i in ids) and len(ids) <= 15

    first = client.get("/api/preview", headers=AJAX).get_json()
    assert len(first["rows"]) == 10 and first["page"] == 1 and first["pages"] > 1
    assert first["columns"][:3] == ["InvoiceNo", "StockCode", "Product"]
    second = client.get("/api/preview?page=2", headers=AJAX).get_json()
    assert second["rows"] != first["rows"]
    found = client.get("/api/preview?q=garden", headers=AJAX).get_json()
    assert 0 < found["total"] < first["total"]
    assert all("garden" in " ".join(map(str, row)).lower() for row in found["rows"])
    assert client.get("/api/preview?q=zzzzzz", headers=AJAX).get_json()["total"] == 0


def test_segment_customer_explorer(client, loaded):
    data = client.get("/api/segments/customers?segment=VIP%20Customers&limit=5", headers=AJAX).get_json()
    assert data["columns"][:2] == ["CustomerID", "Segment"]
    assert 0 < len(data["rows"]) <= 5 and all(r[1] == "VIP Customers" for r in data["rows"])


# ═══ recommendations: "Generate More Recommendations" ═══════════════════════════
def test_recommendations_are_served_five_at_a_time_until_exhausted(client, loaded):
    seen, offset, calls = [], 0, 0
    while True:
        batch = client.get(f"/api/recommendations?offset={offset}", headers=AJAX).get_json()
        assert len(batch["items"]) <= 5
        seen += batch["items"]
        offset, calls = batch["next_offset"], calls + 1
        if not batch["has_more"]:
            break
        assert calls < 40
    assert len(seen) == batch["total"] > 5
    assert [item["rank"] for item in seen] == list(range(1, len(seen) + 1))
    assert len({item["product"] for item in seen}) == len(seen)             # never repeats a product
    for item in seen:
        assert set(item) == {"rank", "product", "category", "reason", "detail", "color"}
        assert item["product"] and item["reason"]


def test_recommendation_api_never_exposes_scores(client, loaded):
    text = client.get("/api/recommendations?offset=0", headers=AJAX).get_data(as_text=True).lower()
    assert not any(word in text for word in ("similarity", "cosine", "score"))


# ═══ exports ═══════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("fmt, mimetype", [("csv", "text/csv"), ("json", "application/json"),
                                           ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")])
def test_every_export_is_available_in_every_format(client, loaded, fmt, mimetype):
    for kind in ("insights", "recommendations", "segments", "dataset"):
        response = client.get(f"/export/{kind}?format={fmt}")
        assert response.status_code == 200, (kind, fmt)
        assert response.mimetype == mimetype
        assert "attachment" in response.headers["Content-Disposition"]
        assert len(response.data) > 50


def test_recommendation_export_has_no_score_column(client, loaded):
    frame = pd.read_csv(io.BytesIO(client.get("/export/recommendations?format=csv").data), encoding="utf-8-sig")
    assert list(frame.columns) == ["Rank", "Product", "Category", "Reason", "Explanation"]
    workbook = pd.read_excel(io.BytesIO(client.get("/export/recommendations?format=xlsx").data), sheet_name=None)
    assert set(workbook) == {"Recommendations", "Frequently bought together"}


def test_filtered_dataset_export_honours_the_filters(client, loaded):
    filters = json.dumps({"countries": ["Germany"]})
    frame = pd.read_csv(io.BytesIO(client.get("/export/dataset", query_string={"format": "csv", "filters": filters}).data),
                        encoding="utf-8-sig")
    assert len(frame) > 0 and set(frame["Country"]) == {"Germany"}
    nothing = client.get("/export/dataset", query_string={"format": "csv", "filters": json.dumps({"countries": ["Atlantis"]})},
                         headers=AJAX)
    assert nothing.status_code == 400


def test_interactive_chart_export_is_a_single_html_file(client, loaded):
    response = client.get("/export/charts?scope=dashboard&format=html")
    assert response.status_code == 200 and "html" in response.mimetype
    body = response.get_data(as_text=True)
    assert "Plotly" in body and body.count("plotly-graph-div") >= 8


@pytest.mark.slow
def test_png_chart_export_is_a_zip_of_images(client, loaded):
    response = client.get("/export/charts?scope=recommendations&format=png")
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        names = archive.namelist()
        assert len(names) >= 4 and all(n.endswith(".png") for n in names)
        assert archive.read(names[0])[:8] == b"\x89PNG\r\n\x1a\n"


# ═══ vendored assets ═══════════════════════════════════════════════════════════
def test_plotly_is_served_locally_with_caching(client):
    first = client.get("/vendor/plotly.min.js")
    assert first.status_code == 200 and "javascript" in first.mimetype and len(first.data) > 100_000
    etag = first.headers["ETag"]
    assert client.get("/vendor/plotly.min.js", headers={"If-None-Match": etag}).status_code == 304
