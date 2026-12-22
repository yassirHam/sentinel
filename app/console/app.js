const select = (q) => document.querySelector(q);
const cards = [...document.querySelectorAll("article")];
const statusLine = select("#status");
function metrics(values) {
  document
    .querySelectorAll(".metrics strong")
    .forEach((node, i) => (node.textContent = values[i]));
}
function chapter(i, headline, graphic, caption) {
  const c = cards[i];
  c.querySelector("h3").textContent = headline;
  c.querySelector(".plot").innerHTML =
    '<svg viewBox="0 0 480 180" aria-hidden="true" fill="none" stroke="#98cdff" stroke-width="3">' +
    graphic +
    "</svg>";
  if (caption) c.querySelector("p").textContent = caption;
}
function verdict(ok) {
  return (
    '<circle cx="240" cy="90" r="68"/><path stroke-width="7" d="' +
    (ok ? "M204 90l24 24 48-52" : "M210 60l60 60M270 60l-60 60") +
    '"/>'
  );
}
const historyMs = [];
function traffic(text) {
  let total = 0,
    errors = 0;
  const rows = new Map();
  for (const match of text.matchAll(
    /^sentinel_requests_total\{([^}]+)\} ([\d.e+]+)/gm,
  )) {
    const labels = Object.fromEntries(
      [...match[1].matchAll(/(\w+)="([^"]*)"/g)].map((m) => [m[1], m[2]]),
    );
    const key = labels.method + " " + labels.path;
    const n = Number(match[2]);
    rows.set(key, (rows.get(key) || 0) + n);
    total += n;
    if (labels.status.startsWith("5")) errors += n;
  }
  select("#routes").replaceChildren(
    ...[...rows]
      .sort((a, b) => b[1] - a[1])
      .map(([route, n]) => {
        const row = document.createElement("div"),
          value = document.createElement("span");
        row.className = "route row";
        row.textContent = route;
        value.textContent = n + " requests";
        row.append(value);
        return row;
      }),
  );
  return [total, errors];
}
const probe = select("#refresh");
async function updateService() {
  if (probe.disabled || document.hidden) return;
  probe.disabled = true;
  try {
    const options = { cache: "no-store", signal: AbortSignal.timeout(4500) };
    const start = performance.now();
    const ready = await (await fetch("/readyz", options)).json();
    const ms = performance.now() - start;
    const [health, response] = await Promise.all([
      fetch("/healthz", options).then((r) => r.json()),
      fetch("/metrics", options),
    ]);
    if (
      !response.ok ||
      health.status !== "ok" ||
      typeof ready.ready !== "boolean"
    )
      throw Error();
    signal(ready.ready ? 0x72ffdf : 0xff915a);
    const label = ms.toFixed(1) + " ms";
    metrics([
      ready.ready ? "Ready" : "Not ready",
      label,
      ...traffic(await response.text()),
    ]);
    statusLine.textContent =
      health.service + " · v" + health.version + " · Counters since startup";
    historyMs.push(ms);
    if (historyMs.length > 50) historyMs.shift();
    const max = Math.max(...historyMs, 1);
    const points = historyMs.map((t, i) => [
      5 + (i * 790) / Math.max(historyMs.length - 1, 1),
      155 - (145 * t) / max,
    ]);
    select("#chart").innerHTML =
      '<polyline fill="none" stroke="currentColor" stroke-width="2" points="' +
      points.join(" ") +
      '"/>' +
      points
        .map(
          ([x, y]) =>
            '<circle fill="#2041cc" cx="' + x + '" cy="' + y + '" r="4"/>',
        )
        .join("");
    select("#count").textContent =
      historyMs.length + " probes · Peak " + max.toFixed(1) + " ms";
    chapter(
      0,
      "HTTP 200",
      '<path d="M30 95H140L177 70L210 120L250 24L285 140L320 95H450"/>',
    );
    chapter(
      1,
      ready.ready ? "Ready" : "Not ready",
      verdict(ready.ready),
      "The latest browser request to /readyz took " + label + ".",
    );
    chapter(
      2,
      ready.ready ? "Route traffic" : "Hold traffic",
      '<path d="M50 90H190M290 90H430M400 60L430 90L400 120"/><circle cx="240" cy="90" r="50" fill="' +
        (ready.ready ? "#5ddcb1" : "#fc8855") +
        '"/>',
      ready.ready
        ? "The service is ready to receive requests."
        : "The process is alive. Keep it out of rotation until readiness recovers.",
    );
  } catch {
    signal(0x9aa4b4);
    metrics(["Unknown", "—", "—", "—"]);
    statusLine.textContent = "Connection lost · Retrying";
    select("#routes").textContent = "Metrics unavailable";
    cards.forEach((_, i) =>
      chapter(i, "Unavailable", "", "No current probe result."),
    );
  } finally {
    probe.disabled = false;
  }
}
probe.onclick = updateService;
updateService();
setInterval(updateService, 5000);

function signal(color) {
  document.body.dataset.signal = color;
  document.dispatchEvent(new CustomEvent("readiness", { detail: color }));
}
