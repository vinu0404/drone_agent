const MID = window.MISSION_ID, M = window.MAP;
const $ = (id) => document.getElementById(id);
let alertCount = 0;

function setStatus(s) { const p = $('status'); p.textContent = s; p.className = `pill dot s-${s}`; }

function showFrame(f) {
  $('cam-empty').hidden = true;
  $('hud-left').textContent = `FRAME ${f.frame_no} · ${dt(f.ts)}`;
  $('hud-right').textContent = (f.zone_name || '').toUpperCase();
  $('cap-text').textContent = f.caption;
  $('cam-caption').hidden = false;
  const chips = $('cap-chips'); chips.replaceChildren(...f.objects.map(o => el('span', { class: `chip ${o.object_class}` }, o.name || o.label)));
  const img = $('cam-img'), canvas = $('cam-boxes');
  const hasImage = Boolean(f.has_image || f.image_url);
  const isVideo = window.MISSION_SOURCE === 'video';
  $('camera').classList.toggle('textmode', !isVideo);
  $('cam-source').textContent = isVideo ? (hasImage ? 'DRONE CAMERA · KEYFRAME' : 'DRONE CAMERA · LAST KEYFRAME') : 'SIMULATED FEED · TEXT FRAME';
  if (isVideo && !hasImage) {
    // between keyframes only detections change; keep the last keyframe on screen (boxes would not match it)
  } else if (hasImage) {
    img.onload = () => drawBoxes(img, canvas, f.objects);
    img.src = `/api/v1/frames/${f.id}/image`; img.hidden = false;
  } else { img.hidden = true; canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height); }
  document.querySelectorAll('svg.map polygon.active').forEach(p => p.classList.remove('active'));
  if (f.zone) $(`zone-${f.zone}`)?.classList.add('active');
}

function drawBoxes(img, canvas, objects) {
  const r = img.getBoundingClientRect(); canvas.width = r.width; canvas.height = r.height;
  const ctx = canvas.getContext('2d'); ctx.clearRect(0, 0, r.width, r.height);
  const scale = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight);
  const ox = (r.width - img.naturalWidth * scale) / 2, oy = (r.height - img.naturalHeight * scale) / 2;
  ctx.lineWidth = 2; ctx.font = '12px ui-monospace, monospace';
  for (const o of objects) {
    if (!o.bbox) continue;
    const [x1, y1, x2, y2] = o.bbox, color = o.object_class === 'person' ? '#fb923c' : '#38bdf8';
    ctx.strokeStyle = color; ctx.fillStyle = color;
    ctx.strokeRect(ox + x1 * scale, oy + y1 * scale, (x2 - x1) * scale, (y2 - y1) * scale);
    ctx.fillText(o.name || o.label, ox + x1 * scale + 3, oy + y1 * scale - 4);
  }
}

function showTelemetry(t) {
  if (t.battery_pct != null) { $('g-batt').textContent = `${Math.round(t.battery_pct)}%`; const b = $('g-batt-bar');
    b.style.width = `${t.battery_pct}%`; b.style.background = t.battery_pct < 20 ? 'var(--crit)' : t.battery_pct < 40 ? 'var(--warn)' : 'var(--ok)'; }
  $('g-alt').textContent = `${Math.round(t.alt_m)} m`;
  $('g-link').textContent = t.link_rssi_dbm != null ? `${t.link_rssi_dbm} dBm` : '-';
  $('g-gps').textContent = t.gps_fix ? 'OK' : 'LOST'; $('g-gps').style.color = t.gps_fix ? '' : 'var(--crit)';
  $('g-zone').textContent = t.zone ? t.zone.replace('_', ' ') : '';
  const d = $('drone'); d.setAttribute('cx', M.pad + (t.lon - M.lon_min) * M.sx); d.setAttribute('cy', M.pad + (M.lat_max - t.lat) * M.sy);
}

function addLog(l) {
  const box = $('log'); box.append(el('div', {}, el('span', { class: 'lt' }, hhmm(l.ts)), l.message));
  box.scrollTop = box.scrollHeight;
}

function addAlert(a, live) {
  $('no-alerts')?.remove();
  $('alert-count').textContent = `${++alertCount}`;
  const item = el('div', { class: `item${live ? ' new' : ''}` },
    el('div', { class: 'row' }, sev(a.severity), el('span', { class: 't' }, dt(a.ts)), el('span', { class: 'spacer' }),
      a.frame_id ? el('a', { href: `/api/v1/frames/${a.frame_id}`, target: '_blank' }, `frame ${a.frame_id}`) : null),
    el('div', {}, a.message));
  $('alerts').prepend(item);
  if (a.zone) { const z = $(`zone-${a.zone}`); z?.classList.add('alerting'); setTimeout(() => z?.classList.remove('alerting'), 4000); }
}

async function loadExisting() {
  const alerts = await api(`/api/v1/alerts?mission_id=${MID}&page_size=100`);
  alerts.items.slice().reverse().forEach(a => addAlert(a, false));
  const logs = await api(`/api/v1/missions/${MID}/logs?page_size=100`);
  logs.items.forEach(addLog);
  const first = await api(`/api/v1/frames?mission_id=${MID}&page_size=1`);
  if (first.pagination.total_count) {
    const n = first.pagination.total_count, size = 50, page = Math.ceil(n / size);
    const tail = (await api(`/api/v1/frames?mission_id=${MID}&page_size=${size}&page=${page}`)).items;
    const asLive = (f) => ({ ...f, objects: f.objects.map(o => ({ ...o, name: o.label })) });
    const lastKey = tail.filter(f => f.image_url).pop();  // video: put the last keyframe on screen first
    if (lastKey) showFrame(asLive(lastKey));
    if (tail.length && tail[tail.length - 1] !== lastKey) showFrame(asLive(tail[tail.length - 1]));
  }
  const sums = await api(`/api/v1/missions/${MID}/summaries?level=one_line`);
  if (sums.items[0]) { $('sum-one').textContent = sums.items[0].text;
    const ms = await api(`/api/v1/missions/${MID}/summaries?level=mission`); $('sum-mission').textContent = ms.items[0]?.text || ''; }
}

function connect() {
  const es = new EventSource(`/api/v1/stream?mission_id=${MID}`);
  es.addEventListener('frame', (e) => showFrame(JSON.parse(e.data)));
  es.addEventListener('telemetry', (e) => showTelemetry(JSON.parse(e.data)));
  es.addEventListener('log', (e) => addLog(JSON.parse(e.data)));
  es.addEventListener('alert', (e) => addAlert(JSON.parse(e.data), true));
  es.addEventListener('mission', (e) => setStatus(JSON.parse(e.data).status));
}

$('build-sum').addEventListener('click', async (e) => {
  e.target.disabled = true; $('sum-one').textContent = 'Summarising…'; $('sum-mission').textContent = '';
  try { const r = await api(`/api/v1/missions/${MID}/summaries/build`, { method: 'POST' });
    $('sum-one').textContent = r.one_line; $('sum-mission').textContent = r.mission_summary; }
  catch (err) { $('sum-one').textContent = ''; $('sum-mission').textContent = err.message; }
  e.target.disabled = false;
});

const status = $('status').textContent.trim();
if (status === 'running' || status === 'pending') connect(); else loadExisting();
