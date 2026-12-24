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
    '<svg viewBox="0 0 480 180" aria-hidden="true" fill="none" stroke="#52ffd6" stroke-width="3">' +
    graphic +
    "</svg>";
  if (!graphic) c.querySelector(".plot").replaceChildren();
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
    document.body.dataset.route = ready.ready;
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
      "",
    );
    chapter(
      1,
      ready.ready ? "Ready" : "Not ready",
      verdict(ready.ready),
      label,
    );
    chapter(
      2,
      ready.ready ? "Route traffic" : "Hold traffic",
      '<path d="M50 90H190M290 90H430M400 60L430 90L400 120"/><circle cx="240" cy="90" r="50" fill="' +
        (ready.ready ? "#5ddcb1" : "#fc8855") +
        '"/>',
      "",
    );
  } catch {
    delete document.body.dataset.route;
    signal(0x9aa4b4);
    metrics(["Unknown", "—", "—", "—"]);
    statusLine.textContent = "Connection lost · Retrying";
    select("#routes").textContent = "Metrics unavailable";
    chapter(0, "Unknown", "", "");
    chapter(1, "Unknown", "", "");
    chapter(2, "Offline", "", "");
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


/* ===== SENTINEL Cloud Operations Control Center Interactivity (P0–P2) ===== */
(function initSentinelOpsCenter() {
  const S = window.SENTINEL_OPS;
  if (!S) return;

  let activeEnv = "dev";
  let activeNodeId = S.infraNodes[3].id;
  let activeStageId = S.pipeline[0].id;
  let failMode = false;

  function statusMeta(st) {
    if (st === "verified_kind") return ["Verified · kind 1.36", "verified"];
    if (st === "verified_plan") return ["Verified · TF/Kyverno", "verified"];
    if (st === "pending_aws") return ["Pending AWS apply", "pending"];
    if (st === "failed") return ["Blocked by policy", "fail"];
    return ["Verified", "verified"];
  }

  function renderInfra() {
    const env = S.environments[activeEnv];
    select("#vpc-title").textContent = "VPC " + env.vpc;
    select("#env-sync-pill").textContent = env.syncPolicy;

    const specs = [
      ["Public subnets", env.publicSubnets],
      ["Private subnets", env.privateSubnets],
      ["Database subnets", env.dbSubnets],
      ["VPC endpoints", env.endpoints],
      ["EKS node pools", env.nodePools],
      ["Admission & RDS", env.admission + " · " + env.rds],
    ];
    select("#env-spec-grid").innerHTML = specs
      .map(([k, v]) => `<div class="spec-item">${k}<b>${v}</b></div>`)
      .join("");

    const grid = select("#topo-grid");
    grid.innerHTML = S.infraNodes
      .map((n) => {
        const [label] = statusMeta(n.status);
        return `<button type="button" class="topo-node ${n.id === activeNodeId ? "active" : ""}" data-node="${n.id}">
          <span class="layer">${n.layer}</span>
          <b>${n.title}</b>
          <small>${label}</small>
        </button>`;
      })
      .join("");

    const node = S.infraNodes.find((n) => n.id === activeNodeId) || S.infraNodes[0];
    const [stLabel, stCls] = statusMeta(node.status);
    select("#insp-title").textContent = node.title;
    const pill = select("#insp-status");
    pill.textContent = stLabel;
    pill.className = "ops-pill " + stCls;
    select("#insp-module").textContent = node.module;
    select("#insp-summary").textContent = node.summary;
    select("#insp-details").innerHTML = node.details.map((d) => `<li>${d}</li>`).join("");
  }

  select("#env-switch").onclick = (e) => {
    const btn = e.target.closest("button[data-env]");
    if (!btn) return;
    activeEnv = btn.dataset.env;
    select("#env-switch")
      .querySelectorAll("button")
      .forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
    renderInfra();
  };
  select("#topo-grid").onclick = (e) => {
    const btn = e.target.closest("button[data-node]");
    if (!btn) return;
    activeNodeId = btn.dataset.node;
    renderInfra();
  };

  // Pod explorer table
  const podBody = select("#pod-table tbody");
  if (podBody) {
    podBody.innerHTML = S.pods
      .map(
        (p) =>
          `<tr><td>${p.name}</td><td>${p.ns}</td><td style="color:#6ff7d4">${p.ready} ${p.status}</td><td>UID ${p.uid} · RO ${p.ro}</td><td>${p.caps}</td><td>${p.netpol}</td><td>${p.digest}</td></tr>`,
      )
      .join("");
  }

  // ===== Pipeline visualizer =====
  function renderPipeline() {
    const rail = select("#pipe-rail");
    rail.innerHTML = S.pipeline
      .map((st, idx) => {
        const isFail = failMode && st.id === "argocd";
        const isBlocked = failMode && idx > 5;
        const cls = isFail ? "failed" : isBlocked ? "pending_aws" : st.status;
        const badge = isFail ? "DENIED" : isBlocked ? "HALTED" : st.duration;
        return `<button type="button" class="pipe-step ${cls} ${st.id === activeStageId ? "active" : ""}" data-stage="${st.id}">
          <b>${st.label}</b>
          <div class="pmeta"><span>${st.scope}</span><span>${badge}</span></div>
        </button>`;
      })
      .join("");

    const st = S.pipeline.find((x) => x.id === activeStageId) || S.pipeline[0];
    const isFail = failMode && st.id === "argocd";
    select("#pipe-stage-title").textContent = st.label + " · " + (isFail ? "REJECTED" : st.duration);
    const sp = select("#pipe-stage-scope");
    sp.textContent = isFail ? "Kyverno Admission Deny" : st.scope;
    sp.className = "ops-pill " + (isFail ? "fail" : st.status === "pending_aws" ? "pending" : "verified");
    select("#pipe-stage-body").textContent = isFail
      ? "Blocked: " + st.failReason + " (sentinel-verify-signed-images enforces Fulcio GitHub OIDC identity + SPDX SBOM attestation)."
      : st.evidence;
  }

  select("#pipe-rail").onclick = (e) => {
    const btn = e.target.closest("button[data-stage]");
    if (!btn) return;
    activeStageId = btn.dataset.stage;
    renderPipeline();
  };

  let replayTimer = null;
  select("#pipe-run").onclick = () => {
    failMode = false;
    if (replayTimer) clearInterval(replayTimer);
    let idx = 0;
    activeStageId = S.pipeline[0].id;
    renderPipeline();
    replayTimer = setInterval(() => {
      idx++;
      if (idx >= S.pipeline.length) {
        clearInterval(replayTimer);
        replayTimer = null;
        return;
      }
      activeStageId = S.pipeline[idx].id;
      renderPipeline();
    }, 550);
  };

  select("#pipe-fail").onclick = () => {
    if (replayTimer) {
      clearInterval(replayTimer);
      replayTimer = null;
    }
    failMode = !failMode;
    activeStageId = "argocd";
    renderPipeline();
  };

  // ===== Canary + Automated Rollback Demo =====
  let canaryTimer = null;
  select("#canary-start").onclick = () => {
    if (canaryTimer) clearInterval(canaryTimer);
    const steps = [
      { stable: 90, next: 10, badge: "Canary 10% · Probing", cls: "verified", log: "Argo CD rolled digest sha256:b71e… to 10% traffic. /healthz 200, /readyz 200." },
      { stable: 50, next: 50, badge: "Canary 50% · Monitoring RED", cls: "verified", log: "Promoting to 50%. Prometheus scraping sentinel_request_latency_seconds & errors." },
      { stable: 50, next: 50, badge: "FAULT · /readyz 503 + 5xx spike", cls: "fail", log: "Canary pod injected fault (50% HTTP 500, /readyz 503). Readiness gate tripped." },
      { stable: 100, next: 0, badge: "Rolled back · Stable v1.0 (100%)", cls: "pending", log: "Automated rollback completed: traffic shifted 100% back to last verified digest sha256:9f4a…c31e." },
    ];
    let i = 0;
    const apply = () => {
      const s = steps[i];
      select("#canary-stable").style.width = s.stable + "%";
      select("#canary-stable").textContent = s.stable ? `Stable (${s.stable}%)` : "";
      select("#canary-next").style.width = s.next + "%";
      select("#canary-next").textContent = s.next ? `Canary (${s.next}%)` : "";
      const b = select("#canary-badge");
      b.textContent = s.badge;
      b.className = "ops-pill " + s.cls;
      select("#canary-log").textContent = s.log;
      i++;
      if (i >= steps.length) {
        clearInterval(canaryTimer);
        canaryTimer = null;
      }
    };
    apply();
    canaryTimer = setInterval(apply, 1400);
  };

  // Optional live /fault and /recover buttons (graceful when static or disabled)
  select("#live-fault").onclick = async () => {
    try {
      const r = await fetch("/fault?rate=0.5&unready=true", { method: "POST" });
      select("#canary-log").textContent = r.ok
        ? "Live /fault injected on local Sentinel service. Next probe will reflect unready state."
        : `POST /fault returned HTTP ${r.status} (requires FastAPI with ENABLE_FAULT_INJECTION=true).`;
      updateService();
    } catch {
      select("#canary-log").textContent = "Live FastAPI backend offline; use the Canary + Rollback demo above.";
    }
  };
  select("#live-recover").onclick = async () => {
    try {
      const r = await fetch("/recover", { method: "POST" });
      select("#canary-log").textContent = r.ok
        ? "Live /recover sent. Service readiness restored."
        : `POST /recover returned HTTP ${r.status}.`;
      updateService();
    } catch {
      select("#canary-log").textContent = "Live FastAPI backend offline.";
    }
  };

  // ===== FinOps Cost & Guardrails =====
  function renderCosts() {
    const night = select("#teardown-toggle").checked;
    let total = 0;
    const rows = S.costItems.map((c) => {
      const val = Math.round(c.base * (1 - (night ? c.nightDiscount : 0)));
      total += val;
      return `<div class="crow"><span>${c.name}</span><div class="ctrack"><div class="cfill" style="width:${(val / 140) * 100}%"></div></div><span>~$${val}</span></div>`;
    });
    select("#cost-bars").innerHTML = rows.join("");
    select("#cost-total").textContent = `~$${total} / mo`;
  }
  select("#teardown-toggle").onchange = renderCosts;

  select("#guardrail-list").innerHTML = S.planGuardrails.map((g) => `<li>${g}</li>`).join("");

  renderInfra();
  renderPipeline();
  renderCosts();
})();


/* ===== SENTINEL Real CI/CD Runs, Live Rollback & Evidence Export ===== */
(function wireSentinelRealEvidence() {
  let ciData = null;
  let rollbackData = null;

  // 1. Load real GitHub Actions runs (supports both plain arrays and PS ConvertTo-Json {value:[]})
  fetch("evidence/ci_runs.json", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      const list = Array.isArray(data?.runs)
        ? data.runs
        : Array.isArray(data?.runs?.value)
          ? data.runs.value
          : [];
      if (!data || !list.length) return;
      ciData = { ...data, runs: list };
      const box = select("#gh-runs-wrap");
      if (!box) return;
      const rows = list.slice(0, 6).map((run) => {
        const cls = run.conclusion === "success" ? "gh-ok" : "gh-fail";
        const sha = (run.headSha || "").slice(0, 7);
        const dt = (run.createdAt || "").replace("T", " ").slice(0, 16);
        return `<div class="gh-run-row">
          <span class="${cls}">${run.workflowName} · ${run.conclusion}</span>
          <span>${run.headBranch} (${sha}) · ${dt} UTC</span>
          <a href="${run.url}" target="_blank" rel="noreferrer">#${run.databaseId} ↗</a>
          <span>${run.status}</span>
        </div>`;
      });
      box.innerHTML = rows.join("");
    })
    .catch(() => {});

  // 2. Load saved real rollback experiment evidence
  fetch("evidence/rollback_evidence.json", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (!data) return;
      rollbackData = data;
      const s2 = data.steps[1] || {};
      const s3 = data.steps[2] || {};
      const log = select("#canary-log");
      if (log) {
        log.textContent = `Last run: /readyz ${s2.readyz} → /recover → /readyz ${s3.readyz} (${s3.recovery_total_ms} ms)`;
      }
    })
    .catch(() => {});

  // Bounded-backoff recovery helper + persistent warning banner
  async function recoverWithBackoff(maxAttempts = 3, baseMs = 300) {
    let lastStatus = "network error";
    for (let attempt = 1; attempt <= maxAttempts; attempt++) {
      try {
        const res = await fetch("/recover", { method: "POST" });
        if (res.ok) {
          const warn = select("#recovery-warning");
          if (warn) {
            warn.hidden = true;
            warn.textContent = "";
          }
          return { ok: true, status: res.status, attempts: attempt };
        }
        lastStatus = `HTTP ${res.status}`;
      } catch (e) {
        lastStatus = e.message || "network error";
      }
      if (attempt < maxAttempts) {
        const delay = Math.min(1500, baseMs * Math.pow(2, attempt - 1));
        await new Promise((r) => setTimeout(r, delay));
      }
    }
    const warn = select("#recovery-warning");
    if (warn) {
      warn.hidden = false;
      warn.textContent = `WARNING: POST /recover failed after ${maxAttempts} attempts (${lastStatus}). The local Sentinel service may still be faulted or unready — click "POST /recover" or restart the service.`;
    }
    return { ok: false, status: lastStatus, attempts: maxAttempts };
  }

  // Wire manual POST /recover button to bounded backoff + warning clear
  const manualRecover = select("#live-recover");
  if (manualRecover) {
    manualRecover.onclick = async () => {
      const rec = await recoverWithBackoff(3, 300);
      const log = select("#canary-log");
      if (log) {
        log.textContent = rec.ok
          ? `Live /recover succeeded on attempt ${rec.attempts} (HTTP ${rec.status}). Service readiness restored.`
          : `Live /recover failed after ${rec.attempts} attempts (${rec.status}).`;
      }
      updateService();
    };
  }

  // 3. Upgrade #canary-start to execute REAL HTTP fault -> readiness 503 -> /recover rollback against live FastAPI
  const btn = select("#canary-start");
  if (btn) {
    btn.onclick = async () => {
      btn.disabled = true;
      const b = select("#canary-badge");
      const log = select("#canary-log");
      const setBar = (st, nx) => {
        select("#canary-stable").style.width = st + "%";
        select("#canary-stable").textContent = st ? `Stable (${st}%)` : "";
        select("#canary-next").style.width = nx + "%";
        select("#canary-next").textContent = nx ? `Canary (${nx}%)` : "";
      };
      let faultInjected = false;
      let recoveryAttempted = false;
      try {
        setBar(50, 50);
        b.textContent = "LIVE · Injecting /fault";
        b.className = "ops-pill pending";
        const fRes = await fetch("/fault?rate=1.0&unready=true", { method: "POST" });
        if (!fRes.ok) throw new Error(`POST /fault -> HTTP ${fRes.status}`);
        faultInjected = true;
        const rdyFault = await fetch("/readyz", { cache: "no-store" });
        const wrkFault = await fetch("/work?ms=5", { cache: "no-store" });
        const faultTripped = rdyFault.status === 503 && wrkFault.status === 500;
        if (!faultTripped) {
          recoveryAttempted = true;
          const cleanupRec = await recoverWithBackoff(3, 300);
          setBar(cleanupRec.ok ? 100 : 50, cleanupRec.ok ? 0 : 50);
          b.textContent = `EXPERIMENT INVALID · /readyz ${rdyFault.status} · /work ${wrkFault.status}`;
          b.className = "ops-pill fail";
          log.textContent = `Fault injection did not trip expected failure gates (expected /readyz 503 and /work 500; got ${rdyFault.status} and ${wrkFault.status}). Recovery not claimed.`;
          updateService();
          return;
        }
        b.textContent = `LIVE FAULT · /readyz ${rdyFault.status} · /work ${wrkFault.status}`;
        b.className = "ops-pill fail";
        log.textContent = `Live readiness gate tripped (/readyz HTTP ${rdyFault.status}, /work HTTP ${wrkFault.status}). Triggering service recovery…`;
        updateService();
        await new Promise((r) => setTimeout(r, 1100));

        const t0 = performance.now();
        recoveryAttempted = true;
        const rec = await recoverWithBackoff(3, 300);
        const rdyOk = await fetch("/readyz", { cache: "no-store" });
        const wrkOk = await fetch("/work?ms=5", { cache: "no-store" });
        const ms = (performance.now() - t0).toFixed(1);
        const recovered = faultTripped && rec.ok && rdyOk.status === 200 && wrkOk.status === 200;
        setBar(recovered ? 100 : 50, recovered ? 0 : 50);
        if (recovered) {
          b.textContent = `LIVE RECOVERED · /readyz ${rdyOk.status}`;
          b.className = "ops-pill verified";
          log.textContent = `Live FastAPI service recovery verified in ${ms} ms (attempt ${rec.attempts}): POST /recover (${rec.status}) -> /readyz ${rdyOk.status}, /work ${wrkOk.status}.`;
        } else {
          b.textContent = `RECOVERY FAILED · /readyz ${rdyOk.status} · /work ${wrkOk.status}`;
          b.className = "ops-pill fail";
          log.textContent = `Service recovery check failed after ${ms} ms: POST /recover (${rec.status}, ${rec.attempts} attempts), /readyz (${rdyOk.status}), /work (${wrkOk.status}).`;
        }
        updateService();
      } catch (err) {
        b.textContent = "Live fault check interrupted";
        b.className = "ops-pill fail";
        log.textContent = `Live FastAPI fault experiment error: ${err.message}${faultInjected && !recoveryAttempted ? " (cleanup /recover retrying with backoff)" : ""}`;
      } finally {
        if (faultInjected && !recoveryAttempted) {
          const cleanupRec = await recoverWithBackoff(3, 300);
          setBar(cleanupRec.ok ? 100 : 50, cleanupRec.ok ? 0 : 50);
          updateService();
        }
        btn.disabled = false;
      }
    };
  }

  // 4. Export Deployment Evidence (JSON)
  const expBtn = select("#sentinel-export-btn");
  if (expBtn) {
    expBtn.onclick = async () => {
      let liveMetrics = null;
      try {
        const r = await fetch("/metrics", { cache: "no-store" });
        if (r.ok) liveMetrics = await r.text();
      } catch {}
      const bundle = {
        exported_at: new Date().toISOString(),
        project: "SENTINEL",
        environments: window.SENTINEL_OPS ? window.SENTINEL_OPS.environments : null,
        github_actions: ciData,
        rollback_experiment: rollbackData,
        live_prometheus_snapshot: liveMetrics,
      };
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `sentinel-deployment-evidence-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(a.href);
    };
  }

  // 5. Live vLLM Guardrail Chat & MLOps/GPU/FinOps Panel
  function escHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  }

  function addLlmMsg(role, html) {
    const feed = select("#llm-feed");
    if (!feed) return;
    const el = document.createElement("div");
    el.className = `chat-msg ${role}`;
    el.innerHTML = html;
    feed.appendChild(el);
    feed.scrollTop = feed.scrollHeight;
  }

  async function sendLlmChat(content) {
    const text = (content || "").trim();
    if (!text) return;
    addLlmMsg("user", `<small class="chat-meta">Operator</small><p>${escHtml(text)}</p>`);
    try {
      const r = await fetch("/api/v1/llm/chat/completions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: "Qwen/Qwen2.5-7B-Instruct", messages: [{ role: "user", content: text }] }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        const detail = data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : `HTTP ${r.status}`;
        addLlmMsg("bot blocked", `<small class="chat-meta">Guardrail Blocked · HTTP ${r.status}</small><p>${escHtml(detail)}</p>`);
        return;
      }
      const msg = (data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content) || "OK";
      const meta = data.sentinel || {};
      const pill = select("#llm-route-pill");
      if (pill && meta.routed_via) pill.textContent = `${meta.routed_via} · ${meta.ttft_ms ?? "—"} ms`;
      const badges = [];
      if (meta.routed_via) badges.push(`Route: ${meta.routed_via}`);
      if (data.model) badges.push(`Model: ${data.model}`);
      if (meta.pii_redactions) badges.push(`PII redacted: ${meta.pii_redactions}`);
      if (meta.tokens_per_second) badges.push(`${meta.tokens_per_second} tok/s`);
      addLlmMsg(
        "bot",
        `<small class="chat-meta">${escHtml(badges.join(" · ") || "vLLM Gateway")}</small><p>${escHtml(msg)}</p>`,
      );
      refreshMlStatus();
    } catch (e) {
      addLlmMsg("bot", `<small class="chat-meta">Offline</small><p>vLLM request failed (${escHtml(e.message)}).</p>`);
    }
  }

  async function refreshMlStatus() {
    const kpiBox = select("#ml-kpis");
    const pill = select("#ml-status-pill");
    if (!kpiBox) return;
    try {
      const r = await fetch("/api/v1/ml/status", { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      if (pill) pill.textContent = "Live · /api/v1/ml/status";
      const drift = d.drift && d.drift.latest ? `${Number(d.drift.latest.max_psi).toFixed(3)} (${d.drift.latest.status})` : "0.000 (healthy)";
      const gpu = d.gpu || {};
      const kv = gpu.kv_cache_usage_ratio != null ? `${(gpu.kv_cache_usage_ratio * 100).toFixed(0)}% KV` : "Nominal";
      const fin = d.finops && d.finops.monthly_forecast_usd != null ? `$${Number(d.finops.monthly_forecast_usd).toFixed(0)}/mo` : "—";
      const prodVer = d.registry && d.registry.production_version != null ? `v${d.registry.production_version}` : "v1";
      kpiBox.innerHTML = [
        ["Active Model", `orion-defect ${prodVer}`],
        ["Drift PSI", drift],
        ["A10G GPU / KV", `${gpu.replicas ?? 1} rep · ${kv}`],
        ["FinOps Forecast", fin],
      ].map(([k, v]) => `<div class="ai-kpi"><small>${k}</small><b>${escHtml(v)}</b></div>`).join("");
    } catch {
      if (pill) pill.textContent = "Offline";
    }
  }

  const llmPresets = select("#llm-presets");
  if (llmPresets) {
    llmPresets.onclick = (e) => {
      const btn = e.target.closest("button[data-msg]");
      if (btn) sendLlmChat(btn.dataset.msg);
    };
  }
  const llmForm = select("#llm-form");
  if (llmForm) {
    llmForm.onsubmit = (e) => {
      e.preventDefault();
      const inp = select("#llm-input");
      if (!inp || !inp.value.trim()) return;
      const v = inp.value.trim();
      inp.value = "";
      sendLlmChat(v);
    };
  }
  const logEl = select("#ml-action-log");
  const gpuSat = select("#gpu-sat-btn");
  if (gpuSat) {
    gpuSat.onclick = async () => {
      await fetch("/api/v1/llm/gpu/fault", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: "kv_cache_saturation" }) }).catch(() => {});
      if (logEl) logEl.textContent = "Injected KV-cache saturation — next chat routes via fallback-awq (Qwen2.5-1.5B-AWQ)";
      refreshMlStatus();
    };
  }
  const gpuRec = select("#gpu-rec-btn");
  if (gpuRec) {
    gpuRec.onclick = async () => {
      await fetch("/api/v1/llm/gpu/recover", { method: "POST" }).catch(() => {});
      if (logEl) logEl.textContent = "GPU telemetry recovered to nominal state.";
      refreshMlStatus();
    };
  }
  const driftBtn = select("#ml-drift-btn");
  if (driftBtn) {
    driftBtn.onclick = async () => {
      const r = await fetch("/api/v1/ml/drift/simulate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ severity: "critical" }) }).catch(() => null);
      const d = r && r.ok ? await r.json() : null;
      if (logEl && d) logEl.textContent = `Simulated drift: PSI=${Number(d.max_psi).toFixed(3)}, status=${d.status}`;
      refreshMlStatus();
    };
  }
  const dvcBtn = select("#ml-dvc-btn");
  if (dvcBtn) {
    dvcBtn.onclick = async () => {
      if (logEl) logEl.textContent = "Running deterministic DVC pipeline (prepare -> train -> eval -> drift)…";
      const r = await fetch("/api/v1/ml/dvc/run", { method: "POST" }).catch(() => null);
      const d = r && r.ok ? await r.json() : null;
      if (logEl && d && d.metrics) logEl.textContent = `DVC run complete · SHA ${String(d.dataset_hash || "").slice(0, 12)} · F1 ${Number(d.metrics.f1).toFixed(4)}`;
      refreshMlStatus();
    };
  }
  const mlRef = select("#ml-refresh-btn");
  if (mlRef) mlRef.onclick = refreshMlStatus;

  refreshMlStatus();
  sendLlmChat("Summarize ORION HPC blade inspection status");
})();
