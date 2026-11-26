/* DataPulse – recommendations page: Plotly charts and "Generate More Recommendations" (five more per click, no reload). */
(function () {
  "use strict";
  const { $, el, icon, cfg } = DP;

  DP.api(`${cfg.urls.charts}recommendations`)
    .then((data) => DP.renderCharts(data.charts))
    .catch((err) => { DP.showChartError("The charts could not be loaded. Reload the page to try again.", document); DP.toast(err.message, { type: "error" }); });

  const grid = $("#recGrid");
  const button = $("#moreBtn");
  const counter = $("#recCount");
  const endNote = $("#recEnd");
  const spinner = $(".spinner-border", button);
  const plusIcon = $(".bi-plus-lg", button);
  const state = window.DP_REC || { offset: 0, total: 0 };

  function card(item, index) {
    return el("article", { class: "card dp-rec is-new", style: { "--reason": item.color, "--i": String(index) } },
      el("div", { class: "dp-rec-top" },
        el("div", { class: "dp-rec-rank", "aria-label": `Recommendation ${item.rank}` }, String(item.rank)),
        el("span", { class: "dp-rec-cat", title: item.category }, item.category)),
      el("div", { class: "dp-rec-body" },
        el("h3", { class: "card-title" }, item.product),
        el("p", { class: "dp-rec-reason" }, icon("stars"), item.reason),
        el("p", { class: "dp-rec-detail card-text" }, item.detail)));
  }

  function update() {
    counter.textContent = `Showing ${state.offset} of ${state.total}`;
    const done = state.offset >= state.total;
    button.disabled = done;
    endNote.hidden = !done;
  }

  button.addEventListener("click", async () => {
    button.disabled = true;
    spinner.hidden = false;
    plusIcon.hidden = true;
    try {
      const data = await DP.api(`${cfg.urls.recommendations}?offset=${state.offset}`);
      const cards = data.items.map(card);
      grid.append(...cards);
      state.offset = data.next_offset;
      state.total = data.total;
      if (cards.length) cards[0].scrollIntoView({ behavior: DP.reduceMotion ? "auto" : "smooth", block: "nearest" });
    } catch (err) {
      DP.toast(err.message, { type: "error" });
    } finally {
      spinner.hidden = true;
      plusIcon.hidden = false;
      update();
    }
  });

  update();
})();
