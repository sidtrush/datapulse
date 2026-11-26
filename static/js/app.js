/* DataPulse – shared front-end utilities (API client, formatting, toasts, Plotly helper, downloads, navigation). */
(function () {
  "use strict";

  const cfg = window.DP_CONFIG || { urls: {}, extensions: [] };
  const DP = (window.DP = { cfg, charts: {}, titles: {} });
  const FONT = '"Manrope", "Segoe UI", system-ui, sans-serif';
  const reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- DOM helpers ----------------------------------------------------- */
  DP.$ = (selector, root) => (root || document).querySelector(selector);
  DP.$$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));

  /** Create an element. Text children are inserted as text nodes, never as HTML. */
  DP.el = function (tag, attrs, ...children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key === "class") node.className = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key === "style" && typeof value === "object") Object.entries(value).forEach(([k, v]) => node.style.setProperty(k, v));
      else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    });
    children.flat().forEach((child) => {
      if (child === null || child === undefined || child === false) return;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    });
    return node;
  };
  DP.icon = (name, extra) => DP.el("i", { class: `bi bi-${name}${extra ? " " + extra : ""}`, "aria-hidden": "true" });
  DP.debounce = (fn, wait) => {
    let timer;
    return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), wait); };
  };
  DP.sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  /* ---------- formatting (mirrors analytics/utils.py) --------------------------- */
  const nfInt = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
  DP.fmt = {
    int: (n) => (n === null || n === undefined || Number.isNaN(+n) ? "–" : nfInt.format(Math.round(+n))),
    dec: (n, d = 2) => (n === null || n === undefined || Number.isNaN(+n) ? "–" : (+n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d })),
    pct: (n, d = 1) => (n === null || n === undefined || Number.isNaN(+n) ? "–" : `${(+n).toFixed(d)}%`),
    money(n) {
      if (n === null || n === undefined || Number.isNaN(+n)) return "–";
      const v = +n, a = Math.abs(v);
      if (a >= 1e9) return `${DP.fmt.dec(v / 1e9)}B`;
      if (a >= 1e6) return `${DP.fmt.dec(v / 1e6)}M`;
      if (a >= 1e4) return `${DP.fmt.dec(v / 1e3, 1)}K`;
      return DP.fmt.dec(v);
    },
    bytes(n) {
      const units = ["B", "KB", "MB", "GB"];
      let v = +n, i = 0;
      while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
      return `${v.toFixed(i ? 1 : 0)} ${units[i]}`;
    },
  };

  /* ---------- API client --------------------------------------------------------- */
  async function parseError(response) {
    let message = `The request failed (${response.status}).`;
    try {
      const data = await response.clone().json();
      if (data && data.error) message = data.error;
    } catch (_) { /* not JSON */ }
    const error = new Error(message);
    error.status = response.status;
    return error;
  }

  DP.api = async function (url, options = {}) {
    const { method = "GET", body, signal } = options;
    const headers = { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" };
    let payload = body;
    if (body && !(body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(url, { method, headers, body: payload, signal, credentials: "same-origin" });
    } catch (err) {
      if (err.name === "AbortError") throw err;
      throw new Error("DataPulse could not be reached. Check that the server is still running.");
    }
    if (!response.ok) throw await parseError(response);
    return response.json();
  };

  /** Download a file produced by the server (errors become toasts instead of a blank error page). */
  DP.download = async function (url, pendingMessage) {
    const note = pendingMessage ? DP.toast(pendingMessage, { type: "info", delay: 60000, icon: "hourglass-split" }) : null;
    try {
      const response = await fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" }, credentials: "same-origin" });
      if (!response.ok) throw await parseError(response);
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") || "";
      const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition);
      const link = DP.el("a", { href: URL.createObjectURL(blob), download: match ? decodeURIComponent(match[1]) : "datapulse-export" });
      document.body.append(link);
      link.click();
      setTimeout(() => { URL.revokeObjectURL(link.href); link.remove(); }, 1500);
    } catch (err) {
      DP.toast(err.message, { type: "error", delay: 7000 });
    } finally {
      if (note) note.hide();
    }
  };

  /* ---------- toasts -------------------------------------------------------------- */
  DP.toast = function (message, { type = "success", delay = 5000, icon } = {}) {
    const container = DP.$("#toasts");
    const icons = { success: "check-circle-fill", error: "exclamation-octagon-fill", info: "info-circle-fill" };
    const node = DP.el("div", { class: `toast dp-toast ${type === "success" ? "" : "is-" + type}`, role: type === "error" ? "alert" : "status", "aria-live": type === "error" ? "assertive" : "polite", "aria-atomic": "true" },
      DP.el("div", { class: "toast-body" }, DP.icon(icon || icons[type]), DP.el("span", {}, message),
        DP.el("button", { type: "button", class: "btn-close", "data-bs-dismiss": "toast", "aria-label": "Dismiss" })));
    container.append(node);
    const toast = new bootstrap.Toast(node, { delay, autohide: true });
    node.addEventListener("hidden.bs.toast", () => node.remove());
    toast.show();
    return toast;
  };

  /* ---------- Plotly --------------------------------------------------------------- */
  function plotConfig(name) {
    return {
      responsive: true, displaylogo: false, scrollZoom: false,
      modeBarButtonsToRemove: ["lasso2d", "select2d"],
      toImageButtonOptions: { format: "png", filename: `datapulse_${name || "chart"}`, scale: 2 },
    };
  }

  /** Render a stored figure (already parsed JSON) into an element. */
  DP.plot = function (element, figure, { name, height } = {}) {
    if (!window.Plotly) { element.textContent = "The charting library did not load."; return Promise.resolve(); }
    const layout = Object.assign({}, figure.layout, { autosize: true });
    delete layout.width;
    layout.font = Object.assign({}, layout.font, { family: FONT });
    if (height === null) {                          // fill whatever height the container's CSS gives it (fullscreen modal)
      delete layout.height;
      element.style.height = "";
    } else {                                        // fixed height = the figure's own height, so nothing is clipped
      const h = height || layout.height || 360;
      layout.height = h;
      element.style.height = `${h}px`;
    }
    Plotly.purge(element);                          // a re-used element must be reset, otherwise react() updates a DOM that no longer exists
    element.replaceChildren();
    return Plotly.react(element, figure.data, layout, plotConfig(name));
  };

  /** Draw every `[data-chart]` card from a `{key: figure}` map. */
  DP.renderCharts = function (charts, root) {
    Object.assign(DP.charts, charts);
    DP.$$("[data-chart]", root).forEach((card) => {
      const key = card.dataset.chart;
      const holder = DP.$(".dp-plot", card);
      const figure = charts[key];
      if (!figure) {
        holder.replaceChildren(DP.el("div", { class: "dp-plot-error" }, "This chart is not available for the current data."));
        return;
      }
      DP.plot(holder, figure, { name: key });
    });
  };

  DP.showChartError = function (message, root) {
    DP.$$("[data-chart] .dp-plot", root).forEach((holder) => holder.replaceChildren(DP.el("div", { class: "dp-plot-error" }, message)));
  };

  /** Expand-to-fullscreen modal for any chart card. */
  function initChartModal() {
    const modalEl = DP.$("#chartModal");
    if (!modalEl) return;
    const title = DP.$("#chartModalTitle");
    const plot = DP.$("#chartModalPlot");
    let current = null;
    document.addEventListener("click", (event) => {
      const button = event.target.closest("[data-expand]");
      if (!button) return;
      current = button.dataset.expand;
      title.textContent = (DP.$(`[data-chart="${current}"] h3`) || {}).textContent || "Chart";
      bootstrap.Modal.getOrCreateInstance(modalEl).show();
    });
    modalEl.addEventListener("shown.bs.modal", () => {
      if (current && DP.charts[current]) DP.plot(plot, DP.charts[current], { name: current, height: null });
    });
    modalEl.addEventListener("hidden.bs.modal", () => { if (window.Plotly) Plotly.purge(plot); plot.replaceChildren(); });
  }

  /* ---------- exports ----------------------------------------------------------------- */
  function initExports() {
    document.addEventListener("click", (event) => {
      const link = event.target.closest("[data-export]");
      if (!link) return;
      event.preventDefault();
      const kind = link.dataset.export;
      const base = cfg.urls.exports[kind];
      if (!base) return;
      const params = new URLSearchParams();
      if (link.dataset.format) params.set("format", link.dataset.format);
      if (link.dataset.scope) params.set("scope", link.dataset.scope);
      const filterable = kind === "dataset" || (kind === "charts" && link.dataset.scope === "dashboard");
      if (filterable && typeof DP.getFilters === "function") {
        const filters = DP.getFilters();
        if (Object.keys(filters).length) params.set("filters", JSON.stringify(filters));
      }
      const pending = kind === "charts" && link.dataset.format === "png" ? "Rendering chart images, this takes a few seconds" : "Preparing your download";
      DP.download(`${base}?${params.toString()}`, pending);
    });
  }

  /* ---------- navigation rail (mobile) --------------------------------------------------- */
  function initRail() {
    const body = document.body;
    document.addEventListener("click", (event) => {
      if (event.target.closest("[data-rail-open]")) body.classList.add("rail-open");
      else if (event.target.closest("[data-rail-close]")) body.classList.remove("rail-open");
    });
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") body.classList.remove("rail-open"); });
  }

  /* ---------- count-up (used once, when the KPI cards first appear) ------------------------ */
  DP.countUp = function (node, target, formatter, duration = 700) {
    if (reduceMotion || !Number.isFinite(+target)) { node.textContent = formatter(target); return; }
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      node.textContent = formatter(target * eased);
      if (t < 1) requestAnimationFrame(step);
      else node.textContent = formatter(target);
    };
    requestAnimationFrame(step);
  };

  DP.reduceMotion = reduceMotion;

  document.addEventListener("DOMContentLoaded", () => {
    initRail();
    initExports();
    initChartModal();
  });
})();
