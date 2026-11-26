"""PDF analytics report: auto-generation after upload, lifecycle endpoints and document content."""
from __future__ import annotations

import io
import time

import pymupdf as fitz
import pytest

from conftest import AJAX

pytestmark = pytest.mark.slow

SECTIONS = ["Executive Summary", "KPI Summary", "Dataset Overview", "Business Insights", "Revenue Analytics",
            "Customer Analytics", "Product Analytics", "Customer Segmentation", "Product Recommendations",
            "Interactive Charts", "Dataset Preview", "Conclusion"]


def wait_for_report(client, timeout: float = 150.0) -> dict:
    deadline = time.time() + timeout
    status: dict = {}
    while time.time() < deadline:
        status = client.get("/api/report/status", headers=AJAX).get_json()
        if status["status"] in ("ready", "failed"):
            return status
        time.sleep(0.5)
    raise AssertionError(f"report did not finish: {status}")


@pytest.fixture(scope="module")
def report(app, loaded):
    client = app.test_client()
    status = wait_for_report(client)               # the report is regenerated automatically after the upload
    assert status["status"] == "ready", status
    return client, status


def test_report_is_generated_automatically_after_upload(report):
    _, status = report
    assert status["pages"] >= 8 and status["generation_seconds"] > 0
    assert status["preview_url"] and status["download_url"] and "path" not in status


def test_generate_returns_the_finished_report_without_rebuilding(report):
    client, status = report
    again = client.post("/api/report/generate", json={}, headers=AJAX)
    assert again.status_code == 200 and again.get_json()["generated_at"] == status["generated_at"]


def test_preview_and_download_serve_a_real_pdf(report):
    client, _ = report
    preview = client.get("/report/preview")
    assert preview.mimetype == "application/pdf" and preview.data.startswith(b"%PDF")
    assert "inline" in preview.headers.get("Content-Disposition", "inline")
    download = client.get("/report/download")
    assert "attachment" in download.headers["Content-Disposition"]
    assert download.headers["Content-Disposition"].count(".pdf") >= 1
    assert "html" in client.get("/report/print").mimetype


def test_pdf_content(report):
    client, status = report
    doc = fitz.open(stream=client.get("/report/download").data, filetype="pdf")
    assert doc.page_count == status["pages"]
    text = [page.get_text() for page in doc]
    full = "\n".join(text)

    # cover page
    assert "DataPulse" in text[0] and "Transforming Raw Data into Actionable Insights" in text[0]
    # automatic table of contents lists all twelve sections
    toc = "\n".join(text[:3])
    for title in SECTIONS:
        assert title in toc, f"{title} missing from the table of contents"
    # every section heading is on a content page
    for title in SECTIONS:
        assert sum(title in page for page in text[2:]) >= 1, title
    # header / footer on content pages
    assert "Page" in text[3] or "Page" in text[4]
    # charts are embedded as images
    assert sum(len(page.get_images()) for page in doc) >= 8
    # the module must never print similarity scores
    assert "cosine similarity score" not in full.lower() and "similarity score" not in full.lower()
    doc.close()


def test_watermark_is_drawn_diagonally_on_content_pages(report):
    client, _ = report
    doc = fitz.open(stream=client.get("/report/download").data, filetype="pdf")
    page = doc[3]
    angled = [line for block in page.get_text("dict")["blocks"] if block["type"] == 0
              for line in block["lines"] if "DataPulse" in "".join(s["text"] for s in line["spans"])
              and abs(line["dir"][1]) > 0.5]
    assert angled, "no rotated DataPulse watermark found"
    doc.close()


def test_regenerate_replaces_the_report(report):
    client, before = report
    queued = client.post("/api/report/generate", json={"force": True}, headers=AJAX)
    assert queued.status_code == 202
    after = wait_for_report(client)
    assert after["status"] == "ready" and after["generated_at"] != before["generated_at"]


def test_concurrent_generate_requests_share_one_job(app, loaded):
    client = app.test_client()
    wait_for_report(client)
    first = client.post("/api/report/generate", json={"force": True}, headers=AJAX).get_json()
    second = client.post("/api/report/generate", json={"force": True}, headers=AJAX).get_json()
    assert first["job_id"] == second["job_id"]
    wait_for_report(client)


def test_report_requires_a_dataset(tmp_path):
    from test_app import isolated_app

    client = isolated_app(tmp_path).test_client()
    assert client.get("/report/preview").status_code in (404, 400)
    assert client.post("/api/report/generate", json={}, headers=AJAX).status_code == 404
