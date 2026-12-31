// The doctor dashboard. Plain JavaScript, so there is nothing to install or build.
const $ = id => document.getElementById(id);
const token = () => sessionStorage.getItem('token');
let current = null, shown = '';

const FLAGS = { trunk_compensation: 'Trunk compensation', below_target_rom: 'Below target', low_model_confidence: 'Model unsure',
                possible_fatigue: 'Possible fatigue', incomplete_session: 'Ended early' };
const EXERCISES = { raise_arm: 'Raise arm', elbow_extension: 'Extend the elbow', object_lifting: 'Lift an object',
                    wrist_lifting: 'Lift the wrist', hand_opening: 'Open the hand' };
const time = t => t ? new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '';

// Builds an element. Text is always set as text, never as HTML, so a comment cannot inject a script.
function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in e ? e[k] = v : e.setAttribute(k, v);
  e.append(...children.filter(c => c !== null && c !== undefined));
  return e;
}

async function api(method, path, body) {
  const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token() },
                                body: body && JSON.stringify(body) });
  if (r.status === 401 && token()) { signOut(); throw new Error('Please sign in again.'); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Not saved. Check the values and try again.');
  return data;
}

function signOut() { sessionStorage.clear(); location.reload(); }
$('logout').onclick = signOut;

$('login').onsubmit = async e => {
  e.preventDefault();
  try {
    const d = await api('POST', '/api/auth/login', Object.fromEntries(new FormData(e.target)));
    sessionStorage.setItem('token', d.token); sessionStorage.setItem('name', d.name);
    start();
  } catch (x) { e.target.querySelector('.error').textContent = x.message; }
};

async function refresh() {
  const [hospitals, patients] = await Promise.all([api('GET', '/api/clinical/hospitals'), api('GET', '/api/clinical/patients')]);
  $('hospitals').replaceChildren(...hospitals.map(h => el('span', { className: 'tag ' + (h.online ? 'ok' : 'flag') },
    `${h.hospital_name}: ${h.online ? 'connected' : 'no contact since ' + (time(h.last_seen) || 'setup')}` +
    (h.pending ? `, ${h.pending} waiting there` : ''))));
  $('patients').replaceChildren(...patients.map(p => el('li', {},
    el('button', { onclick: () => { current = p.code; shown = ''; refresh(); }, 'aria-current': p.code === current },
      el('strong', {}, p.code), ' ', p.flagged ? el('span', { className: 'tag flag' }, `${p.flagged} flagged`) : null,
      el('div', { className: 'soft' }, `${p.sessions} sessions, ${p.to_review} to review`)))));
  if (current) await showPatient();
}

async function showPatient() {
  const d = await api('GET', '/api/clinical/patients/' + encodeURIComponent(current));
  const key = JSON.stringify(d);
  if (key === shown || $('patient').contains(document.activeElement) && shown) return; // do not disturb typing
  shown = key;
  const p = d.patient;
  $('patient').replaceChildren(
    el('section', {}, el('h2', {}, p.code),
      el('p', { className: 'soft' }, `Born ${p.birth_year ?? 'unknown'}. Affected side: ${p.affected_side ?? 'unknown'}. The name is kept only at the hospital.`),
      chart(d.sessions)),
    prescription(d), messages(d),
    el('section', {}, el('h2', {}, 'Sessions'),
      el('p', { className: 'soft' }, 'The numbers are calculated from the recorded repetitions. The text may be written by a local AI and can be wrong.'),
      ...d.sessions.map(session)));
}

function done() { document.activeElement?.blur(); shown = ''; return refresh(); }

function session(s) {
  const m = s.metrics, error = el('p', { className: 'error', role: 'alert' });
  const comment = el('textarea', { rows: 1, placeholder: 'Comment for the patient (optional, no names)', maxLength: 1000, 'aria-label': 'Comment' });
  const save = status => async () => {
    try { await api('PUT', `/api/clinical/sessions/${s.session_id}/review`, { status, comment: comment.value }); await done(); }
    catch (x) { error.textContent = x.message; }
  };
  const fact = (name, value) => el('div', {}, el('dt', {}, name), el('dd', {}, String(value)));
  return el('div', { className: 'session' },
    el('div', {}, el('h3', {}, `${EXERCISES[s.exercise] || s.exercise}, ${s.arm} arm, ${time(s.started_at)}`),
      ...s.flags.map(f => el('span', { className: 'tag flag' }, FLAGS[f] || f))),
    el('dl', { className: 'facts' }, fact('Correct', `${m.correct_reps} of ${m.total_reps}`), fact('Average ROM', m.average_rom_deg + '°'),
      fact('Best ROM', m.best_rom_deg + '°'), fact('Target', m.target_rom_deg + '°'), fact('Highest trunk tilt', m.highest_trunk_tilt_deg + '°'),
      fact('Model confidence', m.average_model_confidence)),
    el('div', {}, s.summary, ' ', el('span', { className: 'tag plain' }, s.summary_source === 'template' ? 'Automatic text' : 'AI text')),
    el('details', {}, el('summary', {}, 'All repetitions'), el('div', { className: 'scroll' }, table(['#', 'ROM', 'Trunk tilt', 'Elbow', 'Seconds', 'Label', 'Confidence'],
      s.reps.map(r => [r.rep, r.max_rom_deg + '°', r.max_trunk_tilt_deg + '°', r.min_elbow_deg + '°', r.duration_s, r.label, r.confidence])))),
    s.review_status
      ? el('div', {}, el('span', { className: 'tag ' + (s.review_status === 'confirmed' ? 'ok' : 'flag') }, s.review_status === 'confirmed' ? 'Confirmed' : 'Needs attention'),
          `${s.reviewed_by}, ${time(s.reviewed_at)}. ${s.review_comment}`)
      : el('div', { className: 'row' }, comment, el('button', { onclick: save('confirmed') }, 'Confirm session'),
          el('button', { className: 'quiet', onclick: save('needs_attention') }, 'Needs attention')), error);
}

function prescription(d) {
  const now = d.prescriptions.find(x => x.exercise === 'raise_arm');
  const number = (name, label, value, min, max) => el('label', {}, label, el('input', { name, type: 'number', value, min, max, required: true }));
  const error = el('p', { className: 'error', role: 'alert' });
  const form = el('form', { className: 'row' },
    number('target_rom_deg', 'Target ROM (°)', now?.target_rom_deg ?? 90, 10, 180), number('max_trunk_tilt_deg', 'Max trunk tilt (°)', now?.max_trunk_tilt_deg ?? 12, 3, 45),
    number('reps', 'Repetitions', now?.reps ?? 10, 1, 100), el('label', {}, 'Note for the patient', el('input', { name: 'note', value: now?.note ?? '', maxLength: 500 })),
    el('button', {}, 'Send new plan'));
  form.onsubmit = async e => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(form));
    for (const k of ['target_rom_deg', 'max_trunk_tilt_deg', 'reps']) v[k] = Number(v[k]);
    try { await api('PUT', `/api/clinical/patients/${current}/prescriptions/raise_arm`, v); await done(); } catch (x) { error.textContent = x.message; }
  };
  return el('section', {}, el('h2', {}, 'Exercise plan: Raise arm'),
    el('p', { className: 'soft' }, now ? `Version ${now.version} by ${now.doctor_name}, ${time(now.created_at)}.` : 'No plan yet. The laptop uses 10 repetitions and a 90° target.'), form, error);
}

function messages(d) {
  const text = el('textarea', { rows: 1, required: true, maxLength: 1000, placeholder: 'Message to the patient (no names)', 'aria-label': 'Message' });
  const error = el('p', { className: 'error', role: 'alert' });
  const form = el('form', { className: 'row' }, text, el('button', {}, 'Send message'));
  form.onsubmit = async e => {
    e.preventDefault();
    try { await api('POST', `/api/clinical/patients/${current}/messages`, { text: text.value }); await done(); } catch (x) { error.textContent = x.message; }
  };
  const progress = u => u.seen_by_patient ? 'Read by the patient ' + time(u.seen_by_patient) : u.on_laptop ? 'In the therapy room' : u.at_hospital ? 'At the hospital' : 'Waiting for the hospital to connect';
  const what = u => u.kind === 'message' ? u.body.text : u.kind === 'review' ? `Review: ${u.body.status.replace('_', ' ')}. ${u.body.comment}`
    : `Plan version ${u.body.version}: ${u.body.reps} repetitions, ${u.body.target_rom_deg}°`;
  return el('section', {}, el('h2', {}, 'Sent to the patient'), form, error,
    d.updates.length ? el('div', { className: 'scroll' }, table(['Sent', 'What', 'Where it is now'], d.updates.slice(0, 8).map(u => [time(u.created_at), what(u), progress(u)]))) : null);
}

function table(head, rows) {
  return el('table', {}, el('thead', {}, el('tr', {}, ...head.map(h => el('th', {}, h)))),
    el('tbody', {}, ...rows.map(r => el('tr', {}, ...r.map(c => el('td', {}, String(c)))))));
}

// Recovery curve: average ROM of each session, with the target as a dashed line.
function chart(sessions) {
  const data = sessions.filter(s => s.exercise === 'raise_arm').slice().reverse();
  if (data.length < 2) return el('p', { className: 'soft' }, 'The recovery curve appears after two sessions.');
  const W = 720, H = 220, L = 44, R = 14, T = 14, B = 34, ns = 'http://www.w3.org/2000/svg';
  const x = i => L + i * (W - L - R) / (data.length - 1), y = v => T + (180 - v) * (H - T - B) / 180;
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `Average range of motion over ${data.length} sessions`);
  const add = (tag, attrs, text) => { const n = document.createElementNS(ns, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); if (text) n.textContent = text; svg.append(n); return n; };
  for (const v of [0, 60, 120, 180]) {
    add('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: '#d6dee6' });
    add('text', { x: L - 8, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 12, fill: '#586878' }, v + '°');
  }
  const path = f => data.map((s, i) => `${i ? 'L' : 'M'}${x(i)},${y(f(s))}`).join('');
  add('path', { d: path(s => s.metrics.target_rom_deg), fill: 'none', stroke: '#9c3d00', 'stroke-width': 2, 'stroke-dasharray': '6 5' });
  add('path', { d: path(s => s.metrics.average_rom_deg), fill: 'none', stroke: '#1c5d99', 'stroke-width': 3 });
  data.forEach((s, i) => add('circle', { cx: x(i), cy: y(s.metrics.average_rom_deg), r: 4, fill: '#1c5d99' })
    .append(Object.assign(document.createElementNS(ns, 'title'), { textContent: `${time(s.started_at)}: ${s.metrics.average_rom_deg}°` })));
  add('text', { x: L, y: H - 10, 'font-size': 12, fill: '#586878' }, time(data[0].started_at));
  add('text', { x: W - R, y: H - 10, 'font-size': 12, 'text-anchor': 'end', fill: '#586878' }, time(data.at(-1).started_at));
  return el('figure', { style: 'margin:0' }, svg, el('figcaption', { className: 'soft' }, 'Average range of motion per session (solid) and the target (dashed), raise arm.'));
}

async function start() {
  if (!token()) { $('login').hidden = false; return; }
  $('login').hidden = true; $('app').hidden = false; $('who').textContent = sessionStorage.getItem('name');
  const tick = () => refresh().catch(x => { $('hospitals').textContent = 'The cloud is not answering: ' + x.message; });
  await tick(); setInterval(tick, 10000);
}
start();
