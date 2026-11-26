/* DataPulse – dataset upload: validation, upload progress, background-job polling, redirect to the dashboard. */
(function () {
  "use strict";
  const { $, el, icon, cfg } = DP;
  const KEY = "datapulse.job";

  const modalEl = $("#uploadModal");
  if (!modalEl) return;
  const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
  const root = $("#uploadRoot");
  const input = $("#fileInput");
  const zone = $("#dropzone");
  const chip = $("#fileChip");
  const errorBox = $("#uploadError");
  const startBtn = $("#uploadStart");
  const cancelBtn = $("#uploadCancel");
  const retryBtn = $("#uploadRetry");
  const closeBtn = $("#uploadClose");
  const spinner = $(".spinner-border", startBtn);
  const startIcon = $("#uploadStartIcon");
  const startText = $("#uploadStartText");
  const title = $("#uploadTitle");
  const sub = $("#uploadSub");
  const stageList = $("#runStages");
  const pulse = $("#pulseLine");
  const pctText = $("#runPct");
  const runTitle = $("#runTitle");
  const runFile = $("#runFile");

  const DEFAULT_SUB = sub.textContent;
  const UPLOAD_STAGE = "Uploading file";
  let file = null;
  let state = "idle";
  let pulseLength = 0;
  let stages = [];
  let polling = false;

  /* ---------- state ---------------------------------------------------------------- */
  function setState(next) {
    state = next;
    root.dataset.state = next;
    const busy = next === "uploading" || next === "processing" || next === "done";
    startBtn.hidden = next === "error" || busy;
    cancelBtn.hidden = busy;
    closeBtn.hidden = busy;
    retryBtn.hidden = next !== "error";
    spinner.hidden = next !== "uploading" && next !== "processing";
    startIcon.hidden = next === "uploading" || next === "processing";
    startBtn.disabled = !file || next === "uploading" || next === "processing";
    startText.textContent = next === "uploading" ? "Uploading" : next === "processing" ? "Processing" : "Analyse dataset";
    title.textContent = busy ? "Preparing your dashboard" : "Upload a dataset";
    sub.textContent = busy ? "This usually takes a few seconds. Keep this window open." : DEFAULT_SUB;
  }

  function showError(heading, message) {
    $("#uploadErrorTitle").textContent = heading;
    $("#uploadErrorText").textContent = message;
    errorBox.hidden = false;
  }
  const clearError = () => { errorBox.hidden = true; };

  /* ---------- file selection --------------------------------------------------------- */
  function validate(candidate) {
    const ext = (candidate.name.split(".").pop() || "").toLowerCase();
    if (!cfg.extensions.includes(ext)) return `"${candidate.name}" is not a supported type. Upload a ${cfg.extensions.map((e) => e.toUpperCase()).join(", ")} file.`;
    if (candidate.size === 0) return "This file is empty.";
    if (candidate.size > cfg.maxUploadMb * 1024 * 1024) return `This file is ${DP.fmt.bytes(candidate.size)}. The limit is ${cfg.maxUploadMb} MB.`;
    return null;
  }

  function choose(candidate) {
    clearError();
    if (!candidate) return;
    const problem = validate(candidate);
    if (problem) { clearFile(); showError("This file cannot be used", problem); return; }
    file = candidate;
    $("#fileName").textContent = candidate.name;
    $("#fileMeta").textContent = `${DP.fmt.bytes(candidate.size)}, ${candidate.name.split(".").pop().toUpperCase()}`;
    chip.hidden = false;
    setState("ready");
  }

  function clearFile() {
    file = null;
    input.value = "";
    chip.hidden = true;
    setState("idle");
  }

  input.addEventListener("change", () => choose(input.files[0]));
  $("#fileClear").addEventListener("click", () => { clearError(); clearFile(); });
  retryBtn.addEventListener("click", () => { clearError(); clearFile(); input.click(); });

  ["dragenter", "dragover"].forEach((name) => zone.addEventListener(name, (e) => { e.preventDefault(); zone.classList.add("is-over"); }));
  ["dragleave", "drop"].forEach((name) => zone.addEventListener(name, (e) => { e.preventDefault(); zone.classList.remove("is-over"); }));
  zone.addEventListener("drop", (e) => { if (e.dataTransfer.files.length) choose(e.dataTransfer.files[0]); });
  zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });

  /* ---------- progress UI ------------------------------------------------------------- */
  function buildStages(serverStages) {
    stages = [UPLOAD_STAGE, ...serverStages];
    stageList.replaceChildren(...stages.map((label) => el("li", { dataset: { stage: label } }, icon("circle"), el("span", {}, label))));
  }

  function paint(activeLabel, percent, done = false) {
    const index = stages.indexOf(activeLabel);
    Array.from(stageList.children).forEach((item, i) => {
      const complete = done || (index >= 0 && i < index);
      const active = !done && i === index;
      item.className = complete ? "is-done" : active ? "is-active" : "";
      item.firstChild.className = `bi bi-${complete ? "check-circle-fill" : active ? "arrow-repeat" : "circle"}`;
    });
    setPercent(percent);
  }

  function setPercent(percent) {
    const value = Math.max(0, Math.min(100, Math.round(percent)));
    pctText.textContent = value;
    if (!pulseLength) {
      pulseLength = pulse.getTotalLength();
      pulse.style.strokeDasharray = pulseLength;
    }
    pulse.style.strokeDashoffset = pulseLength * (1 - value / 100);
  }

  /* ---------- upload (XHR for upload progress) ------------------------------------------ */
  function send(formData, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", cfg.urls.upload);
      xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
      xhr.setRequestHeader("Accept", "application/json");
      xhr.upload.addEventListener("progress", (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); });
      xhr.addEventListener("load", () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (_) { /* keep default */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error(data.error || `The upload failed (${xhr.status}).`));
      });
      xhr.addEventListener("error", () => reject(new Error("The upload was interrupted. Check your connection and try again.")));
      xhr.send(formData);
    });
  }

  startBtn.addEventListener("click", async () => {
    if (!file) return;
    clearError();
    runFile.textContent = file.name;
    buildStages(cfg.stages);
    setState("uploading");
    paint(UPLOAD_STAGE, 0);
    const form = new FormData();
    form.append("file", file);
    try {
      const job = await send(form, (fraction) => paint(UPLOAD_STAGE, fraction * 4));
      buildStages(job.stages);
      sessionStorage.setItem(KEY, JSON.stringify({ id: job.job_id, name: job.filename, stages: job.stages }));
      setState("processing");
      poll(job.job_id, job.stages);
    } catch (err) {
      fail(err.message);
    }
  });

  function fail(message) {
    sessionStorage.removeItem(KEY);
    polling = false;
    setState("error");
    showError("The dataset could not be processed", message);
  }

  /* ---------- polling ---------------------------------------------------------------------- */
  async function poll(jobId, serverStages) {
    if (polling) return;
    polling = true;
    let misses = 0;
    while (polling) {
      try {
        const job = await DP.api(`${cfg.urls.job}${jobId}`);
        misses = 0;
        if (job.status === "failed") return fail(job.error || "Processing failed.");
        if (job.status === "done") {
          polling = false;
          sessionStorage.removeItem(KEY);
          paint(null, 100, true);
          runTitle.textContent = "Dashboard ready";
          setState("done");
          await DP.sleep(DP.reduceMotion ? 0 : 800);
          if (window.location.pathname === (job.redirect || "/")) window.location.reload();
          else window.location.assign(job.redirect || "/");
          return;
        }
        runTitle.textContent = job.stage || "Processing";
        paint(serverStages.includes(job.stage) ? job.stage : stages[1], job.progress || 0);
      } catch (err) {
        if (err.status === 404) return fail("The processing job was lost. Please upload the file again.");
        if (++misses > 8) return fail(err.message);
      }
      await DP.sleep(700);
    }
  }

  /* ---------- resume after a page reload ----------------------------------------------------- */
  async function resume() {
    let saved;
    try { saved = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (_) { saved = null; }
    if (!saved) return;
    try {
      const job = await DP.api(`${cfg.urls.job}${saved.id}`);
      if (job.status === "failed") { sessionStorage.removeItem(KEY); modal.show(); fail(job.error || "Processing failed."); return; }
      if (job.status === "done") { sessionStorage.removeItem(KEY); return; }
      buildStages(saved.stages);
      runFile.textContent = saved.name;
      setState("processing");
      modal.show();
      poll(saved.id, saved.stages);
    } catch (_) {
      sessionStorage.removeItem(KEY);
    }
  }

  /* ---------- keep the modal open while a job runs ---------------------------------------------- */
  modalEl.addEventListener("hide.bs.modal", (event) => { if (state === "processing" || state === "uploading" || state === "done") event.preventDefault(); });
  modalEl.addEventListener("hidden.bs.modal", () => { if (state === "error") { clearError(); clearFile(); } });

  /* ---------- open an earlier dataset ------------------------------------------------------------ */
  modalEl.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-activate]");
    if (!button) return;
    button.disabled = true;
    try {
      const result = await DP.api(`${cfg.urls.activate}${button.dataset.activate}/activate`, { method: "POST" });
      window.location.assign(result.redirect || "/");
    } catch (err) {
      button.disabled = false;
      showError("That dataset could not be opened", err.message);
    }
  });

  setState("idle");
  resume();
})();
