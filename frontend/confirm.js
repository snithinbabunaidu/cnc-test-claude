/* The confirm step: each value next to the drawing; a person agrees, corrects it, or leaves it open. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const SOURCES = {
    drawing: 'read from the drawing', cad: 'taken from CAD', user: 'typed', assumed: 'assumed by the program',
    reference_nc: 'taken from the reference program', confirmed: 'confirmed earlier',
  };
  let refresh = null, jobId = null, request = null, rows = [], material = null, selected = null, page = 0;

  function node(tag, attrs = {}, children = []) {
    const element = document.createElement(tag);
    for (const [name, value] of Object.entries(attrs)) {
      if (name === 'class') element.className = value;
      else if (name === 'text') element.textContent = value;
      else element.setAttribute(name, value);
    }
    element.append(...children);
    return element;
  }
  const short = value => String(Math.round(value * 1e6) / 1e6);
  const number = input => (input.value.trim() === '' ? NaN : Number(input.value));

  // A row is one thing to confirm. `accepted` rows were typed or confirmed before and stay so unless edited.
  // A number left as shown is the original one, which may have more decimals than the box shows.
  const untouched = f => Math.abs(number(f.input) - Number(f.shown)) < 1e-9;
  const entered = f => (untouched(f) ? f.was : number(f.input));
  const changed = row => row.fields.some(f => (typeof f.was === 'number' ? !untouched(f)
    : f.input.value.trim() !== f.was));
  const valid = row => row.fields.every(f => typeof f.was !== 'number'
    || (Number.isFinite(number(f.input)) && (f.name === 'value' || number(f.input) >= 0)));

  function setDone(row, done) {
    row.done = done;
    row.element.classList.toggle('done', done);
    row.button.textContent = done ? '✓ Confirmed' : 'Confirm';
    row.button.setAttribute('aria-pressed', String(done));
    row.button.disabled = done && row.accepted && !changed(row);
  }

  function confirmRow(row) {
    if (!valid(row)) {
      row.problem.textContent = 'Enter numbers; tolerances without a sign.';
      row.problem.hidden = false;
      return false;
    }
    row.problem.hidden = true;
    setDone(row, true);
    progress();
    return true;
  }

  const hasText = () => request.pages.some(p => p.numbers.length);

  // Printed numbers equal to the row's value or one of its limits, as typed now. Zero is the datum.
  function marksFor(row) {
    if (!row.item) return [];
    const [value, plus, minus] = row.fields.map(f => number(f.input));
    if (![value, plus, minus].every(Number.isFinite)) return [];
    const wanted = [value, value + plus, value - minus].filter(v => Math.abs(v) > 1e-6);
    const hits = request.pages.flatMap((p, index) => p.numbers
      .filter(n => wanted.some(v => Math.abs(n.value - v) <= 1e-6))
      .map(n => ({page: index, box: n.box, pair: n.pair})));
    // the middle of a pair of limits counts only when the value is printed nowhere on its own
    const plain = hits.filter(hit => !hit.pair);
    return plain.length ? plain : hits;
  }

  // The texts of the DXF dimensions that state the row's value or one of its limits, as typed now.
  function dxfFor(row) {
    const [value, plus, minus] = row.fields.map(f => number(f.input));
    const wanted = [value, value + plus, value - minus].filter(v => Math.abs(v) > 1e-6);
    const found = row.item.dxf.filter(d => d.values.some(v => wanted.some(w => Math.abs(v - w) <= 1e-6)));
    return [...new Set(found.map(d => d.text))];
  }

  function addRow(parent, label, fields, accepted, meta, item) {
    const row = {label, fields, accepted, item, done: false};
    row.button = node('button', {type: 'button'});
    row.meta = node('div', {class: 'hint'});
    row.problem = node('div', {class: 'error-text'});
    row.problem.hidden = true;
    const inputs = node('div', {class: 'confirm-values'});
    for (const field of fields) {
      field.input = node('input', {type: 'text', 'aria-label': `${label} ${field.name}`, class: field.wide ? 'wide' : ''});
      field.shown = typeof field.was === 'number' ? short(field.was) : field.was;
      field.input.value = field.shown;
      field.input.addEventListener('input', () => {
        setDone(row, row.accepted && !changed(row));
        row.meta.textContent = meta(row);
        if (selected === row) drawMarks();
        progress();
      });
      if (field.sign) inputs.append(node('span', {class: 'hint', text: field.sign}));
      inputs.append(field.input);
    }
    inputs.append(row.button);
    row.element = node('div', {class: 'confirm-row'}, [node('div', {class: 'confirm-label', text: label}), inputs,
      row.meta, row.problem]);
    row.element.addEventListener('focusin', () => select(row));
    row.element.addEventListener('click', () => select(row));
    row.button.addEventListener('click', () => {
      if (row.done) { setDone(row, false); progress(); } else confirmRow(row);
    });
    row.meta.textContent = meta(row);
    setDone(row, accepted);
    parent.append(row.element);
    return row;
  }

  const unitOf = item => (item.name === 'angle deg' ? 'degrees' : item.unit);

  function describe(item) {
    return row => {
      const [value, plus, minus] = row.fields.map(f => number(f.input));
      const parts = [];
      const digits = item.unit === 'mm' ? 3 : 4;
      if ([value, plus, minus].every(Number.isFinite) && (plus || minus)) {
        parts.push(`limits ${(value - minus).toFixed(digits)} to ${(value + plus).toFixed(digits)} ${unitOf(item)}`);
      }
      parts.push(SOURCES[item.source] || item.source);
      if (item.confidence < 1) parts.push(`reader confidence ${Math.round(item.confidence * 100)}%`);
      if (hasText()) {
        parts.push(marksFor(row).length ? 'marked on the drawing' : 'not printed as it stands: check it yourself');
      }
      if (item.dxf) {
        const stated = dxfFor(row);
        parts.push(stated.length ? `in the DXF: ${stated.join(', ')}` : 'not in the DXF as it stands: check it yourself');
      }
      if (item.note) parts.push(item.note);
      return parts.join(' · ');
    };
  }

  function build(id, data) {
    jobId = id; request = data; rows = []; selected = null; page = 0;
    const list = $('confirm-items');
    list.replaceChildren();
    const itemRow = (parent, item, label) => {
      const row = addRow(parent, label, [
        {name: 'value', was: item.value},
        {name: 'plus', was: item.plus, sign: '+'},
        {name: 'minus', was: item.minus, sign: '−'},
      ], !item.open, describe(item), item);
      row.title = item.label;
      row.fields.forEach(f => f.input.setAttribute('aria-label', `${item.label} ${f.name}`));
      rows.push(row);
    };
    const overall = data.items.filter(i => !i.key.startsWith('features.'));
    if (overall.length) list.append(node('h4', {text: 'Whole part'}));
    overall.forEach(item => itemRow(list, item, `${item.name[0].toUpperCase()}${item.name.slice(1)} (${item.unit})`));
    data.features.forEach((feature, index) => {
      const items = data.items.filter(i => i.key.startsWith(`features.${index}.`));
      const heading = [feature.id, feature.kind.replace(/_/g, ' '), feature.description].filter(Boolean).join(' · ');
      list.append(node('h4', {text: heading}));
      if (!items.length) {
        list.append(node('p', {class: 'hint', text: feature.datum_only ? 'At the datum (Z0): nothing to confirm.'
          : 'No dimensions listed for this feature.'}));
      }
      items.forEach(item => itemRow(list, item, `${item.name.replace('angle deg', 'angle')} (${unitOf(item)})`));
    });
    list.append(node('h4', {text: 'Title block'}));
    material = addRow(list, 'Material and condition', [
      {name: 'material', was: data.material.material, wide: true},
      {name: 'condition', was: data.material.condition, wide: true},
    ], !data.material.open, () => 'as written on the drawing or in your notes');
    material.title = 'material';

    $('confirm-warnings').replaceChildren(...data.warnings.map(text => node('li', {text})));
    $('confirm-warning-box').hidden = !data.warnings.length;
    $('confirm-complete').checked = !data.complete_open;
    $('confirm-error').hidden = true;
    $('confirm-drawing').hidden = !data.pages.length;
    $('confirm-layout').classList.toggle('no-drawing', !data.pages.length);
    $('confirm-pages').replaceChildren(...data.pages.map((p, i) => {
      const button = node('button', {type: 'button', text: `Page ${i + 1}`, title: `${p.file}, page ${p.page}`});
      button.addEventListener('click', () => showPage(i));
      return button;
    }));
    $('confirm-pages').hidden = data.pages.length < 2;
    zoom(false);
    if (data.pages.length) showPage(0);
    progress();
  }

  function showPage(index) {
    page = index;
    $('confirm-image').src = `/api/jobs/${encodeURIComponent(jobId)}/pages/${request.pages[index].image}`;
    Array.from($('confirm-pages').children).forEach((b, i) => b.classList.toggle('active', i === index));
    drawMarks();
  }

  function drawMarks() {
    const layer = $('confirm-marks');
    layer.replaceChildren();
    const found = selected ? marksFor(selected) : [];
    for (const mark of found.filter(m => m.page === page)) {
      const [x0, y0, x1, y1] = mark.box;
      const box = node('div', {class: 'confirm-mark'});
      Object.assign(box.style, {left: `${(x0 - .004) * 100}%`, top: `${(y0 - .006) * 100}%`,
        width: `${(x1 - x0 + .008) * 100}%`, height: `${(y1 - y0 + .012) * 100}%`});
      layer.append(box);
    }
    let note = '';
    if (request && !hasText()) note = 'This drawing has no text to mark: check each value by eye.';
    else if (selected?.item) {
      note = found.length ? `${selected.title}: ${found.length} printed match(es)`
        : `${selected.title}: no printed number equals it`;
    }
    $('confirm-mark-note').textContent = note;
    reveal();
  }

  function reveal() {  // keep the first mark in view when zoomed in
    const view = $('confirm-view'), box = $('confirm-marks').firstElementChild;
    if (!box) return;
    view.scrollTo({left: box.offsetLeft + box.offsetWidth / 2 - view.clientWidth / 2,
      top: box.offsetTop + box.offsetHeight / 2 - view.clientHeight / 2});
  }

  function select(row) {
    if (selected === row) return;
    selected?.element.classList.remove('selected');
    selected = row;
    row.element.classList.add('selected');
    const marks = marksFor(row);
    if (marks.length && !marks.some(m => m.page === page)) showPage(marks[0].page);
    else if (request.pages.length) drawMarks();
  }

  function zoom(on) {
    $('confirm-sheet').classList.toggle('zoomed', on);
    $('confirm-zoom').textContent = on ? 'Fit page' : 'Zoom in';
    reveal();
  }

  function progress() {
    if (!material) return;
    const done = rows.filter(r => r.done).length;
    const open = [done < rows.length ? `${rows.length - done} value(s)` : '', material.done ? '' : 'the material',
      $('confirm-complete').checked ? '' : 'completeness'].filter(Boolean);
    $('confirm-progress').textContent = `${done} of ${rows.length} values confirmed. `
      + (open.length ? `Still open: ${open.join(', ')}. Open items end in a Question.` : 'Everything is confirmed.');
  }

  async function submit(skip) {
    const error = $('confirm-error');
    const fail = text => { error.textContent = text; error.hidden = false; };
    error.hidden = true;
    let body = {skip: true};
    if (!skip) {
      const unsaved = rows.concat(material).filter(r => !r.done && changed(r));
      if (unsaved.length) return fail(`Changed but not confirmed: ${unsaved.map(r => r.title).join(', ')}.`);
      const values = {};
      for (const row of rows) {
        if (!row.done || (row.accepted && !changed(row))) continue;
        const [value, plus, minus] = row.fields.map(entered);
        values[row.item.key] = {value, plus, minus};
      }
      const reviewer = $('confirm-name').value.trim();
      body = {reviewer, values, material_confirmed: material.done, complete: $('confirm-complete').checked};
      if (changed(material)) {
        body.material = material.fields[0].input.value.trim();
        body.material_condition = material.fields[1].input.value.trim();
      }
      if ((Object.keys(values).length || body.material_confirmed || body.complete) && !reviewer) {
        $('confirm-name').focus();
        return fail('Enter your name to confirm values.');
      }
    }
    const buttons = [$('confirm-submit'), $('confirm-skip')];
    buttons.forEach(b => { b.disabled = true; });
    try {
      const response = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/confirm`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
      if (!response.ok) {
        const detail = (await response.json().catch(() => ({}))).detail;
        throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail || response.statusText));
      }
      $('confirm-card').hidden = true;
      setTimeout(refresh, 300);
    } catch (problem) {
      fail(problem.message);
    } finally {
      buttons.forEach(b => { b.disabled = false; });
    }
  }

  window.confirmStep = {
    init(onRefresh) {
      refresh = onRefresh;
      $('confirm-submit').addEventListener('click', () => submit(false));
      $('confirm-skip').addEventListener('click', () => submit(true));
      $('confirm-zoom').addEventListener('click', () => zoom(!$('confirm-sheet').classList.contains('zoomed')));
      $('confirm-complete').addEventListener('change', progress);
      $('confirm-image').addEventListener('load', reveal);
      // Enter confirms the row and moves to the next open one, so a drawing can be checked from the keyboard.
      $('confirm-items').addEventListener('keydown', event => {
        if (event.key !== 'Enter' || event.target.tagName !== 'INPUT') return;
        event.preventDefault();
        const all = rows.concat(material);
        const index = all.findIndex(r => r.element.contains(event.target));
        if (index < 0 || !confirmRow(all[index])) return;
        const next = all.slice(index + 1).concat(all.slice(0, index)).find(r => !r.done);
        (next ? next.fields[0].input : $('confirm-complete')).focus();
      });
    },
    // The card is built once per job and kept, so looking at another job does not lose the work.
    render(job) {
      const waiting = job.status === 'waiting_for_confirmation' && job.confirm_request;
      const card = $('confirm-card');
      if (!waiting) { card.hidden = true; return; }
      const fresh = jobId !== job.id;
      if (fresh) build(job.id, job.confirm_request);
      const appeared = card.hidden;
      card.hidden = false;
      if (appeared) card.scrollIntoView({block: 'start'});
    },
    reset() { $('confirm-card').hidden = true; },
  };
})();
