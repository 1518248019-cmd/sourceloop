const $ = id => document.getElementById(id);
const names = {extract:'Extract claims', sources:'Read sources', review:'Independent review', cross:'Cross-review', score:'Peer scoring'};
const labels = {supported:'Supported', partially_supported:'Partially supported', contradicted:'Contradicted', insufficient_evidence:'Insufficient evidence', unresolved:'Unresolved'};
let cfg = null, busy = false, controller = null, lastResult = null;
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));

function safeURL(value) {
  try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) ? url.href : '#'; }
  catch { return '#'; }
}
function badge(a) {
  const verdict = a?.verdict || 'unresolved';
  return `<span class="badge ${Object.hasOwn(labels, verdict) ? verdict : 'unresolved'}">${esc(labels[verdict] || verdict)}</span>`;
}
function resetSteps() {
  $('steps').innerHTML = Object.entries(names).map(([key, label], index) =>
    `<div class="step" id="step-${key}"><b>0${index + 1}</b>${label}</div>`).join('');
}
function progress(event) {
  const el = $('step-' + event.stage);
  if (el) el.className = 'step ' + event.status;
  $('progressMessage').textContent = event.message;
  const line = document.createElement('p');
  line.textContent = `${new Date().toLocaleTimeString()} · ${event.message}`;
  $('log').append(line);
  $('log').scrollTop = $('log').scrollHeight;
  if (event.data) {
    const detail = document.createElement('details');
    const heading = document.createElement('summary');
    heading.textContent = names[event.stage] + ' — data';
    const pre = document.createElement('pre');
    pre.className = 'source-text';
    pre.textContent = JSON.stringify(event.data, null, 2);
    detail.append(heading, pre);
    $('partial').append(detail);
  }
}
function setBusy(value) {
  busy = value;
  $('run').disabled = value || !cfg?.ready;
  $('offline').disabled = value;
  $('loadExample').disabled = value;
  $('stop').classList.toggle('hidden', !value);
  $('input').disabled = value;
}
function showError(message) {
  $('error').textContent = message;
  $('error').classList.remove('hidden');
  $('mode').textContent = 'Run incomplete';
  document.querySelectorAll('.step.running').forEach(el => { el.className = 'step error'; });
}
function evidenceHTML(evidence, sources) {
  const source = sources.find(item => item.id === evidence.source_id);
  return `<div class="quote"><a href="${esc(safeURL(source?.url))}" target="_blank" rel="noopener noreferrer">${esc(evidence.source_id)} · ${esc(source?.title || 'Source')}</a><span class="tiny muted"> · ${evidence.quote_verified ? 'Quote matched to supplied text' : 'Illustrative quotation'}</span><p>“${esc(evidence.quote)}”</p></div>`;
}
function assessmentHTML(assessment, sources) {
  return `${badge(assessment)}<p>${esc(assessment.reason)}</p>
    ${(assessment.evidence || []).map(item => evidenceHTML(item, sources)).join('')}
    ${(assessment.evidence_chain || []).length ? `<div class="tiny muted">Evidence chain</div><ol class="chain">${assessment.evidence_chain.map(step => `<li>${esc(step)}</li>`).join('')}</ol>` : ''}
    ${(assessment.limitations || []).map(item => `<p class="small muted">• ${esc(item)}</p>`).join('')}
    ${(assessment.validation_warnings || []).map(item => `<p class="small" style="color:var(--amber)">${esc(item)}</p>`).join('')}`;
}
function reviewHTML(role, review, claimId, sources, title) {
  const assessment = review?.assessments?.find(item => item.claim_id === claimId);
  return assessment ? `<div class="review"><h3>${esc(title || 'Model ' + role)}</h3>${assessmentHTML(assessment, sources)}</div>` : '';
}
function scoresHTML(result, claimId) {
  const standing = result.standings.find(item => item.claim_id === claimId);
  const scores = result.peer_scores.filter(item => item.claim_id === claimId);
  return `<table class="scoreboard"><thead><tr><th>Evidence chain</th><th>Verdict</th><th>Peer average</th><th>Two peer scores</th></tr></thead><tbody>
    ${standing.candidates.map(row => `<tr class="${standing.winner === row.role ? 'leading' : ''}"><td>Model ${esc(row.role)}${standing.winner === row.role ? ' · selected' : ''}</td><td>${badge(row)}</td><td class="score-value">${esc(row.score.toFixed(1))} / 16</td><td>${row.peer_totals.map(value => esc(value)).join(' · ')}</td></tr>`).join('')}
    </tbody></table><details><summary>Peer scoring details</summary>
    ${scores.map(score => `<div class="score-detail"><strong>Model ${esc(score.reviewer)} → Model ${esc(score.candidate)} · ${esc(score.total)} / 16</strong><p>Relevance ${esc(score.relevance)} · Inference ${esc(score.inference)} · Scope ${esc(score.scope)} · Counterevidence ${esc(score.counterevidence)} (each 0–4)</p><p class="muted">${esc(score.reason)}</p></div>`).join('')}
    <p class="tiny muted">A chain is selected only when both peers rate it at least 8/16, its average is at least 10/16, and it leads by at least 2 points. These thresholds are prototype rules, not calibrated truth probabilities.</p></details>`;
}
function render(result) {
  lastResult = result;
  $('empty').classList.add('hidden');
  $('results').classList.remove('hidden');
  const offline = result.mode !== 'live';
  $('mode').textContent = offline ? 'Illustrative example' : 'Live check complete';
  const finals = result.final.assessments;
  const selected = finals.filter(item => item.selected_role).length;
  const unresolved = finals.filter(item => item.verdict === 'unresolved').length;
  const calls = result.calls || [];
  const tokens = calls.reduce((sum, call) => sum + (call.usage?.total_tokens || 0), 0);
  $('results').innerHTML = `${offline ? '<div class="offline-banner"><strong>SYNTHETIC CLASSROOM EXAMPLE</strong><br>Invented source, reviews and peer scores. No live models or websites were called.</div>' : ''}
    <div class="section-head"><h2>Evidence report</h2><button id="download" class="btn secondary">Download JSON ↓</button></div>
    <div class="summary">${esc(result.final.summary)}</div>
    <div class="metrics"><span class="metric"><strong>${finals.length}</strong> claims</span><span class="metric"><strong>${selected}</strong> selected chains</span><span class="metric"><strong>${finals.length - selected}</strong> without a clear chain winner</span><span class="metric"><strong>${unresolved}</strong> unresolved verdicts</span><span class="metric"><strong>${result.disputed_claim_ids.length}</strong> flagged for cross-review</span>${!offline ? `<span class="metric">${esc(result.elapsed_seconds)}s · ${calls.length} API responses${tokens ? ' · ' + tokens.toLocaleString() + ' tokens' : ''}</span>` : ''}</div>
    ${result.warnings.length ? `<details open><summary>Scope & limitations (${result.warnings.length})</summary>${result.warnings.map(item => `<p class="small muted">${esc(item)}</p>`).join('')}</details>` : ''}
    ${result.claims.map(claim => {
      const final = finals.find(item => item.claim_id === claim.id);
      return `<article class="claim-card"><div class="claim-top"><div class="section-head" style="margin-bottom:8px"><span class="claim-id">${esc(claim.id)}</span>${badge(final)}</div><h3>${esc(claim.text)}</h3><div class="tiny muted">Original wording: “${esc(claim.original_quote)}”</div></div>
        <div class="claim-body"><div class="selection ${final.selected_role ? '' : 'unresolved-note'}"><strong>${final.selected_role ? 'Selected: Model ' + esc(final.selected_role) : (final.verdict === 'unresolved' ? 'No clear verdict' : 'Shared verdict · no chain winner')}</strong><p>${esc(final.selection_reason)}</p></div>
        <h3>Peer evidence scores</h3>${scoresHTML(result, claim.id)}
        <h3>${final.selected_role ? 'Selected evidence chain' : (final.verdict === 'unresolved' ? 'Why this remains unresolved' : 'Shared verdict, without a selected chain')}</h3>${assessmentHTML(final, result.sources)}
        <details open><summary>Independent reviews · A, B and C</summary><div class="review-grid">${'ABC'.split('').map(role => reviewHTML(role, result.initial_reviews[role], claim.id, result.sources)).join('')}</div></details>
        ${Object.keys(result.revisions).length ? `<details><summary>Cross-review · revised positions</summary><div class="review-grid">${'ABC'.split('').map(role => { const before = result.initial_reviews[role].assessments.find(item => item.claim_id === claim.id); return reviewHTML(role, result.revisions[role], claim.id, result.sources, `Model ${role} · initially ${labels[before.verdict]}`); }).join('')}</div></details>` : '<p class="tiny muted">Cross-review was not triggered.</p>'}
        </div></article>`;
    }).join('')}
    <details><summary>Source material (${result.sources.length})</summary>${result.sources.map(source => `<div class="source"><strong>${esc(source.id)} · ${esc(source.title || 'Unreadable source')}</strong><p><a href="${esc(safeURL(source.url))}" target="_blank" rel="noopener noreferrer">${esc(source.url)}</a></p><p class="muted">Status: ${esc(source.status)}${source.truncated ? ' · Truncated excerpt' : ''}${source.error ? ' · ' + esc(source.error) : ''}</p>${source.text ? `<div class="source-text">${esc(source.text)}</div>` : ''}</div>`).join('')}</details>
    <details><summary>Run details & model usage</summary><pre class="source-text">${esc(JSON.stringify({mode:result.mode, run_id:result.run_id, created_at:result.created_at, roles:result.roles, calls:result.calls}, null, 2))}</pre></details>
    <p class="tiny muted">Peer scores rank interpretations of supplied citations. They do not establish that the source is true or that the selected interpretation is correct.</p>`;
  $('download').onclick = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(lastResult, null, 2)], {type:'application/json'}));
    const link = document.createElement('a'); link.href = url; link.download = 'sourceloop-' + result.run_id + '.json'; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
}
async function readJSON(url) { const response = await fetch(url); if (!response.ok) throw new Error('Could not load ' + url); return response.json(); }
$('input').oninput = () => { $('count').textContent = $('input').value.length.toLocaleString() + ' / 12,000'; };
$('loadExample').onclick = async () => { try { const example = await readJSON('/api/example'); $('input').value = example.text; $('input').oninput(); } catch (error) { showError(error.message); } };
$('offline').onclick = async () => { try { const result = await readJSON('/api/offline-example'); resetSteps(); $('log').replaceChildren(); $('partial').replaceChildren(); $('error').classList.add('hidden'); $('progressMessage').textContent = 'Illustrative example loaded. No verification was executed.'; render(result); } catch (error) { showError(error.message); } };
$('stop').onclick = () => controller?.abort();
$('run').onclick = async () => {
  const input = $('input').value.trim();
  if (input.length < 10) { showError('Enter at least 10 characters and include source URLs where possible.'); return; }
  resetSteps(); $('error').classList.add('hidden'); $('log').replaceChildren(); $('partial').replaceChildren(); $('results').classList.add('hidden'); $('empty').classList.remove('hidden');
  $('mode').textContent = 'Live check'; lastResult = null; setBusy(true); controller = new AbortController(); let completed = false;
  try {
    const response = await fetch('/api/check', {method:'POST', headers:{'Content-Type':'application/json', 'X-SourceLoop':'1'}, body:JSON.stringify({text:input}), signal:controller.signal});
    if (!response.ok) { const body = await response.json(); throw new Error(typeof body.detail === 'string' ? body.detail : 'Input validation failed.'); }
    const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = '';
    function consume(line) { if (!line.trim()) return; const event = JSON.parse(line); if (event.type === 'progress') progress(event); if (event.type === 'error') throw new Error(event.message); if (event.type === 'result') { render(event.result); completed = true; } }
    while (true) { const {value, done} = await reader.read(); if (done) break; buffer += decoder.decode(value, {stream:true}); let index; while ((index = buffer.indexOf('\n')) >= 0) { consume(buffer.slice(0, index)); buffer = buffer.slice(index + 1); } }
    buffer += decoder.decode(); if (buffer.trim()) consume(buffer);
    if (!completed) throw new Error('Connection ended before the final result. Partial results remain available.');
  } catch (error) { controller?.abort(); showError(error.name === 'AbortError' ? 'Stopped waiting. Requests already sent to providers may still be billed.' : error.message); }
  finally { controller = null; setBusy(false); }
};
resetSteps();
readJSON('/api/config').then(config => {
  cfg = config;
  $('roles').innerHTML = config.roles.map(role => `<div class="role"><span class="role-name">${esc(role.role)} · Reviewer</span><span class="model">${esc(role.model)}</span></div>`).join('');
  $('modelNote').textContent = config.distinct_models === 3 ? 'Three configured model IDs. Independence still depends on model families and shared evidence.' : 'Roles share one or more models. Separate API keys alone do not create independent model families.';
  $('configAlert').textContent = config.ready ? 'Live API configured. Each check uses 7–10 logical model calls; retries can add cost.' : 'Live API not configured. Fill .env using .env.example, then restart Python. The illustrative example works now.';
  if (config.ready) $('configAlert').style.background = '#edf6ef';
  setBusy(false);
}).catch(() => showError('Could not connect to the Python backend. Start app.py and open http://127.0.0.1:8000.'));
