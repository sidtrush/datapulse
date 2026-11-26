/* DataPulse – customer segmentation page: Plotly charts and the customer explorer. */
(function () {
  "use strict";
  const { $, $$, el, cfg, fmt } = DP;

  /* ---------- charts (stored figures, no computation) ---------------------------------- */
  DP.api(`${cfg.urls.charts}segmentation`)
    .then((data) => DP.renderCharts(data.charts))
    .catch((err) => { DP.showChartError("The charts could not be loaded. Reload the page to try again.", document); DP.toast(err.message, { type: "error" }); });

  /* ---------- customer explorer ----------------------------------------------------------- */
  const table = $("#explorerTable");
  const infoText = $("#explorerInfo");
  const tabs = $$(".dp-tab");
  const LABELS = { CustomerID: "Customer", Segment: "Segment", Recency: "Days since last order", Frequency: "Orders", Monetary: "Revenue", AvgOrderValue: "Avg order value" };
  const NUMERIC = new Set(["Recency", "Frequency", "Monetary", "AvgOrderValue"]);
  let ticket = 0;

  async function loadSegment(segment) {
    const mine = ++ticket;
    infoText.textContent = "Loading customers";
    try {
      const data = await DP.api(`${cfg.urls.segmentCustomers}?limit=25&segment=${encodeURIComponent(segment)}`);
      if (mine !== ticket) return;
      $("thead", table).replaceChildren(el("tr", {}, ...data.columns.map((c) => el("th", { class: NUMERIC.has(c) ? "num" : "" }, LABELS[c] || c))));
      $("tbody", table).replaceChildren(...data.rows.map((row) => el("tr", {}, ...row.map((cell, i) => {
        const col = data.columns[i];
        if (col === "Segment") return el("td", {}, cell);
        if (col === "Recency" || col === "Frequency") return el("td", { class: "num" }, fmt.int(cell));
        return el("td", { class: NUMERIC.has(col) ? "num" : "" }, NUMERIC.has(col) ? fmt.dec(cell) : String(cell));
      }))));
      infoText.textContent = `${segment ? segment : "All segments"}: top ${data.rows.length} customers by revenue`;
    } catch (err) {
      infoText.textContent = err.message;
    }
  }

  tabs.forEach((tab) => tab.addEventListener("click", () => {
    tabs.forEach((t) => { const on = t === tab; t.classList.toggle("active", on); t.setAttribute("aria-selected", String(on)); });
    loadSegment(tab.dataset.segment);
  }));

  loadSegment("");
})();
