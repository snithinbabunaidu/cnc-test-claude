/* Offline setup, evidence review and 3D playback. No CDN or external scripts. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  let job = null, refresh = null, configRefresh = null, downloadTimer = null;
  async function api(path, method = 'GET', body) {
    const response = await fetch('/api' + path, {method, headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined});
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(typeof error.detail === 'string' ? error.detail : JSON.stringify(error.detail || response.statusText));
    }
    return response.json();
  }
  function settings() {
    return {provider: $('ai-provider').value, model: $('ai-model').value.trim(), reviewer_model: $('ai-reviewer').value.trim(), planner: $('ai-planner').value};
  }
  async function checkLocal() {
    $('ai-status').textContent = 'Checking local model service…';
    const status = await api('/local-model');
    $('local-models').replaceChildren(...Array.from(new Set([...status.models, 'qwen3-vl:2b-instruct', 'qwen3-vl:4b-instruct', 'qwen3-vl:8b-instruct'])).map(name => {
      const option = document.createElement('option'); option.value = name; return option;
    }));
    $('ai-status').textContent = status.connected
      ? 'Ollama connected. Installed models: ' + (status.models.join(', ') || 'none — download a vision model.')
      : status.error;
  }
  async function pollDownload() {
    try {
      const state = await api('/local-model/download');
      $('ai-status').textContent = state.error || state.status;
      $('ai-download').disabled = state.running;
      $('ai-progress').hidden = !state.running;
      if (state.total) {
        $('ai-progress').value = state.completed / state.total * 100;
        $('ai-status').textContent += ' · ' + Math.round(state.completed / state.total * 100) + '%';
      }
      if (state.running && !downloadTimer) downloadTimer = setInterval(pollDownload, 1800);
      if (!state.running && downloadTimer) { clearInterval(downloadTimer); downloadTimer = null; }
    } catch (error) { $('ai-status').textContent = error.message; }
  }
  async function machineDetails() {
    try {
      const m = await api('/machines/' + encodeURIComponent($('machine-select').value));
      $('setup-select').replaceChildren(...Object.entries(m.setups).map(([id, setup]) => {
        const option = document.createElement('option'); option.value = id; option.textContent = setup.description || id; return option;
      }));
      $('machine-details').textContent = JSON.stringify({machine: m.display_name, verified: m.verified, scope: m.program_scope,
        spindle_max_rpm: m.spindle_max_rpm, rapid_mode: m.rapid_mode, coolant_on_m: m.coolant_on_m,
        tool_code_format: m.tool_code_format, setups: m.setups}, null, 2);
    } catch (error) { $('machine-details').textContent = error.message; }
  }
  function paragraph(parent, text, className = '') {
    const p = document.createElement('p'); p.textContent = text; p.className = className; parent.appendChild(p);
  }
  function findings(parent, title, review) {
    paragraph(parent, title + ': ' + (review ? (review.summary || review.one_line_verdict || '') : 'Not run'), 'review-heading');
    for (const item of review?.findings || []) paragraph(parent, `${item.severity.toUpperCase()} ${item.block || ''} · ${item.message}`, 'finding-' + item.severity);
  }

  class Playback {
    constructor() {
      this.canvas = $('sim-canvas'); this.ctx = this.canvas.getContext('2d');
      this.data = null; this.position = 0; this.timer = null; this.yaw = -.35; this.pitch = .45; this.zoom = 1;
      let pointer = null;
      this.canvas.addEventListener('pointerdown', e => {pointer = [e.clientX, e.clientY]; this.canvas.setPointerCapture(e.pointerId);});
      this.canvas.addEventListener('pointermove', e => {
        if (!pointer) return;
        this.yaw += (e.clientX - pointer[0]) * .008; this.pitch += (e.clientY - pointer[1]) * .008;
        pointer = [e.clientX, e.clientY]; this.draw();
      });
      this.canvas.addEventListener('pointerup', () => {pointer = null;});
      this.canvas.addEventListener('pointercancel', () => {pointer = null;});
      this.canvas.addEventListener('wheel', e => {e.preventDefault(); this.zoom = Math.max(.3, Math.min(6, this.zoom * Math.exp(-e.deltaY * .001))); this.draw();}, {passive: false});
      new ResizeObserver(() => this.draw()).observe(this.canvas);
      $('sim-slider').addEventListener('input', e => {this.pause(); this.seek(Number(e.target.value));});
      $('sim-start').onclick = () => {this.pause(); this.seek(0);};
      $('sim-end').onclick = () => {this.pause(); this.seek(this.data?.moves.length || 0);};
      $('sim-prev').onclick = () => {this.pause(); this.seek(this.position - 1);};
      $('sim-next').onclick = () => {this.pause(); this.seek(this.position + 1);};
      $('sim-play').onclick = () => {
        if (this.timer) return this.pause();
        if (!this.data?.moves.length) return;
        if (this.position === this.data.moves.length) this.seek(0);
        $('sim-play').textContent = 'Pause';
        this.timer = setInterval(() => {this.seek(this.position + 1); if (this.position === this.data.moves.length) this.pause();}, 1000 / Number($('sim-speed').value));
      };
      $('sim-speed').onchange = () => this.pause();
      $('sim-contact').onclick = () => {
        this.pause();
        const indices = this.data?.moves.map((m, i) => m.collision ? i + 1 : -1).filter(i => i >= 0) || [];
        if (indices.length) this.seek(indices.find(i => i > this.position) || indices[0]);
      };
      $('sim-reset').onclick = () => {this.yaw = -.35; this.pitch = .45; this.zoom = 1; this.draw();};
    }
    pause() {clearInterval(this.timer); this.timer = null; $('sim-play').textContent = 'Play';}
    load(data) {
      this.pause(); this.data = data; this.position = 0;
      $('sim-scope').textContent = data?.scope || 'No simulation available for this job.';
      $('sim-slider').max = data?.moves.length || 0;
      this.fit = data ? [...data.bounds] : null;
      if (data) for (const m of data.moves) for (const part of data.tools[String(m.tool)] || []) for (const [dz,dr] of part.points) {
        this.fit[0] = Math.min(this.fit[0], m.end[0] + dz);
        this.fit[1] = Math.max(this.fit[1], m.end[0] + dz);
        this.fit[2] = Math.max(this.fit[2], Math.abs(m.end[1] + dr));
      }
      $('sim-contact').disabled = !data?.moves.some(m => m.collision);
      this.seek(0);
    }
    seek(position) {
      this.position = Math.max(0, Math.min(this.data?.moves.length || 0, position));
      $('sim-slider').value = this.position;
      const move = this.data?.moves[this.position - 1];
      $('sim-position').textContent = move ? `${this.position}/${this.data.moves.length} · ${move.block} · ${move.kind} · X ${(move.end[1] * 2).toFixed(4)} · Z ${move.end[0].toFixed(4)} in` + (move.collision ? ` · CONTACT: ${move.collision_part}` : '') : 'Initial stock — before the first motion';
      $('sim-position').classList.toggle('finding-error', !!move?.collision);
      $('sim-code').textContent = move ? move.code + (move.notes.length ? '\n' + move.notes.join('\n') : '') : 'Select Play or step through the motions.';
      this.draw();
    }
    draw() {
      const rect = this.canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const dpr = window.devicePixelRatio || 1;
      this.canvas.width = rect.width * dpr; this.canvas.height = rect.height * dpr;
      const ctx = this.ctx; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const w = rect.width, h = rect.height;
      ctx.fillStyle = '#101b2b'; ctx.fillRect(0, 0, w, h);
      ctx.strokeStyle = '#203047'; ctx.lineWidth = .6;
      for (let x = 0; x < w; x += 40) {ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();}
      for (let y = 0; y < h; y += 40) {ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();}
      if (!this.data) {ctx.fillStyle = '#cbd5e1'; ctx.fillText('Run a job to view simulated stock.', 30, 40); return;}
      const [min, max, radius] = this.fit, center = (min + max) / 2;
      const scale = Math.min(w / (max - min + .3), h / (2 * radius + .3)) * .8 * this.zoom;
      const cy = Math.cos(this.yaw), sy = Math.sin(this.yaw), cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
      const project = ([x, y, z]) => {
        x -= center;
        const a = x * cy + z * sy, b = -x * sy + z * cy;
        return [w / 2 + a * scale, h / 2 - (y * cp - b * sp) * scale, y * sp + b * cp];
      };
      const faces = [];
      const face = (points, color) => {
        const projected = points.map(project);
        faces.push({points: projected, z: projected.reduce((sum, p) => sum + p[2], 0) / projected.length, color});
      };
      const move = this.data.moves[this.position - 1];
      const rings = this.data.stocks[move ? move.stock : this.data.initial] || [];
      const sides = 28;
      for (const ring of rings) {
        for (let j = 0; j < ring.length - 1; j++) {
          const [a, b] = [ring[j], ring[j + 1]];
          if (a[1] < 1e-8 && b[1] < 1e-8) continue;
          for (let i = 0; i < sides; i++) {
            const t = i * Math.PI * 2 / sides, u = (i + 1) * Math.PI * 2 / sides;
            const light = 42 + 12 * Math.cos(t - .8);
            face([[a[0], a[1]*Math.cos(t), a[1]*Math.sin(t)], [b[0], b[1]*Math.cos(t), b[1]*Math.sin(t)],
              [b[0], b[1]*Math.cos(u), b[1]*Math.sin(u)], [a[0], a[1]*Math.cos(u), a[1]*Math.sin(u)]], `hsl(209 48% ${light}%)`);
          }
        }
      }
      if (move) for (const part of this.data.tools[String(move.tool)] || []) {
        const points = part.points.map(([z, r]) => [z + move.end[0], r + move.end[1]]);
        const thick = part.cutting ? .035 : .12;
        const color = move.collision ? '#ed665d' : part.cutting ? '#e4b968' : '#8292a5';
        face(points.map(([z,r]) => [z,r,thick]), color);
        face(points.map(([z,r]) => [z,r,-thick]), color);
        for (let i = 0; i < points.length; i++) {
          const a = points[i], b = points[(i+1)%points.length];
          face([[...a,thick], [...b,thick], [...b,-thick], [...a,-thick]], color);
        }
      }
      faces.sort((a,b) => a.z-b.z);
      for (const f of faces) {
        ctx.beginPath(); f.points.forEach((p,i) => i ? ctx.lineTo(p[0],p[1]) : ctx.moveTo(p[0],p[1])); ctx.closePath();
        ctx.fillStyle = f.color; ctx.fill();
      }
      const line = (points, color, dash=[]) => {
        ctx.beginPath(); points.map(project).forEach((p,i) => i ? ctx.lineTo(p[0],p[1]) : ctx.moveTo(p[0],p[1]));
        ctx.strokeStyle = color; ctx.lineWidth = 1.2; ctx.setLineDash(dash); ctx.stroke(); ctx.setLineDash([]);
      };
      line([[min,0,0],[max,0,0]], '#72849b', [6,6]);
      line(this.data.target.map(([z,r]) => [z,r,0]), '#5eead4', [4,4]);
      if (move) {
        const [x,y] = project([move.end[0],move.end[1],0]);
        ctx.beginPath(); ctx.arc(x,y,5,0,2*Math.PI); ctx.fillStyle = move.collision ? '#ff6b6b' : '#f8d69a'; ctx.fill();
      }
      ctx.fillStyle = '#cbd5e1'; ctx.font = '12px Segoe UI';
      ctx.fillText('HEAD1 · revolved stock · inches', 20, 24);
      ctx.fillText('Display mesh tolerance 0.0005 in · verification uses original geometry', 20, h - 18);
    }
  }
  let playback;
  window.studio = {
    init(onRefresh, onConfigRefresh) {
      refresh = onRefresh; configRefresh = onConfigRefresh; playback = new Playback();
      $('ai-check').onclick = () => checkLocal().catch(e => {$('ai-status').textContent = e.message;});
      $('ai-save').onclick = async () => {
        try {await api('/settings', 'PUT', settings()); await configRefresh(); $('ai-status').textContent = 'Settings saved. They apply to new jobs.';}
        catch (e) {$('ai-status').textContent = e.message;}
      };
      $('ai-download').onclick = async () => {
        try {await api('/local-model/download', 'POST', settings()); await pollDownload();}
        catch (e) {$('ai-status').textContent = e.message;}
      };
      $('machine-select').addEventListener('change', machineDetails);
      $('approve-job').onclick = async () => {
        if (!job) return;
        try {
          await api(`/jobs/${job.id}/approve`, 'POST', {reviewer: $('reviewer-name').value, nc_sha256: job.result.verification.nc_sha256,
            acknowledgements: Array.from(document.querySelectorAll('.review-ack:checked')).map(n => n.value)});
          await refresh();
        } catch (e) {$('approval-status').textContent = e.message;}
      };
    },
    config(c) {
      const s = c.settings;
      $('ai-provider').value = s.provider; $('ai-model').value = s.model; $('ai-reviewer').value = s.reviewer_model; $('ai-planner').value = s.planner;
      machineDetails();
    },
    reset() {playback?.pause();},
    render(next) {
      const changed = job?.id !== next.id;
      job = next;
      const r = job.result || {};
      $('review-setup').textContent = JSON.stringify(r.machine_snapshot || {}, null, 2);
      if (changed || playback.data !== r.verification?.simulation) playback.load(r.verification?.simulation);
      if (changed) document.querySelectorAll('.review-ack').forEach(n => {n.checked = false;});
      $('drawing-links').replaceChildren();
      for (const name of job.files) {
        const a = document.createElement('a'); a.textContent = name; a.target = '_blank'; a.rel = 'noopener';
        a.href = `/api/jobs/${job.id}/inputs/${encodeURIComponent(name)}`; $('drawing-links').appendChild(a);
      }
      $('ai-findings').replaceChildren();
      if (!r.ai_required) paragraph($('ai-findings'), 'Manual mode: AI reviews were not requested. Deterministic checks still apply.');
      findings($('ai-findings'), 'Drawing extraction review', r.extraction_review);
      findings($('ai-findings'), 'Final NC review', r.critique);
      $('reference-report').replaceChildren();
      const reference = r.reference_verification;
      if (reference) {
        paragraph($('reference-report'), `Generated: ${r.verification.verdict || r.verification.release} · Reference: ${reference.verdict || reference.release}`.replace(/NO_GO/g, 'NO-GO'));
        paragraph($('reference-report'), 'Reference audit begins with an unknown machine position. Generated code assumes the configured reference position. These are not identical starting conditions.', 'hint');
        for (const check of reference.checks) paragraph($('reference-report'), `${check.status} · ${check.title}: ${check.summary}`);
      } else paragraph($('reference-report'), 'No reference program supplied. Attach one .nc file alongside the drawing to audit both.');
      $('approve-job').disabled = r.release !== 'PASS' || !!r.approval;
      $('approval-status').textContent = r.approval ? `Reviewed by ${r.approval.reviewer} · ${new Date(r.approval.at).toLocaleString()} · exact NC ${r.approval.nc_sha256.slice(0,12)}`
        : r.release === 'PASS' ? 'Go for a supervised first part within the stated model. Complete the review above to enable NC export.'
        : r.verification?.verdict === 'QUESTION' ? 'Approval is locked until the open questions under Verification are answered. A diagnostic bundle remains available.'
        : 'Approval is blocked. See Verification for the reasons; a diagnostic bundle remains available.';
      $('bundle-link').href = `/api/jobs/${job.id}/bundle`;
      $('setup-sheet').hidden = !r.nc_text;
      $('sheet-open').href = `/api/jobs/${job.id}/setup-sheet`;
      $('sheet-save').href = `/api/jobs/${job.id}/setup-sheet?download=true`;
    }
  };
})();
