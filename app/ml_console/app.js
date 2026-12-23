const $ = (id) => document.getElementById(id);
let bannerHoldUntil = 0;

function setBanner(text, holdMs = 0) {
  $('status-banner').textContent = text;
  if (holdMs > 0) bannerHoldUntil = Date.now() + holdMs;
}

async function api(path, method = 'GET', body) {
  const res = await fetch('/api/v1' + path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function badge(text) {
  const span = document.createElement('span');
  const norm = String(text || '').toLowerCase();
  const cls =
    norm.includes('crit') || norm.includes('danger') || norm.includes('quarant') || norm.includes('exceed')
      ? 'danger'
      : norm.includes('warn') || norm.includes('stag') || norm.includes('arch') || norm.includes('dry')
        ? 'warn'
        : 'ok';
  span.className = `badge ${cls}`;
  span.textContent = String(text).toUpperCase();
  return span;
}

function setRows(id, items, cols) {
  const el = $(id);
  if (!items.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = cols.length;
    td.textContent = 'No records yet.';
    td.style.color = '#8ea1bd';
    tr.append(td);
    el.replaceChildren(tr);
    return;
  }
  el.replaceChildren(
    ...items.map((item) => {
      const tr = document.createElement('tr');
      for (const fn of cols) {
        const td = document.createElement('td');
        const val = fn(item);
        if (val instanceof Node) td.append(val);
        else td.textContent = val;
        tr.append(td);
      }
      return tr;
    })
  );
}

function renderMeters(containerId, meters) {
  const el = $(containerId);
  el.replaceChildren(
    ...meters.map(({ label, ratio, text, warnAt = 0.75, dangerAt = 0.90 }) => {
      const row = document.createElement('div');
      row.className = 'meter-row';
      const head = document.createElement('div');
      head.className = 'meter-label';
      const l = document.createElement('span');
      l.textContent = label;
      const r = document.createElement('span');
      r.textContent = text;
      head.append(l, r);

      const track = document.createElement('div');
      track.className = 'meter-track';
      const fill = document.createElement('div');
      const pct = Math.max(0, Math.min(100, Math.round(ratio * 100)));
      fill.className =
        'meter-fill' + (ratio >= dangerAt ? ' danger' : ratio >= warnAt ? ' warn' : '');
      fill.style.width = `${pct}%`;
      track.append(fill);
      row.append(head, track);
      return row;
    })
  );
}

async function refresh() {
  try {
    const [status, reg] = await Promise.all([api('/ml/status'), api('/ml/registry')]);
    const prod = status.production_model;
    $('kpi-model').textContent = prod ? `v${prod.version} (${prod.stage})` : 'None';
    $('kpi-f1').textContent = prod
      ? `F1 ${prod.f1_score.toFixed(3)} · Brier ${prod.brier_score.toFixed(3)}`
      : '—';

    const drift = status.drift;
    $('kpi-drift').textContent = drift ? drift.status.toUpperCase() : 'OK';
    $('kpi-psi').textContent = drift
      ? `Max PSI ${drift.max_psi.toFixed(3)} · JSD ${drift.prediction_jsd.toFixed(3)}`
      : 'Baseline healthy';

    const gpu = status.gpu;
    $('kpi-gpu').textContent = `${Math.round(gpu.utilization_ratio * 100)}% / KV ${Math.round(gpu.kv_cache_usage_ratio * 100)}%`;
    $('kpi-vram').textContent = `${gpu.memory_used_gib}/${gpu.memory_total_gib} GiB · ${gpu.replicas} repl`;

    const fin = status.finops;
    $('kpi-cost').textContent = `$${fin.monthly_forecast_usd.toFixed(0)}/mo`;
    $('kpi-budget').textContent = `${Math.round(fin.budget_utilization_ratio * 100)}% of $${fin.monthly_budget_usd} (${fin.budget_status})`;
    if (document.activeElement !== $('budget-input')) {
      $('budget-input').value = String(fin.monthly_budget_usd);
    }

    const cons = status.consumer;
    $('kpi-consumer').textContent = cons.connected ? 'CONNECTED' : 'STANDBY';
    $('kpi-events').textContent = `${cons.processed_count} events · ${cons.group}`;

    setRows('drift-rows', drift ? drift.features : [], [
      (f) => f.feature,
      (f) => f.psi.toFixed(4),
      (f) => f.ks_stat.toFixed(4),
      (f) => f.ks_p_value.toFixed(4),
      (f) => badge(f.status),
    ]);

    setRows('registry-rows', reg.versions.slice(0, 8), [
      (v) => `v${v.version}`,
      (v) => badge(v.stage),
      (v) => v.f1_score.toFixed(3),
      (v) => v.brier_score.toFixed(3),
      (v) => v.run_id,
    ]);

    $('gpu-bars').replaceChildren(
      ...[
        ['Device', `${gpu.device_name} (${gpu.instance_type})`],
        ['Temp / Power', `${gpu.temperature_c}°C · ${gpu.power_watts}W`],
        ['Replicas / Mode', `${gpu.replicas} (${gpu.fault_mode})`],
      ].map(([label, val]) => {
        const div = document.createElement('div');
        div.className = 'gpu-stat';
        const s = document.createElement('span');
        s.textContent = label;
        const st = document.createElement('strong');
        st.textContent = val;
        div.append(s, st);
        return div;
      })
    );

    renderMeters('gpu-meters', [
      {
        label: 'GPU SM Utilization',
        ratio: gpu.utilization_ratio,
        text: `${Math.round(gpu.utilization_ratio * 100)}%`,
      },
      {
        label: 'GPU VRAM Allocated',
        ratio: gpu.memory_utilization_ratio,
        text: `${gpu.memory_used_gib} / ${gpu.memory_total_gib} GiB`,
      },
      {
        label: 'vLLM PagedAttention KV-Cache',
        ratio: gpu.kv_cache_usage_ratio,
        text: gpu.saturated ? `${Math.round(gpu.kv_cache_usage_ratio * 100)}% · AWQ FALLBACK` : `${Math.round(gpu.kv_cache_usage_ratio * 100)}%`,
        warnAt: 0.70,
        dangerAt: 0.85,
      },
    ]);

    renderMeters('finops-meters', [
      {
        label: `Monthly Budget Utilization (${fin.environment})`,
        ratio: fin.budget_utilization_ratio,
        text: `$${fin.monthly_forecast_usd.toFixed(2)} / $${fin.monthly_budget_usd.toFixed(0)} (${Math.round(fin.budget_utilization_ratio * 100)}%)`,
        warnAt: 0.80,
        dangerAt: 1.0,
      },
    ]);

    $('cost-breakdown').replaceChildren(
      ...Object.entries(fin.hourly_breakdown_usd).map(([k, v]) => {
        const div = document.createElement('div');
        div.className = 'bk-item';
        const s = document.createElement('span');
        s.textContent = k.replaceAll('_', ' ');
        const st = document.createElement('strong');
        st.textContent = `$${Number(v).toFixed(3)}/h`;
        div.append(s, st);
        return div;
      })
    );

    setRows('finops-rows', fin.recommendations, [
      (r) => r.title,
      (r) => r.category,
      (r) => badge(r.severity),
      (r) => `$${r.estimated_monthly_savings_usd.toFixed(2)}`,
    ]);

    setRows('consumer-rows', cons.recent_audit, [
      (a) => a.event_type,
      (a) => a.action,
      (a) => badge(a.status),
      (a) => a.event_id,
    ]);

    if (Date.now() >= bannerHoldUntil) {
      $('status-banner').textContent = `Live telemetry synced · ${new Date().toLocaleTimeString()}`;
    }
  } catch (err) {
    setBanner(`Error: ${err.message}`, 10000);
  }
}

document.querySelectorAll('[data-drift]').forEach((btn) =>
  btn.addEventListener('click', async () => {
    await api('/ml/drift/simulate', 'POST', { severity: btn.dataset.drift });
    await refresh();
  })
);
document.querySelectorAll('[data-gpu]').forEach((btn) =>
  btn.addEventListener('click', async () => {
    await api('/llm/gpu/fault', 'POST', { mode: btn.dataset.gpu });
    await refresh();
  })
);
document.querySelectorAll('[data-spike]').forEach((btn) =>
  btn.addEventListener('click', async () => {
    await api('/finops/simulate', 'POST', { multiplier: Number(btn.dataset.spike) });
    await refresh();
  })
);
document.querySelectorAll('.chip').forEach((chip) =>
  chip.addEventListener('click', () => {
    $('llm-prompt').value = chip.dataset.prompt;
    $('llm-form').requestSubmit();
  })
);
$('budget-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const val = Number($('budget-input').value);
  if (!val || val <= 0) return;
  await api('/finops/budget', 'PUT', { monthly_budget_usd: val });
  await refresh();
});
$('btn-dvc').addEventListener('click', async () => {
  $('status-banner').textContent = 'Running reproducible DVC pipeline (prepare -> train -> eval -> drift)...';
  await api('/ml/dvc/run', 'POST');
  await refresh();
});
$('btn-rollback').addEventListener('click', async () => {
  try {
    await api('/ml/registry/rollback', 'POST');
    await refresh();
  } catch (err) {
    $('status-banner').textContent = err.message;
  }
});
$('btn-gpu-zero').addEventListener('click', async () => {
  await api('/llm/gpu/scale', 'POST', { replicas: 0 });
  await refresh();
});
$('btn-gpu-recover').addEventListener('click', async () => {
  await api('/llm/gpu/recover', 'POST');
  await refresh();
});
$('btn-refresh').addEventListener('click', refresh);

$('btn-live-demo').addEventListener('click', async () => {
  const btn = $('btn-live-demo');
  btn.disabled = true;
  try {
    $('status-banner').textContent = 'Demo 1/5: Running DVC pipeline & MLflow quality gate...';
    await api('/ml/dvc/run', 'POST');
    await refresh();

    $('status-banner').textContent = 'Demo 2/5: Injecting severe statistical drift (PSI/KS/JSD)...';
    await api('/ml/drift/simulate', 'POST', { severity: 'severe' });
    await refresh();

    $('status-banner').textContent = 'Demo 3/5: Saturating GPU KV-cache & testing automatic AWQ-INT4 fallback...';
    await api('/llm/gpu/fault', 'POST', { mode: 'kv_cache_saturated' });
    const res = await api('/llm/chat/completions', 'POST', {
      model: 'Qwen/Qwen2.5-7B-Instruct',
      messages: [{ role: 'user', content: 'Audit FinOps GPU cost for jalal@sentinel.io' }],
      team: 'llmops',
    });
    const t = res.sentinel_telemetry;
    $('llm-output').textContent =
      `[LIVE DEMO] Requested: ${res.requested_model} -> Routed: ${res.model} (${res.routed_via})\n` +
      `TTFT: ${t.ttft_ms} ms | Speed: ${t.tokens_per_second} tok/s | PII Redacted: ${res.pii_redactions}\n\n` +
      res.choices[0].message.content;
    await refresh();

    $('status-banner').textContent = 'Demo 4/5: Scaling idle GPU to 0 for FinOps savings...';
    await api('/llm/gpu/scale', 'POST', { replicas: 0 });
    await refresh();

    $('status-banner').textContent = 'Demo 5/5: Restoring healthy baseline GPU & normal drift...';
    await api('/llm/gpu/recover', 'POST');
    await api('/ml/drift/simulate', 'POST', { severity: 'none' });
    await refresh();
    setBanner('Live demo complete — all MLOps, LLMOps & FinOps guardrails verified!', 15000);
  } catch (err) {
    setBanner(`Demo error: ${err.message}`, 12000);
  } finally {
    btn.disabled = false;
  }
});

$('llm-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const prompt = $('llm-prompt').value.trim();
  if (!prompt) return;
  try {
    const res = await api('/llm/chat/completions', 'POST', {
      model: $('llm-model').value,
      messages: [{ role: 'user', content: prompt }],
      team: 'llmops',
    });
    const t = res.sentinel_telemetry;
    $('llm-output').textContent =
      `Model: ${res.model} (via ${res.routed_via})\n` +
      `TTFT: ${t.ttft_ms} ms | TPOT: ${t.tpot_ms} ms | Speed: ${t.tokens_per_second} tok/s | Cost: $${t.estimated_cost_usd}\n` +
      `PII Redactions: ${res.pii_redactions}\n\n` +
      res.choices[0].message.content;
    await refresh();
  } catch (err) {
    $('llm-output').textContent = `Blocked / Error: ${err.message}`;
  }
});

refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 5000);
