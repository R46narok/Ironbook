'use strict';
/* Hybrd front end: hash-routed single page app, no build step. */

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const view = $('#view');
const topbar = $('#topbar');
const DRAFT_KEY = 'ironbook.draft.v1';
const REST_KEY = 'ironbook.rest.v1';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtNum = (n) => (n == null ? '' : Number.isInteger(+n) ? String(+n) : String(+(+n).toFixed(2)));
const fmtKg = (n) => (n >= 10000 ? `${(n / 1000).toFixed(1)} t` : `${Math.round(n).toLocaleString()} kg`);
const fmtDur = (min) => (min == null ? '–' : min >= 60 ? `${Math.floor(min / 60)}h ${min % 60}m` : `${min}m`);
const fmtSec = (s) => { s = Math.max(0, Math.round(s)); const m = Math.floor(s / 60); return `${m}:${String(s % 60).padStart(2, '0')}`; };
const fmtDate = (iso, opts = { weekday: 'short', day: 'numeric', month: 'short' }) => new Date(iso).toLocaleDateString(undefined, opts);
const fmtTime = (iso) => new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
const initials = (name) => name.replace(/\(.*?\)/g, '').trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join('').toUpperCase();
const nowIso = () => new Date().toISOString();
const avatar = (name, mg) => `<div class="avatar m-${esc((mg || '').replace(/\s+/g, '-'))}">${esc(initials(name))}</div>`;
const SET_TYPES = ['normal', 'warmup', 'drop', 'failure'];
const setLabel = (type, n) => ({ warmup: 'W', drop: 'D', failure: 'F' }[type] || String(n));

function parseDuration(v) {
  v = String(v ?? '').trim();
  if (!v) return null;
  if (v.includes(':')) { const [m, s] = v.split(':'); return (parseInt(m, 10) || 0) * 60 + (parseInt(s, 10) || 0); }
  const n = parseInt(v, 10);
  return Number.isNaN(n) ? null : n;
}
function e1rm(w, r) { if (!w || !r) return 0; return r === 1 ? w : w * (1 + r / 30); }

/* GET responses are cached in memory: a screen renders instantly from the cache, the request is
   re-sent in the background, and the screen quietly re-renders only if the data changed.
   Any write clears the cache. */
const apiCache = new Map();
async function api(path, opts = {}) {
  const method = (opts.method || 'GET').toUpperCase();
  if (method !== 'GET') { const r = await fetchJson(path, opts); apiCache.clear(); return r; }
  const hit = apiCache.get(path);
  const fresh = fetchJson(path).then((data) => {
    const json = JSON.stringify(data);
    if (hit && hit.json !== json) scheduleQuietRender();
    apiCache.set(path, { json });
    return data;
  });
  if (hit) { fresh.catch(() => {}); return JSON.parse(hit.json); }
  return fresh;
}
function prefetch(...paths) { paths.forEach((pth) => { if (!apiCache.has(pth)) api(pth).catch(() => {}); }); }

let quietTimer = null;
function scheduleQuietRender() {
  clearTimeout(quietTimer);
  quietTimer = setTimeout(() => {
    const h = location.hash || '#/';
    const busy = !$('#modal').classList.contains('hidden') || document.querySelector('body > .modal')
      || (document.activeElement && view.contains(document.activeElement) && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName))
      || /^#\/(workout|start|routines\/|plan\/new)/.test(h);
    if (!busy) router({ quiet: true });
  }, 80);
}

async function fetchJson(path, opts = {}) {
  const res = await fetch(`/api${path}`, {
    headers: opts.body ? { 'Content-Type': 'application/json' } : {},
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) { location.href = '/login'; throw new Error('Not signed in'); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

function toast(msg, ms = 2200) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.remove('hidden');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add('hidden'), ms);
}

function setTop(title, { back = null, right = '' } = {}) {
  topbar.innerHTML = `${back ? `<button class="back" aria-label="Back" data-back>&lsaquo;</button>` : ''}<h1>${esc(title)}</h1>${right}`;
  if (back) $('[data-back]', topbar).onclick = () => (typeof back === 'function' ? back() : history.length > 1 ? history.back() : go(back));
}

function go(hash) { location.hash = hash; }

/* ------------------------------------------------------------------ draft (active workout) */
const store = {
  get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};
/* ------------------------------------------------------------------ settings (per device) */
const SETTINGS_KEY = 'ironbook.settings.v1';
const SETTINGS_DEFAULTS = {
  theme: 'auto', accent: 'lime', motion: 'auto', haptics: true, sound: false, confetti: true, wakeLock: true,
  askRpe: true, suggest: true, bar: 20, plates: [25, 20, 15, 10, 5, 2.5, 1.25], dbStep: 2,
};
let settings = { ...SETTINGS_DEFAULTS, ...(store.get(SETTINGS_KEY) || {}) };
const themeMq = window.matchMedia('(prefers-color-scheme: light)');
function applySettings() {
  const r = document.documentElement;
  const mode = settings.theme === 'light' || settings.theme === 'dark' ? settings.theme : (themeMq.matches ? 'light' : 'dark');
  r.dataset.mode = mode;
  if (settings.accent && settings.accent !== 'lime') r.dataset.accent = settings.accent; else delete r.dataset.accent;
  if (settings.motion === 'auto') delete r.dataset.motion; else r.dataset.motion = settings.motion;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = mode === 'light' ? '#f3f4f1' : '#08090b';
}
function setSetting(k, v) { settings[k] = v; store.set(SETTINGS_KEY, settings); applySettings(); manageWakeLock(); }
themeMq.addEventListener?.('change', () => { if (settings.theme === 'auto') applySettings(); });
applySettings();
const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
function buzz(pattern) { if (settings.haptics && navigator.vibrate) navigator.vibrate(pattern); }

let audioCtx = null;
function unlockAudio() {
  if (!settings.sound) return;
  try { audioCtx ||= new (window.AudioContext || window.webkitAudioContext)(); if (audioCtx.state === 'suspended') audioCtx.resume(); } catch { /* no audio */ }
}
function chime() {
  if (!settings.sound) return;
  unlockAudio();
  if (!audioCtx) return;
  const t = audioCtx.currentTime;
  [0, 0.18, 0.36].forEach((d, i) => {
    const o = audioCtx.createOscillator(); const g = audioCtx.createGain();
    o.type = 'sine'; o.frequency.value = i === 2 ? 1175 : 880;
    g.gain.setValueAtTime(0.0001, t + d); g.gain.exponentialRampToValueAtTime(0.35, t + d + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t + d + 0.16);
    o.connect(g).connect(audioCtx.destination); o.start(t + d); o.stop(t + d + 0.18);
  });
}

/* Keep the screen on while a workout is open (needs a secure context, i.e. the https:// address). */
let wakeLock = null;
async function manageWakeLock() {
  const want = settings.wakeLock && draft && currentTab === 'workout' && document.visibilityState === 'visible';
  try {
    if (want && !wakeLock && 'wakeLock' in navigator) {
      wakeLock = await navigator.wakeLock.request('screen');
      wakeLock.addEventListener('release', () => { wakeLock = null; });
    } else if (!want && wakeLock) { await wakeLock.release(); wakeLock = null; }
  } catch { wakeLock = null; }
}
document.addEventListener('visibilitychange', manageWakeLock);

let draft = store.get(DRAFT_KEY);
const saveDraft = () => (draft ? store.set(DRAFT_KEY, draft) : store.del(DRAFT_KEY));

function newSet(prev) {
  return { set_type: prev?.set_type === 'warmup' ? 'warmup' : 'normal', weight_kg: null, reps: null, duration_s: null, rpe: null, done: false };
}

async function exerciseEntry(ex, nSets = 1, targets = {}) {
  let previous = [];
  try { previous = await api(`/exercises/${ex.id ?? ex.exercise_id}/previous`); } catch { /* offline */ }
  const sets = Array.from({ length: Math.max(1, nSets) }, (_, i) => ({ ...newSet(), weight_kg: targets.weight ?? null, reps: targets.reps ?? null, _hint: previous[i] || null }));
  return { exercise_id: ex.id ?? ex.exercise_id, name: ex.name, kind: ex.kind, muscle_group: ex.muscle_group, notes: '', sets, previous };
}

async function startWorkout({ name = 'Workout', routine = null, from = null } = {}) {
  if (draft && !confirm('A workout is already in progress. Discard it and start a new one?')) { go('#/workout'); return; }
  draft = { mode: 'new', id: null, name, started_at: nowIso(), routine_id: routine?.id ?? null, notes: '', exercises: [] };
  if (routine) {
    for (const re of routine.exercises) {
      const reps = re.target_reps && /^\d+$/.test(re.target_reps) ? +re.target_reps : null;
      draft.exercises.push(await exerciseEntry(re, re.target_sets, { reps, weight: re.target_weight_kg }));
    }
  } else if (from) {
    draft.name = from.name;
    for (const e of from.exercises) {
      const entry = await exerciseEntry(e, e.sets.length || 1);
      entry.sets.forEach((s, i) => { s.set_type = e.sets[i]?.set_type || 'normal'; });
      draft.exercises.push(entry);
    }
  }
  saveDraft();
  go('#/workout');
}

function editWorkout(w) {
  if (draft && !confirm('A workout is already in progress. Discard it to edit this one?')) return;
  draft = {
    mode: 'edit', id: w.id, name: w.name, started_at: w.started_at, ended_at: w.ended_at, routine_id: w.routine_id, notes: w.notes || '',
    exercises: w.exercises.map((e) => ({ exercise_id: e.exercise_id, name: e.name, kind: e.kind, muscle_group: e.muscle_group, notes: e.notes || '', previous: [], sets: e.sets.map((s) => ({ ...s, done: true })) })),
  };
  saveDraft();
  go('#/workout');
}

/* ------------------------------------------------------------------ warm-ups and plates */
const ALL_PLATES = [25, 20, 15, 10, 5, 2.5, 2, 1.25, 1, 0.5];
const roundStep = (v, step) => Math.round(Math.round(v / step) * step * 100) / 100;

/* How an exercise is loaded: barbell (plates per side), belt (plates on a dip belt), dumbbell (pairs),
   stack (machine/cable pin) or bodyweight (nothing to load). */
function loadMode(ex) {
  const eq = ex.equipment || '';
  if (ex.kind !== 'weight_reps') return 'bodyweight';
  if (eq === 'barbell') return 'barbell';
  if (eq === 'dumbbell' || eq === 'kettlebell') return 'dumbbell';
  if (eq === 'bodyweight') return 'belt';
  return 'stack';
}

/* Greedy plate breakdown: per side on a barbell, in total on a belt. Returns the plates and what they add up to. */
function platesFor(total, mode) {
  const bar = mode === 'barbell' ? +settings.bar : 0;
  const sides = mode === 'barbell' ? 2 : 1;
  let rem = (total - bar) / sides;
  const plates = [];
  if (rem > 1e-9) for (const p of [...settings.plates].sort((a, b) => b - a)) while (rem >= p - 1e-9) { plates.push(p); rem -= p; }
  const achieved = Math.round((bar + sides * plates.reduce((a, b) => a + b, 0)) * 100) / 100;
  return { plates, achieved, exact: Math.abs(achieved - total) < 1e-6 };
}
function loadable(w, mode) {
  if (mode === 'barbell' || mode === 'belt') return platesFor(w, mode).achieved;
  if (mode === 'dumbbell') return Math.max(+settings.dbStep, roundStep(w, +settings.dbStep));
  return roundStep(w, 2.5);
}
function plateText(w, mode) {
  if (mode === 'barbell') {
    if (w <= +settings.bar) return w < +settings.bar ? `less than the ${settings.bar} kg bar` : 'empty bar';
    const r = platesFor(w, mode);
    return `${r.plates.join(' + ')} per side${r.exact ? '' : ` (makes ${fmtNum(r.achieved)} kg)`}`;
  }
  if (mode === 'belt') {
    if (!w) return 'bodyweight';
    const r = platesFor(w, mode);
    return `on the belt: ${r.plates.join(' + ') || '–'}${r.exact ? '' : ` (makes ${fmtNum(r.achieved)} kg)`}`;
  }
  if (mode === 'dumbbell') return 'per hand';
  return '';
}
function warmupRamp(w, mode) {
  if (!w || mode === 'bodyweight') return [];
  const steps = [];
  const push = (kg, reps) => { if (kg < w - 1e-9 && (!steps.length || kg > steps.at(-1).kg)) steps.push({ kg, reps }); };
  if (mode === 'barbell') {
    const bar = +settings.bar;
    if (w <= bar) return [];
    steps.push({ kg: bar, reps: 10 });
    for (const [pct, reps] of [[0.4, 5], [0.6, 3], [0.8, 2], ...(w >= 100 ? [[0.9, 1]] : [])]) push(loadable(w * pct, mode), reps);
  } else if (mode === 'belt') {
    steps.push({ kg: 0, reps: 5 });
    for (const [pct, reps] of [[0.5, 3], ...(w >= 15 ? [[0.8, 1]] : [])]) push(loadable(roundStep(w * pct, 2.5), mode), reps);
  } else if (mode === 'dumbbell') {
    for (const [pct, reps] of [[0.5, 8], [0.75, 4]]) push(loadable(w * pct, mode), reps);
  } else {
    for (const [pct, reps] of [[0.5, 10], [0.75, 5]]) push(loadable(w * pct, mode), reps);
  }
  return steps;
}

/* Sheet: warm-up ramp and plate breakdown for a working weight. With ex (a workout entry) it can add the ramp as warm-up sets. */
async function openWarmupSheet({ ex = null, ei = null, weight = null, mode = null } = {}) {
  let info = ex;
  if (ex && !ex.equipment) { const all = await getExercises(); info = { ...ex, ...(all.find((x) => x.id === ex.exercise_id) || {}) }; }
  let m = mode || (info ? loadMode(info) : 'barbell');
  const firstWork = ex?.sets.find((x) => x.set_type !== 'warmup');
  let w = weight ?? ex?.sets.find((x) => x.set_type !== 'warmup' && x.weight_kg != null)?.weight_kg
    ?? firstWork?._hint?.weight_kg ?? ex?.previous?.find((x) => x.set_type !== 'warmup')?.weight_kg ?? (m === 'barbell' ? 60 : 20);
  const modes = [['barbell', 'Barbell'], ['belt', 'Dip belt'], ['dumbbell', 'Dumbbells'], ['stack', 'Machine']];
  openSheet(ex ? ex.name : 'Plate calculator', '<div data-wu></div>', { onMount(sheet, close) {
    const body = $('[data-wu]', sheet);
    const draw = () => {
      const ramp = warmupRamp(+w || 0, m);
      body.innerHTML = `${ex ? '' : `<div class="seg" style="margin-bottom:12px">${modes.map(([k, l]) => `<button class="${k === m ? 'on' : ''}" data-mm="${k}">${l}</button>`).join('')}</div>`}
        <label class="lbl">Working weight${m === 'belt' ? ' (added kg)' : m === 'dumbbell' ? ' (per hand)' : ''}</label>
        <div class="row"><input class="field grow" inputmode="decimal" data-ww value="${fmtNum(w)}"><span class="muted">kg</span></div>
        ${m === 'bodyweight' ? '<div class="empty">Bodyweight exercise: warm up with an easy set of 5.</div>' : `
        <div class="ramp">${ramp.map((r, i) => `<div class="ramp-row"><span class="tag">W${i + 1}</span><b class="num">${m === 'belt' && !r.kg ? 'BW' : `${fmtNum(r.kg)} kg`}</b><span class="x">× ${r.reps}</span><span class="pl">${esc(plateText(r.kg, m))}</span></div>`).join('')}
          <div class="ramp-row work"><span class="tag">Work</span><b class="num">${fmtNum(+w || 0)} kg</b><span class="x"></span><span class="pl">${esc(plateText(+w || 0, m))}</span></div></div>
        ${m === 'barbell' || m === 'belt' ? `<div class="small muted" style="margin-top:8px">${m === 'barbell' ? `${settings.bar} kg bar · ` : ''}plates ${settings.plates.join(', ')} kg · change in Settings</div>` : ''}
        ${ex && ramp.length ? '<button class="btn primary block" data-addwu style="margin-top:14px">Add warm-up sets to this exercise</button>' : ''}`}`;
    };
    draw();
    body.oninput = (e) => {
      if (!e.target.matches('[data-ww]')) return;
      w = +e.target.value.replace(',', '.') || 0;
      const pos = e.target.selectionStart; draw();
      const inp = $('[data-ww]', body); inp.focus(); inp.setSelectionRange(pos, pos);
    };
    body.onclick = (e) => {
      const mm = e.target.closest('[data-mm]'); if (mm) { m = mm.dataset.mm; draw(); return; }
      if (e.target.closest('[data-addwu]') && ex) {
        const ramp = warmupRamp(+w || 0, m);
        ex.sets = ex.sets.filter((x) => !(x.set_type === 'warmup' && !x.done));
        ex.sets.unshift(...ramp.map((r) => ({ ...newSet(), set_type: 'warmup', weight_kg: r.kg, reps: r.reps })));
        ex._rpeAsk = null;
        saveDraft(); close(); renderWorkout();
        $(`section[data-ei="${ei}"]`)?.scrollIntoView({ block: 'center' });
        toast(`${ramp.length} warm-up set${ramp.length > 1 ? 's' : ''} added`);
      }
    };
  } });
}

/* ------------------------------------------------------------------ rest timer */
let rest = store.get(REST_KEY) || { default: 90, endsAt: null, total: 0 };
function startRest(sec = rest.default) { unlockAudio(); rest.endsAt = Date.now() + sec * 1000; rest.total = sec; store.set(REST_KEY, rest); tickRest(); }
function stopRest() { rest.endsAt = null; store.set(REST_KEY, rest); tickRest(); }
function tickRest() {
  const el = $('#rest');
  if (!rest.endsAt) { el.classList.add('hidden'); return; }
  const left = (rest.endsAt - Date.now()) / 1000;
  // Away from the workout screen the countdown shows inside the floating "in progress" bar instead.
  if (currentTab !== 'workout' && left > 0) { el.classList.add('hidden'); el.innerHTML = ''; return; }
  if (left <= 0) {
    rest.endsAt = null; store.set(REST_KEY, rest); el.classList.add('hidden');
    buzz([200, 100, 200]); chime();
    toast('Rest over. Next set!');
    return;
  }
  if (el.classList.contains('hidden') || !$('.t', el)) {
    el.innerHTML = `<button class="btn sm" data-r="-15">−15</button><div class="t"></div><button class="btn sm" data-r="15">+15</button><button class="btn sm" data-r="skip">Skip</button><div class="bar"></div>`;
    el.onclick = (ev) => {
      const r = ev.target.closest('[data-r]')?.dataset.r; if (!r) return;
      if (r === 'skip') return stopRest();
      rest.endsAt += +r * 1000; rest.total = Math.max(1, rest.total + +r); store.set(REST_KEY, rest); tickRest();
    };
    el.classList.remove('hidden');
  }
  $('.t', el).textContent = fmtSec(left);
  el.classList.toggle('ending', left <= 5.5);
  $('.bar', el).style.width = `${Math.min(100, (left / rest.total) * 100)}%`;
}
setInterval(() => { tickRest(); updateTimers(); }, 1000);

function updateTimers() {
  if (!draft) return;
  const elapsed = (Date.now() - new Date(draft.started_at)) / 1000;
  const resting = rest.endsAt && rest.endsAt > Date.now();
  $$('#active-bar [data-elapsed]').forEach((el) => { el.textContent = resting ? `Rest ${fmtSec((rest.endsAt - Date.now()) / 1000)}` : ''; });
  $$('[data-elapsed]').forEach((el) => { if (resting && el.closest('#active-bar')) return; el.textContent = draft.mode === 'edit' ? 'Editing' : fmtSec(elapsed).replace(/^(\d+):/, (m, h) => (h >= 60 ? `${Math.floor(h / 60)}:${String(h % 60).padStart(2, '0')}:` : `${h}:`)); });
}

let currentTab = 'home';
function renderActiveBar(route) {
  currentTab = route;
  tickRest();
  const bar = $('#active-bar');
  if (!draft || route === 'workout') { bar.classList.add('hidden'); return; }
  bar.innerHTML = `<span><span class="pulse"></span>${esc(draft.mode === 'edit' ? 'Editing workout' : draft.name)}</span><span data-elapsed></span>`;
  bar.classList.remove('hidden');
  bar.onclick = () => go('#/workout');
  updateTimers();
}

/* ------------------------------------------------------------------ modal */
function openSheet(title, bodyHtml, { foot = '', onMount } = {}) {
  const m = $('#modal');
  m.innerHTML = `<div class="sheet" role="dialog" aria-label="${esc(title)}"><div class="sheet-head"><h3>${esc(title)}</h3><button class="btn ghost" data-close>Close</button></div><div class="sheet-body">${bodyHtml}</div>${foot ? `<div class="sheet-foot">${foot}</div>` : ''}</div>`;
  m.classList.remove('hidden');
  const close = () => { m.classList.add('hidden'); m.innerHTML = ''; };
  $('[data-close]', m).onclick = close;
  m.onclick = (e) => { if (e.target === m) close(); };
  onMount?.(m, close);
  return close;
}

let exerciseCache = null;
async function getExercises() {
  return api('/exercises');
}

async function pickExercises({ multi = true } = {}) {
  const all = await getExercises(true);
  return new Promise((resolve) => {
    const chosen = new Map();
    const close = openSheet('Add exercises', `
      <input class="field" type="search" placeholder="Search exercises" data-q autocomplete="off">
      <div class="row" style="margin:8px 0"><select class="field" data-mg><option value="">All muscles</option>${[...new Set(all.map((e) => e.muscle_group))].sort().map((m) => `<option>${esc(m)}</option>`).join('')}</select>
      <button class="btn sm" data-new>New</button></div>
      <div class="list" data-list></div>`,
    { foot: `<button class="btn primary block" data-add disabled>Add</button>`, onMount(m, closeFn) {
      const list = $('[data-list]', m);
      const draw = () => {
        const q = $('[data-q]', m).value.toLowerCase().split(/\s+/).filter(Boolean);
        const mg = $('[data-mg]', m).value;
        const rows = all.filter((e) => (!mg || e.muscle_group === mg) && q.every((w) => e.name.toLowerCase().includes(w)));
        list.innerHTML = rows.map((e) => `<button class="item ${chosen.has(e.id) ? 'sel' : ''}" data-id="${e.id}">${avatar(e.name, e.muscle_group)}<div class="grow"><div class="t">${esc(e.name)}</div><div class="small muted">${esc(e.muscle_group)} · ${esc(e.equipment)}${e.times_logged ? ` · ${e.times_logged}×` : ''}</div></div></button>`).join('') || '<div class="empty">No matches</div>';
        const add = $('[data-add]', m);
        add.disabled = !chosen.size;
        add.textContent = chosen.size ? `Add ${chosen.size} exercise${chosen.size > 1 ? 's' : ''}` : 'Add';
      };
      $('[data-q]', m).oninput = draw;
      $('[data-mg]', m).onchange = draw;
      list.onclick = (ev) => {
        const id = +ev.target.closest('[data-id]')?.dataset.id; if (!id) return;
        const ex = all.find((e) => e.id === id);
        if (!multi) { closeFn(); resolve([ex]); return; }
        chosen.has(id) ? chosen.delete(id) : chosen.set(id, ex);
        draw();
      };
      $('[data-add]', m).onclick = () => { closeFn(); resolve([...chosen.values()]); };
      $('[data-new]', m).onclick = async () => {
        const ex = await newExerciseForm($('[data-q]', m).value);
        if (ex) { all.unshift(ex); chosen.set(ex.id, ex); draw(); }
      };
      $('[data-close]', m).addEventListener('click', () => resolve([]));
      draw();
    } });
    void close;
  });
}

function newExerciseForm(prefill = '') {
  return new Promise((resolve) => {
    const wrap = document.createElement('div');
    wrap.className = 'modal';
    wrap.innerHTML = `<div class="sheet"><div class="sheet-head"><h3>New exercise</h3><button class="btn ghost" data-x>Cancel</button></div><div class="sheet-body">
      <label class="lbl">Name</label><input class="field" data-n value="${esc(prefill)}">
      <label class="lbl">Muscle group</label><select class="field" data-m>${['chest', 'back', 'shoulders', 'biceps', 'triceps', 'forearms', 'quads', 'hamstrings', 'glutes', 'calves', 'core', 'traps', 'cardio', 'full body', 'other'].map((m) => `<option>${m}</option>`).join('')}</select>
      <label class="lbl">Equipment</label><select class="field" data-e>${['barbell', 'dumbbell', 'machine', 'cable', 'bodyweight', 'kettlebell', 'band', 'other'].map((m) => `<option>${m}</option>`).join('')}</select>
      <label class="lbl">Tracked as</label><select class="field" data-k><option value="weight_reps">Weight × reps</option><option value="reps_only">Reps only</option><option value="duration">Duration</option></select>
      <button class="btn primary block" style="margin-top:16px" data-s>Create</button></div></div>`;
    document.body.appendChild(wrap);
    const done = (v) => { wrap.remove(); resolve(v); };
    $('[data-x]', wrap).onclick = () => done(null);
    $('[data-s]', wrap).onclick = async () => {
      try {
        const ex = await api('/exercises', { method: 'POST', body: { name: $('[data-n]', wrap).value, muscle_group: $('[data-m]', wrap).value, equipment: $('[data-e]', wrap).value, kind: $('[data-k]', wrap).value } });
        exerciseCache = null;
        done({ ...ex, times_logged: 0 });
      } catch (e) { toast(e.message); }
    };
  });
}

/* ------------------------------------------------------------------ views */
const routes = [
  [/^#?\/?$/, viewHome, 'home'],
  [/^#\/workout$/, viewWorkout, 'workout'],
  [/^#\/start$/, () => (draft ? go('#/workout') : startWorkout()), 'workout'],
  [/^#\/w\/(\d+)$/, viewWorkoutDetail, 'home'],
  [/^#\/exercises$/, viewExercises, 'more'],
  [/^#\/exercises\/(\d+)$/, viewExercise, 'more'],
  [/^#\/routines$/, viewRoutines, 'more'],
  [/^#\/routines\/(new|\d+)$/, viewRoutineEdit, 'more'],
  [/^#\/stats$/, viewStats, 'stats'],
  [/^#\/plan$/, viewPlan, 'plan'],
  [/^#\/plan\/new$/, viewPlanNew, 'plan'],
  [/^#\/settings$/, viewSettings, 'more'],
  [/^#\/more$/, viewMore, 'more'],
  [/^#\/friends$/, () => viewFriends('feed'), 'friends'],
  [/^#\/friends\/(board|people)$/, viewFriends, 'friends'],
  [/^#\/friends\/u\/(\d+)$/, viewFriendProfile, 'friends'],
];

/* ------------------------------------------------------------------ motion */
const reduceMotion = () => settings.motion === 'reduce' || (settings.motion !== 'full' && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
let lastDepth = 1;
let celebrate = false;

function enterView(dir) {
  view.classList.remove('enter-fwd', 'enter-back', 'entering');
  void view.offsetWidth; // restart the animation
  view.classList.add(`enter-${dir}`, 'entering');
  clearTimeout(enterView._t);
  enterView._t = setTimeout(() => view.classList.remove('entering'), 900);
}

function enterTab() {
  view.classList.remove('enter-fwd', 'enter-back', 'entering', 'enter-tab');
  void view.offsetWidth;
  view.classList.add('enter-tab');
}

function moveTabIndicator() {
  const ind = $('#tabs .tab-ind');
  const on = $('#tabs a.on');
  if (!ind) return;
  if (!on) { ind.style.opacity = '0'; return; }
  ind.style.opacity = '1';
  ind.style.width = `${on.offsetWidth}px`;
  ind.style.transform = `translateX(${on.offsetLeft - 7}px)`;
}
window.addEventListener('resize', moveTabIndicator);
// Labels change width when the web font arrives: keep the indicator on its tab.
if (window.ResizeObserver) { const ro = new ResizeObserver(() => moveTabIndicator()); document.querySelectorAll('#tabs a').forEach((el) => ro.observe(el)); }

function countUps(root) {
  if (reduceMotion()) return;
  $$('.hero-stats b, .stat-grid b', root).forEach((el) => {
    if (el.dataset.counted) return;
    el.dataset.counted = '1';
    const txt = el.textContent;
    const m = txt.match(/[\d,]*\.?\d+/);
    if (!m) return;
    const target = parseFloat(m[0].replace(/,/g, ''));
    if (!target) return;
    const decimals = (m[0].split('.')[1] || '').length;
    const comma = m[0].includes(',');
    const fmt = (v) => (comma ? Math.round(v).toLocaleString() : v.toFixed(decimals));
    const t0 = performance.now(); const dur = 750;
    const step = (now) => {
      const k = Math.min(1, (now - t0) / dur);
      const e = 1 - Math.pow(1 - k, 3);
      el.textContent = txt.replace(m[0], fmt(target * e));
      if (k < 1) requestAnimationFrame(step); else el.textContent = txt;
    };
    requestAnimationFrame(step);
  });
}

function confetti() {
  if (reduceMotion()) return;
  const c = document.createElement('canvas');
  c.className = 'confetti';
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  c.width = innerWidth * dpr; c.height = innerHeight * dpr;
  document.body.appendChild(c);
  const ctx = c.getContext('2d');
  ctx.scale(dpr, dpr);
  const colors = [cssVar('--g1'), cssVar('--g2'), cssVar('--g3'), '#ffffff', '#7c9bff', '#ffc94d'];
  const parts = Array.from({ length: 140 }, () => ({
    x: innerWidth / 2 + (Math.random() - 0.5) * 80, y: innerHeight * 0.35,
    vx: (Math.random() - 0.5) * 14, vy: -Math.random() * 14 - 4,
    w: 5 + Math.random() * 6, h: 8 + Math.random() * 8, r: Math.random() * 6, vr: (Math.random() - 0.5) * 0.4,
    col: colors[(Math.random() * colors.length) | 0],
  }));
  const t0 = performance.now();
  const frame = (now) => {
    const t = (now - t0) / 1000;
    ctx.clearRect(0, 0, innerWidth, innerHeight);
    for (const p of parts) {
      p.vy += 0.42; p.vx *= 0.99; p.x += p.vx; p.y += p.vy; p.r += p.vr;
      ctx.save(); ctx.globalAlpha = Math.max(0, 1 - t / 2.2); ctx.translate(p.x, p.y); ctx.rotate(p.r);
      ctx.fillStyle = p.col; ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h * Math.abs(Math.cos(p.r * 2))); ctx.restore();
    }
    if (t < 2.3) requestAnimationFrame(frame); else c.remove();
  };
  requestAnimationFrame(frame);
}

let firstRender = true;
async function router(opts = {}) {
  const h = location.hash || '#/';
  for (const [re, fn, tab] of routes) {
    const m = h.match(re);
    if (m) {
      const quiet = opts.quiet === true;
      const scrollY = window.scrollY;
      $$('#tabs a').forEach((a) => a.classList.toggle('on', a.dataset.tab === tab));
      $('#tabs').classList.toggle('hidden', tab === 'workout');
      moveTabIndicator();
      renderActiveBar(tab);
      manageWakeLock();
      view.oninput = null; view.onclick = null; view.onchange = null;
      const depth = (h.match(/\//g) || []).length + (/^#\/(workout|start)$/.test(h) ? 1 : 0);
      let full = false;
      if (!quiet) {
        window.scrollTo(0, 0);
        // Switching between tabs: a quick fade. Drilling in/out or first load: slide + staggered entry.
        full = firstRender || depth !== lastDepth;
        if (full) enterView(depth >= lastDepth ? 'fwd' : 'back'); else enterTab();
        lastDepth = depth;
        firstRender = false;
      }
      try { await fn(...m.slice(1)); } catch (e) { view.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
      if (quiet) window.scrollTo(0, scrollY);
      else if (full) countUps(view);
      return;
    }
  }
  go('#/');
}
window.addEventListener('hashchange', () => router());

const ICON = {
  bolt: '<svg viewBox="0 0 24 24"><path d="M13 3L5 14h6l-1 7 8-11h-6z"/></svg>',
  list: '<svg viewBox="0 0 24 24"><path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/></svg>',
  people: '<svg viewBox="0 0 24 24"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6.5 6.5 0 0 1 3.5 6"/></svg>',
  chart: '<svg viewBox="0 0 24 24"><path d="M4 19V9M10 19V5M16 19v-6M22 19H2"/></svg>',
};
const emptyState = (icon, text) => `<div class="empty"><div class="empty-art">${ICON[icon]}</div>${text}</div>`;

function workoutCard(w) {
  const lines = w.exercises.slice(0, 4).map((e) => `<li><b>${e.sets.length}×</b>${esc(e.name)}</li>`).join('');
  const more = w.exercises.length > 4 ? `<li><b></b>+${w.exercises.length - 4} more</li>` : '';
  const d = new Date(w.started_at);
  return `<a class="card link" href="#/w/${w.id}"><div class="card-top">
      <div class="date-badge"><div class="d">${d.getDate()}</div><div class="m">${d.toLocaleDateString(undefined, { month: 'short' })}</div></div>
      <div class="grow"><h3>${esc(w.name)}</h3><div class="small muted">${d.toLocaleDateString(undefined, { weekday: 'long' })} · ${fmtTime(w.started_at)}</div></div></div>
    <div class="metrics"><div><b>${fmtDur(w.duration_min)}</b></div><div><b>${fmtKg(w.total_volume_kg)}</b></div><div><b>${w.total_sets}</b><span>sets</span></div></div>
    <ul class="exlist">${lines}${more}</ul></a>`;
}

function greeting() {
  const h = new Date().getHours();
  return h < 5 ? 'Late night' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
}

async function viewHome() {
  topbar.innerHTML = `<div class="brand"><div class="logo"><svg viewBox="0 0 24 24"><path d="M3 12h18M7 7v10M17 7v10M4.5 9.5v5M19.5 9.5v5"/></svg></div><h1>Hybrd</h1></div>`;
  view.innerHTML = `<section class="hero" data-hero><div class="greet">${greeting()}</div><div class="big">Ready to <em>lift</em>?</div><div data-week></div>
      <button class="btn primary block xl" data-start>${draft ? 'Resume workout' : 'Start workout'}</button></section>
    <div data-install></div><div data-routines></div><h2>History</h2><div data-feed></div><div data-more></div>`;
  $('[data-start]').onclick = () => (draft ? go('#/workout') : startWorkout());
  renderInstall();
  api('/plans/today').then((t) => {
    const day = t?.today;
    if (!day || !$('[data-hero]')) return;
    const line = document.createElement('div');
    line.className = 'plan-line';
    if (day.status === 'done') {
      line.innerHTML = `<span>✅</span><span><b>${esc(day.name)}</b> from your plan is done today</span>`;
    } else if (day.status === 'today') {
      line.innerHTML = `<span>🗓️</span><span>Plan · Week ${day.week}: <b>${esc(day.name)}</b> · ${day.exercises.length} exercises</span>`;
      if (!draft) {
        const b = $('[data-start]');
        b.textContent = `Start ${day.name}`;
        b.onclick = () => startPlanned(day);
        b.insertAdjacentHTML('afterend', '<button class="btn ghost block" data-empty style="margin-top:6px">or start an empty workout</button>');
        $('[data-empty]').onclick = () => startWorkout();
      }
    } else return;
    $('[data-start]').before(line);
  }).catch(() => {});
  const monday = new Date(); monday.setHours(0, 0, 0, 0); monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
  const [routines, workouts, week] = await Promise.all([api('/routines'), api('/workouts?limit=20'), api(`/workouts?limit=50&since=${encodeURIComponent(monday.toISOString())}`)]);
  const trained = new Set(week.map((w) => new Date(w.started_at).toDateString()));
  const today = new Date().toDateString();
  const days = Array.from({ length: 7 }, (_, i) => { const d = new Date(monday); d.setDate(d.getDate() + i); return d; });
  const vol = week.reduce((a, w) => a + w.total_volume_kg, 0);
  const sets = week.reduce((a, w) => a + w.total_sets, 0);
  $('[data-week]').innerHTML = `<div class="week">${days.map((d) => `<div class="day ${trained.has(d.toDateString()) ? 'on' : ''} ${d.toDateString() === today ? 'today' : ''}">${d.toLocaleDateString(undefined, { weekday: 'narrow' })}<div class="dot"></div></div>`).join('')}</div>
    <div class="hero-stats"><div><b>${week.length}</b><span>this week</span></div><div><b>${fmtKg(vol)}</b><span>volume</span></div><div><b>${sets}</b><span>sets</span></div></div>`;
  if (routines.length) {
    $('[data-routines]').innerHTML = `<h2>Quick start</h2><div class="quick">${routines.map((r) => `<button data-rid="${r.id}"><i></i><b>${esc(r.name)}</b><span>${r.exercises.length} exercise${r.exercises.length === 1 ? '' : 's'}</span></button>`).join('')}</div>`;
    $('[data-routines]').onclick = (e) => { const id = +e.target.closest('[data-rid]')?.dataset.rid; if (id) startWorkout({ name: routines.find((r) => r.id === id).name, routine: routines.find((r) => r.id === id) }); };
  }
  const feed = $('[data-feed]');
  let offset = workouts.length;
  feed.innerHTML = workouts.length ? workouts.map(workoutCard).join('') : emptyState('bolt', 'No workouts yet. Start one above, or let your agent log one over MCP.');
  const more = $('[data-more]');
  const drawMore = (n) => { more.innerHTML = n === 20 ? '<button class="btn block" style="margin-top:10px">Load more</button>' : ''; };
  drawMore(workouts.length);
  more.onclick = async () => {
    const next = await api(`/workouts?limit=20&offset=${offset}`);
    offset += next.length;
    feed.insertAdjacentHTML('beforeend', next.map(workoutCard).join(''));
    drawMore(next.length);
  };
}

/* ---- active workout editor */
function viewWorkout() {
  if (!draft) { go('#/'); return; }
  const isEdit = draft.mode === 'edit';
  setTop(isEdit ? 'Edit workout' : 'Workout', {
    back: () => go(isEdit ? `#/w/${draft.id}` : '#/'),
    right: `<span class="timer" data-elapsed></span><button class="btn primary sm" data-finish>${isEdit ? 'Save' : 'Finish'}</button>`,
  });
  renderWorkout();
  $('[data-finish]', topbar).onclick = finishWorkout;
  updateTimers();
}

function setRow(ex, s, i, ei) {
  const n = ex.sets.slice(0, i + 1).filter((x) => x.set_type !== 'warmup').length;
  const p = s._hint || ex.previous?.[i];
  const prevTxt = p ? (ex.kind === 'duration' ? fmtSec(p.duration_s || 0) : ex.kind === 'reps_only' ? `${p.reps ?? '–'}${p.weight_kg ? ` +${fmtNum(p.weight_kg)}` : ''}` : `${fmtNum(p.weight_kg) || 0}×${p.reps ?? '–'}`) : '–';
  let inputs;
  if (ex.kind === 'duration') {
    inputs = `<td><input inputmode="decimal" data-f="weight_kg" value="${fmtNum(s.weight_kg)}" placeholder="${p ? fmtNum(p.weight_kg) || '' : ''}"></td><td><input inputmode="numeric" data-f="duration_s" value="${s.duration_s != null ? fmtSec(s.duration_s) : ''}" placeholder="${p?.duration_s ? fmtSec(p.duration_s) : 'm:ss'}"></td>`;
  } else {
    inputs = `<td><input inputmode="decimal" data-f="weight_kg" value="${fmtNum(s.weight_kg)}" placeholder="${p ? fmtNum(p.weight_kg) || (ex.kind === 'reps_only' ? '+0' : '') : ''}"></td><td><input inputmode="numeric" data-f="reps" value="${s.reps ?? ''}" placeholder="${p?.reps ?? ''}"></td>`;
  }
  return `<tr class="${s.done ? 'done' : ''}" data-ei="${ei}" data-si="${i}">
    <td><button class="setno ${s.set_type}" data-act="type">${setLabel(s.set_type, n)}</button></td>
    <td><button class="prev" data-act="prev">${prevTxt}</button></td>${inputs}
    <td><button class="check" data-act="done" aria-label="Complete set"><svg viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg>${s.done && s.rpe != null ? `<span class="rpe-badge" data-act="rpeedit" aria-label="Effort RPE ${fmtNum(s.rpe)}">${fmtNum(s.rpe)}</span>` : ''}</button></td>
    <td><button class="del-set" data-act="delset" aria-label="Remove set">×</button></td></tr>${s.done && ex._rpeAsk === i ? rpeRow(ei, i, s.rpe) : ''}`;
}

const RPE_OPTS = [[6, '4+ left'], [7, '3 left'], [8, '2 left'], [9, '1 left'], [10, 'max']];
function rpeRow(ei, i, cur) {
  return `<tr class="rpe-row" data-ei="${ei}" data-si="${i}"><td colspan="6"><div class="rpe-pick"><span class="q">RPE</span>${RPE_OPTS.map(([v, l]) => `<button class="${cur === v ? 'on' : ''}" data-act="rpe" data-v="${v}"><b>${v}</b><small>${l}</small></button>`).join('')}<button class="skip" data-act="rpeskip" aria-label="Skip">✕</button></div></td></tr>`;
}

function renderWorkout() {
  const isEdit = draft.mode === 'edit';
  view.innerHTML = `
    <input class="wname" data-wname value="${esc(draft.name)}" aria-label="Workout name">
    <div class="small muted">${isEdit ? `${fmtDate(draft.started_at)} · ${fmtTime(draft.started_at)}` : `Started ${fmtTime(draft.started_at)}`}</div>
    ${draft.exercises.map((ex, ei) => `<section class="ex" data-ei="${ei}">
      <div class="ex-head">${avatar(ex.name, ex.muscle_group)}<a href="#/exercises/${ex.exercise_id}">${esc(ex.name)}</a><button class="btn ghost sm" data-act="exmenu">•••</button></div>
      ${ex.suggestion?.reason && settings.suggest ? `<div class="ex-sugg a-${ex.suggestion.action}">${esc(ex.suggestion.reason)}</div>` : ''}
      <input class="ex-note" data-f="exnote" placeholder="Add a note" value="${esc(ex.notes)}">
      <table class="sets"><thead><tr><th>Set</th><th>Previous</th><th>${ex.kind === 'reps_only' ? '+kg' : 'kg'}</th><th>${ex.kind === 'duration' ? 'Time' : 'Reps'}</th><th></th><th></th></tr></thead>
      <tbody>${ex.sets.map((s, i) => setRow(ex, s, i, ei)).join('')}</tbody></table>
      <button class="btn block sm add-set" data-act="addset">+ Add set</button></section>`).join('')}
    <div class="stack" style="margin-top:16px">
      <button class="btn primary block" data-addex>+ Add exercise</button>
      <textarea class="field" data-wnotes placeholder="Workout notes">${esc(draft.notes)}</textarea>
      ${isEdit ? `<label class="lbl">Start</label><input class="field" type="datetime-local" data-start value="${toLocalInput(draft.started_at)}">
        <label class="lbl">End</label><input class="field" type="datetime-local" data-end value="${draft.ended_at ? toLocalInput(draft.ended_at) : ''}">` : ''}
      <div class="row"><button class="btn grow" data-rest>Rest timer: ${rest.default}s</button><button class="btn danger grow" data-discard>${isEdit ? 'Cancel edit' : 'Discard'}</button></div>
    </div>`;

  $('[data-wname]').oninput = (e) => { draft.name = e.target.value; saveDraft(); };
  $('[data-wnotes]').oninput = (e) => { draft.notes = e.target.value; saveDraft(); };
  if (isEdit) {
    $('[data-start]').onchange = (e) => { if (e.target.value) { draft.started_at = new Date(e.target.value).toISOString(); saveDraft(); } };
    $('[data-end]').onchange = (e) => { draft.ended_at = e.target.value ? new Date(e.target.value).toISOString() : null; saveDraft(); };
  }
  $('[data-addex]').onclick = async () => {
    const picked = await pickExercises();
    for (const ex of picked) draft.exercises.push(await exerciseEntry(ex));
    saveDraft(); renderWorkout();
    if (picked.length) $$('.ex').at(-1)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };
  $('[data-rest]').onclick = (e) => {
    const opts = [0, 30, 60, 90, 120, 150, 180, 240, 300];
    rest.default = opts[(opts.indexOf(rest.default) + 1) % opts.length];
    store.set(REST_KEY, rest);
    e.target.textContent = rest.default ? `Rest timer: ${rest.default}s` : 'Rest timer: off';
  };
  $('[data-discard]').onclick = () => {
    if (!confirm(isEdit ? 'Discard your changes?' : 'Discard this workout? Nothing will be saved.')) return;
    const back = isEdit ? `#/w/${draft.id}` : '#/';
    draft = null; saveDraft(); stopRest(); go(back);
  };
  view.oninput = onSetInput;
  view.onclick = onSetClick;
}

function toLocalInput(iso) {
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

function onSetInput(e) {
  const f = e.target.dataset.f; if (!f) return;
  const ei = +e.target.closest('[data-ei]').dataset.ei;
  const ex = draft.exercises[ei];
  if (f === 'exnote') { ex.notes = e.target.value; saveDraft(); return; }
  const si = +e.target.closest('tr').dataset.si;
  const v = e.target.value.replace(',', '.');
  if (f === 'duration_s') ex.sets[si].duration_s = parseDuration(v);
  else if (f === 'reps') ex.sets[si].reps = v === '' ? null : parseInt(v, 10);
  else ex.sets[si].weight_kg = v === '' || Number.isNaN(+v) ? null : +v;
  saveDraft();
}

function onSetClick(e) {
  const btn = e.target.closest('[data-act]'); if (!btn) return;
  const act = btn.dataset.act;
  const ei = +btn.closest('[data-ei]').dataset.ei;
  const ex = draft.exercises[ei];
  const tr = btn.closest('tr');
  const si = tr ? +tr.dataset.si : -1;
  const s = ex.sets[si];
  const redrawEx = () => {
    const tbody = $(`section[data-ei="${ei}"] tbody`);
    tbody.innerHTML = ex.sets.map((x, i) => setRow(ex, x, i, ei)).join('');
    saveDraft();
  };
  if (act === 'addset') {
    const last = ex.sets.at(-1);
    const ns = newSet(last);
    ns._hint = ex.previous?.[ex.sets.length] || null;
    if (last && (last.weight_kg != null || last.reps != null || last.duration_s != null)) {
      ns.set_type = last.set_type === 'warmup' ? 'normal' : last.set_type === 'drop' ? 'normal' : last.set_type;
    }
    ex.sets.push(ns); redrawEx();
  } else if (act === 'delset') {
    ex.sets.splice(si, 1); redrawEx();
  } else if (act === 'type') {
    s.set_type = SET_TYPES[(SET_TYPES.indexOf(s.set_type) + 1) % SET_TYPES.length]; redrawEx();
  } else if (act === 'prev') {
    const p = s._hint || ex.previous?.[si]; if (!p) return;
    s.weight_kg = p.weight_kg; s.reps = p.reps; s.duration_s = p.duration_s; redrawEx();
  } else if (act === 'rpe') {
    s.rpe = +btn.dataset.v; ex._rpeAsk = null; redrawEx();
  } else if (act === 'rpeskip') {
    ex._rpeAsk = null; redrawEx();
  } else if (act === 'rpeedit') {
    ex._rpeAsk = si; redrawEx();
  } else if (act === 'done') {
    if (!s.done) {
      const p = s._hint || ex.previous?.[si];
      // Empty fields take the greyed-out values from last time.
      if (p) { s.weight_kg ??= p.weight_kg; s.reps ??= p.reps; s.duration_s ??= p.duration_s; }
      if (s.weight_kg == null && s.reps == null && s.duration_s == null) { toast('Enter weight and reps first'); return; }
      if (ex.kind === 'weight_reps' && s.reps == null) { toast('Enter reps first'); return; }
      s.done = true;
      ex._rpeAsk = settings.askRpe && s.set_type !== 'warmup' && ex.kind !== 'duration' ? si : null;
      if (draft.mode === 'new' && rest.default && s.set_type !== 'warmup') startRest();
      buzz(15);
    } else { s.done = false; if (ex._rpeAsk === si) ex._rpeAsk = null; }
    redrawEx();
    if (s.done) {
      $(`section[data-ei="${ei}"] tr[data-si="${si}"]`)?.classList.add('pop');
      if (ex.sets.every((x) => x.done)) {
        const card = $(`section[data-ei="${ei}"]`);
        card?.classList.remove('all-done'); void card?.offsetWidth; card?.classList.add('all-done');
      }
    }
  } else if (act === 'exmenu') {
    openSheet(ex.name, `<div class="stack">
      ${ex.kind === 'weight_reps' ? '<button class="btn block primary" data-m="warmup">Warm-up sets &amp; plates</button>' : ''}
      <button class="btn block" data-m="up">Move up</button><button class="btn block" data-m="down">Move down</button>
      <button class="btn block" data-m="replace">Replace exercise</button>
      <button class="btn block danger" data-m="remove">Remove exercise</button></div>`, { onMount(m, close) {
      m.querySelector('.sheet-body').onclick = async (ev) => {
        const k = ev.target.dataset.m; if (!k) return;
        close();
        if (k === 'warmup') { openWarmupSheet({ ex, ei }); return; }
        if (k === 'remove') { if (!confirm(`Remove ${ex.name}?`)) return; draft.exercises.splice(ei, 1); }
        if (k === 'up' && ei > 0) [draft.exercises[ei - 1], draft.exercises[ei]] = [draft.exercises[ei], draft.exercises[ei - 1]];
        if (k === 'down' && ei < draft.exercises.length - 1) [draft.exercises[ei + 1], draft.exercises[ei]] = [draft.exercises[ei], draft.exercises[ei + 1]];
        if (k === 'replace') {
          const [nx] = await pickExercises({ multi: false }); if (!nx) return;
          const entry = await exerciseEntry(nx);
          entry.sets = ex.sets.map((x) => ({ ...x, _hint: null }));
          draft.exercises[ei] = entry;
        }
        saveDraft(); renderWorkout();
      };
    } });
  }
}

async function finishWorkout() {
  const isEdit = draft.mode === 'edit';
  let exercises = draft.exercises.map((ex) => ({ ...ex, sets: ex.sets.filter((s) => s.done) })).filter((ex) => ex.sets.length);
  if (!exercises.length) {
    const withValues = draft.exercises.map((ex) => ({ ...ex, sets: ex.sets.filter((s) => s.weight_kg != null || s.reps != null || s.duration_s != null) })).filter((ex) => ex.sets.length);
    if (!withValues.length) { toast('Complete at least one set first'); return; }
    if (!confirm('No sets are ticked as done. Save the sets that have values?')) return;
    exercises = withValues;
  } else {
    const undone = draft.exercises.reduce((n, ex) => n + ex.sets.filter((s) => !s.done && (s.weight_kg != null || s.reps != null)).length, 0);
    if (undone && !confirm(`${undone} set${undone > 1 ? 's are' : ' is'} not ticked and will be dropped. Finish anyway?`)) return;
  }
  const body = {
    name: draft.name.trim() || 'Workout', started_at: draft.started_at,
    ended_at: isEdit ? draft.ended_at : nowIso(), notes: draft.notes || null, routine_id: draft.routine_id,
    ...(isEdit || !draft.plan_day_id ? {} : { plan_day_id: draft.plan_day_id }),
    exercises: exercises.map((ex) => ({ exercise_id: ex.exercise_id, notes: ex.notes || null, sets: ex.sets.map(({ set_type, weight_kg, reps, duration_s, rpe }) => ({ set_type, weight_kg, reps, duration_s, rpe })) })),
  };
  try {
    const saved = isEdit ? await api(`/workouts/${draft.id}`, { method: 'PUT', body }) : await api('/workouts', { method: 'POST', body });
    draft = null; saveDraft(); stopRest();
    celebrate = !isEdit;
    toast(isEdit ? 'Workout updated' : 'Workout saved 💪');
    go(`#/w/${saved.id}`);
  } catch (e) { toast(e.message, 4000); }
}

/* ---- workout detail */
async function viewWorkoutDetail(id) {
  setTop('Workout', { back: '#/' });
  const w = await api(`/workouts/${id}`);
  const prs = await api('/records');
  const prMap = new Map(prs.map((p) => [p.exercise_id, p]));
  const setText = (e, s) => (e.kind === 'duration' ? `${fmtSec(s.duration_s || 0)}${s.weight_kg ? ` @ ${fmtNum(s.weight_kg)} kg` : ''}` : e.kind === 'reps_only' ? `${s.reps ?? 0} reps${s.weight_kg ? ` (+${fmtNum(s.weight_kg)} kg)` : ''}` : `${fmtNum(s.weight_kg) || 0} kg × ${s.reps ?? 0}`);
  view.innerHTML = `<div class="detail-title">${esc(w.name)}</div>${w.plan_day_id ? '<a class="plan-chip" href="#/plan">🗓️ Planned session · completed</a>' : ''}
    <div class="small muted">${fmtDate(w.started_at, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })} · ${fmtTime(w.started_at)}</div>
    <div class="metrics"><div><b>${fmtDur(w.duration_min)}</b><span>time</span></div><div><b>${fmtKg(w.total_volume_kg)}</b><span>volume</span></div><div><b>${w.total_sets}</b><span>sets</span></div></div>
    ${w.notes ? `<p>${esc(w.notes)}</p>` : ''}
    ${w.exercises.map((e) => {
      const pr = prMap.get(e.exercise_id);
      let n = 0;
      // Badge exactly one set per record that was set in this workout.
      const pending = pr ? [pr.best_e1rm, pr.heaviest_weight].filter((r) => r && r.workout_id === w.id) : [];
      return `<div class="card"><a class="row" href="#/exercises/${e.exercise_id}" style="color:inherit">${avatar(e.name, e.muscle_group)}<h3 class="grow">${esc(e.name)}</h3></a>${e.notes ? `<div class="small muted">${esc(e.notes)}</div>` : ''}
      <table class="detail-sets">${e.sets.map((s) => {
        let isPr = false;
        for (let i = pending.length - 1; s.set_type !== 'warmup' && i >= 0; i--) {
          if (pending[i].weight_kg === s.weight_kg && pending[i].reps === s.reps) { pending.splice(i, 1); isPr = true; }
        }
        return `<tr><td><span>${setLabel(s.set_type, s.set_type === 'warmup' ? 0 : ++n)}</span></td><td><b>${setText(e, s)}</b>${isPr ? '<span class="pr">PR</span>' : ''}</td></tr>`;
      }).join('')}</table></div>`;
    }).join('')}
    <div class="stack" style="margin-top:18px">
      <button class="btn primary block" data-repeat>Repeat this workout</button>
      <div class="row"><button class="btn grow" data-edit>Edit</button><button class="btn grow" data-routine>Save as routine</button></div>
      <button class="btn danger block" data-del>Delete workout</button></div>`;
  if (celebrate) {
    celebrate = false;
    const nPr = $$('.pr', view).length;
    setTimeout(() => { if (settings.confetti) confetti(); if (nPr) toast(`🏆 ${nPr} new personal record${nPr > 1 ? 's' : ''}!`, 3200); }, 250);
  }
  $('[data-repeat]').onclick = () => startWorkout({ from: w });
  $('[data-edit]').onclick = () => editWorkout(w);
  $('[data-routine]').onclick = async () => {
    const name = prompt('Routine name', w.name); if (!name) return;
    const exercises = w.exercises.map((e) => {
      const work = e.sets.filter((s) => s.set_type !== 'warmup');
      return { exercise_id: e.exercise_id, target_sets: work.length || 1, target_reps: work[0]?.reps != null ? String(work[0].reps) : null, target_weight_kg: work[0]?.weight_kg ?? null };
    });
    const r = await api('/routines', { method: 'POST', body: { name, exercises } });
    toast('Routine saved'); go(`#/routines/${r.id}`);
  };
  $('[data-del]').onclick = async () => {
    if (!confirm('Delete this workout permanently?')) return;
    await api(`/workouts/${id}`, { method: 'DELETE' }); toast('Deleted'); go('#/');
  };
}

/* ---- exercises */
async function viewExercises() {
  setTop('Exercises', { back: '#/more', right: '<button class="btn ghost sm" data-new>New</button>' });
  const all = await getExercises(true);
  const groups = [...new Set(all.map((e) => e.muscle_group))].sort();
  let mg = '';
  view.innerHTML = `<input class="field" type="search" placeholder="Search ${all.length} exercises" data-q><div class="filters" data-f><button class="on" data-g="">All</button>${groups.map((g) => `<button data-g="${esc(g)}">${esc(g)}</button>`).join('')}</div><div class="list" data-list></div>`;
  $('[data-f]').onclick = (e) => { const b = e.target.closest('[data-g]'); if (!b) return; mg = b.dataset.g; $$('[data-f] button').forEach((x) => x.classList.toggle('on', x === b)); draw(); };
  const draw = () => {
    const q = $('[data-q]').value.toLowerCase().split(/\s+/).filter(Boolean);
    const rows = all.filter((e) => (!mg || e.muscle_group === mg) && q.every((w) => e.name.toLowerCase().includes(w)));
    $('[data-list]').innerHTML = rows.map((e) => `<a class="item" href="#/exercises/${e.id}">${avatar(e.name, e.muscle_group)}<div class="grow"><div class="t">${esc(e.name)}</div><div class="small muted">${esc(e.muscle_group)} · ${esc(e.equipment)}</div></div>${e.times_logged ? `<span class="chip">${e.times_logged}×</span>` : ''}</a>`).join('') || '<div class="empty">No matches</div>';
  };
  $('[data-q]').oninput = draw;
  $('[data-new]', topbar).onclick = async () => { const ex = await newExerciseForm($('[data-q]').value); if (ex) go(`#/exercises/${ex.id}`); };
  draw();
}

function lineChart(points, { unit = 'kg', h = 170 } = {}) {
  if (points.length < 2) return '<div class="empty small">Log this exercise a few more times to see a trend.</div>';
  const W = 340; const H = h; const L = 34; const R = 8; const T = 10; const B = 22;
  const ys = points.map((p) => p.y); let lo = Math.min(...ys); let hi = Math.max(...ys);
  if (hi === lo) { hi += 1; lo -= 1; }
  const pad = (hi - lo) * 0.1; lo -= pad; hi += pad;
  const xs = points.map((p) => +new Date(p.x)); const x0 = Math.min(...xs); const x1 = Math.max(...xs) || x0 + 1;
  const sx = (x) => L + ((x - x0) / (x1 - x0 || 1)) * (W - L - R);
  const sy = (y) => T + (1 - (y - lo) / (hi - lo)) * (H - T - B);
  const path = points.map((p, i) => `${i ? 'L' : 'M'}${sx(+new Date(p.x)).toFixed(1)},${sy(p.y).toFixed(1)}`).join('');
  const ticks = [lo + pad, (lo + hi) / 2, hi - pad];
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Trend chart">
    ${ticks.map((t) => `<line x1="${L}" x2="${W - R}" y1="${sy(t)}" y2="${sy(t)}" stroke="var(--line)"/><text x="${L - 4}" y="${sy(t) + 3}" text-anchor="end">${Math.round(t)}</text>`).join('')}
    <defs><linearGradient id="lg" x1="0" x2="1"><stop offset="0" style="stop-color:var(--g1)"/><stop offset="1" style="stop-color:var(--g3)"/></linearGradient><linearGradient id="la" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style="stop-color:var(--g2)" stop-opacity=".28"/><stop offset="1" style="stop-color:var(--g2)" stop-opacity="0"/></linearGradient></defs>
    <path d="${path}L${sx(Math.max(...xs)).toFixed(1)},${H - B}L${sx(Math.min(...xs)).toFixed(1)},${H - B}Z" fill="url(#la)" class="area"/>
    <path class="draw" pathLength="1" d="${path}" fill="none" stroke="url(#lg)" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>
    ${points.map((p) => `<circle cx="${sx(+new Date(p.x))}" cy="${sy(p.y)}" r="3.5" fill="var(--bg)" style="stroke:var(--g2)" stroke-width="2"/>`).join('')}
    <text x="${L}" y="${H - 4}">${fmtDate(points[0].x, { day: 'numeric', month: 'short' })}</text>
    <text x="${W - R}" y="${H - 4}" text-anchor="end">${fmtDate(points.at(-1).x, { day: 'numeric', month: 'short' })}</text>
    <text x="${W - R}" y="${T + 2}" text-anchor="end">${unit}</text></svg>`;
}

async function viewExercise(id) {
  const h = await api(`/exercises/${id}/history?limit=50`);
  const ex = h.exercise;
  setTop(ex.name, { back: '#/exercises' });
  const rec = h.records;
  const metric = ex.kind === 'weight_reps' ? 'best_e1rm_kg' : ex.kind === 'duration' ? 'max_duration_s' : 'max_reps';
  const unit = ex.kind === 'weight_reps' ? 'kg (est. 1RM)' : ex.kind === 'duration' ? 'sec' : 'reps';
  const pts = h.sessions.filter((s) => s[metric]).map((s) => ({ x: s.started_at, y: s[metric] })).reverse();
  const recTile = (label, r, fmt) => (r ? `<div class="card"><b>${fmt(r)}</b><span class="small muted">${label}<br>${fmtDate(r.date, { day: 'numeric', month: 'short', year: '2-digit' })}</span></div>` : '');
  const setStr = (s) => (ex.kind === 'duration' ? fmtSec(s.duration_s || 0) : ex.kind === 'reps_only' ? `${s.reps ?? 0}${s.weight_kg ? ` (+${fmtNum(s.weight_kg)})` : ''}` : `${fmtNum(s.weight_kg) || 0}×${s.reps ?? 0}`);
  view.innerHTML = `<div class="small muted" style="text-transform:capitalize">${esc(ex.muscle_group)} · ${esc(ex.equipment)}</div>
    <h2>Records</h2>
    ${rec ? `<div class="stat-grid">
      ${recTile('Est. 1RM', rec.best_e1rm, (r) => `${fmtNum(r.value)} kg`)}
      ${recTile('Heaviest', rec.heaviest_weight, (r) => `${fmtNum(r.value)} kg × ${r.reps}`)}
      ${recTile('Most reps', rec.most_reps, (r) => `${r.value}${r.weight_kg ? ` @ ${fmtNum(r.weight_kg)} kg` : ''}`)}
      ${recTile('Best set volume', rec.best_set_volume, (r) => `${fmtNum(r.value)} kg`)}
      ${recTile('Longest', rec.longest_duration, (r) => fmtSec(r.value))}</div>` : '<div class="empty">Not logged yet.</div>'}
    <h2>Progress · ${unit}</h2><div class="card chart">${lineChart(pts, { unit })}</div>
    <h2>History</h2>
    ${h.sessions.map((s) => `<a class="card link" href="#/w/${s.workout_id}"><div class="row"><b class="grow">${esc(s.workout_name)}</b><span class="small muted">${fmtDate(s.started_at, { day: 'numeric', month: 'short', year: '2-digit' })}</span></div>
      <div class="small" style="margin-top:4px">${s.sets.map((x) => `<span class="chip" style="margin:2px 2px 0 0">${x.set_type === 'warmup' ? 'W ' : ''}${setStr(x)}</span>`).join('')}</div></a>`).join('') || '<div class="empty">No sessions yet.</div>'}`;
}

/* ---- routines */
async function viewRoutines() {
  setTop('Routines', { back: '#/more', right: '<a class="btn ghost sm" href="#/routines/new">New</a>' });
  const rs = await api('/routines');
  view.innerHTML = rs.length ? rs.map((r) => `<div class="card"><div class="row"><div class="grow"><h3>${esc(r.name)}</h3><div class="small muted">${r.exercises.length} exercise${r.exercises.length === 1 ? '' : 's'} · ${r.exercises.reduce((a, e) => a + e.target_sets, 0)} sets</div></div>
      <a class="btn sm" href="#/routines/${r.id}">Edit</a><button class="btn primary sm" data-start="${r.id}">Start</button></div>
    <ul class="exlist">${r.exercises.map((e) => `<li><b>${e.target_sets}×</b>${esc(e.name)}${e.target_reps ? ` · ${esc(e.target_reps)} reps` : ''}</li>`).join('')}</ul></div>`).join('')
    : emptyState('list', 'No routines yet. Create one, or save a finished workout as a routine.') + '<a class="btn primary block" href="#/routines/new">Create routine</a>';
  view.onclick = (e) => { const id = +e.target.closest('[data-start]')?.dataset.start; if (id) { const r = rs.find((x) => x.id === id); startWorkout({ name: r.name, routine: r }); } };
}

async function viewRoutineEdit(id) {
  view.onclick = null;
  const isNew = id === 'new';
  const r = isNew ? { name: '', notes: '', exercises: [] } : await api(`/routines/${id}`);
  setTop(isNew ? 'New routine' : 'Edit routine', { back: '#/routines', right: '<button class="btn primary sm" data-save>Save</button>' });
  const draw = () => {
    view.innerHTML = `<label class="lbl">Name</label><input class="field" data-name value="${esc(r.name)}" placeholder="e.g. Push day">
      ${r.exercises.map((e, i) => `<div class="card" data-i="${i}" style="margin-top:10px"><div class="row"><b class="grow">${esc(e.name)}</b><button class="btn ghost sm" data-up>↑</button><button class="btn ghost sm danger" data-rm>×</button></div>
        <div class="row" style="margin-top:6px"><div class="grow"><label class="lbl">Sets</label><input class="field" inputmode="numeric" data-k="target_sets" value="${e.target_sets ?? 3}"></div>
        <div class="grow"><label class="lbl">Reps</label><input class="field" data-k="target_reps" value="${esc(e.target_reps ?? '')}" placeholder="8-12"></div>
        <div class="grow"><label class="lbl">kg</label><input class="field" inputmode="decimal" data-k="target_weight_kg" value="${fmtNum(e.target_weight_kg)}"></div></div></div>`).join('')}
      <div class="stack" style="margin-top:14px"><button class="btn block" data-add>+ Add exercises</button>
      <textarea class="field" data-notes placeholder="Notes">${esc(r.notes || '')}</textarea>
      ${isNew ? '' : '<button class="btn danger block" data-del>Delete routine</button>'}</div>`;
    $('[data-name]').oninput = (e) => { r.name = e.target.value; };
    $('[data-notes]').oninput = (e) => { r.notes = e.target.value; };
    view.oninput = (e) => { const k = e.target.dataset.k; if (!k) return; const i = +e.target.closest('[data-i]').dataset.i; r.exercises[i][k] = e.target.value; };
    $('[data-add]').onclick = async () => { (await pickExercises()).forEach((x) => r.exercises.push({ exercise_id: x.id, name: x.name, target_sets: 3, target_reps: '', target_weight_kg: null })); draw(); };
    $$('[data-rm]').forEach((b) => { b.onclick = () => { r.exercises.splice(+b.closest('[data-i]').dataset.i, 1); draw(); }; });
    $$('[data-up]').forEach((b) => { b.onclick = () => { const i = +b.closest('[data-i]').dataset.i; if (i > 0) { [r.exercises[i - 1], r.exercises[i]] = [r.exercises[i], r.exercises[i - 1]]; draw(); } }; });
    const del = $('[data-del]');
    if (del) del.onclick = async () => { if (!confirm('Delete this routine?')) return; await api(`/routines/${id}`, { method: 'DELETE' }); go('#/routines'); };
  };
  draw();
  $('[data-save]', topbar).onclick = async () => {
    try {
      const body = { name: r.name, notes: r.notes, exercises: r.exercises.map((e) => ({ exercise_id: e.exercise_id, target_sets: parseInt(e.target_sets, 10) || 1, target_reps: e.target_reps || null, target_weight_kg: e.target_weight_kg === '' || e.target_weight_kg == null ? null : +String(e.target_weight_kg).replace(',', '.') })) };
      isNew ? await api('/routines', { method: 'POST', body }) : await api(`/routines/${id}`, { method: 'PUT', body });
      toast('Routine saved'); go('#/routines');
    } catch (e) { toast(e.message); }
  };
}

/* ---- stats */
async function viewStats(days = +(store.get('ironbook.statsDays') || 30)) {
  view.oninput = null; view.onclick = null;
  setTop('Progress', { right: '<a class="btn ghost sm" href="/api/export" download>Export</a>' });
  const [s, hl] = await Promise.all([api(`/stats?days=${days}`), api('/load?weeks=12')]);
  const wk = s.weekly;
  const maxV = Math.max(1, ...wk.map((w) => w.volume_kg));
  const bw = wk.length ? Math.min(40, 300 / wk.length - 6) : 0;
  const bars = wk.length ? `<svg viewBox="0 0 340 150" role="img" aria-label="Weekly volume"><defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style="stop-color:var(--g1)"/><stop offset="1" style="stop-color:var(--g3)"/></linearGradient></defs>${wk.map((w, i) => {
    const x = 30 + i * (300 / wk.length); const hgt = (w.volume_kg / maxV) * 110;
    return `<rect x="${x}" y="${125 - hgt}" width="${bw}" height="${Math.max(hgt, 1)}" rx="6" fill="url(#bg)" class="bar-grow" style="animation-delay:${i * 60}ms"><title>${w.week_start}: ${fmtKg(w.volume_kg)}, ${w.workouts} workouts</title></rect><text x="${x + bw / 2}" y="140" text-anchor="middle">${fmtDate(w.week_start, { day: 'numeric', month: 'numeric' })}</text>`;
  }).join('')}<text x="2" y="14">${fmtKg(maxV)}</text></svg>` : '<div class="empty small">No data in this range.</div>';
  view.innerHTML = `<div class="seg" data-seg>${[7, 30, 90, 365].map((d) => `<button class="${d === days ? 'on' : ''}" data-d="${d}">${d === 365 ? '1y' : `${d}d`}</button>`).join('')}</div>
    <div class="stat-grid" style="margin-top:12px">
      <div class="card feature"><b>${s.workouts}</b><span class="small muted">Workouts</span></div>
      <div class="card"><b>${fmtKg(s.volume_kg)}</b><span class="small muted">Volume</span></div>
      <div class="card"><b>${s.working_sets}</b><span class="small muted">Working sets</span></div>
      <div class="card"><b>${fmtDur(s.avg_duration_min)}</b><span class="small muted">Avg duration</span></div></div>
    <div class="dk-cols"><div class="dk-col"><h2>Muscle heatmap</h2><div class="card heat" data-heat></div></div>
    <div class="dk-col"><h2>Hybrid load</h2><div class="card" data-hybrid></div>
    <h2>Weekly volume</h2><div class="card chart">${bars}</div></div></div>
    <p class="small muted" style="margin-top:20px">${s.all_time_workouts} workouts logged all-time.</p>`;
  await renderHeatmap($('[data-heat]'));
  renderHybrid($('[data-hybrid]'), hl);
  $('[data-seg]').onclick = (e) => { const d = +e.target.dataset.d; if (d) { store.set('ironbook.statsDays', d); viewStats(d).then(() => countUps(view)); } };
}

/* ------------------------------------------------------------------ muscle heatmap + hybrid load */
// Body regions for the left half of each figure (viewBox 0 0 200 400, centre line x=100); the right half is mirrored.
const BODY = {
  front: {
    chest: 'M98 72 L98 112 Q87 119 75 113 Q66 106 67 92 Q69 79 81 73 Q90 70 98 72 Z',
    front_delts: 'M79 70 Q68 76 65 90 Q63 99 58 104 Q52 99 52 89 Q53 74 65 67 Q72 65 79 70 Z',
    side_delts: 'M62 66 Q50 70 47 84 Q45 95 49 103 L52 100 Q49 88 53 78 Q56 71 62 66 Z',
    traps: 'M91 56 Q84 63 70 65 Q80 67 92 66 Z',
    biceps: 'M50 108 Q45 122 47 140 Q53 146 59 141 Q64 124 61 107 Q56 103 50 108 Z',
    forearms: 'M46 147 Q39 168 39 192 Q44 196 49 193 Q57 172 59 148 Q53 152 46 147 Z',
    abs: 'M89 120 L98 120 L98 178 Q92 178 89 174 Q87 147 89 120 Z',
    obliques: 'M86 118 Q76 118 72 126 Q71 150 75 166 Q80 175 87 176 Q84 147 86 118 Z',
    quads: 'M73 190 Q64 222 68 260 Q76 268 86 264 Q94 234 95 204 Q85 199 73 190 Z',
    adductors: 'M97 204 Q95 236 89 264 L94 263 Q99 235 99 206 Z',
    calves: 'M70 284 Q64 314 70 352 L80 354 Q88 320 86 286 Q78 290 70 284 Z',
  },
  back: {
    traps: 'M93 50 L100 50 L100 106 Q93 99 88 88 Q81 75 66 69 Q82 64 93 50 Z',
    rear_delts: 'M66 69 Q55 71 51 85 Q49 95 53 102 Q58 93 64 87 Q71 79 80 76 Z',
    side_delts: 'M62 66 Q50 70 47 84 Q45 95 49 103 L52 100 Q49 88 53 78 Q56 71 62 66 Z',
    upper_back: 'M100 108 L100 126 Q91 123 86 113 Q82 101 84 89 Q91 100 100 108 Z',
    lats: 'M82 88 Q71 93 70 108 Q72 134 86 156 L99 158 L99 129 Q88 125 83 112 Q79 100 82 88 Z',
    lower_back: 'M87 159 L99 161 L99 184 L85 182 Q84 169 87 159 Z',
    triceps: 'M50 108 Q45 122 47 140 Q53 146 59 141 Q64 124 61 107 Q56 103 50 108 Z',
    forearms: 'M46 147 Q39 168 39 192 Q44 196 49 193 Q57 172 59 148 Q53 152 46 147 Z',
    glutes: 'M99 188 L99 224 Q86 232 75 222 Q68 206 74 193 Q85 185 99 188 Z',
    hamstrings: 'M75 228 Q66 248 70 272 Q78 278 86 274 Q94 252 96 230 Q86 234 75 228 Z',
    adductors: 'M97 230 Q95 252 89 274 L94 273 Q99 252 99 231 Z',
    calves: 'M70 284 Q61 302 65 324 Q70 344 75 354 L82 354 Q90 322 86 286 Q78 290 70 284 Z',
  },
};
// Non-muscle parts drawn as a quiet silhouette.
const BODY_BASE = 'M100 8 Q117 8 117 30 Q117 46 108 51 L109 60 Q126 66 134 68 Q150 72 153 88 Q156 100 152 110 Q156 124 153 142 Q161 166 161 194 Q162 206 156 210 Q150 212 150 200 L148 194 Q141 172 140 150 Q137 136 138 124 L130 112 Q130 150 125 168 Q128 182 126 196 Q136 228 132 262 Q128 270 122 276 Q136 314 130 354 Q132 364 136 372 L116 374 Q116 364 118 352 Q112 320 114 286 Q112 278 114 270 Q106 236 104 206 L100 204 L96 206 Q94 236 86 270 Q88 278 86 286 Q88 320 82 352 Q84 364 84 374 L64 372 Q68 364 70 354 Q64 314 78 276 Q72 270 68 262 Q64 228 74 196 Q72 182 75 168 Q70 150 70 112 L62 124 Q63 136 60 150 Q59 172 52 194 L50 200 Q50 212 44 210 Q38 206 39 194 Q39 166 47 142 Q44 124 48 110 Q44 100 47 88 Q50 72 66 68 Q74 66 91 60 L92 51 Q83 46 83 30 Q83 8 100 8 Z';
const HEAT_LABEL = { none: 'Not trained', low: 'Low (<5)', building: 'Building (5-9)', optimal: 'Target (10-20)', high: 'High (20+)' };

function bodyFigure(side, byMuscle, sel) {
  const paths = Object.entries(BODY[side]).map(([m, d], i) => {
    const st = byMuscle[m]?.status || 'none';
    return `<path d="${d}" data-m="${m}" class="mz h-${st}${sel === m ? ' sel' : ''}" style="animation-delay:${80 + i * 35}ms"/>`;
  }).join('');
  return `<svg viewBox="30 0 140 404" class="body-fig" role="img" aria-label="${side} view">
    <path d="${BODY_BASE}" class="body-base"/>
    <g>${paths}</g><g transform="translate(200 0) scale(-1 1)">${paths}</g>
    ${side === 'front' ? '<path d="M98.5 132h-8M98.5 146h-8M98.5 160h-8" class="abs-lines"/><path d="M101.5 132h8M101.5 146h8M101.5 160h8" class="abs-lines"/>' : ''}
    <text x="100" y="396" text-anchor="middle">${side === 'front' ? 'Front' : 'Back'}</text></svg>`;
}

function muscleDetail(m) {
  if (!m) return '<div class="small muted">Tap a muscle to see what trained it.</div>';
  const delta = m.sets - m.avg_prev;
  const trend = m.avg_prev || m.sets ? `<span class="trend ${delta >= 0 ? 'up' : 'down'}">${delta >= 0 ? '▲' : '▼'} ${fmtNum(Math.abs(Math.round(delta * 10) / 10))} vs avg</span>` : '';
  const tops = m.top_exercises.map((t) => `<li><span>${esc(t.name)}</span><b>${t.sets} sets</b></li>`).join('');
  return `<div class="md-head"><span class="dot h-${m.status}"></span><b>${esc(m.label)}</b><span class="md-n">${fmtNum(m.sets)}</span><span class="small muted">sets</span>${trend}</div>
    <div class="small muted">${m.direct_sets} direct · ${m.indirect_sets} as a helper (½) · prev 4-week avg ${fmtNum(m.avg_prev)}</div>
    ${tops ? `<ul class="md-ex">${tops}</ul>` : '<div class="small muted" style="margin-top:6px">Nothing hit it in this window.</div>'}`;
}

let heatState = { offset: 0, sel: null };
async function renderHeatmap(box, { animate = true } = {}) {
  const end = new Date(); end.setDate(end.getDate() - heatState.offset * 7);
  const d = await api(`/muscles?days=7&end=${localISO(end)}`);
  const by = Object.fromEntries(d.muscles.map((m) => [m.muscle, m]));
  const lag = d.muscles.filter((m) => m.sets > 0 && m.sets < d.target_sets_per_week[0]).sort((a, b) => a.sets - b.sets);
  const untrained = d.muscles.filter((m) => !m.sets);
  const range = heatState.offset === 0 ? 'Last 7 days' : `${fmtDay(d.from, { day: 'numeric', month: 'short' })} – ${fmtDay(d.to, { day: 'numeric', month: 'short' })}`;
  box.innerHTML = `<div class="heat-nav"><button data-hn="1" aria-label="Previous week">‹</button><span>${range}</span><button data-hn="-1" ${heatState.offset === 0 ? 'disabled' : ''} aria-label="Next week">›</button></div>
    <div class="bodies${animate ? ' anim' : ''}">${bodyFigure('front', by, heatState.sel)}${bodyFigure('back', by, heatState.sel)}</div>
    <div class="heat-legend">${['none', 'low', 'building', 'optimal', 'high'].map((s) => `<span><i class="dot h-${s}"></i>${HEAT_LABEL[s]}</span>`).join('')}</div>
    <div class="muscle-detail" data-md>${muscleDetail(by[heatState.sel])}</div>
    ${lag.length ? `<div class="lagging"><div class="lbl">Below ${d.target_sets_per_week[0]} sets</div><div class="chips">${lag.map((m) => `<button class="chip h-${m.status}" data-pick="${m.muscle}">${esc(m.label)} <b>${fmtNum(m.sets)}</b></button>`).join('')}</div></div>` : ''}
    ${untrained.length ? `<div class="lagging"><div class="lbl">Not trained</div><div class="small muted">${untrained.map((m) => esc(m.label)).join(' · ')}</div></div>` : ''}
    ${!lag.length && !untrained.length ? '<div class="small" style="margin-top:10px;color:var(--good)">Every muscle hit at least 10 sets. 💪</div>' : ''}`;
  const pick = (m) => {
    heatState.sel = heatState.sel === m ? null : m;
    box.querySelectorAll('.mz').forEach((p) => p.classList.toggle('sel', p.dataset.m === heatState.sel));
    box.querySelector('[data-md]').innerHTML = muscleDetail(by[heatState.sel]);
  };
  box.onclick = (e) => {
    const n = e.target.closest('[data-hn]');
    if (n && !n.disabled) { heatState.offset = Math.max(0, heatState.offset + +n.dataset.hn); renderHeatmap(box, { animate: false }); return; }
    const p = e.target.closest('[data-m],[data-pick]');
    if (p) pick(p.dataset.m || p.dataset.pick);
  };
}

const LOAD_STATUS = {
  steady: ['Steady', 'good'], low: ['Light', 'blue'], caution: ['Climbing fast', 'warn'], spike: ['Load spike', 'bad'],
  returning: ['Building back up', 'blue'], unknown: ['Not enough data', 'muted'],
};
function renderHybrid(box, d) {
  const wk = d.weeks;
  const max = Math.max(100, ...wk.map((w) => w.total), d.current.chronic_weekly_avg);
  const W = 340, H = 170, top = 14, base = 140, n = wk.length, step = 300 / n, bw = Math.min(22, step - 6);
  const y = (v) => base - (v / max) * (base - top);
  const bars = wk.map((w, i) => {
    const x = 32 + i * step + (step - bw) / 2;
    let acc = 0;
    const seg = [['lifting', 'ld-lift'], ['running', 'ld-run'], ['other_cardio', 'ld-other']].map(([k, cls]) => {
      if (!w[k]) return '';
      const y0 = y(acc), y1 = y(acc + w[k]); acc += w[k];
      return `<rect x="${x}" y="${y1}" width="${bw}" height="${Math.max(1, y0 - y1)}" class="${cls}"/>`;
    }).join('');
    const tip = `Week of ${fmtDay(w.week_start, { day: 'numeric', month: 'short' })}${w.current ? ' (so far)' : ''}: ${w.total} total · lifting ${w.lifting} (${w.lifting_sessions}×, ${fmtKg(w.tonnage_kg)}) · running ${w.running} (${w.runs}×, ${fmtNum(w.run_km)} km)${w.other_cardio ? ` · other ${w.other_cardio}` : ''}${w.change_pct != null ? ` · ${w.change_pct > 0 ? '+' : ''}${w.change_pct}% vs previous` : ''}`;
    return `<g class="bar-grow${w.current ? ' cur' : ''}" style="animation-delay:${i * 45}ms"><title>${esc(tip)}</title>${seg}${w.spike ? `<text x="${x + bw / 2}" y="${y(w.total) - 4}" text-anchor="middle" class="spike">⚠</text>` : ''}</g>
      ${i % 2 === (n - 1) % 2 ? `<text x="${x + bw / 2}" y="${base + 14}" text-anchor="middle">${fmtDay(w.week_start, { day: 'numeric', month: 'numeric' })}</text>` : ''}`;
  }).join('');
  const cy = y(d.current.chronic_weekly_avg);
  const chart = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Weekly lifting and running load">
    <line x1="30" x2="334" y1="${base}" y2="${base}" class="axis"/>
    ${bars}
    ${d.current.chronic_weekly_avg ? `<line x1="30" x2="334" y1="${cy}" y2="${cy}" class="chronic"/><text x="334" y="${cy - 4}" text-anchor="end" class="chronic-t">usual week ${d.current.chronic_weekly_avg}</text>` : ''}
    <text x="2" y="${top + 4}">${max}</text></svg>`;
  const c = d.current;
  const [label, tone] = LOAD_STATUS[c.status] || LOAD_STATUS.unknown;
  const r = c.acwr == null ? null : Math.min(2, c.acwr);
  const gauge = `<div class="acwr"><div class="acwr-track"><span style="left:0;width:40%" class="z-low"></span><span style="left:40%;width:25%" class="z-ok"></span><span style="left:65%;width:10%" class="z-warn"></span><span style="left:75%;width:25%" class="z-bad"></span>${r != null ? `<i style="left:${(r / 2) * 100}%"></i>` : ''}</div>
    <div class="acwr-scale"><span>0</span><span style="left:40%">0.8</span><span style="left:65%">1.3</span><span style="left:75%">1.5</span><span style="left:100%">2+</span></div></div>`;
  const kinds = [['lifting', 'Lifting', 'ld-lift'], ['running', 'Running', 'ld-run'], ['other_cardio', 'Other cardio', 'ld-other']]
    .filter(([k]) => k !== 'other_cardio' || c.acute_by_kind[k] || c.chronic_by_kind[k]);
  box.innerHTML = `<div class="load-status t-${tone}">
      <div class="ls-top"><span class="status-chip t-${tone}">${label}</span><span class="ls-ratio">${c.acwr != null ? `<b>${c.acwr.toFixed(2)}</b><span class="small muted"> acute : chronic</span>` : ''}</span></div>
      <p class="small">${esc(c.message)}</p>${gauge}
      <div class="ls-split">${kinds.map(([k, lab, cls]) => `<div><span class="sw ${cls}"></span><span class="small muted">${lab}</span><b>${c.acute_by_kind[k]}</b><span class="small muted">usual ${c.chronic_by_kind[k]}</span></div>`).join('')}</div>
    </div>
    <div class="chart" style="margin-top:12px">${chart}</div>
    <div class="ld-legend"><span><i class="sw ld-lift"></i>Lifting</span><span><i class="sw ld-run"></i>Running</span>${wk.some((w) => w.other_cardio) ? '<span><i class="sw ld-other"></i>Other cardio</span>' : ''}<span><i class="sw dash"></i>Usual week</span></div>
    <details class="method"><summary>How load is counted</summary><p class="small muted">${esc(d.method)} Units are minutes × effort, so a hard hour in the gym is about 420 and a 30-minute tempo run about 240.${d.last_cardio_sync ? ` Garmin runs last synced ${fmtDay(d.last_cardio_sync.slice(0, 10), { day: 'numeric', month: 'short' })}.` : ' No Garmin runs synced yet.'}</p></details>`;
}

/* ------------------------------------------------------------------ boot */

/* ------------------------------------------------------------------ training plans */
const WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const localISO = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const fmtDay = (iso, opts = { weekday: 'short', day: 'numeric', month: 'short' }) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, opts);
const STATUS_LABEL = { done: 'Done', missed: 'Missed', skipped: 'Skipped', today: 'Today', upcoming: 'Planned' };

function targetText(e) {
  const reps = e.reps ? `${e.sets}×${esc(e.reps)}` : `${e.sets} sets`;
  return `${reps}${e.weight_kg ? ` · ${fmtNum(e.weight_kg)} kg` : ''}${e.rpe ? ` · RPE ${fmtNum(e.rpe)}` : ''}`;
}
const SUGG_LABEL = { increase: 'add weight', hold: 'hold', repeat: 'repeat', decrease: 'reset lighter', return: 'ease back in', back_off: 'lighter today', start: 'start here' };
function suggText(e) {
  const sg = e.suggested;
  if (!settings.suggest || !sg || !sg.reason || sg.action === 'plan' || (sg.weight_kg == null && sg.action === 'hold')) return '';
  const w = sg.weight_kg != null ? `${fmtNum(sg.weight_kg)} kg` : 'bodyweight';
  const sets = sg.sets && sg.sets !== e.sets ? ` · ${sg.sets} sets` : '';
  return `<button class="sugg a-${sg.action}" data-why="${esc(sg.reason)}">→ <b>${w}${sets}</b> ${SUGG_LABEL[sg.action] || ''}<i>ⓘ</i></button>`;
}
document.addEventListener('click', (e) => { const w = e.target.closest('[data-why]'); if (w) { e.stopPropagation(); toast(w.dataset.why, 5500); } }, true);
function lastText(e) {
  const l = e.last_time;
  if (!l || !l.length) return '';
  const top = l.reduce((a, b) => ((b.weight_kg || 0) > (a.weight_kg || 0) ? b : a), l[0]);
  return `Last: ${top.weight_kg != null ? `${fmtNum(top.weight_kg)} kg × ` : ''}${top.reps ?? (top.duration_s ? fmtSec(top.duration_s) : '')}${l.length > 1 ? ` (${l.length} sets)` : ''}`;
}

async function startPlanned(day) {
  if (draft && !confirm('A workout is already in progress. Discard it and start this session?')) { go('#/workout'); return; }
  const full = day.exercises && day.exercises.length && 'muscle_group' in day.exercises[0] ? day : await api(`/plan-days/${day.id}`);
  draft = { mode: 'new', id: null, name: full.name, started_at: nowIso(), routine_id: null, plan_day_id: full.id, notes: '', exercises: [] };
  for (const e of full.exercises) {
    const reps = e.reps && /^\d+$/.test(e.reps) ? +e.reps : null;
    const sg = settings.suggest && e.suggested?.reason ? e.suggested : null;
    const entry = await exerciseEntry({ id: e.exercise_id, name: e.name, kind: e.kind, muscle_group: e.muscle_group }, sg?.sets ?? e.sets, { reps, weight: sg ? sg.weight_kg : e.weight_kg });
    entry.suggestion = sg ? { weight_kg: sg.weight_kg, action: sg.action, reason: sg.reason } : null;
    draft.exercises.push(entry);
  }
  saveDraft();
  go('#/workout');
}

function sessionCard(day, { label, today = false } = {}) {
  const done = day.status === 'done';
  const btn = done
    ? `<a class="btn block" href="#/w/${day.workout_ids[0]}">View workout</a>`
    : day.skipped ? `<button class="btn block" data-unskip="${day.id}">Unskip session</button>`
      : `<button class="btn primary block ${today ? 'xl' : ''}" data-startday="${day.id}">${draft?.plan_day_id === day.id ? 'Resume session' : 'Start session'}</button>`;
  return `<section class="session ${today ? 'is-today' : ''}"><div class="row"><div class="when grow">${label}</div><span class="status-chip ${day.status}">${STATUS_LABEL[day.status]}</span></div>
    <h3>${esc(day.name)}</h3>
    <ul class="targets">${day.exercises.map((e) => `<li>${avatar(e.name, e.muscle_group)}<div class="grow"><div class="nm">${esc(e.name)}</div>${lastText(e) ? `<div class="last">${lastText(e)}</div>` : ''}${suggText(e)}</div><span class="tgt">${targetText(e)}</span></li>`).join('') || '<li class="muted">No exercises yet. Tap the day in the calendar to add some.</li>'}</ul>
    ${btn}</section>`;
}

function ring(pct) {
  const r = 32; const c = 2 * Math.PI * r; const v = Math.max(0, Math.min(100, pct ?? 0));
  return `<div class="ring"><svg viewBox="0 0 78 78"><defs><linearGradient id="ringgrad" x1="0" x2="1" y1="0" y2="1"><stop offset="0" style="stop-color:var(--g1)"/><stop offset="1" style="stop-color:var(--g3)"/></linearGradient></defs>
    <circle class="bg" cx="39" cy="39" r="${r}"/><circle class="fg" cx="39" cy="39" r="${r}" stroke-dasharray="${c}" stroke-dashoffset="${c}" data-off="${c * (1 - v / 100)}"/></svg><b>${pct == null ? '–' : `${pct}%`}</b></div>`;
}

function calendar(plan) {
  const todayIso = localISO();
  const cur = plan.summary.current_week;
  const rows = plan.weeks_detail.map((w) => {
    const cells = WD.map((_, i) => {
      const d = new Date(`${w.start}T12:00:00`); d.setDate(d.getDate() + i);
      const iso = localISO(d);
      const day = w.days.find((x) => x.date === iso);
      const isToday = iso === todayIso ? ' is-today-date' : '';
      if (!day) return `<div class="cell rest${isToday}"><span class="dn">${d.getDate()}</span></div>`;
      return `<button class="cell s-${day.status}${isToday}" data-day="${day.id}" aria-label="${esc(day.name)}, ${fmtDay(iso)}, ${STATUS_LABEL[day.status]}"><span class="dn">${d.getDate()}</span><span class="lb">${esc(day.name.split(/\s+/)[0].slice(0, 6))}</span></button>`;
    }).join('');
    return `<div class="cal-row ${w.week === cur ? 'current' : ''}"><span class="wk">W${w.week}</span>${cells}</div>`;
  }).join('');
  return `<div class="cal"><div class="cal-row head"><span></span>${WD.map((d) => `<span>${d[0]}</span>`).join('')}</div>${rows}
    <div class="legend"><span><i style="background:var(--grad)"></i>Done</span><span><i style="border:1.5px dashed var(--accent)"></i>Today</span><span><i style="background:var(--surface-3)"></i>Planned</span><span><i style="background:color-mix(in srgb,var(--bad) 35%,transparent)"></i>Missed</span><span><i style="background:repeating-linear-gradient(135deg,var(--surface-3) 0 2px,transparent 2px 4px)"></i>Skipped</span></div></div>`;
}

async function viewPlan() {
  setTop('Plan', { right: '<a class="btn ghost sm" href="#/plan/new">New</a>' });
  const [plan, all] = await Promise.all([api('/plans/active'), api('/plans')]);
  const others = all.filter((p) => !plan || p.id !== plan.id);
  const otherList = others.length ? `<h2>Other plans</h2>${others.map((p) => `<div class="card"><div class="plan-item"><div class="grow"><h3>${esc(p.name)}</h3><div class="small muted">${fmtDay(p.start_date, { day: 'numeric', month: 'short' })} → ${fmtDay(p.end_date, { day: 'numeric', month: 'short' })} · ${p.summary.done}/${p.summary.sessions} done</div>
      <div class="bar"><i style="width:${p.summary.sessions ? (100 * p.summary.done) / p.summary.sessions : 0}%"></i></div></div><button class="btn sm" data-activate="${p.id}">Make active</button></div></div>`).join('')}` : '';
  if (!plan) {
    view.innerHTML = `${emptyState('list', 'No active training plan yet.<br>Build one here from your routines, or ask your agent to create one over MCP.')}<a class="btn primary block" href="#/plan/new">Create a plan</a>${otherList}`;
    bindPlanList();
    return;
  }
  const s = plan.summary;
  const [todayDay, readiness] = await Promise.all([plan.today ? api(`/plan-days/${plan.today.id}`) : null, api('/readiness/today').catch(() => null)]);
  const nextDay = !todayDay && plan.next_session ? await api(`/plan-days/${plan.next_session.id}`) : null;
  view.innerHTML = `<section class="plan-head"><div class="kicker">${s.finished ? 'Finished' : s.current_week ? `Week ${s.current_week} of ${plan.weeks}` : `Starts ${fmtDay(plan.start_date)}`}</div>
      <h3>${esc(plan.name)}</h3>${goalChips(plan.goal)}
      <div class="ring-row">${ring(s.adherence_pct)}<div class="ring-stats"><div><b>${s.done}/${s.sessions}</b>sessions done</div><div><b>${s.missed}</b>missed</div><div><b>${s.upcoming + s.today}</b>to go</div><div><b>${s.skipped}</b>skipped</div></div></div></section>
    <div class="dk-cols"><div class="dk-col">${readinessCard(readiness)}
    <h2>${todayDay ? 'Today' : 'Next up'}</h2>
    ${todayDay ? sessionCard(todayDay, { label: `${fmtDay(todayDay.date)} · Week ${todayDay.week}`, today: true })
      : nextDay ? `<div class="small muted" style="margin:-4px 2px 10px">Rest day today.</div>${sessionCard(nextDay, { label: `${fmtDay(nextDay.date)} · Week ${nextDay.week}` })}`
        : emptyState('bolt', 'No more sessions in this plan.')}</div>
    <div class="dk-col"><h2>Calendar</h2>${calendar(plan)}
    <div class="row" style="margin-top:14px"><button class="btn grow" data-planmenu>Plan options</button></div>
    ${otherList}</div></div>`;
  requestAnimationFrame(() => setTimeout(() => $$('.ring .fg').forEach((c) => { c.style.strokeDashoffset = c.dataset.off; }), 60));
  view.onclick = async (e) => {
    const t = e.target.closest('[data-day],[data-startday],[data-unskip],[data-activate],[data-planmenu],[data-checkin]');
    if (!t) return;
    if ('checkin' in t.dataset) openCheckin(readiness);
    else if (t.dataset.day) openDaySheet(+t.dataset.day);
    else if (t.dataset.startday) startPlanned(todayDay?.id === +t.dataset.startday ? todayDay : nextDay);
    else if (t.dataset.unskip) { await api(`/plan-days/${t.dataset.unskip}`, { method: 'PATCH', body: { skipped: false } }); router({ quiet: true }); }
    else if (t.dataset.activate) { await api(`/plans/${t.dataset.activate}`, { method: 'PATCH', body: { active: true } }); toast('Plan activated'); router({ quiet: true }); }
    else if ('planmenu' in t.dataset) planMenu(plan);
  };
}

function readinessCard(r) {
  if (!r) return '';
  const comps = (r.components || []).map((c) => `<span>${esc(c.name)} <b>${esc(c.detail)}</b></span>`).join('');
  const checked = r.energy != null || r.soreness != null || r.motivation != null;
  return `<section class="ready band-${r.band}"><div class="ready-score num">${r.score ?? '–'}</div>
    <div class="grow"><div class="kicker">Readiness today</div><div class="advice">${esc(r.advice)}</div>${comps ? `<div class="comps">${comps}</div>` : ''}</div>
    <button class="btn sm" data-checkin>${checked ? 'Edit' : 'Check in'}</button></section>`;
}

function openCheckin(r) {
  const vals = { energy: r?.energy ?? null, soreness: r?.soreness ?? null, motivation: r?.motivation ?? null };
  const rows = [['energy', 'Energy', 'drained', 'great'], ['soreness', 'Soreness', 'none', 'very sore'], ['motivation', 'Motivation', 'low', 'high']];
  openSheet('How do you feel today?', `${rows.map(([k, l, lo, hi]) => `<div class="ci-row"><div class="row"><b class="grow">${l}</b><span class="small muted">1 ${lo} · 5 ${hi}</span></div>
      <div class="seg" data-k="${k}">${[1, 2, 3, 4, 5].map((v) => `<button class="${vals[k] === v ? 'on' : ''}" data-v="${v}">${v}</button>`).join('')}</div></div>`).join('')}
    <div class="small muted" style="margin:12px 2px 0">Combined with last night's sleep and HRV from Garmin when those have been synced.</div>
    <button class="btn primary block" data-save style="margin-top:14px">Save check-in</button>`, { onMount(m, close) {
    $('.sheet-body', m).onclick = async (e) => {
      const b = e.target.closest('[data-v]');
      if (b) { const k = b.closest('[data-k]').dataset.k; vals[k] = +b.dataset.v; $$(`[data-k="${k}"] button`, m).forEach((x) => x.classList.toggle('on', x === b)); return; }
      if (e.target.closest('[data-save]')) {
        if (Object.values(vals).every((v) => v == null)) { toast('Pick at least one'); return; }
        const out = await api('/readiness/today', { method: 'PUT', body: vals });
        close(); toast(`Readiness ${out.score}: ${out.advice}`, 3500); router({ quiet: true });
      }
    };
  } });
}

function bindPlanList() {
  view.onclick = async (e) => {
    const t = e.target.closest('[data-activate]');
    if (t) { await api(`/plans/${t.dataset.activate}`, { method: 'PATCH', body: { active: true } }); toast('Plan activated'); router({ quiet: true }); }
  };
}

function planMenu(plan) {
  openSheet(plan.name, `<div class="stack">
    <label class="lbl">Name</label><input class="field" data-pn value="${esc(plan.name)}">
    <label class="lbl">Goal</label><input class="field" data-pg value="${esc(plan.goal || '')}" placeholder="e.g. Squat 140 kg; 5K under 20 min">
    <label class="lbl">Length (weeks)</label><input class="field" data-pw inputmode="numeric" value="${plan.weeks}">
    <button class="btn primary block" data-save>Save changes</button>
    <button class="btn block" data-archive>Archive plan</button>
    <button class="btn block danger" data-del>Delete plan</button>
    <p class="small muted">Shortening a plan removes the sessions after the new end. Your logged workouts are always kept.</p></div>`, {
    onMount(m, close) {
      $('[data-save]', m).onclick = async () => {
        try {
          await api(`/plans/${plan.id}`, { method: 'PATCH', body: { name: $('[data-pn]', m).value, goal: $('[data-pg]', m).value, weeks: parseInt($('[data-pw]', m).value, 10) || plan.weeks } });
          close(); toast('Plan updated'); router({ quiet: true });
        } catch (err) { toast(err.message); }
      };
      $('[data-archive]', m).onclick = async () => { await api(`/plans/${plan.id}`, { method: 'PATCH', body: { archived: true } }); close(); toast('Plan archived'); router({ quiet: true }); };
      $('[data-del]', m).onclick = async () => {
        if (!confirm(`Delete "${plan.name}" and all its planned sessions? Logged workouts are kept.`)) return;
        await api(`/plans/${plan.id}`, { method: 'DELETE' }); close(); toast('Plan deleted'); router({ quiet: true });
      };
    },
  });
}

async function openDaySheet(dayId) {
  const day = await api(`/plan-days/${dayId}`);
  let editing = false;
  const items = day.exercises.map((e) => ({ ...e }));
  const close = openSheet(`${day.name}`, '<div data-body></div>', {
    onMount(m, closeFn) {
      const body = $('[data-body]', m);
      const draw = () => {
        if (!editing) {
          body.innerHTML = `<div class="row" style="margin-bottom:10px"><span class="small muted grow">${fmtDay(day.date, { weekday: 'long', day: 'numeric', month: 'long' })} · Week ${day.week}</span><span class="status-chip ${day.status}">${STATUS_LABEL[day.status]}</span></div>
            ${day.notes ? `<p class="small">${esc(day.notes)}</p>` : ''}
            <ul class="targets">${items.map((e) => `<li>${avatar(e.name, e.muscle_group)}<div class="grow"><div class="nm">${esc(e.name)}</div>${lastText(e) ? `<div class="last">${lastText(e)}</div>` : ''}${suggText(e)}</div><span class="tgt">${targetText(e)}</span></li>`).join('') || '<li class="muted">No exercises planned.</li>'}</ul>
            <div class="stack">
              ${day.status === 'done' ? `<a class="btn primary block" href="#/w/${day.workout_ids[0]}">View workout</a>` : `<button class="btn primary block" data-a="start">Start session</button>`}
              <div class="row"><button class="btn grow" data-a="edit">Edit targets</button><button class="btn grow" data-a="skip">${day.skipped ? 'Unskip' : 'Skip'}</button></div>
              <div class="row"><input class="field grow" type="date" data-move value="${day.date}" aria-label="Move to date"><button class="btn" data-a="move">Move</button></div>
              <button class="btn block danger" data-a="delete">Remove session</button></div>`;
        } else {
          body.innerHTML = `<label class="lbl">Session name</label><input class="field" data-name value="${esc(day.name)}">
            <div class="edit-ex" style="border:0;padding-bottom:0"><span class="hd" style="text-align:left">Exercise</span><span class="hd">Sets</span><span class="hd">Reps</span><span class="hd">kg</span><span></span></div>
            <div data-rows>${items.map((e, i) => `<div class="edit-ex" data-i="${i}"><span class="nm">${esc(e.name)}</span><input data-k="sets" inputmode="numeric" value="${e.sets ?? ''}"><input data-k="reps" value="${esc(e.reps ?? '')}" placeholder="8-12"><input data-k="weight_kg" inputmode="decimal" value="${fmtNum(e.weight_kg)}"><button class="del-set" data-rm="${i}" aria-label="Remove">×</button></div>`).join('')}</div>
            <div class="stack" style="margin-top:12px"><button class="btn block" data-a="add">+ Add exercises</button>
            <button class="btn primary block" data-a="save">Save session</button><button class="btn block ghost" data-a="cancel">Cancel</button></div>`;
        }
      };
      body.oninput = (e) => {
        const k = e.target.dataset.k; if (!k) return;
        const i = +e.target.closest('[data-i]').dataset.i;
        items[i][k] = e.target.value;
      };
      body.onclick = async (e) => {
        const rm = e.target.closest('[data-rm]');
        if (rm) { items.splice(+rm.dataset.rm, 1); draw(); return; }
        const a = e.target.closest('[data-a]')?.dataset.a; if (!a) return;
        try {
          if (a === 'start') { closeFn(); startPlanned(day); }
          else if (a === 'edit') { editing = true; draw(); }
          else if (a === 'cancel') { editing = false; items.splice(0, items.length, ...day.exercises.map((x) => ({ ...x }))); draw(); }
          else if (a === 'add') {
            const picked = await pickExercises();
            picked.forEach((x) => items.push({ exercise_id: x.id, name: x.name, muscle_group: x.muscle_group, kind: x.kind, sets: 3, reps: '', weight_kg: null }));
            draw();
          } else if (a === 'save') {
            const exercises = items.map((x) => ({ exercise_id: x.exercise_id, sets: parseInt(x.sets, 10) || 1, reps: x.reps || null, weight_kg: x.weight_kg === '' || x.weight_kg == null ? null : +String(x.weight_kg).replace(',', '.'), rpe: x.rpe ?? null, notes: x.notes ?? null }));
            await api(`/plan-days/${day.id}`, { method: 'PATCH', body: { name: $('[data-name]', body).value, exercises } });
            closeFn(); toast('Session updated'); router({ quiet: true });
          } else if (a === 'skip') {
            await api(`/plan-days/${day.id}`, { method: 'PATCH', body: { skipped: !day.skipped } });
            closeFn(); toast(day.skipped ? 'Session restored' : 'Session skipped'); router({ quiet: true });
          } else if (a === 'move') {
            const to = $('[data-move]', body).value;
            if (!to || to === day.date) return;
            await api(`/plan-days/${day.id}`, { method: 'PATCH', body: { move_to: to } });
            closeFn(); toast(`Moved to ${fmtDay(to)}`); router({ quiet: true });
          } else if (a === 'delete') {
            if (!confirm(`Remove ${day.name} on ${fmtDay(day.date)} from the plan?`)) return;
            await api(`/plan-days/${day.id}`, { method: 'DELETE' });
            closeFn(); toast('Session removed'); router({ quiet: true });
          }
        } catch (err) { toast(err.message, 3500); }
      };
      draw();
    },
  });
  void close;
}

async function viewPlanNew() {
  setTop('New plan', { back: '#/plan', right: '<button class="btn primary sm" data-create>Create</button>' });
  const routines = await api('/routines');
  const slots = {}; // weekday index -> { routine_id | null, name }
  const opts = (sel) => `<option value="">Empty session</option>${routines.map((r) => `<option value="${r.id}" ${sel === r.id ? 'selected' : ''}>${esc(r.name)}</option>`).join('')}`;
  view.innerHTML = `<label class="lbl">Plan name</label><input class="field" data-n placeholder="e.g. Strength block">
    <label class="lbl">Goal</label><input class="field" data-g placeholder="Optional, e.g. Bench 100 kg; 5K under 20 min">
    <div class="row"><div class="grow"><label class="lbl">Start week of</label><input class="field" type="date" data-s value="${localISO()}"></div>
      <div style="width:110px"><label class="lbl">Weeks</label><input class="field" data-w inputmode="numeric" value="6"></div></div>
    <label class="lbl">Training days</label><div class="week-pick" data-days>${WD.map((d, i) => `<button data-wd="${i}">${d}</button>`).join('')}</div>
    <div data-slots></div>
    <h2>Progression</h2>
    <div class="row"><div class="grow"><label class="lbl">Add per week (kg)</label><input class="field" data-inc inputmode="decimal" value="2.5"></div>
      <div class="grow"><label class="lbl">Deload</label><select class="field" data-dl><option value="">None</option><option value="3">Every 3 wks</option><option value="4" selected>Every 4 wks</option><option value="5">Every 5 wks</option><option value="6">Every 6 wks</option></select></div></div>
    <p class="small muted">Week-1 loads come from each routine's target weights. Every week adds the increment, deload weeks drop 10%. You can fine-tune any single session afterwards.${routines.length ? '' : ' Tip: create routines first to fill sessions automatically.'}</p>`;
  const drawSlots = () => {
    $('[data-slots]').innerHTML = Object.keys(slots).sort().map((i) => `<div class="card slot"><div class="row"><span class="dayname">${WD[i]}</span>
      <select class="field grow" data-r="${i}">${opts(slots[i].routine_id)}</select></div>
      <input class="field" style="margin-top:8px" data-sn="${i}" value="${esc(slots[i].name)}" placeholder="Session name"></div>`).join('');
  };
  $('[data-days]').onclick = (e) => {
    const b = e.target.closest('[data-wd]'); if (!b) return;
    const i = b.dataset.wd;
    if (slots[i]) delete slots[i]; else slots[i] = { routine_id: routines[Object.keys(slots).length % Math.max(1, routines.length)]?.id ?? null, name: '' };
    if (slots[i] && slots[i].routine_id) slots[i].name = routines.find((r) => r.id === slots[i].routine_id).name;
    b.classList.toggle('on', !!slots[i]);
    drawSlots();
  };
  view.onchange = (e) => {
    const r = e.target.dataset.r;
    if (r !== undefined) { slots[r].routine_id = e.target.value ? +e.target.value : null; slots[r].name = e.target.value ? routines.find((x) => x.id === +e.target.value).name : slots[r].name; drawSlots(); }
  };
  view.oninput = (e) => { const i = e.target.dataset.sn; if (i !== undefined) slots[i].name = e.target.value; };
  $('[data-create]', topbar).onclick = async () => {
    const name = $('[data-n]').value.trim();
    if (!name) { toast('Give the plan a name'); return; }
    if (!Object.keys(slots).length) { toast('Pick at least one training day'); return; }
    const body = {
      name, goal: $('[data-g]').value || null, start_date: $('[data-s]').value, weeks: parseInt($('[data-w]').value, 10) || 4,
      schedule: Object.keys(slots).map((i) => ({ weekday: +i + 1, name: slots[i].name || undefined, routine_id: slots[i].routine_id || undefined, exercises: slots[i].routine_id ? undefined : [] })),
      progression: { weight_increment_kg: +String($('[data-inc]').value || 0).replace(',', '.'), deload_every: $('[data-dl]').value ? +$('[data-dl]').value : null, deload_pct: 10 },
    };
    try {
      await api('/plans', { method: 'POST', body });
      toast('Plan created 🗓️'); go('#/plan');
    } catch (err) { toast(err.message, 3500); }
  };
}

/* ------------------------------------------------------------------ install as app */
/* Plan goal: "A; B; C" (or one per line) renders as target chips, anything else as a plain line. */
function goalChips(goal) {
  const parts = String(goal || '').split(/\s*(?:;|\n)\s*/).map((g) => g.trim()).filter(Boolean);
  if (!parts.length) return '';
  if (parts.length === 1) return `<div class="goal">${esc(parts[0])}</div>`;
  return `<div class="goals">${parts.map((g) => `<span class="goal-chip">${esc(g)}</span>`).join('')}</div>`;
}

/* ------------------------------------------------------------------ settings view */

/* "More" tab: the less-used screens, so the tab bar keeps five roomy tabs. */
function viewMore() {
  setTop('More');
  const row = (href, icon, label, sub) => `<a class="item more-item" href="${href}"><span class="more-ic">${icon}</span><div class="grow"><div class="lbl">${label}</div><div class="sub">${sub}</div></div><span class="muted">›</span></a>`;
  view.innerHTML = `<div class="list set-list">
    ${row('#/routines', '<svg viewBox="0 0 24 24"><path d="M5 4h14v16H5zM8 8h8M8 12h8M8 16h5"/></svg>', 'Routines', 'Saved workout templates')}
    ${row('#/exercises', '<svg viewBox="0 0 24 24"><path d="M2 12h3M19 12h3M5 8v8M19 8v8M8 6v12M16 6v12M8 12h8"/></svg>', 'Exercises', 'Library, history and records')}
    ${row('#/settings', '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/></svg>', 'Settings', 'Account, theme, workout and plates')}
  </div>`;
}

/* Account (only when the server has accounts turned on). */
async function renderAccount() {
  const box = $('[data-account]');
  let me;
  try { me = await api('/me'); } catch { return; }
  if (!box || !me.accounts) return;
  box.innerHTML = `
    <h2>Account</h2>
    <div class="list set-list">
      <div class="item acct-me">${userAvatar(me, 52)}<div class="grow"><div class="lbl">${esc(me.username)}</div><div class="sub">Profile picture shows in Friends.</div></div>
        <div class="acct-pic"><button class="btn sm" data-acct="pic">${me.avatar ? 'Change' : 'Add photo'}</button>${me.avatar ? '<button class="btn ghost sm" data-acct="nopic">Remove</button>' : ''}</div></div>
      <button class="item" data-acct="password"><div class="grow"><div class="lbl">Change password</div><div class="sub">Signs out your other devices.</div></div><span class="muted">›</span></button>
      <button class="item" data-acct="token"><div class="grow"><div class="lbl">API token</div><div class="sub">For Garmin sync and AI agents (MCP). ${me.has_api_token ? 'Making a new one stops the old one.' : 'None yet.'}</div></div><span class="muted small">${me.has_api_token ? 'New' : 'Create'}</span></button>
      <button class="item" data-acct="logout"><div class="grow"><div class="lbl">Sign out</div><div class="sub">Also clears this device's offline copies.</div></div><span class="muted">⎋</span></button>
    </div>`;
  box.onclick = async (e) => {
    const t = e.target.closest('[data-acct]');
    if (!t) return;
    e.stopPropagation();
    const what = t.dataset.acct;
    if (what === 'pic') {
      try { t.disabled = true; if (await pickAvatar()) { toast('Profile picture updated'); renderAccount(); } }
      catch (err) { toast(err.message); } finally { t.disabled = false; }
    } else if (what === 'nopic') {
      await api('/me/avatar', { method: 'DELETE' }); toast('Profile picture removed'); renderAccount();
    } else if (what === 'logout') {
      apiCache.clear();
      [DRAFT_KEY].forEach((k) => store.del(k));
      if (window.caches) for (const k of await caches.keys()) if (k.startsWith('ironbook')) await caches.delete(k);
      const f = document.createElement('form'); f.method = 'post'; f.action = '/logout'; document.body.append(f); f.submit();
    } else if (what === 'password') {
      openSheet('Change password', `<div class="stack">
        <input class="field" type="password" data-cur placeholder="Current password" autocomplete="current-password">
        <input class="field" type="password" data-new placeholder="New password (8+ characters)" autocomplete="new-password">
        <button class="btn primary" data-save>Save</button></div>`, { onMount(m, close) {
        $('[data-save]', m).onclick = async () => {
          try { await api('/me/password', { method: 'POST', body: { current: $('[data-cur]', m).value, new: $('[data-new]', m).value } }); close(); toast('Password changed'); }
          catch (err) { toast(err.message); }
        };
      } });
    } else if (what === 'token') {
      if (me.has_api_token && !confirm('Make a new API token? The old one stops working (update Garmin sync and agents).')) return;
      const { token } = await api('/me/token', { method: 'POST' });
      me.has_api_token = true;
      const mcp = `${location.origin}/mcp`;
      openSheet('API token', `<div class="stack">
        <p class="small muted">Copy it now: it is shown only once. Send it as <code>Authorization: Bearer &lt;token&gt;</code>.</p>
        <input class="field" readonly value="${esc(token)}" data-tok>
        <button class="btn primary" data-copy>Copy token</button>
        <p class="small muted">Claude Code: <code>claude mcp add --transport http ironbook ${esc(mcp)} --header "Authorization: Bearer ${esc(token)}"</code></p>
        <p class="small muted">Garmin sync: put <code>IRONBOOK_URL=${esc(location.origin)}</code> and <code>IRONBOOK_TOKEN=…</code> in <code>~/.config/ironbook/sync.env</code>.</p></div>`, { onMount(m) {
        $('[data-copy]', m).onclick = async () => { try { await navigator.clipboard.writeText(token); toast('Copied'); } catch { $('[data-tok]', m).select(); } };
      } });
    }
  };
}

function viewSettings() {
  setTop('Settings', { back: '#/more' });
  const sw = (key, on, disabled = false) => `<button class="switch" role="switch" aria-checked="${!!on}" data-sw="${key}"${disabled ? ' disabled' : ''}></button>`;
  const item = (label, sub, control) => `<div class="item"><div class="grow"><div class="lbl">${label}</div>${sub ? `<div class="sub">${sub}</div>` : ''}</div>${control}</div>`;
  const themes = [['auto', 'Auto'], ['light', 'Light'], ['dark', 'Dark']];
  const accents = [['lime', '#e3ff4f', '#3dffb4'], ['ocean', '#7ef0ff', '#7c9bff'], ['ember', '#ffd166', '#ff6b6b'], ['violet', '#f0a6ff', '#818cf8']];
  const restOpts = [0, 60, 90, 120, 150, 180, 240];
  const statsDays = +(store.get('ironbook.statsDays') || 30);
  const canVibrate = !!navigator.vibrate;
  const canWake = 'wakeLock' in navigator;
  const wakeSub = canWake ? 'Screen stays on while a workout is open.'
    : window.isSecureContext ? 'Not supported by this browser.' : 'Only works on the https:// address.';
  const mcpUrl = `${location.origin}/mcp`;
  view.innerHTML = `
    <div data-account></div>
    <h2>Appearance</h2>
    <div class="list set-list">
      <div class="set-block"><div class="lbl">Theme</div>
        <div class="theme-pick" data-pick-theme>${themes.map(([k, l]) => `<button class="${settings.theme === k ? 'on' : ''}" data-t="${k}"><span class="pv ${k}"></span>${l}</button>`).join('')}</div>
        <div class="sub small muted" style="margin-top:8px">Auto follows your phone's light/dark setting.</div></div>
      <div class="set-block"><div class="lbl">Accent</div>
        <div class="swatches" data-pick-accent>${accents.map(([k, a, b]) => `<button class="${settings.accent === k ? 'on' : ''}" data-a="${k}" aria-label="${k}" style="background:linear-gradient(135deg, ${a}, ${b})"></button>`).join('')}</div></div>
      ${item('Animations', 'Reduced turns off transitions and count-ups.', `<div class="seg" data-pick-motion>${[['auto', 'Auto'], ['full', 'Full'], ['reduce', 'Reduced']].map(([k, l]) => `<button class="${settings.motion === k ? 'on' : ''}" data-m="${k}">${l}</button>`).join('')}</div>`)}
      ${item('Celebrate records', 'Confetti when a workout sets a PR.', sw('confetti', settings.confetti))}
    </div>
    <h2>Workout</h2>
    <div class="list set-list">
      ${item('Rest timer', 'Starts after each completed working set.', `<select class="field" data-rest-def>${restOpts.map((v) => `<option value="${v}"${v === rest.default ? ' selected' : ''}>${v ? fmtSec(v) : 'Off'}</option>`).join('')}</select>`)}
      ${item('Sound when rest ends', 'A short chime. Your phone must not be on silent.', sw('sound', settings.sound))}
      ${item('Vibration', canVibrate ? 'Haptic tap on set done and when rest ends.' : 'Not supported on iPhone browsers.', sw('haptics', settings.haptics && canVibrate, !canVibrate))}
      ${item('Keep screen awake', wakeSub, sw('wakeLock', settings.wakeLock && canWake, !canWake))}
    </div>
    <h2>Coaching</h2>
    <div class="list set-list">
      ${item('Suggested loads', 'Planned sessions start at a weight based on your last sets, effort and readiness.', sw('suggest', settings.suggest))}
      ${item('Ask for effort (RPE)', 'After each working set, tap how hard it was. Makes suggestions smarter.', sw('askRpe', settings.askRpe))}
    </div>
    <h2>Plates &amp; warm-ups</h2>
    <div class="list set-list">
      ${item('Barbell', 'Used for plates per side.', `<select class="field" data-bar>${[20, 15, 10, 7].map((v) => `<option value="${v}"${v === +settings.bar ? ' selected' : ''}>${v} kg</option>`).join('')}</select>`)}
      <div class="set-block"><div class="lbl">Plates you have</div>
        <div class="plate-pick" data-plates>${ALL_PLATES.map((p) => `<button class="${settings.plates.includes(p) ? 'on' : ''}" data-p="${p}">${fmtNum(p)}</button>`).join('')}</div></div>
      ${item('Dumbbell steps', 'Smallest jump between dumbbells.', `<select class="field" data-dbstep>${[1, 2, 2.5, 5].map((v) => `<option value="${v}"${v === +settings.dbStep ? ' selected' : ''}>${v} kg</option>`).join('')}</select>`)}
      <button class="item" data-platecalc><div class="grow"><div class="lbl">Plate calculator</div><div class="sub">Warm-up ramp and plates for any weight.</div></div><span class="muted">›</span></button>
    </div>
    <h2>Progress</h2>
    <div class="list set-list">
      ${item('Default period', 'What the Progress tab opens on.', `<div class="seg" data-days>${[7, 30, 90, 365].map((d) => `<button class="${d === statsDays ? 'on' : ''}" data-d="${d}">${d === 365 ? '1y' : `${d}d`}</button>`).join('')}</div>`)}
    </div>
    <h2>Data</h2>
    <div class="list set-list">
      <a class="item" href="/api/export" download="ironbook-export.json"><div class="grow"><div class="lbl">Export all data</div><div class="sub">Workouts, routines and plans as JSON.</div></div><span class="muted">↓</span></a>
      <button class="item" data-clear><div class="grow"><div class="lbl">Refresh cached data</div><div class="sub">Clears offline copies on this device. Your log is safe on the server.</div></div><span class="muted">↻</span></button>
      <button class="item" data-mcp><div class="grow"><div class="lbl">Agent (MCP) address</div><div class="sub"><code>${esc(mcpUrl)}</code></div></div><span class="muted small">Copy</span></button>
    </div>
    <div data-install style="margin-top:14px"></div>
    <div class="about">Hybrd · settings are saved on this device</div>`;
  renderInstall();
  renderAccount();
  view.onclick = async (e) => {
    const t = e.target.closest('[data-t],[data-a],[data-m],[data-sw],[data-d],[data-clear],[data-mcp],[data-p],[data-platecalc]');
    if (!t) return;
    if (t.dataset.p) {
      const p = +t.dataset.p; const on = !settings.plates.includes(p);
      if (!on && settings.plates.length === 1) { toast('Keep at least one plate'); return; }
      setSetting('plates', on ? [...settings.plates, p].sort((a, b) => b - a) : settings.plates.filter((x) => x !== p));
      t.classList.toggle('on', on); return;
    }
    if ('platecalc' in t.dataset) { openWarmupSheet(); return; }
    if (t.dataset.t) { setSetting('theme', t.dataset.t); $$('[data-pick-theme] button').forEach((b) => b.classList.toggle('on', b === t)); }
    else if (t.dataset.a) { setSetting('accent', t.dataset.a); $$('[data-pick-accent] button').forEach((b) => b.classList.toggle('on', b === t)); moveTabIndicator(); }
    else if (t.dataset.m) { setSetting('motion', t.dataset.m); $$('[data-pick-motion] button').forEach((b) => b.classList.toggle('on', b === t)); }
    else if (t.dataset.sw) {
      const k = t.dataset.sw; const v = t.getAttribute('aria-checked') !== 'true';
      setSetting(k, v); t.setAttribute('aria-checked', String(v));
      if (k === 'sound' && v) chime();
      if (k === 'haptics' && v) buzz(30);
    } else if (t.dataset.d) { store.set('ironbook.statsDays', +t.dataset.d); $$('[data-days] button').forEach((b) => b.classList.toggle('on', b === t)); }
    else if ('clear' in t.dataset) {
      apiCache.clear();
      if (window.caches) for (const k of await caches.keys()) if (k.startsWith('ironbook')) await caches.delete(k);
      toast('Cached data cleared');
    } else if ('mcp' in t.dataset) {
      try { await navigator.clipboard.writeText(mcpUrl); toast('Copied'); } catch { prompt('MCP address', mcpUrl); }
    }
  };
  view.onchange = (e) => {
    if (e.target.matches('[data-bar]')) { setSetting('bar', +e.target.value); return; }
    if (e.target.matches('[data-dbstep]')) { setSetting('dbStep', +e.target.value); return; }
    if (e.target.matches('[data-rest-def]')) { rest.default = +e.target.value; store.set(REST_KEY, rest); toast(rest.default ? `Rest timer ${fmtSec(rest.default)}` : 'Rest timer off'); }
  };
}

let installPrompt = null;
const isStandalone = () => window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
const isIOS = () => /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); installPrompt = e; renderInstall(); });
window.addEventListener('appinstalled', () => { installPrompt = null; renderInstall(); toast('Hybrd installed'); });

function renderInstall() {
  const slot = $('[data-install]');
  if (!slot) return;
  if (isStandalone() || store.get('ironbook.installDismissed')) { slot.innerHTML = ''; return; }
  let body;
  if (installPrompt) body = '<div class="grow"><b>Install Hybrd</b><div class="small muted">Full screen, home screen icon, works offline.</div></div><button class="btn primary sm" data-inst>Install</button>';
  else if (isIOS()) body = `<div class="grow"><b>Add to Home Screen</b><div class="small muted">Tap <span class="ios-share" aria-label="Share"></span> Share, then <b>Add to Home Screen</b>.${location.protocol === 'https:' ? '' : ' Use the https:// address for offline support.'}</div></div>`;
  else { slot.innerHTML = ''; return; }
  slot.innerHTML = `<div class="install card"><div class="row">${body}<button class="btn ghost sm" data-x aria-label="Dismiss">✕</button></div></div>`;
  const b = $('[data-inst]', slot);
  if (b) b.onclick = async () => { installPrompt.prompt(); await installPrompt.userChoice; installPrompt = null; renderInstall(); };
  $('[data-x]', slot).onclick = () => { store.set('ironbook.installDismissed', true); renderInstall(); };
}


/* ------------------------------------------------------------------ friends (accounts mode) */
const REACTS = ['💪', '🔥', '👏', '🤯'];
const ago = (iso) => {
  const s = (Date.now() - new Date(iso)) / 1000;
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  if (s < 7 * 86400) return `${Math.round(s / 86400)}d ago`;
  return fmtDate(iso, { day: 'numeric', month: 'short' });
};
const hue = (name) => [...name].reduce((a, c) => (a * 31 + c.charCodeAt(0)) % 360, 7);
const userAvatar = (u, size = 40) => (u.avatar
  ? `<img class="avatar so-av so-img" src="${esc(u.avatar)}" alt="" loading="lazy" style="--h:${hue(u.username)};width:${size}px;height:${size}px">`
  : `<span class="avatar so-av" style="--h:${hue(u.username)};width:${size}px;height:${size}px;font-size:${Math.max(11, Math.round(size / 3))}px">${esc(u.username.slice(0, 2).toUpperCase())}</span>`);

/* Profile picture: square-crop and shrink to 256 px JPEG in the browser, so uploads are ~30 KB. */
async function pickAvatar() {
  const input = document.createElement('input');
  input.type = 'file'; input.accept = 'image/*';
  const file = await new Promise((res) => { input.onchange = () => res(input.files[0]); input.click(); });
  if (!file) return null;
  let img;
  try { img = await createImageBitmap(file); } catch { throw new Error("Couldn't read that image"); }
  const side = Math.min(img.width, img.height); const out = 256;
  const cv = document.createElement('canvas'); cv.width = out; cv.height = out;
  cv.getContext('2d').drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, out, out);
  const blob = await new Promise((res) => cv.toBlob(res, 'image/jpeg', 0.85));
  const r = await fetch('/api/me/avatar', { method: 'POST', headers: { 'Content-Type': 'image/jpeg' }, body: blob });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || 'Upload failed');
  apiCache.clear();
  return data;
}
const friendsSeg = (on, reqs = 0) => `<div class="seg so-seg">${[['feed', 'Feed', '#/friends'], ['board', 'Leaderboard', '#/friends/board'], ['people', 'People', '#/friends/people']]
  .map(([k, l, h]) => `<button class="${k === on ? 'on' : ''}" data-go="${h}">${l}</button>`).join('')}</div>`;

function feedCard(it) {
  const me = it.user;
  const head = `<div class="row so-head"><a href="#/friends/u/${me.id}">${userAvatar(me, 38)}</a><div class="grow"><a class="so-name" href="#/friends/u/${me.id}">${esc(me.username)}</a><div class="small muted">${ago(it.at)}</div></div>${it.prs?.length ? `<span class="so-pr">🏆 ${it.prs.length} PR${it.prs.length > 1 ? 's' : ''}</span>` : ''}</div>`;
  let body;
  if (it.kind === 'w') {
    body = `<h3 class="so-title">${esc(it.name)}</h3>
      <div class="so-stats"><div><b>${fmtDur(it.duration_min)}</b><span>time</span></div><div><b>${fmtKg(it.volume_kg)}</b><span>volume</span></div><div><b>${it.sets}</b><span>sets</span></div></div>
      ${it.best_sets.length ? `<ul class="so-best">${it.best_sets.map((b) => `<li><span class="grow">${esc(b.name)}${it.prs.includes(b.name) ? ' <span class="so-pr sm">PR</span>' : ''}</span><b>${b.weight_kg ? `${fmtNum(b.weight_kg)} kg × ${b.reps ?? '–'}` : b.reps ? `${b.reps} reps` : b.duration_s ? fmtSec(b.duration_s) : ''}</b></li>`).join('')}</ul>` : ''}
      ${it.exercises.length > it.best_sets.length ? `<div class="small muted" style="margin-top:6px">+ ${it.exercises.length - it.best_sets.length} more exercise${it.exercises.length - it.best_sets.length > 1 ? 's' : ''}</div>` : ''}`;
  } else {
    const pace = it.distance_km && it.duration_min ? fmtSec((it.duration_min * 60) / it.distance_km) : null;
    body = `<h3 class="so-title">${it.sport === 'running' ? '🏃' : it.sport === 'cycling' ? '🚴' : it.sport === 'swimming' ? '🏊' : '❤️'} ${esc(it.name)}</h3>
      <div class="so-stats"><div><b>${it.distance_km ?? '–'}${it.distance_km ? ' km' : ''}</b><span>distance</span></div><div><b>${fmtDur(it.duration_min)}</b><span>time</span></div><div><b>${pace ? `${pace}/km` : it.avg_hr ? Math.round(it.avg_hr) : '–'}</b><span>${pace ? 'pace' : 'avg HR'}</span></div></div>`;
  }
  if (it.notes) body += `<p class="so-note">${esc(it.notes)}</p>`;
  const counts = Object.fromEntries(it.reactions.map((r) => [r.emoji, r.count]));
  const key = `data-owner="${me.id}" data-kind="${it.kind}" data-item="${it.id}"`;
  const reacts = `<div class="so-reacts" ${key}>${REACTS.map((e) => `<button class="${it.my_reaction === e ? 'on' : ''}" data-react="${e}">${e}${counts[e] ? ` <span>${counts[e]}</span>` : ''}</button>`).join('')}
    <button class="so-cbtn" data-ctoggle>💬${it.comments.length ? ` <span>${it.comments.length}</span>` : ''}</button></div>
    ${it.reacted_by.length ? `<div class="small muted so-by">${esc(it.reacted_by.slice(0, 3).join(', '))}${it.reacted_by.length > 3 ? ` +${it.reacted_by.length - 3}` : ''} reacted</div>` : ''}`;
  const comments = `<div class="so-comments${it.comments.length ? '' : ' hidden'}" ${key}>${it.comments.map((c) => `<div class="so-c"><b>${esc(c.username)}</b> ${esc(c.text)}${c.mine || me.id === meUser.id ? ` <button class="so-x" data-cdel="${c.id}" aria-label="Delete">×</button>` : ''}</div>`).join('')}
    <form class="so-cform" data-cform><input class="field" maxlength="500" placeholder="Say something nice…" enterkeyhint="send"><button class="btn sm">Send</button></form></div>`;
  return `<div class="card so-card">${head}${body}${reacts}${comments}</div>`;
}

let meUser = { id: 0 };
async function socialClick(e, refresh) {
  const go2 = e.target.closest('[data-go]');
  if (go2) { go(go2.dataset.go); return true; }
  const r = e.target.closest('[data-react]');
  if (r) {
    const box = r.closest('[data-owner]');
    const on = r.classList.contains('on');
    await api('/social/react', { method: 'POST', body: { owner: +box.dataset.owner, kind: box.dataset.kind, item: +box.dataset.item, emoji: on ? null : r.dataset.react } });
    if (!on) buzz?.(15);
    refresh(); return true;
  }
  const t = e.target.closest('[data-ctoggle]');
  if (t) { const c = t.closest('.so-card').querySelector('.so-comments'); c.classList.toggle('hidden'); if (!c.classList.contains('hidden')) c.querySelector('input').focus(); return true; }
  const d = e.target.closest('[data-cdel]');
  if (d) { await api(`/social/comments/${d.dataset.cdel}`, { method: 'DELETE' }); refresh(); return true; }
  return false;
}
function bindCommentForms(refresh) {
  $$('[data-cform]').forEach((f) => {
    f.onsubmit = async (e) => {
      e.preventDefault();
      const input = $('input', f); const text = input.value.trim(); if (!text) return;
      const box = f.closest('[data-owner]');
      input.disabled = true;
      try { await api('/social/comments', { method: 'POST', body: { owner: +box.dataset.owner, kind: box.dataset.kind, item: +box.dataset.item, text } }); refresh(); }
      catch (err) { toast(err.message); input.disabled = false; }
    };
  });
}

async function viewFriends(tab) {
  const me = await api('/me');
  if (!me.accounts) { setTop('Friends'); view.innerHTML = emptyState('people', 'Friends need accounts, which this server has turned off.'); return; }
  meUser = { id: me.id, username: me.username };
  setTop('Friends', { right: `<a class="btn ghost sm" href="#/friends/u/${me.id}">You</a>` });
  const refresh = () => { apiCache.clear(); router({ quiet: true }); };
  if (tab === 'feed') {
    const items = await api('/social/feed');
    view.innerHTML = friendsSeg('feed')
      + (items.length ? `<div class="so-feed">${items.map(feedCard).join('')}</div>` : emptyState('people', 'Nothing in the last 3 weeks yet.'));
  } else if (tab === 'board') {
    const lb = await api('/social/leaderboard');
    const medal = (i) => ['🥇', '🥈', '🥉'][i] || `<span class="so-rank">${i + 1}</span>`;
    const unit = { sessions: '', volume_kg: ' kg', cardio_km: ' km', streak: ' wk' };
    view.innerHTML = friendsSeg('board') + `<p class="small muted so-sub">Week of ${fmtDay(lb.week_start, { day: 'numeric', month: 'short' })} · resets Monday</p>`
      + '<div class="dk-grid2">' + Object.entries(lb.boards).map(([k, b]) => {
        const max = Math.max(1, ...b.rows.map((r) => r.value));
        return `<div class="card so-board"><h3>${esc(b.label)}</h3>${b.rows.map((r, i) => `<a class="so-lrow${r.me ? ' me' : ''}" href="#/friends/u/${r.id}"><span class="so-medal">${r.value ? medal(i) : '·'}</span>${userAvatar(r, 30)}<div class="grow"><div class="so-lname">${esc(r.username)}${r.me ? ' <span class="muted small">you</span>' : ''}</div><div class="so-lbar"><i style="width:${(100 * r.value) / max}%"></i></div></div><b>${k === 'volume_kg' ? fmtKg(r.value) : `${fmtNum(r.value)}${unit[k]}`}</b></a>`).join('')}</div>`;
      }).join('') + '</div>';
  } else {
    const f = await api('/social/friends');
    view.innerHTML = friendsSeg('people') + `<p class="small muted so-sub">Everyone on Hybrd is your friend. Tap someone to see their profile.</p>
      ${f.friends.length ? `<div class="list">${f.friends.map((u) => `<a class="item" href="#/friends/u/${u.id}">${userAvatar(u, 36)}<div class="grow"><div class="lbl">${esc(u.username)}</div><div class="sub">joined ${fmtDate(u.since, { day: 'numeric', month: 'short', year: 'numeric' })}</div></div><span class="muted">›</span></a>`).join('')}</div>` : emptyState('people', 'Nobody else is here yet. Share the link so friends can create an account.')}`;
  }
  view.onclick = (e) => socialClick(e, refresh);
  bindCommentForms(refresh);
}

async function viewFriendProfile(id) {
  const [p, items] = await Promise.all([api(`/social/profile/${id}`), api(`/social/feed?days=60&user=${id}`)]);
  meUser = (await api('/me')); meUser = { id: meUser.id, username: meUser.username };
  setTop(p.me ? 'You' : p.user.username, { back: '#/friends' });
  const refresh = () => { apiCache.clear(); router({ quiet: true }); };
  const w = p.week; const st = p.streak;
  // 12-week activity grid, Monday-first columns
  const days = new Set(p.calendar);
  const today = new Date(); today.setHours(12, 0, 0, 0);
  const monday = new Date(today); monday.setDate(today.getDate() - ((today.getDay() + 6) % 7) - 7 * 11);
  let grid = '';
  for (let wk = 0; wk < 12; wk++) {
    grid += '<div class="so-gcol">';
    for (let d = 0; d < 7; d++) {
      const dt = new Date(monday); dt.setDate(monday.getDate() + wk * 7 + d);
      const iso = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
      grid += `<i class="${days.has(iso) ? 'on' : ''}${dt > today ? ' fut' : ''}"></i>`;
    }
    grid += '</div>';
  }
  const plan = p.plan;
  view.innerHTML = `
    <div class="card so-hero">${userAvatar(p.user, 64)}<div class="grow"><h3>${esc(p.user.username)}</h3><div class="small muted">${p.all_time_workouts} workout${p.all_time_workouts === 1 ? '' : 's'} logged</div></div>
      <div class="so-streak"><b>🔥 ${st.weeks}</b><span>week streak</span></div></div>
    <div class="dk-cols"><div class="dk-col"><h2>This week</h2>
    <div class="stat-grid"><div class="card"><b>${w.workouts}</b><span class="small muted">workouts</span></div><div class="card"><b>${fmtKg(w.volume_kg)}</b><span class="small muted">volume</span></div>
      <div class="card"><b>${w.cardio_km} km</b><span class="small muted">cardio · ${w.cardio_min} min</span></div><div class="card"><b>${st.days_last_30}</b><span class="small muted">active days (30d)</span></div></div>
    <h2>Last 12 weeks</h2><div class="card so-grid">${grid}</div>
    ${plan ? `<h2>Current plan</h2><div class="card so-plan"><h3>${esc(plan.name)}</h3>${plan.goal ? `<div class="small muted" style="margin-top:4px">🎯 ${esc(plan.goal)}</div>` : ''}
      <div class="so-stats"><div><b>${plan.current_week ? `${plan.current_week}/${plan.weeks}` : `${plan.weeks}`}</b><span>week</span></div><div><b>${plan.done}/${plan.sessions}</b><span>sessions</span></div><div><b>${plan.adherence_pct ?? '–'}${plan.adherence_pct != null ? '%' : ''}</b><span>on track</span></div></div>
      ${plan.today ? `<div class="small" style="margin-top:8px">Today: <b>${esc(plan.today)}</b></div>` : plan.next ? `<div class="small" style="margin-top:8px">Next: <b>${esc(plan.next)}</b> · ${fmtDay(plan.next_date)}</div>` : ''}</div>` : ''}
    </div><div class="dk-col">${p.top_lifts.length ? `<h2>Best lifts</h2><div class="card"><ul class="so-best">${p.top_lifts.map((l) => `<li><span class="grow">${esc(l.exercise)}<span class="small muted"> · ${fmtNum(l.weight_kg)} × ${l.reps}</span></span><b>${fmtNum(l.e1rm_kg)} kg</b></li>`).join('')}</ul><div class="small muted" style="margin-top:6px">Estimated 1-rep max</div></div>` : ''}
    ${p.head_to_head?.length ? `<h2>You vs ${esc(p.user.username)}</h2><div class="card">${p.head_to_head.map((h) => { const m = Math.max(h.me, h.them); return `<div class="so-h2h"><div class="row"><span class="grow small">${esc(h.exercise)}</span><span class="small ${h.me >= h.them ? 'so-win' : 'muted'}">${fmtNum(h.me)}</span><span class="small muted"> vs </span><span class="small ${h.them > h.me ? 'so-win' : 'muted'}">${fmtNum(h.them)}</span></div><div class="so-hbar"><span><i class="me" style="width:${(100 * h.me) / m}%"></i></span><span><i class="them" style="width:${(100 * h.them) / m}%"></i></span></div></div>`; }).join('')}<div class="small muted" style="margin-top:6px">Estimated 1RM, kg · you on the left</div></div>` : ''}
    </div></div><h2>Recent</h2>${items.length ? `<div class="so-feed">${items.map(feedCard).join('')}</div>` : emptyState('people', 'No activity in the last 60 days.')}`;
  view.onclick = (e) => socialClick(e, refresh);
  bindCommentForms(refresh);
}

/* Show the Friends tab only when the server has accounts. */
async function initFriendsTab() {
  try {
    const me = await api('/me');
    const tab = $('#tabs [data-tab="friends"]');
    if (!tab || me.accounts) return;
    tab.classList.add('hidden'); // single-user install: no Friends
    moveTabIndicator();
  } catch { /* offline */ }
}

/* iOS Safari ignores user-scalable=no: block pinch zoom explicitly. */
['gesturestart', 'gesturechange', 'gestureend'].forEach((t) => document.addEventListener(t, (e) => e.preventDefault(), { passive: false }));
document.addEventListener('touchmove', (e) => { if (e.touches.length > 1) e.preventDefault(); }, { passive: false });
initFriendsTab();
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
window.addEventListener('offline', () => toast('Offline: showing saved data. New workouts are kept on this device until you finish online.', 4000));
router().then(() => {
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 300));
  idle(() => prefetch('/load?weeks=12', `/muscles?days=7&end=${localISO()}`, '/routines', '/exercises', '/plans/active', '/plans', '/records', `/stats?days=${+(store.get('ironbook.statsDays') || 30)}`));
});
tickRest();
window.addEventListener('load', moveTabIndicator);
document.fonts?.ready.then(moveTabIndicator);
