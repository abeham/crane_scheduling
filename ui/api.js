// The server's JSON API and the run's event stream (ui/server.py has the contract).

async function check(r) {
  let body;
  try { body = await r.json(); } catch { body = null; }
  if (!r.ok || (body && body.error)) throw new Error((body && body.error) || `${r.status} ${r.statusText}`);
  return body;
}

export async function getJSON(path) {
  return check(await fetch(path, { cache: "no-store" }));
}

export async function postJSON(path, data) {
  return check(await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) }));
}

export const api = {
  instances: () => getJSON("/api/instances"),
  instance: (name) => getJSON("/api/instance?name=" + encodeURIComponent(name)),
  plans: (name) => getJSON("/api/plans?name=" + encodeURIComponent(name)),
  plan: (name, source) => getJSON(`/api/plan?name=${encodeURIComponent(name)}&source=${encodeURIComponent(source)}`),
  runs: () => getJSON("/api/runs"),
  run: (body) => postJSON("/api/run", body),
  stop: (runId, kill = false) => postJSON("/api/stop", { run_id: runId, kill }),
};

// Server-sent events of a run. The server numbers events and replays from Last-Event-ID, so a
// reconnect continues where it stopped; ids already seen are dropped anyway. The stream is closed
// on done / error, since EventSource would otherwise reconnect after the server ends it.
export function openEvents(runId, on) {
  let maxId = -1;
  let closed = false;
  const es = new EventSource("/api/events?run_id=" + encodeURIComponent(runId));
  const handle = (kind) => (e) => {
    const id = e.lastEventId === "" ? NaN : +e.lastEventId;
    if (!Number.isNaN(id)) {
      if (id <= maxId) return;
      maxId = id;
    }
    let data;
    try { data = JSON.parse(e.data); } catch { return; }
    on[kind] && on[kind](data);
    if (kind === "status" && (data.state === "done" || data.state === "error")) close();
  };
  for (const k of ["progress", "plan", "status"]) es.addEventListener(k, handle(k));
  es.onerror = () => { if (!closed && on.neterror) on.neterror(es.readyState); };
  function close() { closed = true; es.close(); }
  return { close };
}
