/* DataPulse – dashboard: KPI cards, insight cards, Plotly charts, global filters and the dataset preview. */
(function () {
  "use strict";
  const { $, $$, el, icon, cfg, fmt } = DP;

  const options = JSON.parse($("#filterOptions").textContent);
  const body = $("#dashBody");
  const kpiGrid = $("#kpiGrid");
  const insightGrid = $("#insightGrid");
  const emptyAlert = $("#filterEmpty");
  const summary = $("#filterSummary");

  let applied = {};            // filters currently in effect (what exports use)
  let firstPaint = true;
  let request = 0;

  DP.getFilters = () => applied;

  /* ======================================================================================
     KPI + insight cards
     ====================================================================================== */
  const KPI_DEFS = [
    { label: "Total revenue", icon: "cash-stack", tone: "#7C3AED", value: (k) => k.total_revenue, format: fmt.int,
      sub: (k) => (k.revenue_growth === null || k.revenue_growth === undefined)
        ? el("span", {}, k.trend || "Not enough history for a trend")
        : el("span", {}, el("b", { class: k.revenue_growth < 0 ? "down" : "" }, `${k.revenue_growth >= 0 ? "Up" : "Down"} ${fmt.pct(Math.abs(k.revenue_growth))}`), " in the second half") },
    { label: "Customers", icon: "people", tone: "#3B82F6", value: (k) => k.total_customers, format: fmt.int,
      sub: (k) => el("span", {}, `${fmt.pct(k.customer_retention, 0)} ordered more than once`) },
    { label: "Orders", icon: "receipt", tone: "#22D3EE", value: (k) => k.total_orders, format: fmt.int,
      sub: (k) => el("span", {}, `${fmt.dec(k.avg_basket_items, 1)} products per order`) },
    { label: "Products", icon: "box-seam", tone: "#F472B6", value: (k) => k.total_products, format: fmt.int,
      sub: (k) => el("span", {}, `${fmt.int(k.units_sold)} units sold`) },
    { label: "Average order value", icon: "graph-up-arrow", tone: "#34D399", value: (k) => k.avg_order_value, format: (v) => fmt.dec(v),
      sub: (k) => el("span", {}, `${fmt.dec(k.avg_revenue_per_customer)} per customer`) },
    { label: "VIP customers", icon: "star", tone: "#FBBF24", value: (k) => k.vip_customers, format: fmt.int,
      sub: (k) => el("span", {}, `${fmt.pct(k.total_customers ? (k.vip_customers / k.total_customers) * 100 : 0, 0)} of customers`) },
  ];

  function renderKpis(k) {
    const cards = KPI_DEFS.map((def) => {
      const value = el("strong", { class: "dp-kpi-value" }, def.format(def.value(k)));
      if (firstPaint) DP.countUp(value, def.value(k), def.format);
      return el("article", { class: "dp-kpi", style: { "--tone": def.tone } },
        el("div", { class: "dp-kpi-icon" }, icon(def.icon)),
        el("span", { class: "dp-kpi-label" }, def.label),
        value,
        el("span", { class: "dp-kpi-sub" }, def.sub(k)));
    });
    kpiGrid.replaceChildren(...cards);
  }

  function renderInsights(cards) {
    insightGrid.replaceChildren(...cards.map((c) =>
      el("article", { class: `dp-insight tone-${c.tone || "purple"}` },
        el("div", { class: "dp-insight-icon" }, icon(c.icon || "stars")),
        el("div", {}, el("h3", {}, c.title), el("strong", {}, c.value)),
        el("p", {}, c.detail))));
  }

  /* ======================================================================================
     Loading data (unfiltered = stored results, filtered = cached re-aggregation)
     ====================================================================================== */
  function describe(filters, rows) {
    const parts = [];
    if (filters.date_from || filters.date_to) parts.push(`${filters.date_from || "start"} to ${filters.date_to || "end"}`);
    if (filters.countries) parts.push(`${filters.countries.length} ${filters.countries.length === 1 ? "country" : "countries"}`);
    if (filters.categories) parts.push(`${filters.categories.length} ${filters.categories.length === 1 ? "category" : "categories"}`);
    if (filters.customer) parts.push(`${filters.customer.length} ${filters.customer.length === 1 ? "customer" : "customers"}`);
    if (filters.revenue_min !== undefined || filters.revenue_max !== undefined) parts.push("line revenue range");
    if (filters.quantity_min !== undefined || filters.quantity_max !== undefined) parts.push("quantity range");
    return parts.length ? `${fmt.int(rows)} rows match: ${parts.join(", ")}.` : `All ${fmt.int(rows)} rows are included.`;
  }

  async function load(filters) {
    const ticket = ++request;
    body.classList.add("is-refreshing");
    body.setAttribute("aria-busy", "true");
    try {
      const hasFilters = Object.keys(filters).length > 0;
      const data = hasFilters ? await DP.api(cfg.urls.dashboard, { method: "POST", body: { filters } }) : await DP.api(cfg.urls.dashboard);
      if (ticket !== request) return;                         // a newer request superseded this one
      applied = filters;
      if (data.empty) {
        emptyAlert.hidden = false;
        body.hidden = true;
        summary.textContent = "No rows match these filters.";
        return;
      }
      emptyAlert.hidden = true;
      body.hidden = false;
      renderKpis(data.kpis);
      renderInsights(data.insights);
      DP.renderCharts(data.charts, body);
      summary.textContent = describe(filters, data.rows);
      firstPaint = false;
    } catch (err) {
      if (ticket !== request) return;
      DP.toast(err.message, { type: "error", delay: 7000 });
      if (firstPaint) DP.showChartError("The charts could not be loaded. Reload the page to try again.", body);
    } finally {
      if (ticket === request) {
        body.classList.remove("is-refreshing");
        body.setAttribute("aria-busy", "false");
        $("#applyFilters").disabled = false;
      }
    }
  }

  /* ======================================================================================
     Filter widgets
     ====================================================================================== */
  /** Multi-select dropdown with search, select all and clear. */
  class MultiSelect {
    constructor(host, values, noun) {
      this.host = host;
      this.values = values;
      this.noun = noun;
      this.selected = new Set();
      this.button = el("button", { type: "button", class: "dp-multi-btn", "aria-haspopup": "listbox", "aria-expanded": "false" },
        el("span", {}), icon("chevron-down"));
      this.search = el("input", { type: "search", placeholder: `Search ${noun}`, "aria-label": `Search ${noun}` });
      this.list = el("ul", { class: "dp-multi-list", role: "listbox", "aria-multiselectable": "true" });
      this.panel = el("div", { class: "dp-multi-panel" }, this.search, this.list,
        el("div", { class: "dp-multi-tools" },
          el("button", { type: "button", onclick: () => this.setAll(true) }, "Select all"),
          el("button", { type: "button", onclick: () => this.setAll(false) }, "Clear")));
      host.append(this.button, this.panel);
      this.renderList();
      this.updateLabel();
      this.button.addEventListener("click", () => this.toggle());
      this.search.addEventListener("input", () => this.renderList());
      document.addEventListener("click", (e) => { if (!host.contains(e.target)) this.toggle(false); });
      host.addEventListener("keydown", (e) => { if (e.key === "Escape") { this.toggle(false); this.button.focus(); } });
    }

    toggle(force) {
      const open = force === undefined ? !this.host.classList.contains("open") : force;
      this.host.classList.toggle("open", open);
      this.button.setAttribute("aria-expanded", String(open));
      if (open) this.search.focus({ preventScroll: true });
    }

    renderList() {
      const query = this.search.value.trim().toLowerCase();
      const items = this.values.filter((v) => !query || v.toLowerCase().includes(query));
      this.list.replaceChildren(...items.map((value) => {
        const box = el("input", { type: "checkbox", value, checked: this.selected.has(value) });
        box.addEventListener("change", () => { box.checked ? this.selected.add(value) : this.selected.delete(value); this.updateLabel(); });
        return el("li", { role: "option" }, el("label", {}, box, el("span", {}, value)));
      }));
      if (!items.length) this.list.append(el("li", { class: "dp-muted", style: { padding: "8px" } }, "Nothing matches"));
    }

    setAll(on) {
      this.selected = on ? new Set(this.values) : new Set();
      this.renderList();
      this.updateLabel();
    }

    updateLabel() {
      const n = this.selected.size;
      const label = this.button.firstChild;
      label.textContent = n === 0 ? `All ${this.noun}` : n === 1 ? [...this.selected][0] : `${n} selected`;
    }

    get value() { return [...this.selected]; }
    reset() { this.selected.clear(); this.search.value = ""; this.renderList(); this.updateLabel(); }
  }

  const countries = new MultiSelect($("#multiCountries"), options.countries || [], "countries");
  const categories = new MultiSelect($("#multiCategories"), options.categories || [], "categories");

  /* customer type-ahead with chips */
  const customerInput = $("#customerInput");
  const suggestions = $("#customerSuggest");
  const chips = $("#customerChips");
  const customers = new Set();
  let suggestionItems = [];
  let activeIndex = -1;

  function renderChips() {
    chips.replaceChildren(...[...customers].map((id) => el("span", { class: "dp-chip" }, id,
      el("button", { type: "button", "aria-label": `Remove customer ${id}`, onclick: () => { customers.delete(id); renderChips(); } }, icon("x-lg")))));
  }

  function closeSuggestions() {
    suggestions.hidden = true;
    customerInput.setAttribute("aria-expanded", "false");
    activeIndex = -1;
  }

  function pick(id) {
    customers.add(id);
    customerInput.value = "";
    closeSuggestions();
    renderChips();
  }

  const fetchSuggestions = DP.debounce(async () => {
    const q = customerInput.value.trim();
    if (!q) { closeSuggestions(); return; }
    try {
      const data = await DP.api(`${cfg.urls.customers}?q=${encodeURIComponent(q)}`);
      suggestionItems = data.customers.filter((id) => !customers.has(id));
      suggestions.replaceChildren(...suggestionItems.map((id, i) =>
        el("li", { role: "option", id: `cust-opt-${i}`, onmousedown: (e) => { e.preventDefault(); pick(id); } }, id)));
      if (!suggestionItems.length) suggestions.replaceChildren(el("li", { class: "dp-muted", role: "presentation" }, "No customer with that ID"));
      suggestions.hidden = false;
      customerInput.setAttribute("aria-expanded", "true");
      activeIndex = -1;
    } catch (_) { closeSuggestions(); }
  }, 200);

  customerInput.addEventListener("input", fetchSuggestions);
  customerInput.addEventListener("blur", () => setTimeout(closeSuggestions, 120));
  customerInput.addEventListener("keydown", (e) => {
    const options_ = $$("li[role=option]", suggestions);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!options_.length) return;
      e.preventDefault();
      activeIndex = (activeIndex + (e.key === "ArrowDown" ? 1 : -1) + options_.length) % options_.length;
      options_.forEach((o, i) => o.setAttribute("aria-selected", String(i === activeIndex)));
      customerInput.setAttribute("aria-activedescendant", options_[activeIndex].id);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const id = suggestionItems[activeIndex >= 0 ? activeIndex : 0];
      if (id) pick(id);
    } else if (e.key === "Escape") {
      closeSuggestions();
    } else if (e.key === "Backspace" && !customerInput.value && customers.size) {
      customers.delete([...customers].pop());
      renderChips();
    }
  });

  /* collect / reset */
  function collect() {
    const f = {};
    const num = (id) => { const v = $(id).value.trim(); return v === "" ? undefined : Number(v); };
    const from = $("#dateFrom").value, to = $("#dateTo").value;
    if (from) f.date_from = from;
    if (to) f.date_to = to;
    if (countries.value.length) f.countries = countries.value;
    if (categories.value.length) f.categories = categories.value;
    if (customers.size) f.customer = [...customers];
    [["#revMin", "revenue_min"], ["#revMax", "revenue_max"], ["#qtyMin", "quantity_min"], ["#qtyMax", "quantity_max"]].forEach(([id, key]) => {
      const v = num(id);
      if (v !== undefined && !Number.isNaN(v)) f[key] = v;
    });
    return f;
  }

  function validate(f) {
    if (f.date_from && f.date_to && f.date_from > f.date_to) return "The start date is after the end date.";
    if (f.revenue_min !== undefined && f.revenue_max !== undefined && f.revenue_min > f.revenue_max) return "The minimum line revenue is above the maximum.";
    if (f.quantity_min !== undefined && f.quantity_max !== undefined && f.quantity_min > f.quantity_max) return "The minimum quantity is above the maximum.";
    return null;
  }

  $("#filterForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = collect();
    const problem = validate(f);
    if (problem) { DP.toast(problem, { type: "error" }); return; }
    $("#applyFilters").disabled = true;
    load(f);
  });

  $("#resetFilters").addEventListener("click", () => {
    $("#filterForm").reset();
    countries.reset();
    categories.reset();
    customers.clear();
    renderChips();
    load({});
  });

  /* ======================================================================================
     Dataset preview (server-side search + pagination)
     ====================================================================================== */
  const LABELS = { InvoiceNo: "Invoice", StockCode: "Stock code", Product: "Product", Category: "Category", Quantity: "Qty", UnitPrice: "Unit price",
    TotalPrice: "Total", InvoiceDate: "Date", CustomerID: "Customer", Country: "Country" };
  const NUMERIC = new Set(["Quantity", "UnitPrice", "TotalPrice"]);
  const pager = $("#previewPager");
  const table = $("#previewTable");
  const info = $("#previewInfo");
  const searchBox = $("#previewSearch");
  let previewPage = 1;
  let previewTicket = 0;

  async function loadPreview(page) {
    const ticket = ++previewTicket;
    try {
      const q = searchBox.value.trim();
      const data = await DP.api(`${cfg.urls.preview}?page=${page}&q=${encodeURIComponent(q)}`);
      if (ticket !== previewTicket) return;
      previewPage = data.page;
      $("thead", table).replaceChildren(el("tr", {}, ...data.columns.map((c) => el("th", { class: NUMERIC.has(c) ? "num" : "" }, LABELS[c] || c))));
      $("tbody", table).replaceChildren(...data.rows.map((row) => el("tr", {},
        ...row.map((cell, i) => {
          const col = data.columns[i];
          const text = col === "Quantity" ? fmt.int(cell) : NUMERIC.has(col) ? fmt.dec(cell) : String(cell ?? "");
          return el("td", { class: NUMERIC.has(col) ? "num" : "", title: NUMERIC.has(col) ? null : text }, text);
        }))));
      if (!data.rows.length) $("tbody", table).replaceChildren(el("tr", {}, el("td", { colspan: data.columns.length, class: "dp-muted" }, "No rows match your search.")));
      const per = cfg.previewSize || 10;
      const from = data.total ? (data.page - 1) * per + 1 : 0;
      const to = Math.min(data.total, data.page * per);
      info.textContent = q ? `${fmt.int(data.total)} matching rows, showing ${fmt.int(from)} to ${fmt.int(to)}` : `Showing ${fmt.int(from)} to ${fmt.int(to)} of ${fmt.int(data.total)} rows`;
      renderPager(data.page, data.pages);
    } catch (err) {
      info.textContent = err.message;
    }
  }

  function pageItem(label, page, { active = false, disabled = false, aria } = {}) {
    const link = el("button", { type: "button", class: "page-link", "aria-label": aria || `Page ${label}`, "aria-current": active ? "page" : null, disabled }, label);
    if (!disabled && !active) link.addEventListener("click", () => loadPreview(page));
    return el("li", { class: `page-item${active ? " active" : ""}${disabled ? " disabled" : ""}` }, link);
  }

  function renderPager(page, pages) {
    const items = [pageItem("Previous", page - 1, { disabled: page <= 1, aria: "Previous page" })];
    const window_ = new Set([1, pages, page - 1, page, page + 1].filter((p) => p >= 1 && p <= pages));
    let last = 0;
    [...window_].sort((a, b) => a - b).forEach((p) => {
      if (p - last > 1) items.push(el("li", { class: "page-item disabled" }, el("span", { class: "page-link", "aria-hidden": "true" }, "…")));
      items.push(pageItem(String(p), p, { active: p === page }));
      last = p;
    });
    items.push(pageItem("Next", page + 1, { disabled: page >= pages, aria: "Next page" }));
    pager.replaceChildren(...items);
  }

  searchBox.addEventListener("input", DP.debounce(() => loadPreview(1), 300));

  /* ======================================================================================
     go
     ====================================================================================== */
  cfg.previewSize = Number($("#previewTable").closest("section").dataset.perPage) || 10;
  load({});
  loadPreview(1);
})();
