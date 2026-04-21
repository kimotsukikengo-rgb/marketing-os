/**
 * 自走マーケティングOS Dashboard
 * daily_loop.py が生成する state.json を読み込んで表示
 */

const jpy = (n) => '¥' + Math.round(n).toLocaleString('ja-JP');
const pct = (n) => (n * 100).toFixed(2) + '%';
const el = (sel) => document.querySelector(sel);

async function loadState() {
  try {
    const res = await fetch('state.json?' + Date.now());
    if (!res.ok) throw new Error('state.json not found — run: python scripts/daily_loop.py');
    return await res.json();
  } catch (e) {
    console.error(e);
    return null;
  }
}

function renderKpi(k) {
  const map = {
    ctr: { value: pct(k.ctr), el: '[data-kpi="ctr"] .value' },
    cvr: { value: pct(k.cvr), el: '[data-kpi="cvr"] .value' },
    cpa: { value: jpy(k.cpa), el: '[data-kpi="cpa"] .value' },
    roas: { value: k.roas.toFixed(2) + 'x', el: '[data-kpi="roas"] .value' },
  };
  for (const m of Object.values(map)) el(m.el).textContent = m.value;
}

function renderCampaigns(list) {
  const tbody = el('#campaigns tbody');
  tbody.innerHTML = '';
  list.forEach(c => {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td>${c.id}</td>
      <td>${jpy(c.cost_jpy)}</td>
      <td>${pct(c.ctr)}</td>
      <td>${pct(c.cvr)}</td>
      <td>${jpy(c.cpa)}</td>
      <td>${c.roas.toFixed(2)}x</td>`;
    tbody.appendChild(tr);
  });
}

function renderAnomalies(list) {
  const box = el('#anomalies');
  if (!list.length) { box.innerHTML = '<div class="item low"><div class="title">異常なし ✅</div></div>'; return; }
  box.innerHTML = list.map(a => `
    <div class="item ${a.severity}">
      <div class="title">${a.ad_id} — CPA ${jpy(a.latest_cpa)} / target ${jpy(a.target_cpa)}</div>
      <div class="desc">z=${a.zscore} / WoW=${(a.wow_change*100).toFixed(1)}% / flags: ${Object.entries(a.flags).filter(([,v])=>v).map(([k])=>k).join(', ')}</div>
    </div>
  `).join('');
}

function renderExperiments(list) {
  const box = el('#experiments');
  if (!list.length) { box.innerHTML = '<div class="item low">実験なし</div>'; return; }
  box.innerHTML = list.map(e => {
    const cls = e.decision === 'A_wins' || e.decision === 'B_wins' ? 'won'
      : e.decision === 'equivalent' ? 'inconclusive' : 'inconclusive';
    return `
      <div class="exp ${cls}">
        <div class="exp-head">
          <span>${e.exp_id} / ${e.metric.toUpperCase()}</span>
          <span class="exp-prob">P(A>B) = ${(e.p_a_gt_b*100).toFixed(1)}%</span>
        </div>
        <div class="exp-meta">
          A: ${e.a.success}/${e.a.trials} (${pct(e.a.rate)}) — B: ${e.b.success}/${e.b.trials} (${pct(e.b.rate)})<br>
          期待リフト: ${(e.expected_lift*100).toFixed(1)}% / 95%CI: [${(e.ci_95[0]*100).toFixed(1)}%, ${(e.ci_95[1]*100).toFixed(1)}%] / 判定: <b>${e.decision}</b>
        </div>
      </div>`;
  }).join('');
}

function renderAllocation(alloc) {
  const box = el('#allocation');
  const entries = Object.entries(alloc).sort((a,b)=>b[1]-a[1]);
  const total = entries.reduce((s,[,v])=>s+v,0) || 1;
  box.innerHTML = entries.map(([k,v]) => {
    const pct = (v/total*100).toFixed(1);
    return `
      <div class="bar-row">
        <span class="label">${k}</span>
        <div class="bar"><div class="bar-fill" style="width:${pct}%"></div></div>
        <span class="amount">${jpy(v)} (${pct}%)</span>
      </div>`;
  }).join('');
}

function renderMemory(m) {
  el('#memory').innerHTML = `
    <div class="mem-box win"><div class="count">${m.wins}</div><div class="lbl">勝ちパターン</div></div>
    <div class="mem-box lose"><div class="count">${m.loses}</div><div class="lbl">負けパターン</div></div>
    <div class="mem-box retired"><div class="count">${m.retired}</div><div class="lbl">引退</div></div>
  `;
}

function renderGuardrails(list) {
  const box = el('#guardrails');
  if (!list.length) { box.innerHTML = '<div class="item low"><div class="title">違反なし ✅</div></div>'; return; }
  box.innerHTML = list.map(g => `
    <div class="item ${g.severity || 'medium'}">
      <div class="title">${g.action}${g.ad_id ? ' — ' + g.ad_id : ''}</div>
      <div class="desc">${g.reason}</div>
    </div>`).join('');
}

function renderTodos(list) {
  const box = el('#todos');
  const sorted = [...list].sort((a,b)=>{
    const order = { high:0, medium:1, low:2 };
    return order[a.priority]-order[b.priority];
  });
  box.innerHTML = sorted.map(t => `
    <div class="item ${t.priority}">
      <div class="title">${t.content}</div>
      <div class="desc">dept=${t.dept} / status=${t.status} / id=${t.id}</div>
    </div>`).join('');
}

function renderActions(actions, execResults) {
  const box = el('#actions');
  if (!actions || !actions.length) {
    box.innerHTML = '<div class="item low"><div class="title">実行アクションなし</div></div>';
    return;
  }
  const resultsByKey = {};
  (execResults || []).forEach(r => {
    const a = r.action || {};
    const k = `${a.action}-${a.ad_id || a.campaign_id}`;
    resultsByKey[k] = r.result || r;
  });
  box.innerHTML = actions.map(a => {
    const k = `${a.action}-${a.ad_id || a.campaign_id}`;
    const r = resultsByKey[k] || {};
    const statusLabel = r.status || 'pending';
    const cls = statusLabel === 'dry_run' ? 'low'
      : statusLabel === 'blocked' ? 'high'
      : statusLabel === 'error' ? 'critical'
      : 'win';
    return `
      <div class="item ${cls}">
        <div class="title">${a.action} / ${a.platform} ${a.ad_id || a.campaign_id || ''}</div>
        <div class="desc">status: ${statusLabel}${a.budget_jpy ? ' / budget=¥'+a.budget_jpy.toLocaleString() : ''}${a.reason ? ' / '+a.reason : ''}</div>
      </div>`;
  }).join('');
}

function renderObservability(s) {
  const obs = s.observability || {};
  const mode = s.mode || 'dry_run';
  const fetch = s.fetch_result || {};
  const recon = s.reconcile || {};
  const badge = (label, cls) => `<span class="badge ${cls}">${label}</span>`;
  el('#observability').innerHTML = `
    <div class="obs-grid">
      <div class="obs-cell">
        <div class="obs-label">実行モード</div>
        <div class="obs-value">${badge(mode, mode === 'production' ? 'ok' : mode === 'sandbox' ? 'warn' : 'dim')}</div>
      </div>
      <div class="obs-cell">
        <div class="obs-label">LLM tokens today</div>
        <div class="obs-value">${(obs.llm_tokens_today || 0).toLocaleString()} / ${(obs.llm_token_cap || 0).toLocaleString()}</div>
      </div>
      <div class="obs-cell">
        <div class="obs-label">fetch rows</div>
        <div class="obs-value">${fetch.new_rows ?? 0} new / dup ${fetch.skipped_duplicates ?? 0}</div>
      </div>
      <div class="obs-cell">
        <div class="obs-label">reconcile</div>
        <div class="obs-value">${recon.status || 'n/a'}</div>
      </div>
    </div>
  `;
}

async function main() {
  const s = await loadState();
  if (!s) {
    el('#generated-at').textContent = 'state.jsonなし — scripts/daily_loop.py を実行してください';
    return;
  }
  el('#generated-at').textContent = `更新: ${s.generated_at} / 対象: ${s.yesterday} / mode=${s.mode || 'dry_run'}`;
  renderKpi(s.kpi);
  renderCampaigns(s.campaigns);
  renderAnomalies(s.anomalies);
  renderExperiments(s.experiments);
  renderAllocation(s.allocation);
  renderMemory(s.patterns);
  renderGuardrails(s.guardrails);
  renderActions(s.actions, s.exec_results);
  renderObservability(s);
  renderTodos(s.todos);
}

el('#reload').addEventListener('click', main);
main();
