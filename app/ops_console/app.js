let token = '';
const $ = id => document.getElementById(id);
async function api(path, method = 'GET', body) {
  const response = await fetch('/api/v1' + path, {method, headers: {Authorization: 'Bearer ' + token, 'Content-Type':'application/json'}, ...(body ? {body: JSON.stringify(body)} : {})});
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Request failed: ' + response.status);
  return data;
}
function rows(id, records, columns) {
  $(id).replaceChildren(...records.map(record => {
    const row = document.createElement('tr');
    for (const column of columns) { const cell = document.createElement('td'); cell.textContent = column(record); row.append(cell); }
    return row;
  }));
}
async function refresh() {
  if (!token) return;
  try {
    const [status, incidents, actions, events] = await Promise.all([api('/ops/status'), api('/incidents'), api('/actions'), api('/events')]);
    $('bus').textContent = status.bus_up ? 'CONNECTED' : 'OFFLINE';
    $('pending').textContent = status.outbox_pending;
    $('incidents').textContent = incidents.items.length;
    $('recoveries').textContent = status.actions.succeeded || 0;
    if (document.activeElement !== $('mode')) $('mode').value = status.mode;
    rows('incident-rows', incidents.items, [x=>x.title, x=>x.severity, x=>x.status, x=>x.source, x=>new Date(x.created_at*1000).toLocaleString()]);
    rows('action-rows', actions.items, [x=>x.action, x=>x.status, x=>x.detail.reason || ('Verified ' + new Date(x.detail.verified_at*1000).toLocaleTimeString()), x=>x.incident_id]);
    rows('event-rows', events.items.slice(0,20), [x=>x.kind, x=>x.published_id || 'PENDING', x=>x.id]);
    $('message').textContent = 'Connected · ' + (status.worker_running ? 'Consumer running' : 'Consumer stopped') + ' · Updated ' + new Date().toLocaleTimeString();
  } catch (error) { $('message').textContent = error.message; }
}
$('connect').addEventListener('submit', event=>{event.preventDefault(); token=$('token').value.trim(); refresh();});
$('refresh').addEventListener('click',refresh);
$('save-mode').addEventListener('click',async()=>{try{await api('/ops/mode','PUT',{mode:$('mode').value}); await refresh();}catch(error){$('message').textContent=error.message;}});
setInterval(()=>{if(!document.hidden) refresh();},5000);
