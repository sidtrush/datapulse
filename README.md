# DataPulse

**Transforming Raw Data into Actionable Insights**

DataPulse is a dynamic e-commerce analytics and recommendation dashboard. Upload a CSV, XLSX or JSON file of
orders and the platform cleans it, segments customers with RFM + K-Means, builds product recommendations with
cosine similarity, draws eight interactive Plotly charts, writes plain-language insights and can export a
branded PDF analytics report. Everything is computed once, right after the upload. The pages then display the
stored results, so they open instantly and every filter responds in a fraction of a second.

---

## Contents

1. [Quick start](#quick-start)
2. [Features](#features)
3. [How it works](#how-it-works)
4. [Project structure](#project-structure)
5. [Dataset format](#dataset-format)
6. [Analytics report (PDF)](#analytics-report-pdf)
7. [Configuration](#configuration)
8. [API overview](#api-overview)
9. [Testing](#testing)
10. [Design decisions](#design-decisions)
11. [Troubleshooting](#troubleshooting)

---

## Quick start

**Requirements:** Python 3.10 or newer and a MongoDB server (local or Atlas).

```bash
# 1. create an environment and install the dependencies
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. start MongoDB (skip if it already runs on localhost:27017)
#    docker run -d --name datapulse-mongo -p 27017:27017 mongo:7

# 3. run the application
python app.py
```

Open <http://127.0.0.1:5000>, choose **Upload dataset** and drop in a file. A ready-made demo dataset is in
`sample_data/`:

| File | Content |
| --- | --- |
| `sample_ecommerce_20000.csv` | about 17,000 order lines (generated with `--rows 20000`), 10 countries, 12 months, with realistic dirt: duplicates, blanks and cancellations |
| `sample_ecommerce_3000.xlsx` | about 2,500 order lines as an Excel workbook |
| `sample_ecommerce_3000.json` | the same data as JSON records |

Generate your own with `python sample_data/generate_sample_data.py --rows 50000 --format csv` (`--rows` is the target size before dirty rows are added and the order count varies slightly).

**No MongoDB at hand?** Set `DATAPULSE_USE_MONGOMOCK=1` to use the in-memory mock database (data is lost when
the server stops). It is meant for demos and tests.

```bash
DATAPULSE_USE_MONGOMOCK=1 python app.py          # Windows PowerShell: $env:DATAPULSE_USE_MONGOMOCK=1; python app.py
```

Production style: `gunicorn --workers 1 --threads 8 "app:create_app()"`. Use a single worker process,
because background jobs run in a thread pool inside the app.

---

## Features

### Dashboard
- Dark, modern interface with a sidebar, gradient cards, rounded corners, hover animations and a loading spinner.
- Six KPI cards: **Revenue, Customers, Orders, Products, Average order value, VIP customers**.
- Dataset information: file name, rows, columns, missing values, duplicates removed, file size and processing time.
- Eight interactive Plotly charts (monthly revenue, top products, sales by country, revenue distribution,
  category distribution, top customers, orders per month, customer purchase trend) plus a revenue heatmap,
  a revenue forecast and a customer distribution chart. Hover, zoom, pan, full-screen view and PNG download on each.
- **Global filters** for date range, country, category, customer, revenue range and quantity range. One click
  updates every KPI, insight and chart.
- Business insight cards (best month, top product, top country, retention, growth trend, forecast, data quality...).
- Dataset preview: 10 rows per page, scrollable, searchable, paginated.

### Customer segmentation
- RFM (recency, frequency, monetary) per customer, then **K-Means with an automatically chosen k** (3 to 5, silhouette based).
- Segments labelled **VIP, Loyal, Regular, At Risk and Lost** customers.
- RFM scatter plot, cluster distribution, revenue by cluster, customers by cluster, radar chart, segment funnel,
  k-selection chart, a statistics table and a customer explorer. Hover shows the details.

### Product recommendations
- Top 5 recommendations from **item-based cosine similarity**, combined with basket co-occurrence and demand signals.
- Each card shows the product name, category and the **reason** it was recommended. **Similarity scores are never
  shown** in the interface, exports or the PDF.
- **Generate More Recommendations** adds five more cards per click without reloading the page, up to a ranked pool of 100.
- Recommendation network graph, Frequently Bought Together pairs, Top Recommended Products and category distribution.

### Exports
Insights, recommendations, customer segments and the (filtered) dataset as **CSV, XLSX or JSON**, plus all charts of a
page as a ZIP of high-resolution PNGs or as one interactive HTML file.

### Analytics report
One-click branded PDF with preview, download, regenerate and print. See [below](#analytics-report-pdf).

---

## How it works

```
Upload ─▶ validate ─▶ save ─▶ preprocess ─▶ store in MongoDB ─▶ segmentation ─▶ recommendations
                                                                     │
        redirect to dashboard ◀─ insights ◀─ interactive charts ◀────┘            └─▶ PDF report (background)
```

1. `POST /upload` validates the extension and size, saves the file with a sanitised name and answers immediately with a job id.
2. A background worker runs the eight stages. The browser polls `/api/jobs/<id>` and shows live progress.
3. Results (cleaned records, segments, recommendation pool, chart JSON, insights) are stored in MongoDB.
4. The dashboard, segmentation and recommendation pages only **read** stored results. Filters run light aggregations on a cached DataFrame.
5. The PDF report is rebuilt automatically after every new upload.

| Collection | Purpose |
| --- | --- |
| `datasets` | file metadata, quality report, KPIs, report state |
| `cleaned_records` | the cleaned order lines |
| `customer_segments` | RFM values, cluster and segment per customer |
| `charts` | pre-generated Plotly figure JSON per page |
| `results` | insights, narrative text, recommendation pool, filter options |
| `jobs` | progress of upload and report jobs |

---

## Project structure

```
datapulse/
├── app.py                     Flask application factory, routes, exports, error handling
├── config.py                  All tunables (environment overridable)
├── requirements.txt
├── analytics/
│   ├── preprocess.py          Loading CSV/XLSX/JSON, column detection, cleaning, filters
│   ├── segmentation.py        RFM + K-Means with automatic k, segment labels and statistics
│   ├── recommendation.py      Cosine similarity, co-occurrence, ranking, network layout
│   ├── visualization.py       Every Plotly figure (dashboard, segmentation, recommendations)
│   ├── insights.py            KPIs, insight cards, forecast, executive summary, conclusion
│   ├── pipeline.py            Background upload and report jobs, filter payloads, preview
│   ├── storage.py             MongoDB repository (mongomock supported)
│   ├── report.py              PDF report assembly (ReportLab)
│   ├── report_components.py   Cover page, header/footer, watermark, table of contents, flowables
│   ├── theme.py               Plotly themes (dark for the web, light for print)
│   └── utils.py               Formatting helpers
├── templates/                 index.html, segmentation.html, recommendations.html, partials
├── static/                    css/app.css, js/*.js, vendored Bootstrap 5, icons and fonts (no CDN)
├── sample_data/               demo datasets and generator
├── tests/                     pytest suite (runs without MongoDB)
├── uploads/                   uploaded files
└── output/                    generated reports
```

---

## Dataset format

A dataset needs, at minimum, a **customer**, a **product**, a **date** and either **price** or **total** per line.
Header names are detected automatically (for example `CustomerID`, `Cust ID`, `user_id`; `Description`,
`Product Name`; `InvoiceDate`, `Order Date`; `Qty`, `Quantity`).

| Canonical column | Required | If missing |
| --- | --- | --- |
| CustomerID | yes | upload is rejected with a clear message |
| Product / Description | yes | rejected |
| InvoiceDate | yes | rejected |
| UnitPrice or TotalPrice | one of them | the other is derived |
| Quantity | no | assumed to be 1 |
| InvoiceNo | no | one order = one customer on one day |
| Category | no | derived from product names |
| StockCode, Country | no | filled with the product name / "Unknown" |

Cleaning: blank strings count as missing, exact duplicates and rows without key fields are removed,
cancellations and zero or negative values are dropped, text is normalised, dates are parsed, and a report of what
changed is shown on the dashboard. Files with fewer than 10 valid rows are rejected.

---

## Analytics report (PDF)

**Export Analytics Report** (top bar) opens a window with a loading animation while the report is built in the
background. When it is done, the PDF appears in a preview with **Download PDF**, **Regenerate** and **Print**
buttons, and the toast *Analytics Report Generated Successfully* confirms it.

The report contains a cover page, a header and footer on every page, a diagonal 45° *DataPulse* watermark and an
automatic table of contents with twelve sections: Executive Summary, KPI Summary, Dataset Overview, Business
Insights, Revenue Analytics, Customer Analytics, Product Analytics, Customer Segmentation, Product
Recommendations, Interactive Charts, Dataset Preview and Conclusion. Charts are rendered with Plotly + Kaleido
(a light print theme). Recommendations are listed with their reasons only, never with similarity scores.

It is regenerated automatically after every upload, and stored under `output/<dataset id>/`.
Most browsers preview PDFs inline; if yours does not, the window offers an **Open in a new tab** link.

---

## Configuration

Set variables in the shell or in a `.env` file (see `.env.example`).

| Variable | Default | Meaning |
| --- | --- | --- |
| `MONGO_URI` | `mongodb://localhost:27017` | MongoDB connection string |
| `MONGO_DB_NAME` | `datapulse` | database name |
| `MONGO_TIMEOUT_MS` | `4000` | server selection timeout |
| `DATAPULSE_USE_MONGOMOCK` | `0` | `1` = in-memory database (demo / tests) |
| `MAX_UPLOAD_MB` | `100` | upload size limit |
| `SECRET_KEY` | development value | **change in production** |
| `DATAPULSE_WORKERS` | `2` | background worker threads |
| `HOST` / `PORT` | `127.0.0.1` / `5000` | bind address for `python app.py` |
| `FLASK_DEBUG` | `0` | `1` = Flask debug mode |

Analytics settings (k range, scatter sampling, recommendation pool size, page size) are in `config.py`.

---

## API overview

| Method and path | Purpose |
| --- | --- |
| `GET /`, `/segmentation`, `/recommendations` | pages |
| `POST /upload` | start processing, returns `202` with a job id |
| `GET /api/jobs/<id>` | job progress |
| `GET /api/datasets`, `POST /api/datasets/<id>/activate` | recent datasets |
| `GET`/`POST /api/dashboard` | KPIs, insights, charts (POST body `{"filters": {...}}`) |
| `GET /api/charts/<scope>` | stored charts: `dashboard`, `segmentation`, `recommendations` |
| `GET /api/preview`, `/api/customers`, `/api/segments/customers` | table data |
| `GET /api/recommendations?offset=` | next five recommendations |
| `GET /export/<insights\|recommendations\|segments\|dataset\|charts>` | downloads (`?format=csv\|xlsx\|json`) |
| `POST /api/report/generate`, `GET /api/report/status` | PDF report lifecycle |
| `GET /report/preview`, `/report/download`, `/report/print` | the PDF |
| `GET /health` | liveness and database status |

Requests that change state must carry `X-Requested-With: XMLHttpRequest` (the bundled JavaScript does this).

---

## Testing

```bash
pytest                      # everything, under a minute (uses the in-memory database, no MongoDB needed)
pytest -m "not slow"        # skip PDF and PNG rendering
```

The suite covers cleaning and file formats, column detection, filters, RFM and K-Means, recommendations
(ordering, uniqueness, no similarity scores), KPIs and insights, every Plotly chart, the upload pipeline, all JSON
APIs, pagination of "Generate More Recommendations", every export format, input validation and security
behaviour, and the PDF report (auto-generation, table of contents, watermark, regeneration).

---

## Design decisions

- **Compute once, display many times.** All heavy work happens after the upload in a background job; the pages
  only read MongoDB. A filter recomputes on a cached DataFrame and the result is cached again.
- **Plotly only.** All charts are interactive Plotly figures; there is no Matplotlib and no static image in the UI.
  Kaleido renders static images for the PDF and PNG export only.
- **No CDN.** Plotly.js is served from the installed Python package, Bootstrap, icons and fonts are vendored, so the app works offline.
- **Recommendations explain themselves.** A reason ("Frequently purchased together", "Trending product", ...) is more useful to a business user than a number, so scores are not stored in the output.
- **Security.** Extension whitelist, `secure_filename`, upload size limit, header check on state-changing requests,
  escaped output (text nodes in JavaScript, Jinja autoescape), `nosniff` and frame headers.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| "MongoDB is not reachable" page | start MongoDB or set `MONGO_URI`; for a quick demo use `DATAPULSE_USE_MONGOMOCK=1` |
| PDF preview is blank | your browser has no inline PDF viewer; use **Open in a new tab** or **Download PDF** |
| Charts missing in the PDF, `warnings` in the report status | Kaleido could not start Chromium; reinstall with `pip install kaleido==0.2.1` |
| Upload rejected | check the extension (CSV, XLSX, JSON) and that the required columns exist |
| Large files are slow | processing scales with rows; raise `DATAPULSE_WORKERS` only for several simultaneous uploads |
