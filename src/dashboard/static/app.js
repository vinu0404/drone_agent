// Shared helpers. All model/user text is inserted with textContent (never innerHTML).
async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {} };
  if (opts.body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.body); }
  const r = await fetch(path, init);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const details = (data.details || []).map(d => d.line ? `line ${d.line}: ${d.reason}` : `${d.field}: ${d.reason}`).join('; ');
    throw new Error((data.message || `HTTP ${r.status}`) + (details ? ` (${details})` : ''));
  }
  return data;
}
function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') n.className = v; else if (k.startsWith('on')) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return n;
}
const TZ = document.querySelector('.side .foot')?.textContent.replace('Times in ', '').trim() || undefined;
function hhmm(iso) { return new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: TZ }); }
function dt(iso) { return new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: TZ }); }
function sev(s) { return el('span', { class: `sev sev-${s}` }, s); }
