/* DataPulse – "Export Analytics Report": loading animation, background build, in-browser preview, download, print, regenerate. */
(function () {
  "use strict";
  const { $, el, cfg } = DP;

  const button = $("#reportBtn");
  const modalEl = $("#reportModal");
  if (!button || !modalEl) return;

  const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
  const root = $("#reportRoot");
  const frame = $("#reportFrame");
  const stageText = $("#reportStage");
  const workTitle = $("#reportWorkTitle");
  const bar = $("#reportBar");
  const progress = bar.parentElement;
  const meta = $("#reportMeta");
  const download = $("#reportDownload");
  const printBtn = $("#reportPrint");
  const regenBtn = $("#reportRegenerate");
  const errorText = $("#reportError");

  const MIN_ANIMATION_MS = 1100;           // the loading state is always visible long enough to read
  let running = false;
  let current = null;

  function setState(state) {
    root.dataset.state = state;
    const ready = state === "ready";
    download.hidden = !ready;
    printBtn.hidden = !ready;
    regenBtn.hidden = state === "working";
  }

  function setProgress(percent, stage) {
    const value = Math.max(0, Math.min(100, Math.round(percent || 0)));
    bar.style.width = `${value}%`;
    progress.setAttribute("aria-valuenow", String(value));
    if (stage) stageText.textContent = stage;
  }

  function showReady(report) {
    current = report;
    meta.replaceChildren(
      el("span", {}, "Pages ", el("b", {}, String(report.pages || "-"))),
      el("span", {}, "Size ", el("b", {}, report.size_human || "-")),
      el("span", {}, "Generated ", el("b", {}, report.generated_at ? new Date(report.generated_at).toLocaleString() : "-")),
      report.generation_seconds ? el("span", {}, "Built in ", el("b", {}, `${report.generation_seconds} s`)) : null,
    );
    if (report.warnings && report.warnings.length) meta.append(el("span", {}, `${report.warnings.length} chart(s) were skipped`));
    frame.src = `${report.preview_url}#view=FitH`;
    download.href = report.download_url;
    $("#reportOpen").href = report.preview_url;
    setState("ready");
  }

  function showFailed(message) {
    errorText.textContent = message || "Something went wrong while building the PDF.";
    setState("failed");
  }

  async function waitForReport() {
    // Poll the stored report state until the background build finishes.
    for (let attempts = 0; attempts < 600; attempts += 1) {
      const status = await DP.api(cfg.urls.reportStatus);
      if (status.status === "ready") return status;
      if (status.status === "failed") throw new Error(status.error || "Report generation failed.");
      if (status.status === "none") throw new Error("The report was not started. Please try again.");
      setProgress(status.progress, status.stage);
      await DP.sleep(800);
    }
    throw new Error("The report is taking longer than expected. Try again in a moment.");
  }

  async function run(force) {
    if (running) return;
    running = true;
    setState("working");
    workTitle.textContent = force ? "Regenerating your report" : "Building your report";
    setProgress(4, "Collecting analytics results");
    frame.removeAttribute("src");
    const started = performance.now();
    try {
      let result = await DP.api(cfg.urls.reportGenerate, { method: "POST", body: { force } });
      if (result.status !== "ready") result = await waitForReport();
      const wait = MIN_ANIMATION_MS - (performance.now() - started);
      setProgress(100, "Report ready");
      if (wait > 0) await DP.sleep(wait);
      showReady(result);
      DP.toast("Analytics Report Generated Successfully", { type: "success", icon: "check-circle-fill" });
    } catch (err) {
      showFailed(err.message);
    } finally {
      running = false;
    }
  }

  button.addEventListener("click", () => { modal.show(); run(false); });
  regenBtn.addEventListener("click", () => run(true));
  $("#reportRetry").addEventListener("click", () => run(true));

  printBtn.addEventListener("click", () => {
    try {
      frame.contentWindow.focus();
      frame.contentWindow.print();
    } catch (_) {
      if (current && current.print_url) window.open(current.print_url, "_blank", "noopener");
    }
  });

  modalEl.addEventListener("hidden.bs.modal", () => { if (!running) frame.removeAttribute("src"); });
})();
