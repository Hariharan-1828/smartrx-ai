/* ═══════════════════════════════════════════════════════════════
   SmartRx AI – Frontend Logic
   ═══════════════════════════════════════════════════════════════ */
"use strict";

// ── DOM refs ──────────────────────────────────────────────────────────────────
const dropZone = document.getElementById("dropZone");
const fileInput = document.getElementById("fileInput");
const previewImg = document.getElementById("previewImg");
const fileInfoRow = document.getElementById("fileInfoRow");
const fileName = document.getElementById("fileName");
const btnClear = document.getElementById("btnClear");
const btnAnalyse = document.getElementById("btnAnalyse");
const btnLabel = document.getElementById("btnLabel");
const btnLoading = document.getElementById("btnLoading");
const btnDemo = document.getElementById("btnDemo");

// Mode tabs
const modeTabImage = document.getElementById("modeTabImage");
const modeTabText = document.getElementById("modeTabText");
const imageModePanel = document.getElementById("imageModePanel");
const textModePanel = document.getElementById("textModePanel");

// Manual text mode
const manualTextarea = document.getElementById("manualTextarea");
const btnAnalyseText = document.getElementById("btnAnalyseText");
const btnTextLabel = document.getElementById("btnTextLabel");
const btnTextLoading = document.getElementById("btnTextLoading");

// Step checks
const checkA = document.getElementById("checkA");
const checkB = document.getElementById("checkB");
const checkC = document.getElementById("checkC");
const checkD = document.getElementById("checkD");
const stepItems = ["stepA", "stepB", "stepC", "stepD"].map(id => document.getElementById(id));
const checks = [checkA, checkB, checkC, checkD];

// Col 2
const ocrTextarea = document.getElementById("ocrTextarea");
const ocrConfLabel = document.getElementById("ocrConfLabel");
const confTag = document.getElementById("confTag");
const btnCopy = document.getElementById("btnCopy");
const ocrEmpty = document.getElementById("ocrEmpty");

// Col 3
const medBadge = document.getElementById("medBadge");
const medsEmpty = document.getElementById("medsEmpty");
const medList = document.getElementById("medList");
const noMedsWarn = document.getElementById("noMedsWarn");
const statusPills = document.getElementById("statusPills");

// Nav tabs
const tabs = Array.from(document.querySelectorAll(".nav-tab"));

let selectedFile = null;

// ── Init ──────────────────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
  checkStatus();
  resetSteps();
});

// ── Nav tabs (UI only) ────────────────────────────────────────────────────────
tabs.forEach(tab => {
  tab.addEventListener("click", () => {
    tabs.forEach(t => { t.classList.remove("active"); t.setAttribute("aria-selected", "false"); });
    tab.classList.add("active");
    tab.setAttribute("aria-selected", "true");
  });
});

// ── Mode tab switching ────────────────────────────────────────────────────────
modeTabImage.addEventListener("click", () => {
  modeTabImage.classList.add("active");
  modeTabText.classList.remove("active");
  imageModePanel.classList.remove("hidden");
  textModePanel.classList.add("hidden");
});
modeTabText.addEventListener("click", () => {
  modeTabText.classList.add("active");
  modeTabImage.classList.remove("active");
  textModePanel.classList.remove("hidden");
  imageModePanel.classList.add("hidden");
});

// ── Manual text enable/disable ────────────────────────────────────────────────
manualTextarea.addEventListener("input", () => {
  btnAnalyseText.disabled = manualTextarea.value.trim().length < 5;
});

// ── System Status ─────────────────────────────────────────────────────────────
async function checkStatus() {
  try {
    const res = await fetch("/api/status");
    const d = await res.json();
    const items = [
      { label: "Pillow", ok: d.pil },
      { label: "Tesseract", ok: d.tesseract },
      { label: "OpenCV", ok: d.opencv, optional: true },
      { label: `${d.medicines_loaded} medicines`, ok: true },
    ];
    statusPills.innerHTML = items.map(it => `
      <span class="status-pill">
        <span class="s-dot ${it.ok ? "ok" : it.optional ? "off" : "err"}"></span>
        ${it.label}
      </span>`).join("");
  } catch {
    statusPills.innerHTML = `<span class="status-pill"><span class="s-dot err"></span>Server offline</span>`;
  }
}

// ── Drag & Drop ───────────────────────────────────────────────────────────────
if (dropZone) {
  dropZone.addEventListener("click", () => fileInput.click());
  dropZone.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") fileInput.click(); });
  dropZone.addEventListener("dragover", e => { e.preventDefault(); dropZone.classList.add("drag-over"); });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag-over"));
  dropZone.addEventListener("drop", e => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    if (e.dataTransfer.files[0]) handleFile(e.dataTransfer.files[0]);
  });
}
fileInput.addEventListener("change", () => {
  if (fileInput.files[0]) handleFile(fileInput.files[0]);
});

function handleFile(file) {
  if (!file.type.startsWith("image/")) { toast("⚠ Please select an image file."); return; }
  selectedFile = file;
  const reader = new FileReader();
  reader.onload = e => {
    previewImg.src = e.target.result;
    previewImg.classList.remove("hidden");
    dropZone.classList.add("has-image");
    fileInfoRow.classList.remove("hidden");
    fileName.textContent = `${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
    btnAnalyse.disabled = false;
    resetSteps();
    clearResults();
  };
  reader.readAsDataURL(file);
}

btnClear.addEventListener("click", () => {
  selectedFile = null;
  fileInput.value = "";
  previewImg.src = "";
  previewImg.classList.add("hidden");
  dropZone.classList.remove("has-image");
  fileInfoRow.classList.add("hidden");
  fileName.textContent = "";
  btnAnalyse.disabled = true;
  resetSteps();
  clearResults();
});

// ── Steps ─────────────────────────────────────────────────────────────────────
function resetSteps() {
  checks.forEach(c => { c.className = "step-check pending"; });
  stepItems.forEach(s => s.classList.remove("done", "active"));
}
function setStepDone(idx) {
  checks[idx].className = "step-check done";
  stepItems[idx].classList.add("done");
  stepItems[idx].classList.remove("active");
}
function setStepActive(idx) {
  stepItems[idx].classList.add("active");
  checks[idx].className = "step-check active";
}
const delay = ms => new Promise(r => setTimeout(r, ms));

// ── Image Analyse ─────────────────────────────────────────────────────────────
btnAnalyse.addEventListener("click", () => runImageAnalysis(false));

async function runImageAnalysis(isDemo) {
  if (!isDemo && !selectedFile) return;

  btnLabel.classList.add("hidden");
  btnLoading.classList.remove("hidden");
  btnAnalyse.disabled = true;
  btnDemo.disabled = true;
  resetSteps();
  clearResults();

  try {
    setStepActive(0); await delay(300);
    setStepDone(0);
    setStepActive(1); await delay(350);

    let res;
    if (isDemo) {
      res = await fetch("/api/demo");
    } else {
      const formData = new FormData();
      formData.append("image", selectedFile);
      res = await fetch("/api/upload", { method: "POST", body: formData });
    }
    setStepDone(1);
    setStepActive(2); await delay(250);

    if (!res.ok) {
      const err = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
      throw new Error(err.error || `Server error ${res.status}`);
    }

    const data = await res.json();
    setStepDone(2);
    setStepActive(3); await delay(200);
    setStepDone(3);

    if (isDemo && data.image_preview && dropZone) {
      previewImg.src = data.image_preview;
      previewImg.classList.remove("hidden");
      dropZone.classList.add("has-image");
    }

    renderResults(data);
    if (isDemo) toast("✅ Demo prescription analysed! " + (data.medicines || []).length + " medicines found.");

  } catch (err) {
    toast(`❌ ${err.message}`);
    console.error(err);
    resetSteps();
  } finally {
    btnLabel.classList.remove("hidden");
    btnLoading.classList.add("hidden");
    btnAnalyse.disabled = !selectedFile;
    if (btnDemo) btnDemo.disabled = false;
  }
}

// ── Demo Button ───────────────────────────────────────────────────────────────
btnDemo.addEventListener("click", () => runImageAnalysis(true));

// ── Manual Text Analyse ───────────────────────────────────────────────────────
btnAnalyseText.addEventListener("click", async () => {
  const text = manualTextarea.value.trim();
  if (!text) return;

  btnTextLabel.classList.add("hidden");
  btnTextLoading.classList.remove("hidden");
  btnAnalyseText.disabled = true;
  clearResults();

  try {
    const res = await fetch("/api/analyse-text", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text })
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
      throw new Error(err.error || "Server error");
    }
    const data = await res.json();
    [0, 1, 2, 3].forEach(i => { setStepActive(i); setStepDone(i); });
    renderResults(data);
    const n = (data.medicines || []).length;
    toast(n > 0 ? `✅ Found ${n} medicine(s)!` : "⚠ No medicines detected. Try adding medicine names.");
  } catch (err) {
    toast(`❌ ${err.message}`);
    console.error(err);
  } finally {
    btnTextLabel.classList.remove("hidden");
    btnTextLoading.classList.add("hidden");
    btnAnalyseText.disabled = false;
  }
});

// ── Render ────────────────────────────────────────────────────────────────────
function renderResults(data) {
  const text = data.extracted_text || "";
  const conf = data.confidence || 0;
  const meds = data.medicines || [];

  ocrEmpty.classList.add("hidden");
  ocrTextarea.value = text || "(No text extracted)";
  ocrConfLabel.textContent = conf > 0 ? `OCR Confidence: ${conf}%` : (data.manual ? "Manual input" : "");

  let confClass = "conf-low";
  if (conf >= 70 || data.manual) confClass = "conf-high";
  else if (conf >= 40) confClass = "conf-medium";
  confTag.className = `ocr-conf-tag ${confClass}`;
  confTag.textContent = data.manual ? "Manual Input" : `${conf}% confidence`;
  confTag.classList.remove("hidden");

  if (meds.length === 0) {
    medsEmpty.classList.add("hidden");
    noMedsWarn.classList.remove("hidden");
    medList.innerHTML = "";
    medBadge.textContent = "";
  } else {
    medsEmpty.classList.add("hidden");
    noMedsWarn.classList.add("hidden");
    medBadge.textContent = `${meds.length} found`;
    medList.innerHTML = meds.map((m, i) => buildMedCard(m, i)).join("");
    setTimeout(() => {
      meds.forEach((m, i) => {
        const fill = document.getElementById(`cfill${i}`);
        const pct = document.getElementById(`cpct${i}`);
        if (!fill) return;
        const v = m.confidence || 80;
        fill.style.width = `${v}%`;
        fill.style.background = v >= 80 ? "#16a34a" : v >= 60 ? "#d97706" : "#dc2626";
        if (pct) { pct.textContent = `${v}%`; pct.style.color = fill.style.background; }
      });
    }, 60);
  }
}

function buildMedCard(med, idx) {
  const dosage = med.detected_dosage
    ? `Detected: ${med.detected_dosage}`
    : (med.dosage || "See prescription");

  return `
  <div class="med-card" style="animation:fadeUp 0.35s ease ${idx * 0.07}s both">
    <div class="med-card-head">
      <div class="med-pill-icon">💊</div>
      <div>
        <div class="med-card-name">${med.name}</div>
        <div class="med-card-sub">${med.category || ""} · ${dosage}</div>
      </div>
    </div>
    <div class="med-card-body">
      <div class="med-info-row">
        <div class="med-info-icon icon-use">🔵</div>
        <div class="med-info-content">
          <div class="med-info-label">USE</div>
          <div class="med-info-value">${med.use || "—"}</div>
        </div>
      </div>
      <div class="med-info-pair">
        <div class="med-info-pair-item">
          <div class="med-info-icon icon-timing">🟠</div>
          <div class="med-info-content">
            <div class="med-info-label">TIMING</div>
            <div class="med-info-value">${med.timing || "—"}</div>
          </div>
        </div>
        <div class="med-info-pair-item">
          <div class="med-info-icon icon-freq">🟢</div>
          <div class="med-info-content">
            <div class="med-info-label">FREQUENCY</div>
            <div class="med-info-value">${med.frequency || "—"}</div>
          </div>
        </div>
      </div>
      <div class="med-info-row">
        <div class="med-info-icon icon-caution">🔴</div>
        <div class="med-info-content">
          <div class="med-info-label">CAUTION</div>
          <div class="med-info-value">${med.precautions || "—"}</div>
        </div>
      </div>
      <div class="conf-bar-row">
        <span class="conf-bar-label">Match confidence:</span>
        <div class="conf-bar-track"><div class="conf-bar-fill" id="cfill${idx}"></div></div>
        <span class="conf-pct" id="cpct${idx}">—</span>
      </div>
    </div>
  </div>`;
}

// ── Copy ──────────────────────────────────────────────────────────────────────
btnCopy.addEventListener("click", () => {
  const text = ocrTextarea.value;
  if (!text) return;
  navigator.clipboard.writeText(text).then(() => {
    btnCopy.textContent = "✓ Copied!";
    setTimeout(() => { btnCopy.textContent = "Copy"; }, 2000);
  });
});

// ── Clear ─────────────────────────────────────────────────────────────────────
function clearResults() {
  ocrTextarea.value = "";
  ocrConfLabel.textContent = "";
  confTag.className = "ocr-conf-tag hidden";
  ocrEmpty.classList.remove("hidden");
  medsEmpty.classList.remove("hidden");
  noMedsWarn.classList.add("hidden");
  medList.innerHTML = "";
  medBadge.textContent = "";
}

// ── Toast ─────────────────────────────────────────────────────────────────────
function toast(msg) {
  const container = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

// ── Keyframe ──────────────────────────────────────────────────────────────────
const style = document.createElement("style");
style.textContent = `
@keyframes fadeUp {
  from { opacity:0; transform:translateY(10px); }
  to   { opacity:1; transform:translateY(0); }
}`;
document.head.appendChild(style);
