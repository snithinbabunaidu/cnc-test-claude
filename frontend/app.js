/* swissnc frontend: vanilla JS, no build step. */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const STAGE_ORDER = ["queued", "ingest", "requirements", "clarify", "confirm", "plan", "post", "verify", "critique", "gate", "done", "failed"];
  const STATUS_CLASS = {
    PASS: "badge-pass", FAIL: "badge-fail", WARN: "badge-warn",
    UNKNOWN: "badge-neutral", UNSUPPORTED: "badge-neutral", NOT_RUN: "badge-neutral",
    queued: "badge-neutral", running: "badge-info", waiting_for_answers: "badge-warn", waiting_for_confirmation: "badge-warn",
    done: "badge-pass", failed: "badge-fail",
    GO: "badge-pass", NO_GO: "badge-fail", QUESTION: "badge-warn",
  };
  const VERDICT_LABEL = { GO: "Go · first part", NO_GO: "No-go", QUESTION: "Question" };
  // The job list only carries the release status; it maps one to one onto the verdict.
  const verdictOfRelease = (release) => ({ PASS: "GO", FAIL: "NO_GO", UNKNOWN: "QUESTION", UNSUPPORTED: "QUESTION" })[release];

  const FEATURE_KINDS = ["face", "od_cylinder", "shoulder", "chamfer", "groove", "neck", "flange", "taper", "radius", "thread", "knurl", "cross_hole", "axial_hole", "flat", "slot", "cutoff", "other"];
  const FEATURE_NUM_FIELDS = ["z_start", "z_end", "diameter", "diameter_end"];
  const DEFAULT_EXTS = [".pdf", ".png", ".jpg", ".jpeg", ".dxf", ".step", ".stp", ".nc", ".txt", ".json"];
  const DRAWING_EXTS = [".pdf", ".png", ".jpg", ".jpeg", ".step", ".stp"];
  const MODE_NOTES = {
    generate: "Upload a drawing with Local AI enabled, or enter requirements below. Add one reference NC file to compare.",
    audit: "Audit needs an .nc file; requirements (drawing or manual form) are optional and enable the profile checks.",
  };

  const state = {
    config: null,
    files: [],
    mode: "generate",
    jobId: null,
    job: null,
    es: null,
    stageBlocks: new Map(),
    currentStage: null,
    listTimer: null,
    // manifest-level fields the manual form has no inputs for (kept so a loaded manifest round-trips)
    manualExtra: {},
  };

  // ------------------------------------------------------------------ helpers
  async function api(path, opts) {
    const res = await fetch("/api" + path, opts);
    if (!res.ok) {
      let msg = res.statusText;
      try { const j = await res.json(); msg = j.detail ? (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail)) : msg; } catch (_) { /* ignore */ }
      throw new Error(`${res.status}: ${msg}`);
    }
    const ct = res.headers.get("content-type") || "";
    return ct.includes("json") ? res.json() : res.text();
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = v;
        else if (k === "html") node.innerHTML = v;
        else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
        else if (v !== null && v !== undefined) node.setAttribute(k, v);
      }
    }
    (children || []).forEach((c) => node.appendChild(typeof c === "string" ? document.createTextNode(c) : c));
    return node;
  }

  function setBadge(node, label, cls) {
    node.textContent = label;
    node.className = "badge " + (cls || "badge-neutral");
  }

  function fmtTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    return isNaN(d) ? "" : d.toLocaleTimeString([], { hour12: false });
  }

  function fmtDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString();
  }

  function fmtNum(v, digits) {
    if (v === null || v === undefined) return "";
    return typeof v === "number" ? (Number.isInteger(v) ? String(v) : v.toFixed(digits === undefined ? 4 : digits)) : String(v);
  }

  // one side of a change made on the confirm screen: a dimension with its tolerance, or a text
  function shownChange(side) {
    if (!side || typeof side !== "object") return side || "nothing";
    return side.plus || side.minus ? `${side.value} +${side.plus}/-${side.minus}` : String(side.value);
  }

  function dimCell(dim) {
    if (!dim) return el("td", { text: "" });
    let s = fmtNum(dim.value);
    if (dim.plus || dim.minus) s += ` +${fmtNum(dim.plus)}/-${fmtNum(dim.minus)}`;
    const td = el("td", { class: "mono" }, [s]);
    const meta = [];
    if (dim.unit) meta.push(dim.unit);
    if (dim.source) meta.push(dim.source);
    if (dim.confidence !== undefined && dim.confidence < 1) meta.push(`conf ${dim.confidence}`);
    if (meta.length) td.appendChild(el("div", { class: "dim-src", text: meta.join(" | ") }));
    return td;
  }

  // ------------------------------------------------------------------ theme
  function initTheme() {
    const saved = localStorage.getItem("swissnc-theme");
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = saved || (prefersDark ? "dark" : "light");
    $("#theme-toggle").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("swissnc-theme", next);
    });
  }

  // ------------------------------------------------------------------ config
  async function loadConfig() {
    try {
      state.config = await api("/config");
    } catch (e) {
      state.config = { model: "?", api_key_configured: false, machine_ids: [], default_machine_id: "star_sv32jii_fanuc18itb" };
    }
    const c = state.config;
    setBadge($("#model-badge"), c.api_key_configured ? `local: ${c.model}` : 'Manual requirements', "badge-muted");
    setBadge($("#key-badge"), c.api_key_configured ? "Local AI selected" : "No model required", "badge-info");
    $("#fake-badge").hidden = !c.fake_pipeline;
    // Without a model key the drawing reader cannot run: say so and open the manual form.
    const hasKey = !!c.api_key_configured;
    $("#nokey-banner").hidden = hasKey;
    $("#manual-panel").open = !hasKey;
    $("#manual-hint").textContent = hasKey
      ? "Skip the drawing reader: enter requirements manually"
      : "Load the demo or enter part dimensions";
    const sel = $("#machine-select");
    sel.innerHTML = "";
    const ids = c.machine_ids && c.machine_ids.length ? c.machine_ids : [c.default_machine_id || "star_sv32jii_fanuc18itb"];
    ids.forEach((id) => sel.appendChild(el("option", { value: id, text: id })));
    if (ids.includes(c.default_machine_id)) sel.value = c.default_machine_id;
    if (c.settings) window.studio.config(c);
  }

  // ------------------------------------------------------------------ job form
  function renderFileList() {
    const ul = $("#file-list");
    ul.innerHTML = "";
    state.files.forEach((f, i) => {
      ul.appendChild(el("li", null, [
        el("span", { class: "name", text: `${f.name} (${(f.size / 1024).toFixed(0)} KB)` }),
        el("button", { type: "button", title: "Remove", text: "x", onclick: () => { state.files.splice(i, 1); renderFileList(); } }),
      ]));
    });
  }

  function addFiles(list) {
    const allowed = (state.config && state.config.allowed_extensions) || DEFAULT_EXTS;
    const err = $("#form-error");
    err.hidden = true;
    for (const f of list) {
      const ext = f.name.includes(".") ? "." + f.name.split(".").pop().toLowerCase() : "";
      if (!allowed.includes(ext)) { err.textContent = `Skipped ${f.name}: unsupported type`; err.hidden = false; continue; }
      if (f.size > 50 * 1024 * 1024) { err.textContent = `Skipped ${f.name}: over 50 MB`; err.hidden = false; continue; }
      if (!state.files.some((x) => x.name === f.name && x.size === f.size)) state.files.push(f);
    }
    renderFileList();
  }

  function initForm() {
    const dz = $("#dropzone");
    const input = $("#file-input");
    dz.addEventListener("click", () => input.click());
    dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
    input.addEventListener("change", () => { addFiles(input.files); input.value = ""; });
    ["dragenter", "dragover"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.add("drag"); }));
    ["dragleave", "drop"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.remove("drag"); }));
    dz.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));

    $$("#mode-toggle button").forEach((b) => b.addEventListener("click", () => {
      state.mode = b.dataset.mode;
      $$("#mode-toggle button").forEach((x) => x.classList.toggle("active", x === b));
      $("#mode-note").textContent = MODE_NOTES[state.mode] || "";
    }));
    $("#mode-note").textContent = MODE_NOTES[state.mode];

    $("#job-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = $("#form-error");
      err.hidden = true;
      const fail = (msg) => { err.textContent = msg; err.hidden = false; };

      // Manual requirements -> manifest.json (only when at least one feature is present).
      let manifestBlob = null;
      if (manualFeatureCount() > 0) {
        let manifest;
        try { manifest = buildManualManifest(); } catch (ex) { $("#manual-panel").open = true; return fail(ex.message); }
        if (state.files.some((f) => f.name.toLowerCase() === "manifest.json")) {
          return fail("You attached a manifest.json and also filled the manual form. Remove one of them.");
        }
        manifestBlob = new Blob([JSON.stringify(manifest, null, 2)], { type: "application/json" });
      }

      const extOf = (f) => (f.name.includes(".") ? "." + f.name.split(".").pop().toLowerCase() : "");
      const hasNc = state.files.some((f) => extOf(f) === ".nc");
      const hasReq = !!manifestBlob || state.files.some((f) => extOf(f) === ".json" || DRAWING_EXTS.includes(extOf(f)));
      if (state.mode === "audit" && !hasNc) return fail("Audit needs an .nc file.");
      if (state.mode === "generate" && !hasReq) {
        return fail(state.config && state.config.api_key_configured
          ? "Generate needs requirements: upload a drawing or fill the manual form."
          : "Generate needs requirements: no model key is configured, so fill the manual form (or upload a manifest.json).");
      }
      if (!state.files.length && !manifestBlob) return fail("Add at least one file or fill the manual requirements form.");

      const fd = new FormData();
      state.files.forEach((f) => fd.append("files", f, f.name));
      if (manifestBlob) fd.append("files", manifestBlob, "manifest.json");
      fd.append("notes", $("#notes").value);
      fd.append("machine_id", $("#machine-select").value);
      fd.append("mode", state.mode);
      fd.append('setup_id', $('#setup-select').value);
      const btn = $("#submit-btn");
      btn.disabled = true;
      try {
        const r = await api("/jobs", { method: "POST", body: fd });
        state.files = [];
        renderFileList();
        await loadJobList();
        selectJob(r.job_id);
      } catch (ex) {
        err.textContent = ex.message;
        err.hidden = false;
      } finally {
        btn.disabled = false;
      }
    });
  }

  // ------------------------------------------------------------------ manual requirements
  function parseNum(raw, label) {
    const s = String(raw === null || raw === undefined ? "" : raw).trim();
    if (s === "") return null;
    const v = Number(s);
    if (!Number.isFinite(v)) throw new Error(`${label}: "${s}" is not a number`);
    return v;
  }

  function userDim(value, tol, unit) {
    const t = Math.abs(tol || 0);
    return { value, plus: t, minus: t, unit: unit || "in", source: "user", confidence: 1.0 };
  }

  // A loaded value that is left alone keeps where it came from, so a program's reading does not become a
  // person's by passing through the form. A value someone changes is theirs.
  function formDim(loaded, value, tol, tolUntouched, unit) {
    if (!loaded) return userDim(value, tol, unit);
    const dim = Object.assign({}, loaded, { unit });
    if (!tolUntouched) dim.plus = dim.minus = Math.abs(tol || 0);
    if (value !== loaded.value) Object.assign(dim, { value, source: "user", confidence: 1.0, note: null });
    else if (unit !== (loaded.unit || "in") && dim.source === "confirmed") dim.source = "drawing";
    return dim;
  }

  function manualFeatureCount() {
    return $$("#feature-list .feat").length;
  }

  function renumberFeatures() {
    const rows = $$("#feature-list .feat");
    rows.forEach((r, i) => {
      $(".feat-id", r).textContent = `F${i + 1}`;
      $(".feat-up", r).disabled = i === 0;
      $(".feat-down", r).disabled = i === rows.length - 1;
    });
    const n = rows.length;
    $("#feature-count").textContent = n ? `${n} feature${n === 1 ? "" : "s"} -> manifest.json is attached on Start job` : "No features yet. The form is ignored until you add one.";
  }

  function featureRow(data) {
    data = data || {};
    const row = el("div", { class: "feat" });
    // Feature fields the form has no inputs for (length, angle, radius, notes, ...) ride along untouched.
    row._extra = data._extra || {};
    row._loaded = data._loaded || {};
    row._fromJob = !!data._loaded;
    row._loadedTol = data.tol === null || data.tol === undefined ? "" : String(data.tol);
    const kind = el("select", { class: "feat-kind", title: "Feature kind" });
    FEATURE_KINDS.forEach((k) => kind.appendChild(el("option", { value: k, text: k })));
    kind.value = FEATURE_KINDS.includes(data.kind) ? data.kind : "od_cylinder";
    const desc = el("input", { type: "text", class: "feat-desc", placeholder: "description" });
    desc.value = data.description || "";
    const nums = el("div", { class: "feat-nums" });
    FEATURE_NUM_FIELDS.concat(["tol"]).forEach((f) => {
      const inp = el("input", { type: "text", inputmode: "decimal", class: "feat-num", "data-field": f, placeholder: f === "tol" ? "0" : "-" });
      const v = data[f];
      inp.value = v === null || v === undefined ? "" : String(v);
      nums.appendChild(inp);
    });
    const move = (dir) => {
      const sib = dir < 0 ? row.previousElementSibling : row.nextElementSibling;
      if (!sib) return;
      if (dir < 0) sib.before(row); else sib.after(row);
      renumberFeatures();
    };
    row.appendChild(el("div", { class: "feat-head" }, [
      el("span", { class: "feat-id mono" }),
      kind,
      el("button", { type: "button", class: "feat-btn feat-up", title: "Move up", text: "▲", onclick: () => move(-1) }),
      el("button", { type: "button", class: "feat-btn feat-down", title: "Move down", text: "▼", onclick: () => move(1) }),
      el("button", { type: "button", class: "feat-btn feat-del", title: "Remove", text: "×", onclick: () => { row.remove(); renumberFeatures(); } }),
    ]));
    row.appendChild(desc);
    row.appendChild(nums);
    return row;
  }

  function addFeature(data) {
    const row = featureRow(data);
    $("#feature-list").appendChild(row);
    renumberFeatures();
    return row;
  }

  function clearManualForm() {
    $("#m-part-name").value = "";
    $("#m-drawing-ref").value = "";
    $("#m-revision").value = "";
    $("#m-unit").value = "in";
    $("#m-material").value = "440C";
    $("#m-material-condition").value = "unknown";
    $("#m-stock-dia").value = "0.375";
    $("#m-stock-tol").value = "0.0005";
    $("#m-overall-length").value = "";
    $("#m-general-tol").value = "";
    $("#feature-list").innerHTML = "";
    state.manualExtra = {};
    renumberFeatures();
    $("#manual-status").textContent = "";
  }

  /** Read the manual panel into a RequirementsManifest-shaped object. Throws on bad numbers. */
  function buildManualManifest() {
    const unit = $("#m-unit").value === "mm" ? "mm" : "in";
    const stockDia = parseNum($("#m-stock-dia").value, "Stock dia");
    const stockTol = parseNum($("#m-stock-tol").value, "Stock tol") || 0;
    const overall = parseNum($("#m-overall-length").value, "Overall length");
    const generalTol = $("#m-general-tol").value.trim();
    const extra = state.manualExtra || {};
    const features = $$("#feature-list .feat").map((row) => {
      const id = $(".feat-id", row).textContent;
      const feat = { id, kind: $(".feat-kind", row).value, description: $(".feat-desc", row).value.trim() };
      const get = (f) => $(`.feat-num[data-field="${f}"]`, row).value;
      const tol = parseNum(get("tol"), `${id} tol`) || 0;
      const tolUntouched = get("tol").trim() === row._loadedTol;
      FEATURE_NUM_FIELDS.forEach((f) => {
        const v = parseNum(get(f), `${id} ${f}`);
        if (v !== null) feat[f] = formDim(row._loaded[f], v, tol, tolUntouched, unit);
      });
      Object.entries(row._extra || {}).forEach(([k, v]) => { if (!(k in feat)) feat[k] = v; });
      return feat;
    });
    const m = {
      part_name: $("#m-part-name").value.trim() || "unnamed",
      drawing_ref: $("#m-drawing-ref").value.trim(),
      revision: $("#m-revision").value.trim(),
      unit,
      material: $("#m-material").value.trim(),
      material_condition: $("#m-material-condition").value,
      stock_diameter: stockDia === null ? null
        : formDim(extra.stock, stockDia, stockTol, $("#m-stock-tol").value.trim() === extra.stockTol, unit),
      overall_length: overall === null ? null : formDim(extra.overall, overall, extra.overall_length_tol || 0, true, unit),
      general_tolerance: generalTol || null,
      features,
      notes: Array.isArray(extra.notes) ? extra.notes : [],
      questions: [],
      extraction_notes: Array.isArray(extra.extraction_notes) ? extra.extraction_notes : [],
      review: extra.review || null,
    };
    // "Nothing is missing" was said about the loaded list: a person who removed from it must say so again.
    if (m.review && $$("#feature-list .feat").filter((row) => row._fromJob).length < extra.featureCount) {
      m.review = Object.assign({}, m.review, { complete: false });
    }
    return m;
  }

  /** Fill the manual panel from a RequirementsManifest (example file or a job result). */
  function loadManifestIntoForm(m, label) {
    if (!m || typeof m !== "object") return;
    clearManualForm();
    const dimVal = (d) => (d && typeof d.value === "number" ? d.value : "");
    const dimTol = (d) => (d ? Math.max(Math.abs(d.plus || 0), Math.abs(d.minus || 0)) : 0);
    $("#m-part-name").value = m.part_name && m.part_name !== "unnamed" ? m.part_name : "";
    $("#m-drawing-ref").value = m.drawing_ref || "";
    $("#m-revision").value = m.revision || "";
    $("#m-unit").value = m.unit === "mm" ? "mm" : "in";
    $("#m-material").value = m.material || "";
    $("#m-material-condition").value = ["unknown", "annealed", "hardened"].includes(m.material_condition) ? m.material_condition : "unknown";
    $("#m-stock-dia").value = String(dimVal(m.stock_diameter));
    $("#m-stock-tol").value = m.stock_diameter ? String(dimTol(m.stock_diameter)) : "";
    $("#m-overall-length").value = String(dimVal(m.overall_length));
    $("#m-general-tol").value = m.general_tolerance || "";
    state.manualExtra = {
      notes: m.notes || [],
      extraction_notes: m.extraction_notes || [],
      overall_length_tol: m.overall_length ? dimTol(m.overall_length) : 0,
      stock: m.stock_diameter || null,
      stockTol: $("#m-stock-tol").value.trim(),
      overall: m.overall_length || null,
      review: m.review || null,
      featureCount: (m.features || []).length,
    };
    (m.features || []).forEach((f) => {
      const data = { kind: f.kind, description: f.description || "" };
      let tol = 0;
      FEATURE_NUM_FIELDS.forEach((k) => {
        data[k] = dimVal(f[k]);
        tol = Math.max(tol, dimTol(f[k]));
      });
      data.tol = tol || "";
      data._loaded = Object.fromEntries(FEATURE_NUM_FIELDS.filter((k) => f[k]).map((k) => [k, f[k]]));
      const extra = {};
      Object.entries(f).forEach(([k, v]) => {
        if (["id", "kind", "description", "z_start", "z_end", "diameter", "diameter_end"].includes(k)) return;
        if (v === null || v === undefined) return;
        if (Array.isArray(v) && !v.length) return;
        extra[k] = v;
      });
      data._extra = extra;
      addFeature(data);
    });
    $("#manual-panel").open = true;
    $("#manual-status").textContent = label || "";
  }

  async function loadExample() {
    const btn = $("#manual-load-example");
    btn.disabled = true;
    try {
      const m = await api("/examples/simple_step_manifest.json");
      loadManifestIntoForm(m, "Simple stepped part loaded. Click Start job to simulate.");
    } catch (e) {
      $("#manual-status").textContent = `could not load example: ${e.message}`;
    } finally {
      btn.disabled = false;
    }
  }

  function initManualPanel() {
    $("#manual-load-example").addEventListener("click", loadExample);
    $("#manual-clear").addEventListener("click", clearManualForm);
    $("#feature-add").addEventListener("click", () => {
      const row = addFeature({ kind: "od_cylinder" });
      $(".feat-desc", row).focus();
    });
    $("#edit-manifest").addEventListener("click", () => {
      const m = state.job && state.job.result && state.job.result.manifest;
      if (!m) return;
      loadManifestIntoForm(m, `loaded from job ${state.jobId}; edit and Start job to re-run`);
      $("#manual-panel").scrollIntoView({ behavior: "smooth", block: "start" });
    });
    renumberFeatures();
  }

  // ------------------------------------------------------------------ job list
  async function loadJobList() {
    let jobs = [];
    try { jobs = await api("/jobs"); } catch (_) { return; }
    const ul = $("#job-list");
    ul.innerHTML = "";
    if (!jobs.length) ul.appendChild(el("li", { class: "hint", text: "No jobs yet." }));
    jobs.forEach((j) => {
      const badge = el("span");
      const verdict = j.status === "done" ? verdictOfRelease(j.release) : undefined;
      setBadge(badge, verdict ? VERDICT_LABEL[verdict] : j.status.replace(/_/g, " "), STATUS_CLASS[verdict || j.status]);
      const li = el("li", { class: j.id === state.jobId ? "active" : "", onclick: () => selectJob(j.id) }, [
        el("div", { class: "row" }, [el("span", { class: "jid", text: j.id }), badge]),
        el("div", { class: "row" }, [el("span", { class: "jsum", text: j.summary || `${j.mode} | ${j.stage}` }), el("span", { class: "hint", text: fmtTime(j.created) })]),
      ]);
      ul.appendChild(li);
    });
  }

  // ------------------------------------------------------------------ job view
  function resetJobView() {
    window.studio.reset();
    window.confirmStep.reset();
    $("#event-log").innerHTML = "";
    state.stageBlocks = new Map();
    state.currentStage = null;
    $("#question-card").hidden = true;
    $("#result-panel").hidden = true;
    $("#error-card").hidden = true;
  }

  function closeStream() {
    if (state.es) { state.es.close(); state.es = null; }
  }

  async function selectJob(id) {
    if (state.jobId === id && state.es) return;
    closeStream();
    state.jobId = id;
    resetJobView();
    $("#empty-state").hidden = true;
    $("#job-view").hidden = false;
    $$("#job-list li").forEach((li) => li.classList.toggle("active", li.querySelector(".jid") && li.querySelector(".jid").textContent === id));
    await refreshStatus();
    openStream();
  }

  function openStream() {
    closeStream();
    const id = state.jobId;
    const es = new EventSource(`/api/jobs/${encodeURIComponent(id)}/events`);
    state.es = es;
    es.onmessage = (m) => {
      if (state.jobId !== id) return;
      let ev;
      try { ev = JSON.parse(m.data); } catch (_) { return; }
      if (ev.type === "done") { refreshStatus(); return; }
      appendEvent(ev);
      if (["question", "confirm", "error", "stage"].includes(ev.type)) refreshStatus();
    };
    es.onerror = () => {
      // EventSource reconnects on its own (with Last-Event-ID). If the job is finished, stop.
      if (state.job && (state.job.status === "done" || state.job.status === "failed")) closeStream();
    };
  }

  async function refreshStatus() {
    const id = state.jobId;
    if (!id) return;
    let job;
    try { job = await api(`/jobs/${encodeURIComponent(id)}`); } catch (e) { return; }
    if (state.jobId !== id) return;
    state.job = job;
    renderJobHeader(job);
    renderQuestions(job);
    window.confirmStep.render(job);
    renderError(job);
    renderResult(job);
    if (job.status === "done" || job.status === "failed") {
      closeStream();
      markStagesFinished(job.status === "failed");
    }
    loadJobList();
  }

  function renderJobHeader(job) {
    $("#job-title").textContent = job.id;
    $("#job-meta").textContent = [
      job.mode, job.machine_id, (job.files || []).join(", "), fmtDate(job.created),
    ].filter(Boolean).join("  |  ");
    setBadge($("#status-badge"), `${job.status.replace(/_/g, " ")} - ${job.stage}`, STATUS_CLASS[job.status]);
  }

  // ------------------------------------------------------------------ event log
  function stageBlock(stage) {
    const key = stage || "general";
    if (state.stageBlocks.has(key)) return state.stageBlocks.get(key);
    const block = el("div", { class: "stage-block", "data-stage": key }, [
      el("div", { class: "stage-head" }, [el("span", { class: "dot" }), el("span", { class: "stage-name", text: key }), el("span", { class: "stage-msg" })]),
      el("div", { class: "stage-lines" }),
    ]);
    $("#event-log").appendChild(block);
    state.stageBlocks.set(key, block);
    return block;
  }

  function appendEvent(ev) {
    const type = ev.type || "log";
    if (type === "stage") {
      state.stageBlocks.forEach((b) => { if (b.classList.contains("active")) { b.classList.remove("active"); b.classList.add("finished"); } });
      const block = stageBlock(ev.stage);
      block.classList.add("active");
      block.classList.remove("finished");
      $(".stage-msg", block).textContent = ev.message || "";
      state.currentStage = ev.stage || state.currentStage;
      if (!ev.message) return;
      // Also log the stage message as a line so timing is visible.
    }
    const block = stageBlock(ev.stage || state.currentStage);
    const lines = $(".stage-lines", block);
    let text = ev.message || "";
    if (type === "question" && ev.data && Array.isArray(ev.data.questions)) {
      text += "\n" + ev.data.questions.map((q) => `  - ${q.text}`).join("\n");
    } else if (type === "error" && ev.data && ev.data.traceback) {
      text += "\n" + ev.data.traceback;
    } else if (type === "artifact" && ev.data && Object.keys(ev.data).length) {
      text += "  " + JSON.stringify(ev.data);
    }
    if (type === "error") block.classList.add("errored");
    lines.appendChild(el("div", { class: `line ${type}` }, [el("span", { class: "ts", text: fmtTime(ev.ts) }), el("span", { class: "msg", text: text })]));
    const main = $(".main");
    if (main.scrollHeight - main.scrollTop - main.clientHeight < 200) main.scrollTop = main.scrollHeight;
  }

  function markStagesFinished(failed) {
    state.stageBlocks.forEach((b) => {
      b.classList.remove("active");
      if (failed && !b.classList.contains("finished")) b.classList.add("errored");
      else b.classList.add("finished");
    });
  }

  // ------------------------------------------------------------------ questions
  function renderQuestions(job) {
    const card = $("#question-card");
    const list = $("#question-list");
    if (job.status !== "waiting_for_answers" || !job.questions || !job.questions.length) {
      card.hidden = true;
      list.innerHTML = "";
      return;
    }
    if (!card.hidden && list.children.length === job.questions.length) return; // keep typed input
    list.innerHTML = "";
    job.questions.forEach((q) => {
      const meta = [];
      if (q.feature_ids && q.feature_ids.length) meta.push(`features: ${q.feature_ids.join(", ")}`);
      if (q.default_if_unanswered) meta.push(`default: ${q.default_if_unanswered}`);
      if (q.blocking === false) meta.push("non-blocking");
      list.appendChild(el("div", { class: "question", "data-qid": q.id }, [
        el("div", { class: "qtext", text: q.text }),
        q.why ? el("div", { class: "qwhy", text: q.why }) : el("span"),
        el("input", { type: "text", placeholder: q.default_if_unanswered ? `default: ${q.default_if_unanswered}` : "Your answer" }),
        meta.length ? el("div", { class: "qmeta", text: meta.join("  |  ") }) : el("span"),
      ]));
    });
    card.hidden = false;
    const first = $("input", list);
    if (first) first.focus();
  }

  async function postAnswers(proceed) {
    const answers = {};
    $$("#question-list .question").forEach((qd) => {
      const v = $("input", qd).value.trim();
      if (v) answers[qd.dataset.qid] = v;
    });
    if (!proceed && !Object.keys(answers).length) return;
    $("#submit-answers").disabled = true;
    $("#proceed-defaults").disabled = true;
    try {
      await api(`/jobs/${encodeURIComponent(state.jobId)}/answers`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answers, proceed_with_defaults: !!proceed }),
      });
      $("#question-card").hidden = true;
      $("#question-list").innerHTML = "";
      setTimeout(refreshStatus, 300);
    } catch (e) {
      alert(e.message);
    } finally {
      $("#submit-answers").disabled = false;
      $("#proceed-defaults").disabled = false;
    }
  }

  // ------------------------------------------------------------------ error
  function renderError(job) {
    const card = $("#error-card");
    if (job.status !== "failed") { card.hidden = true; return; }
      $("#error-text").textContent = job.error || "unknown error";
      $("#error-bundle").href = `/api/jobs/${encodeURIComponent(job.id)}/bundle`;
      $("#error-sheet").hidden = !(job.result && job.result.nc_text);
      $("#error-sheet").href = `/api/jobs/${encodeURIComponent(job.id)}/setup-sheet`;
    card.hidden = false;
  }

  // ------------------------------------------------------------------ result
  function renderResult(job) {
    const panel = $("#result-panel");
    if (job.status !== "done" || !job.result) { panel.hidden = true; return; }
    const r = job.result;
    const v = r.verification || null;
    const release = r.release || (v && v.release) || "NOT_RUN";
    const verdict = (v && v.verdict) || verdictOfRelease(release);
    setBadge($("#release-badge"), VERDICT_LABEL[verdict] || release.replace(/_/g, " "), STATUS_CLASS[verdict || release] || "badge-neutral");
    $("#result-summary").textContent = r.summary || "";
    $("#result-summary").appendChild(el("div", { class: "hint", text: `iterations: ${r.iterations || 0}` + (v && v.machine_id ? `  |  machine: ${v.machine_id}` : "") }));

    // NC
    const nc = r.nc_text || "";
    $("#nc-text").textContent = nc || "(no NC program in the result)";
    $("#nc-info").textContent = nc ? `${nc.split("\n").length} lines` + (v && v.nc_sha256 ? `  |  sha256 ${v.nc_sha256.slice(0, 12)}` : "") : "";
    $("#copy-nc").disabled = !nc || !r.approval;
    $("#download-nc").disabled = !nc || !r.approval;

    // Verification
    const tbody = $("#checks-table tbody");
    tbody.innerHTML = "";
    const reasons = $("#release-reasons");
    reasons.innerHTML = "";
    const list = (title, items) => {
      if (!items || !items.length) return;
      reasons.appendChild(el("p", { text: title }));
      reasons.appendChild(el("ul", null, items.map((item) => el("li", { text: item }))));
    };
    if (v) {
      list(verdict === "QUESTION" ? "Answer these before this program can be approved:" : "Why it is a no-go:", v.verdict_reasons);
      list("Not covered by this verdict:", v.not_covered);
    }
    if (v && v.profile_deviation_max_in !== null && v.profile_deviation_max_in !== undefined) {
      reasons.appendChild(el("p", { text: `Max profile deviation ${fmtNum(v.profile_deviation_max_in)} in` }));
    }
    (v ? v.checks : []).forEach((c) => {
      const badge = el("span");
      setBadge(badge, c.status, STATUS_CLASS[c.status] || "badge-neutral");
      const hasDetails = (c.findings && c.findings.length) || (c.assumptions && c.assumptions.length);
      const row = el("tr", { class: "check-row" }, [
        el("td", { class: "caret", text: hasDetails ? "+" : "" }),
        el("td", null, [badge]),
        el("td", null, [document.createTextNode(c.title || c.id), c.blocks_release === false ? el("div", { class: "hint", text: "non-blocking" }) : el("span")]),
        el("td", { text: c.summary || "" }),
      ]);
      tbody.appendChild(row);
      if (hasDetails) {
        const ul = el("ul", { class: "findings" });
        (c.findings || []).forEach((f) => ul.appendChild(el("li", null, [
          el("span", { class: `sev ${f.severity || "error"}`, text: f.severity || "error" }),
          el("span", { class: "blk", text: f.block || "-" }),
          document.createTextNode(f.message || ""),
        ])));
        (c.assumptions || []).forEach((a) => ul.appendChild(el("li", null, [el("span", { class: "sev info", text: "assumed" }), document.createTextNode(a)])));
        const det = el("tr", { class: "findings-row", hidden: "" }, [el("td", { colspan: "4" }, [ul])]);
        tbody.appendChild(det);
        row.addEventListener("click", () => { det.hidden = !det.hidden; $(".caret", row).textContent = det.hidden ? "+" : "-"; });
      }
    });
    if (!v) tbody.appendChild(el("tr", null, [el("td", { colspan: "4", class: "hint", text: "No verification report." })]));

    // Backplot
    const bp = $("#backplot");
    bp.innerHTML = v && v.backplot_svg ? v.backplot_svg : '<span class="hint">No backplot available.</span>';

    // Requirements
    const m = r.manifest || null;
    $("#edit-manifest").hidden = !m;
    const mh = $("#manifest-head");
    mh.innerHTML = "";
    if (m) {
      [["Part", m.part_name], ["Drawing", m.drawing_ref], ["Rev", m.revision], ["Unit", m.unit], ["Material", [m.material, m.material_condition].filter(Boolean).join(", ")],
        ["Stock dia", m.stock_diameter ? fmtNum(m.stock_diameter.value) : ""], ["Overall length", m.overall_length ? fmtNum(m.overall_length.value) : ""], ["General tol", m.general_tolerance],
        ["Checked by", m.review ? `${m.review.by} (${fmtDate(m.review.at)})` : ""],
        ["Changed while checking", ((r.confirmation && r.confirmation.changes) || [])
          .map((c) => `${c.label}: ${shownChange(c.from)} to ${shownChange(c.to)}`).join("; ")]]
        .filter(([, val]) => val)
        .forEach(([k, val]) => mh.appendChild(el("span", null, [el("b", { text: k + ":" }), document.createTextNode(val)])));
    }
    const ftb = $("#features-table tbody");
    ftb.innerHTML = "";
    (m ? m.features : []).forEach((f) => {
      const notes = [].concat(f.notes || [], (f.open_questions || []).map((q) => "? " + q));
      if (f.angle_deg) notes.unshift(`angle ${fmtNum(f.angle_deg.value, 2)} deg`);
      if (f.diameter_end) notes.unshift(`dia end ${fmtNum(f.diameter_end.value)}`);
      if (f.radius) notes.unshift(`radius ${fmtNum(f.radius.value)}`);
      if (f.depth) notes.unshift(`depth ${fmtNum(f.depth.value)}`);
      if (f.count) notes.unshift(`count ${f.count}`);
      if (f.surface_finish) notes.unshift(`finish ${f.surface_finish}`);
      ftb.appendChild(el("tr", null, [
        el("td", { class: "mono", text: f.id }), el("td", { text: f.kind }), el("td", { text: f.description || "" }),
        dimCell(f.z_start), dimCell(f.z_end), dimCell(f.diameter), dimCell(f.length), el("td", { class: "hint", text: notes.join("; ") }),
      ]));
    });
    if (!m || !m.features.length) ftb.appendChild(el("tr", null, [el("td", { colspan: "8", class: "hint", text: "No requirements manifest." })]));

    // Plan
    const p = r.plan || null;
    const ph = $("#plan-head");
    ph.innerHTML = "";
    if (p) {
      [["Machine", p.machine_id], ["Setup", p.setup_id], ["Stock protrusion", fmtNum(p.stock_protrusion_front)],
        ["Unfulfilled", (p.unfulfilled_feature_ids || []).join(", ")], ["Assumptions", (p.assumptions || []).join("; ")]]
        .filter(([, val]) => val)
        .forEach(([k, val]) => ph.appendChild(el("span", null, [el("b", { text: k + ":" }), document.createTextNode(val)])));
      if (p.rationale) ph.appendChild(el("div", { class: "hint", text: p.rationale }));
    }
    const otb = $("#ops-table tbody");
    otb.innerHTML = "";
    (p ? p.operations : []).forEach((op) => {
      otb.appendChild(el("tr", null, [
        el("td", { class: "mono", text: op.id }), el("td", { text: op.kind }), el("td", { class: "mono", text: op.tool_id }),
        el("td", null, [document.createTextNode(op.description || ""), op.justification ? el("div", { class: "hint", text: op.justification }) : el("span")]),
        el("td", { class: "mono", text: (op.feature_ids || []).join(", ") }),
        el("td", { class: "mono", text: fmtNum(op.rpm, 0) }), el("td", { class: "mono", text: fmtNum(op.feed_ipr) }),
        el("td", { class: "mono", text: fmtNum(op.z) }), el("td", { class: "mono", text: fmtNum(op.x_dia) }),
      ]));
    });
    if (!p || !p.operations.length) otb.appendChild(el("tr", null, [el("td", { colspan: "9", class: "hint", text: "No operation plan." })]));

    panel.hidden = false;
    window.studio.render(job);
  }

  function initResultPanel() {
    $$("#result-tabs button").forEach((b) => b.addEventListener("click", () => {
      $$("#result-tabs button").forEach((x) => x.classList.toggle("active", x === b));
      $$("#result-panel .tab-panel").forEach((p) => { p.hidden = p.dataset.tab !== b.dataset.tab; });
    }));
    $("#copy-nc").addEventListener("click", async () => {
      try { const nc = await api(`/jobs/${state.jobId}/nc`); await navigator.clipboard.writeText(nc); $("#copy-nc").textContent = "Copied"; }
      catch (_) { $("#copy-nc").textContent = "Copy failed"; }
      setTimeout(() => { $("#copy-nc").textContent = "Copy"; }, 1500);
    });
    $("#download-nc").addEventListener("click", async () => {
      let nc;
      try { nc = await api(`/jobs/${state.jobId}/nc`); } catch (error) { $('#nc-info').textContent = error.message; return; }
      const blob = new Blob([nc], { type: "text/plain" });
      const url = URL.createObjectURL(blob);
      const a = el("a", { href: url, download: `${state.jobId}.nc` });
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    $("#submit-answers").addEventListener("click", () => postAnswers(false));
    $("#proceed-defaults").addEventListener("click", () => postAnswers(true));
    $("#question-list").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); postAnswers(false); } });
  }

  // ------------------------------------------------------------------ boot
  async function boot() {
    initTheme();
    initForm();
    initManualPanel();
    initResultPanel();
    window.studio.init(refreshStatus, loadConfig);
    window.confirmStep.init(refreshStatus);
    await loadConfig();
    await loadJobList();
    state.listTimer = setInterval(loadJobList, 8000);
    const hashId = location.hash.replace(/^#/, "");
    if (hashId) selectJob(hashId);
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
