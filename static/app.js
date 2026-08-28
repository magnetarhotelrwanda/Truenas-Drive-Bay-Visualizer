const grid = document.getElementById("bay-grid");
const errorBanner = document.getElementById("error-banner");
const lastUpdated = document.getElementById("last-updated");
const modal = document.getElementById("drive-modal");
const modalTitle = document.getElementById("modal-title");
const modalTable = document.getElementById("modal-table");
const locateBtn = document.getElementById("locate-btn");
const locateStopBtn = document.getElementById("locate-stop-btn");
const locateStatus = document.getElementById("locate-status");

const settingsPanel = document.getElementById("settings-panel");
const colsSlider = document.getElementById("cols-slider");
const rowsSlider = document.getElementById("rows-slider");
const colsValue = document.getElementById("cols-value");
const rowsValue = document.getElementById("rows-value");
const hDirToggle = document.getElementById("h-dir-toggle");
const flipRowsSlider = document.getElementById("flip-rows-slider");
const flipRowsValue = document.getElementById("flip-rows-value");

let currentSlot = null;
let currentConfig = null;

function stateClass(drive) {
  if (!drive) return "empty";
  const state = (drive.state || "").toUpperCase();
  if (state.includes("RDY") || state.includes("READY")) return "ready";
  if (state.includes("FAIL") || state.includes("MISSING")) return "fault";
  return "warning";
}

function renderGrid(data) {
  grid.style.setProperty("--cols", data.cols);
  grid.style.setProperty("--rows", data.rows);
  grid.innerHTML = "";
  data.grid.forEach(cell => {
    const div = document.createElement("div");
    div.className = `bay ${stateClass(cell.drive)}`;
    div.style.gridColumnStart = cell.col + 1;
    div.style.gridRowStart = cell.row + 1;

    const slotLabel = document.createElement("div");
    slotLabel.className = "slot-num";
    slotLabel.textContent = `Slot ${cell.slot}`;
    div.appendChild(slotLabel);

    if (cell.drive) {
      const serial = document.createElement("div");
      serial.className = "serial";
      serial.textContent = cell.drive.serial || "";
      div.appendChild(serial);
    }

    div.addEventListener("click", () => openModal(cell));
    grid.appendChild(div);
  });
}

function openModal(cell) {
  currentSlot = cell.slot;
  modalTitle.textContent = `Slot ${cell.slot}`;
  modalTable.innerHTML = "";
  locateStatus.textContent = "";

  const rows = cell.drive
    ? [
        ["State", cell.drive.state],
        ["Model", cell.drive.model],
        ["Serial", cell.drive.serial],
        ["Type", cell.drive.drive_type],
        ["Firmware", cell.drive.firmware],
        ["Size", cell.drive.size],
        ["SAS Address", cell.drive.sas_address],
        ["Enclosure", cell.drive.enclosure],
      ]
    : [["Status", "Empty bay"]];

  rows.forEach(([label, value]) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${label}</td><td>${value ?? "-"}</td>`;
    modalTable.appendChild(tr);
  });

  const hasDrive = !!cell.drive;
  locateBtn.disabled = !hasDrive;
  locateStopBtn.disabled = !hasDrive;
  modal.classList.remove("hidden");

  if (hasDrive) loadSmartInfo(cell.slot);
}

async function loadSmartInfo(slot) {
  const loadingRow = document.createElement("tr");
  loadingRow.id = "smart-loading-row";
  loadingRow.innerHTML = `<td colspan="2" class="smart-loading">Loading health data...</td>`;
  modalTable.appendChild(loadingRow);

  try {
    const res = await fetch(`/api/drive/${slot}/smart`);
    const data = await res.json();
    document.getElementById("smart-loading-row")?.remove();

    // Guard against a stale response landing after the modal moved on
    if (currentSlot !== slot) return;

    if (data.error) return; // stay quiet — not every drive/setup will resolve cleanly

    const smartRows = [
      ["Health", data.health],
      ["Power-on hours", data.power_on_hours],
      ["Data written", data.data_written],
    ].filter(([, v]) => v !== undefined && v !== null);

    smartRows.forEach(([label, value]) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td>${label}</td><td>${value}</td>`;
      modalTable.appendChild(tr);
    });
  } catch (e) {
    document.getElementById("smart-loading-row")?.remove();
  }
}

document.getElementById("modal-close").addEventListener("click", () => {
  modal.classList.add("hidden");
});

async function locate(action) {
  locateStatus.textContent = "Sending command...";
  try {
    const res = await fetch(`/api/locate/${currentSlot}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    const data = await res.json();
    locateStatus.textContent = data.message + (data.command ? `\n$ ${data.command}` : "");
  } catch (e) {
    locateStatus.textContent = `Request failed: ${e}`;
  }
}

locateBtn.addEventListener("click", () => locate("on"));
locateStopBtn.addEventListener("click", () => locate("off"));

async function loadDrives() {
  try {
    const res = await fetch("/api/drives");
    const data = await res.json();
    if (data.error) {
      errorBanner.textContent = data.error;
      errorBanner.classList.remove("hidden");
    } else {
      errorBanner.classList.add("hidden");
    }
    renderGrid(data);
    currentConfig = data.config;
    lastUpdated.textContent = `Updated ${new Date().toLocaleTimeString()}`;
  } catch (e) {
    errorBanner.textContent = `Failed to reach backend: ${e}`;
    errorBanner.classList.remove("hidden");
  }
}

document.getElementById("refresh-btn").addEventListener("click", loadDrives);

// ---- Settings panel ----

function setToggleActive(group, value) {
  group.querySelectorAll(".toggle-option").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.value === value);
  });
}

function openSettings() {
  if (currentConfig) {
    colsSlider.value = currentConfig.cols;
    rowsSlider.value = currentConfig.rows;
    colsValue.textContent = currentConfig.cols;
    rowsValue.textContent = currentConfig.rows;
    setToggleActive(hDirToggle, currentConfig.h_dir);
    flipRowsSlider.max = currentConfig.rows;
    flipRowsSlider.value = currentConfig.flip_rows ?? 0;
    flipRowsValue.textContent = currentConfig.flip_rows ?? 0;
  }
  settingsPanel.classList.remove("hidden");
}

document.getElementById("settings-close").addEventListener("click", () => {
  settingsPanel.classList.add("hidden");
});

colsSlider.addEventListener("input", () => { colsValue.textContent = colsSlider.value; });
rowsSlider.addEventListener("input", () => {
  rowsValue.textContent = rowsSlider.value;
  // Keep the flip-rows range in sync with Height so it can't exceed it
  flipRowsSlider.max = rowsSlider.value;
  if (parseInt(flipRowsSlider.value, 10) > parseInt(rowsSlider.value, 10)) {
    flipRowsSlider.value = rowsSlider.value;
    flipRowsValue.textContent = flipRowsSlider.value;
  }
});
flipRowsSlider.addEventListener("input", () => { flipRowsValue.textContent = flipRowsSlider.value; });

[hDirToggle].forEach(group => {
  group.querySelectorAll(".toggle-option").forEach(btn => {
    btn.addEventListener("click", () => setToggleActive(group, btn.dataset.value));
  });
});

document.getElementById("settings-save").addEventListener("click", async () => {
  const h_dir = hDirToggle.querySelector(".toggle-option.active").dataset.value;

  const payload = {
    cols: parseInt(colsSlider.value, 10),
    rows: parseInt(rowsSlider.value, 10),
    h_dir,
    flip_rows: parseInt(flipRowsSlider.value, 10),
  };

  await fetch("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  settingsPanel.classList.add("hidden");
  loadDrives();
});

// ---- TLS certificate ----

const certInfoEl = document.getElementById("cert-info");
const certStatusEl = document.getElementById("cert-status");
const certFileInput = document.getElementById("cert-file-input");
const keyFileInput = document.getElementById("key-file-input");

async function loadCertInfo() {
  try {
    const res = await fetch("/api/cert/status");
    const data = await res.json();
    if (!data.exists) {
      certInfoEl.textContent = "No certificate found yet — one will be generated on next restart.";
      return;
    }
    const kind = data.self_signed ? "Self-signed" : "Custom (uploaded)";
    certInfoEl.textContent = `${kind} — expires ${data.expires || "unknown"}`;
  } catch (e) {
    certInfoEl.textContent = "Could not load certificate status.";
  }
}

document.getElementById("edit-btn").addEventListener("click", () => {
  openSettings();
  loadCertInfo();
});

document.getElementById("cert-regenerate-btn").addEventListener("click", async () => {
  if (!confirm("This will restart the app (a few seconds of downtime) to apply the new certificate. Continue?")) return;

  certStatusEl.textContent = "Regenerating certificate...";
  try {
    const res = await fetch("/api/cert/regenerate", { method: "POST" });
    const data = await res.json();
    certStatusEl.textContent = data.message;
  } catch (e) {
    certStatusEl.textContent = `Request failed: ${e}`;
  }
});

function readFileAsText(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsText(file);
  });
}

document.getElementById("cert-upload-btn").addEventListener("click", async () => {
  const certFile = certFileInput.files[0];
  const keyFile = keyFileInput.files[0];
  if (!certFile || !keyFile) {
    certStatusEl.textContent = "Select both a cert file and a key file first.";
    return;
  }

  if (!confirm("This will restart the app (a few seconds of downtime) to apply the new certificate. Continue?")) return;

  certStatusEl.textContent = "Uploading...";
  try {
    const [cert, key] = await Promise.all([readFileAsText(certFile), readFileAsText(keyFile)]);
    const res = await fetch("/api/cert/upload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cert, key }),
    });
    const data = await res.json();
    certStatusEl.textContent = data.message;
  } catch (e) {
    certStatusEl.textContent = `Upload failed: ${e}`;
  }
});

loadDrives();
setInterval(loadDrives, 30000);
