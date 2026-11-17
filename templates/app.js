const $ = id => document.getElementById(id);
const ROLES = ['A', 'B', 'C'];
const STAGES = [
  {key:'extract', label:'Extract claims', detail:'Up to 3 checkable claims'},
  {key:'sources', label:'Read sources', detail:'First 5 cited links'},
  {key:'review', label:'Independent review', detail:'A, B and C in parallel'},
  {key:'cross', label:'Cross-review', detail:'Only if reviewers disagree'},
  {key:'score', label:'Peer scoring', detail:'Each scores the other two'},
];
const STATE_TEXT = {pending:'Waiting', running:'Running…', done:'Done', skipped:'Not needed', error:'Failed', stopped:'Stopped', idle:'Not run (demo)'};
const STATE_ICON = {done:'✓', skipped:'–', error:'!', stopped:'■'};
const VERDICTS = {
  supported:{label:'Supported', icon:'✓'}, partially_supported:{label:'Partially supported', icon:'◐'},
  contradicted:{label:'Contradicted', icon:'✕'}, insufficient_evidence:{label:'Insufficient evidence', icon:'○'},
  unresolved:{label:'Unresolved', icon:'?'},
};
const VIA = {archive:'Read archived copy', pasted:'Pasted text', search:'Found by search'}; // how a retrieved source's text was obtained
// Mirrors source_types.py; a label for the reader, it never changes a verdict.
const KINDS = {academic:'Academic', company:'Company', news:'News', government:'Government', web:'Web'};
const MIN_PASTE = 50; // CheckInput.source_texts minimum in app.py
const CRITERIA =[['relevance', 'Relevance'], ['inference', 'Inference'], ['scope', 'Scope'], ['counterevidence', 'Counter-evidence']];
// Mirrors aggregate_scores() in app.py; used only to explain the server's decision.
const RULE = {minPeer:8, minAverage:10, minLead:2};
const OUTCOMES = {
  selected:{cls:'selected', kind:'Evidence chain selected'},
  consensus_without_winner:{cls:'agree', kind:'All reviewers agree · no chain selected'},
  unresolved:{cls:'unresolved', kind:'Reviewers disagree · no chain selected'},
};

let cfg = null, busy = false, controller = null, lastResult = null, ctx = null, stageLog = [];
let clockTimer = null, startedAt = 0, lastSignal = 0;
let widgetAPI = null, widgetHint = ''; // set when running inside the desktop widget (widget.py)
const claimView = {}; // claimId -> {role, phase}

const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const num = value => Number.isFinite(Number(value)) ? Number(value) : 0;
const fmt = value => num(value).toFixed(1).replace(/\.0$/, '');
const plural = (n, word, many = word + 's') => `${n} ${n === 1 ? word : many}`;
const verdictLabel = verdict => VERDICTS[verdict]?.label || verdict || 'Unresolved';
const find = (review, claimId) => review?.assessments?.find(item => item.claim_id === claimId);
const hasRevisions = result => Object.keys(result?.revisions || {}).length > 0;
const modelOf = role => ctx?.roles?.find(item => item.role === role)?.model || '';
const clock = s => { s = Math.max(0, Math.round(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };

function safeURL(value) {
  try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) ? url.href : '#'; }
  catch { return '#'; }
}
function kindBadges(source) {
  const tags = [];
  if (source.kind && KINDS[source.kind]) tags.push(`<span class="kind k-${esc(source.kind)}">${KINDS[source.kind]}</span>`);
  if (source.format === 'pdf') tags.push('<span class="kind">PDF</span>');
  if (source.read_via_api) tags.push(`<span class="kind" title="${esc(source.read_via_api)}">API</span>`);
  if (source.cached) tags.push('<span class="kind" title="Reused from a recent check of the same link">Cached</span>');
  return tags.length ? `<span class="kinds">${tags.join('')}</span>` : '';
}
function badge(verdict, extra = '') {
  const key = Object.hasOwn(VERDICTS, verdict) ? verdict : 'unresolved';
  return `<span class="badge v-${key} ${extra}"><i aria-hidden="true">${VERDICTS[key].icon}</i>${esc(verdictLabel(verdict))}</span>`;
}

/* ---------- Views ---------- */
function showView(name) {
  $('composeView').hidden = name !== 'compose';
  $('workView').hidden = name !== 'work';
  $('historyView').hidden = name !== 'history';
  $('evalView').hidden = name !== 'eval';
  for (const [view, id] of [['compose','mobileCheck'],['history','mobileHistory'],['eval','mobileEval'],['work','mobileReport']]) {
    if (view === name) $(id).setAttribute('aria-current', 'page'); else $(id).removeAttribute('aria-current');
  }
  scrollTo(0, 0);
}
function goHome() {
  if (busy) return;
  showView('compose');
  updateInput();
  $('input').focus();
  checkClipboard();
}

/* ---------- Compose ---------- */
// Same rules as extract_urls() in app.py, so the preview matches what the server will fetch.
function detectURLs(text) {
  const found = [];
  for (let url of text.match(/https?:\/\/[^\s<>"\]]+/g) || []) {
    url = url.replace(/[.,;:!?）。，；]+$/u, '');
    while (url.endsWith(')') && (url.match(/\)/g) || []).length > (url.match(/\(/g) || []).length) url = url.slice(0, -1);
    if (!found.includes(url)) found.push(url);
  }
  return found;
}
function updateInput() {
  const text = $('input').value;
  $('count').textContent = text.length.toLocaleString() + ' / 12,000';
  const urls = detectURLs(text);
  $('links').innerHTML = urls.map((url, i) => `<span class="link-chip ${i >= 5 ? 'over' : ''}" title="${esc(url)}"><b>${i < 5 ? 'S' + (i + 1) : 'skip'}</b><span>${esc(url.replace(/^https?:\/\//, ''))}</span></span>`).join('');
  $('links').hidden = !urls.length;
  $('runBtn').disabled = busy || !cfg?.ready || text.trim().length < 10;
}
function composeMessage(kind, html) {
  const box = $('composeMsg');
  box.hidden = !html;
  box.className = 'compose-msg ' + kind;
  box.innerHTML = html;
}

/* ---------- Progress ---------- */
function resetSteps(state = 'pending') {
  $('steps').innerHTML = STAGES.map((stage, i) =>
    `<li class="vstep ${state}" id="step-${stage.key}"><span class="ic" aria-hidden="true">${i + 1}</span><span><span class="nm">${stage.label}</span><span class="st">${STATE_TEXT[state]}</span></span></li>`).join('');
}
function setStage(key, state) {
  const el = $('step-' + key);
  if (!el) return;
  el.className = 'vstep ' + state;
  el.querySelector('.st').textContent = state === 'pending' ? STAGES.find(s => s.key === key).detail : STATE_TEXT[state];
  el.querySelector('.ic').textContent = STATE_ICON[state] || String(STAGES.findIndex(s => s.key === key) + 1);
}
function startClock() {
  startedAt = lastSignal = Date.now();
  const tick = () => {
    const quiet = Math.round((Date.now() - lastSignal) / 1000);
    $('clock').textContent = clock((Date.now() - startedAt) / 1000);
    $('clock').title = quiet >= 5 ? `Last server signal ${quiet}s ago` : '';
  };
  tick(); clockTimer = setInterval(tick, 1000);
}
function stopClock() { clearInterval(clockTimer); clockTimer = null; }

function verdictRow(reviews, claimId) {
  return `<span class="row-badges">${ROLES.map(role => `<span>${role} ${badge(find(reviews?.[role], claimId)?.verdict)}</span>`).join('')}</span>`;
}
function stagePreview(stage, data) {
  if (!data) return '';
  if (stage === 'extract' && data.claims) return `<ul>${data.claims.map(c => `<li><b>${esc(c.id)}</b> ${esc(c.text)}</li>`).join('')}</ul>`;
  if (stage === 'sources' && data.sources) return `<ul>${data.sources.map(s => `<li><span class="src">${esc(s.id)}</span> ${s.status === 'retrieved' ? `<span class="st-ok">${VIA[s.via] || 'Read'}</span> ${kindBadges(s)} ${esc(s.title)}${s.truncated ? ' · truncated' : ''}` : `<span class="st-bad">Unavailable</span> ${esc(s.error)}`}</li>`).join('')}</ul>`;
  const reviews = data.initial_reviews || data.revisions;
  if ((stage === 'review' || stage === 'cross') && reviews) {
    return `<ul>${(reviews.A?.assessments || []).map(a => `<li><b>${esc(a.claim_id)}</b> ${verdictRow(reviews, a.claim_id)}</li>`).join('')}</ul>`;
  }
  if (stage === 'score' && data.standings) return `<ul>${data.standings.map(s => `<li><b>${esc(s.claim_id)}</b> ${s.winner ? 'Selected: Reviewer ' + esc(s.winner) : (s.status === 'consensus_without_winner' ? 'All agree, no chain selected' : 'Unresolved')} <span class="muted">· ${(s.candidates || []).map(c => esc(c.role) + ' ' + fmt(c.score)).join(' · ')}</span></li>`).join('')}</ul>`;
  return '';
}
function feedItemHTML(entry) {
  const stage = STAGES.find(s => s.key === entry.stage);
  return `<li class="${entry.status === 'done' ? 'done' : ''}"><time>${esc(entry.time)}</time><b>${esc(stage?.label || entry.stage)}</b> · ${esc(entry.message)}${stagePreview(entry.stage, entry.data)}</li>`;
}
function progress(event) {
  setStage(event.stage, event.status);
  $('progressMsg').textContent = event.message;
  const entry = {...event, time:new Date().toLocaleTimeString()};
  stageLog.push(entry);
  $('feed').insertAdjacentHTML('beforeend', feedItemHTML(entry));
}
function setBusy(value) {
  busy = value;
  $('stopBtn').hidden = !value;
  $('newBtn').disabled = value;
  $('demoBtn').disabled = value;
  $('demoLink').disabled = value;
  $('sampleBtn').disabled = value;
  $('clipBtn').disabled = value;
  $('screenBtn').disabled = value;
  $('input').readOnly = value;
  $('workView').setAttribute('aria-busy', String(value));
  updateInput();
}
function showError(message, stopped = false) {
  $('errorBox').innerHTML = `<b>${stopped ? 'Stopped waiting' : 'The check did not finish'}</b>${esc(message)}`;
  $('errorBox').hidden = false;
  document.querySelectorAll('.vstep.running').forEach(el => setStage(el.id.replace('step-', ''), stopped ? 'stopped' : 'error'));
  $('feedTitleText').textContent = stageLog.length ? 'Results received before the run ended' : 'No stage finished';
  $('liveFeed').querySelector('.spinner').hidden = true;
}

/* ---------- Report pieces ---------- */
function outcomeStatus(standing, final) {
  if (standing?.status && OUTCOMES[standing.status]) return standing.status;
  if (final?.selected_role) return 'selected';
  return final?.verdict === 'unresolved' ? 'unresolved' : 'consensus_without_winner';
}
function ruleHTML(standing) {
  const [top, second] = standing?.candidates || [];
  if (!top || !second) return '';
  const low = Math.min(...(top.peer_totals || [0]).map(num));
  const lead = num(top.score) - num(second.score);
  const checks = [
    [low >= RULE.minPeer, `both peers ≥ ${RULE.minPeer}`, `lowest ${fmt(low)}`],
    [num(top.score) >= RULE.minAverage, `average ≥ ${RULE.minAverage}`, fmt(top.score)],
    [lead >= RULE.minLead, `lead ≥ ${RULE.minLead}`, `${fmt(lead)} over ${esc(second.role)}`],
  ];
  return `<div class="rule"><span>Top chain <b>${esc(top.role)}</b> vs. selection rule:</span>${checks.map(([ok, label, value]) =>
    `<span><span class="${ok ? 'ok' : 'no'}" aria-hidden="true">${ok ? '✓' : '✕'}</span><span class="sr-only">${ok ? 'met' : 'not met'}:</span> ${label} <span class="muted">(${value})</span></span>`).join('')}</div>`;
}
function outcomeHTML(status, standing, final) {
  const o = OUTCOMES[status];
  const kind = status === 'selected' ? `${o.kind} · Reviewer ${esc(final.selected_role)}` : o.kind;
  const verdict = status === 'unresolved' ? 'unresolved' : final?.verdict;
  const text = status === 'selected' ? final.selection_reason
    : status === 'consensus_without_winner' ? 'No evidence chain clearly led the peer scores. Agreement between reviewers is not proof.'
    : 'Reviewers disagree and no evidence chain clearly led the peer scores. Compare the three reviews below.';
  return `<div class="outcome ${o.cls}"><div class="outcome-top">${badge(verdict, 'badge-lg')}<span class="outcome-kind">${kind}</span></div>
    <p>${esc(text)}</p>${ruleHTML(standing)}</div>`;
}
function evidenceHTML(item) {
  const source = ctx.sources.find(s => s.id === item.source_id);
  const check = item.quote_verified ? '<span class="ok-txt">✓ Found in source text</span>'
    : `<span class="warn-txt">${ctx.synthetic ? 'Invented quote · not checked' : 'Not matched to source text'}</span>`;
  return `<blockquote class="quote"><p>“${esc(item.quote)}”</p><footer><a class="src" href="#src-${esc(item.source_id)}">${esc(item.source_id)}</a><span class="t">${esc(source?.title || 'Source')}</span>· ${check}</footer></blockquote>`;
}
function peerHTML(claimId, role) {
  const scores = (lastResult.peer_scores || []).filter(s => s.claim_id === claimId && s.candidate === role);
  const standing = (lastResult.standings || []).find(s => s.claim_id === claimId);
  const cand = standing?.candidates?.find(c => c.role === role);
  return `<p class="h5">Peer scores for this chain</p>
    ${cand ? `<p class="rv-score"><b>${fmt(cand.score)}</b> / 16 average of ${plural(scores.length, 'anonymous rating')}</p>` : ''}
    ${scores.map(s => `<div class="peer"><div class="peer-top"><span>From <b>Reviewer ${esc(s.reviewer)}</b> <span class="muted">· saw it as “${esc(s.candidate_id)}”</span></span><b>${esc(s.total)} / 16</b></div>
      <dl class="crit">${CRITERIA.map(([key, label]) => `<div><dt>${label}</dt><dd>${esc(s[key])}<span class="muted">/4</span></dd></div>`).join('')}</dl>
      <p>${esc(s.reason)}</p></div>`).join('') || '<p class="muted">No peer scores recorded.</p>'}
    ${hasRevisions(lastResult) ? '<p class="fineprint" style="margin-top:8px">Peers scored the chain as it stood after cross-review.</p>' : ''}`;
}
function rvPanelHTML(claimId) {
  const view = claimView[claimId];
  const revised = hasRevisions(lastResult);
  const phase = revised ? view.phase : 'initial';
  const source = phase === 'final' ? lastResult.revisions : lastResult.initial_reviews;
  const a = find(source?.[view.role], claimId);
  const before = phase === 'final' ? find(lastResult.initial_reviews?.[view.role], claimId) : null;
  const standing = (lastResult.standings || []).find(s => s.claim_id === claimId);
  const seg = revised ? `<div class="seg" role="group" aria-label="Review round">
      <button type="button" data-phase="final" aria-pressed="${phase === 'final'}">After cross-review</button>
      <button type="button" data-phase="initial" aria-pressed="${phase === 'initial'}">Initial review</button></div>` : '<span class="fineprint">Cross-review was not needed for this run.</span>';
  if (!a) return `<div class="rv-panel-head"><h4>Reviewer ${esc(view.role)}</h4>${seg}</div><p class="muted">No assessment returned.</p>`;
  const changed = before && before.verdict !== a.verdict;
  return `<div class="rv-panel-head"><h4>Reviewer ${esc(view.role)} <span class="muted mono" style="font-size:12px;font-weight:400">${esc(modelOf(view.role))}</span>
      ${standing?.winner === view.role ? '<span class="tag sel">Selected chain</span>' : ''} ${a.needs_review ? '<span class="tag flag">Flagged for review</span>' : ''}</h4>${seg}</div>
    <div class="detail-cols"><div>
      <p class="h5">Verdict</p><p>${badge(a.verdict)} ${changed ? `<span class="fineprint">changed from ${esc(verdictLabel(before.verdict))}</span>` : (before ? '<span class="fineprint">unchanged after cross-review</span>' : '')}</p>
      <p class="reason" style="margin-top:8px">${esc(a.reason)}</p>
      ${a.model_verdict && a.model_verdict !== a.verdict ? `<p class="callout">The model said <b>${esc(verdictLabel(a.model_verdict))}</b>, but none of its quotes could be found in an associated source, so the program recorded ${esc(verdictLabel(a.verdict))}.</p>` : ''}
      <p class="h5">Quoted evidence</p>${(a.evidence || []).length ? a.evidence.map(evidenceHTML).join('') : '<p class="muted" style="font-size:13px">No verified quotation.</p>'}
      ${(a.evidence_chain || []).length ? `<p class="h5">Reasoning steps</p><ol class="steps">${a.evidence_chain.map(s => `<li>${esc(s)}</li>`).join('')}</ol>` : ''}
      ${(a.limitations || []).length ? `<p class="h5">Limitations</p><ul class="limits">${a.limitations.map(s => `<li>${esc(s)}</li>`).join('')}</ul>` : ''}
      ${(a.validation_warnings || []).map(w => `<p class="callout">${esc(w)}</p>`).join('')}
    </div><div>${peerHTML(claimId, view.role)}</div></div>`;
}
function rvTabsHTML(claim, standing) {
  const revised = hasRevisions(lastResult);
  return ROLES.map(role => {
    const initial = find(lastResult.initial_reviews?.[role], claim.id);
    const after = revised ? find(lastResult.revisions[role], claim.id) : null;
    const cand = standing?.candidates?.find(c => c.role === role);
    const selected = claimView[claim.id].role === role;
    const width = Math.max(0, Math.min(100, num(cand?.score) / 16 * 100));
    const verdicts = after && after.verdict !== initial?.verdict
      ? `${badge(initial?.verdict)}<span class="arrow" aria-hidden="true">→</span><span class="sr-only">then</span>${badge(after.verdict)}`
      : badge((after || initial)?.verdict);
    return `<button type="button" role="tab" class="rv-tab" id="rv-${esc(claim.id)}-${role}" data-claim="${esc(claim.id)}" data-role="${role}" aria-selected="${selected}" aria-controls="rvp-${esc(claim.id)}" tabindex="${selected ? 0 : -1}">
      <span class="rv-top"><span class="rv-name"><span class="long">Reviewer </span>${role}</span>${standing?.winner === role ? '<span class="tag sel">Selected</span>' : ''}</span>
      <span class="rv-model">${esc(modelOf(role))}</span>
      <span class="rv-verdicts">${verdicts}</span>
      ${cand ? `<span class="rv-score"><b>${fmt(cand.score)}</b>/16<span class="long"> peer score</span></span><span class="meter" aria-hidden="true"><span style="width:${width}%"></span><i></i></span>` : ''}
    </button>`;
  }).join('');
}
function claimHTML(claim) {
  const final = find(lastResult.final, claim.id);
  const standing = (lastResult.standings || []).find(s => s.claim_id === claim.id);
  const status = outcomeStatus(standing, final);
  claimView[claim.id] = {role:standing?.winner || 'A', phase:'final'};
  const disputed = (lastResult.disputed_claim_ids || []).includes(claim.id);
  const sameWording = claim.original_quote?.trim() === claim.text?.trim();
  return `<article class="claim" id="claim-${esc(claim.id)}" tabindex="-1" aria-labelledby="ct-${esc(claim.id)}">
    <div class="claim-head"><div class="claim-meta"><span class="cid">Claim ${esc(claim.id.replace(/^C/, ''))}</span>
      ${ctx.synthetic ? '<span class="tag demo">Demo</span>' : ''}
      <span>Cites ${(claim.source_ids || []).length ? claim.source_ids.map(sid => `<a class="src" href="#src-${esc(sid)}">${esc(sid)}</a>`).join(' ') : '<span class="tag flag">no source</span>'}</span>
      ${disputed ? '<span class="tag flag">Disputed</span>' : ''}</div>
      <h3 class="claim-text" id="ct-${esc(claim.id)}">${esc(claim.text)}</h3>
      ${sameWording ? '' : `<p class="claim-orig">Original wording: “${esc(claim.original_quote)}”</p>`}</div>
    ${outcomeHTML(status, standing, final)}
    <div class="claim-sec"><div class="sec-label">Reviewers <span>Select a reviewer to read their evidence and peer scores</span></div>
      <div class="rv-tabs" role="tablist" aria-label="Reviewers for claim ${esc(claim.id)}">${rvTabsHTML(claim, standing)}</div>
      <p class="score-note">Peer score = average of two anonymous ratings (0–16). The marker shows the selection minimum of ${RULE.minAverage}. It rates how well the evidence is used, not the chance the claim is true.</p>
      <div class="rv-panel" role="tabpanel" id="rvp-${esc(claim.id)}" aria-labelledby="rv-${esc(claim.id)}-${claimView[claim.id].role}" tabindex="0">${rvPanelHTML(claim.id)}</div>
    </div></article>`;
}
function refreshClaim(claimId) {
  const claim = lastResult.claims.find(c => c.id === claimId);
  const standing = (lastResult.standings || []).find(s => s.claim_id === claimId);
  const card = $('claim-' + claimId);
  card.querySelector('.rv-tabs').innerHTML = rvTabsHTML(claim, standing);
  const panel = card.querySelector('.rv-panel');
  panel.setAttribute('aria-labelledby', `rv-${claimId}-${claimView[claimId].role}`);
  panel.innerHTML = rvPanelHTML(claimId);
}
function highlight(text, quotes) {
  const ranges = [];
  for (const quote of quotes) {
    const needle = quote.split(/\s+/).filter(Boolean).join(' ');
    if (!needle) continue;
    for (let i = text.indexOf(needle); i >= 0; i = text.indexOf(needle, i + needle.length)) ranges.push([i, i + needle.length]);
  }
  ranges.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const r of ranges) { const last = merged[merged.length - 1]; if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]); else merged.push([...r]); }
  let html = '', pos = 0;
  for (const [start, end] of merged) { html += esc(text.slice(pos, start)) + `<mark>${esc(text.slice(start, end))}</mark>`; pos = end; }
  return {html:html + esc(text.slice(pos)), count:merged.length};
}
function sourcesHTML() {
  const all = [lastResult.final, ...Object.values(lastResult.initial_reviews || {}), ...Object.values(lastResult.revisions || {})];
  return (lastResult.sources || []).map(source => {
    const quotes = [...new Set(all.flatMap(r => r?.assessments || []).flatMap(a => a.evidence || []).filter(e => e.source_id === source.id).map(e => e.quote))];
    const citing = (lastResult.claims || []).filter(c => (c.source_ids || []).includes(source.id)).map(c => c.id);
    const ok = source.status === 'retrieved';
    const marked = source.text ? highlight(source.text, quotes) : null;
    const copy = source.via === 'archive'
      ? `<dt>Copy reviewed</dt><dd>Internet Archive snapshot from ${esc(new Date(source.archived_at).toLocaleDateString())} · <a href="${esc(safeURL(source.final_url))}" target="_blank" rel="noopener noreferrer">open snapshot</a><br><span class="muted">${esc(source.live_error)} It may differ from the current page.</span></dd>`
      : source.via === 'pasted' ? '<dt>Copy reviewed</dt><dd>Text pasted by the user, not fetched from the link</dd>'
      : source.read_via_api ? `<dt>Copy reviewed</dt><dd>${esc(source.read_via_api)}, because the article page blocks automated readers</dd>`
      : source.final_url && source.final_url !== source.url ? `<dt>Redirected to</dt><dd><a href="${esc(safeURL(source.final_url))}" target="_blank" rel="noopener noreferrer">${esc(source.final_url)}</a></dd>` : '';
    return `<article class="source" id="src-${esc(source.id)}" tabindex="-1"><div class="source-head"><span class="src">${esc(source.id)}</span><h3>${esc(source.title || 'Unreadable source')}</h3>${kindBadges(source)}<span class="${ok ? 'st-ok' : 'st-bad'}">${ok ? '✓ ' + (VIA[source.via] || 'Read') : '✕ Unavailable'}</span></div>
      <dl class="kv"><dt>Link</dt><dd><a href="${esc(safeURL(source.url))}" target="_blank" rel="noopener noreferrer">${esc(source.url)}</a></dd>
        ${copy}
        <dt>Cited by</dt><dd>${citing.length ? citing.map(id => `<a href="#claim-${esc(id)}">${esc(id)}</a>`).join(', ') : '<span class="muted">No extracted claim</span>'}</dd>
        ${source.retrieved_at ? `<dt>Retrieved</dt><dd>${esc(new Date(source.retrieved_at).toLocaleString())}</dd>` : ''}
        ${ok ? `<dt>Text reviewed</dt><dd>${(source.text || '').length.toLocaleString()} characters${source.truncated ? ` · <b>truncated</b>${source.original_characters ? ' from ' + num(source.original_characters).toLocaleString() : ''}` : ''}</dd>` : ''}
        ${source.error ? `<dt>Problem</dt><dd>${esc(source.error)}</dd>` : ''}</dl>
      ${marked ? `<details class="more"><summary>Show retrieved text${marked.count ? ` · ${plural(marked.count, 'quoted passage')} highlighted` : ''}</summary><div class="source-text" tabindex="0" role="region" aria-label="Retrieved text of ${esc(source.id)}">${marked.html}</div></details>` : ''}
      ${!ok && canRecheck() ? `<div class="paste-src"><label for="paste-${esc(source.id)}">Paste this page’s text to check it</label>
        <p class="fineprint" id="paste-hint-${esc(source.id)}">Open the link in your browser, select all (⌘A), copy, and paste here. It will be marked as pasted, not fetched.</p>
        <textarea id="paste-${esc(source.id)}" data-url="${esc(source.url)}" aria-describedby="paste-hint-${esc(source.id)}" maxlength="200000"></textarea></div>` : ''}
    </article>`;
  }).join('') + (missingSources().length && canRecheck() ? `<div class="recheck-bar"><button id="recheckBtn" class="btn btn-primary" type="button">Re-check with pasted text</button>
      <span class="fineprint">Runs the whole check again, about 7–10 model calls.</span><p id="recheckMsg" class="capture-msg error" role="alert"></p></div>` : '')
    || '<div class="box"><p class="muted">No source links were found in the input.</p></div>';
}
// Pasting needs a live run to repeat; the demo result was never run.
const canRecheck = () => lastResult?.mode === 'live' && cfg?.ready;
const missingSources = () => (lastResult?.sources || []).filter(s => s.status !== 'retrieved');
function recheck() {
  const fresh = [...document.querySelectorAll('.paste-src textarea')].filter(box => box.value.trim());
  const problem = !fresh.length ? 'Paste the text of at least one source first.'
    : fresh.some(box => box.value.trim().length < MIN_PASTE) ? `Pasted text must be at least ${MIN_PASTE} characters.` : '';
  if (problem) { $('recheckMsg').textContent = problem; return; }
  // Keep text pasted in earlier rounds, so each re-check only asks for what is still missing.
  const texts = Object.fromEntries((lastResult.sources || []).filter(s => s.via === 'pasted').map(s => [s.url, s.text]));
  fresh.forEach(box => { texts[box.dataset.url] = box.value.trim(); });
  $('input').value = lastResult.input;
  runCheck(texts);
}
function detailsHTML() {
  const calls = lastResult.calls || [];
  const sum = key => calls.reduce((n, c) => n + num(c.usage?.[key]), 0);
  const log = lastResult.mode === 'live' && stageLog.length
    ? `<ol class="feed">${stageLog.map(feedItemHTML).join('')}</ol>`
    : `<p class="fineprint">${ctx.synthetic ? 'The demo result was not produced by a run.' : 'Stage events are only kept for runs made in this browser tab.'}</p>`;
  return `<section class="box"><h3>Submitted text</h3><div class="pre">${esc(lastResult.input)}</div></section>
    <section class="box"><h3>Models and API usage</h3>
      <p class="fineprint" style="margin-bottom:10px">${(lastResult.roles || []).map(r => `Reviewer ${esc(r.role)}: <span class="mono">${esc(r.model)}</span>`).join(' · ')}</p>
      ${calls.length ? `<div class="tbl-wrap"><table class="calls"><thead><tr><th>#</th><th>Role</th><th>Task</th><th>Model returned</th><th class="num">Prompt</th><th class="num">Completion</th><th class="num">Total</th></tr></thead><tbody>
        ${calls.map((c, i) => `<tr><td>${i + 1}</td><td>${esc(c.role)}</td><td>${esc(c.task)}</td><td class="mono">${esc(c.returned_model)}</td><td class="num">${esc(c.usage?.prompt_tokens ?? '—')}</td><td class="num">${esc(c.usage?.completion_tokens ?? '—')}</td><td class="num">${esc(c.usage?.total_tokens ?? '—')}</td></tr>`).join('')}
        </tbody><tfoot><tr><td colspan="4">Total reported by the provider</td><td class="num">${sum('prompt_tokens').toLocaleString()}</td><td class="num">${sum('completion_tokens').toLocaleString()}</td><td class="num">${sum('total_tokens').toLocaleString()}</td></tr></tfoot></table></div>
        <p class="fineprint" style="margin-top:8px">Costs are not estimated. Check your provider dashboard for charges.</p>` : '<p class="fineprint">No API calls were made.</p>'}</section>
    <section class="box"><h3>Stage log</h3>${log}</section>
    <section class="box"><h3>Run metadata</h3><pre class="raw">${esc(JSON.stringify({schema_version:lastResult.schema_version, mode:lastResult.mode, run_id:lastResult.run_id, created_at:lastResult.created_at, elapsed_seconds:lastResult.elapsed_seconds, disputed_claim_ids:lastResult.disputed_claim_ids, roles:lastResult.roles}, null, 2))}</pre></section>`;
}

function render(result) {
  lastResult = result;
  $('mobileReport').disabled = false;
  const synthetic = result.mode !== 'live';
  ctx = {sources:result.sources || [], roles:result.roles || cfg?.roles || [], synthetic};
  const claims = result.claims || [];
  const statusOf = c => outcomeStatus((result.standings || []).find(s => s.claim_id === c.id), find(result.final, c.id));
  const count = st => claims.filter(c => statusOf(c) === st).length;
  const read = ctx.sources.filter(s => s.status === 'retrieved').length;
  const calls = result.calls || [];
  const tokens = calls.reduce((n, c) => n + num(c.usage?.total_tokens), 0);
  const distinct = new Set(ctx.roles.map(r => r.model)).size;
  const meta = synthetic ? ['Demo result', 'Invented data'] : [
    result.created_at ? new Date(result.created_at).toLocaleString() : '', `${esc(result.elapsed_seconds)}s`,
    plural(calls.length, 'model call'), tokens ? tokens.toLocaleString() + ' tokens' : '',
    distinct && distinct < 3 ? `${plural(distinct, 'model')} for 3 roles` : '3 different models'].filter(Boolean);
  $('report').innerHTML = `
    ${synthetic ? '<div class="demo-banner" role="note"><b>DEMO</b><span>Invented source, reviews and scores to show the layout. No model or website was contacted.</span></div>' : ''}
    <div class="report-head"><div><h1 id="reportTitle" tabindex="-1">Report</h1><p class="report-meta">${meta.map(m => `<span>${m}</span>`).join('')}</p></div>
      <div class="export-actions"><button id="markdownBtn" class="btn btn-outline btn-sm" type="button">Download Markdown</button><button id="pdfBtn" class="btn btn-outline btn-sm" type="button">Download PDF</button></div></div>
    <div class="stats">
      <div class="stat s-sel"><b>${count('selected')}</b><span>Evidence chain selected</span></div>
      <div class="stat s-agr"><b>${count('consensus_without_winner')}</b><span>All agree, no chain selected</span></div>
      <div class="stat s-unr"><b>${count('unresolved')}</b><span>Unresolved</span></div>
      <div class="stat"><b>${read}/${ctx.sources.length}</b><span>Sources read</span></div>
    </div>
    ${(result.warnings || []).length ? `<div class="notes" role="note"><ul>${result.warnings.map(w => `<li>${esc(w)}</li>`).join('')}</ul></div>` : ''}
    ${missingSources().length && canRecheck() ? `<div class="notes paste-note" role="note"><p>${plural(missingSources().length, 'source')} could not be read, even from the Internet Archive. <button type="button" data-paste>Paste ${missingSources().length === 1 ? 'its' : 'their'} text</button> and re-check.</p></div>` : ''}
    <div class="tabs" role="tablist" aria-label="Report sections">
      <button type="button" class="tab" role="tab" id="tab-claims" aria-controls="panel-claims" aria-selected="true">Claims<span class="n">${claims.length}</span></button>
      <button type="button" class="tab" role="tab" id="tab-sources" aria-controls="panel-sources" aria-selected="false" tabindex="-1">Sources<span class="n">${ctx.sources.length}</span></button>
      <button type="button" class="tab" role="tab" id="tab-details" aria-controls="panel-details" aria-selected="false" tabindex="-1">Run details</button>
    </div>
    <div class="tabpanel" role="tabpanel" id="panel-claims" aria-labelledby="tab-claims">${claims.map(claimHTML).join('') || '<div class="box"><p class="muted">No claims were extracted.</p></div>'}</div>
    <div class="tabpanel" role="tabpanel" id="panel-sources" aria-labelledby="tab-sources" hidden>${sourcesHTML()}</div>
    <div class="tabpanel" role="tabpanel" id="panel-details" aria-labelledby="tab-details" hidden>${detailsHTML()}</div>
    <p class="fineprint">SourceLoop rates how well each reviewer used the supplied quotations. A matched quote only shows the words appear in the source. Verify important claims yourself.</p>`;
  $('claimNav').innerHTML = claims.map(c => `<li><a href="#claim-${esc(c.id)}"><span class="cid">${esc(c.id)}</span><span class="ctext">${esc(c.text)}</span><span class="cbadge">${badge(statusOf(c) === 'unresolved' ? 'unresolved' : find(result.final, c.id)?.verdict)}</span></a></li>`).join('');
  $('claimNavPanel').hidden = !claims.length;
  $('report').hidden = false;
  $('markdownBtn').onclick = () => exportResult('md');
  $('pdfBtn').onclick = () => exportResult('pdf');
  $('recheckBtn')?.addEventListener('click', recheck);
  document.querySelector('[data-paste]')?.addEventListener('click', () => {
    selectTab($('tab-sources'));
    document.querySelector('.paste-src textarea')?.focus();
  });
  $('reportTitle').focus({preventScroll:true});
}

/* ---------- Interaction ---------- */
function selectTab(tab, focus) {
  if (tab.classList.contains('rv-tab')) {
    claimView[tab.dataset.claim].role = tab.dataset.role;
    refreshClaim(tab.dataset.claim);
    if (focus) $(`rv-${tab.dataset.claim}-${tab.dataset.role}`).focus();
    return;
  }
  tab.closest('[role=tablist]').querySelectorAll('[role=tab]').forEach(t => {
    const on = t === tab;
    t.setAttribute('aria-selected', String(on)); t.tabIndex = on ? 0 : -1;
    $(t.getAttribute('aria-controls')).hidden = !on;
  });
  if (focus) tab.focus();
}
function reveal(id) {
  const target = $(id);
  if (!target) return;
  const panel = target.closest('.tabpanel');
  if (panel?.hidden) selectTab($(panel.getAttribute('aria-labelledby')));
  target.querySelector('details')?.setAttribute('open', '');
  target.scrollIntoView({block:'start'});
  target.focus({preventScroll:true});
}
document.addEventListener('click', event => {
  const tab = event.target.closest('[role=tab]');
  if (tab) { selectTab(tab); return; }
  const phase = event.target.closest('.seg button');
  if (phase) { const claimId = phase.closest('.rv-panel').id.replace('rvp-', ''); claimView[claimId].phase = phase.dataset.phase; refreshClaim(claimId); return; }
  const link = event.target.closest('a[href^="#src-"], a[href^="#claim-"]');
  if (link) { event.preventDefault(); reveal(decodeURIComponent(link.getAttribute('href').slice(1))); return; }
  if (!event.target.closest('#statusPanel, #statusBtn')) toggleStatus(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') toggleStatus(false);
  const tab = event.target.closest?.('[role=tab]');
  if (!tab || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  const tabs = [...tab.closest('[role=tablist]').querySelectorAll('[role=tab]')];
  const i = tabs.indexOf(tab);
  const next = {ArrowLeft:tabs[(i - 1 + tabs.length) % tabs.length], ArrowRight:tabs[(i + 1) % tabs.length], Home:tabs[0], End:tabs[tabs.length - 1]}[event.key];
  event.preventDefault(); selectTab(next, true);
});
function toggleStatus(open = $('statusPanel').hidden) {
  $('statusPanel').hidden = !open;
  $('statusBtn').setAttribute('aria-expanded', String(open));
}
$('statusBtn').onclick = () => toggleStatus();

async function readJSON(url) { const response = await fetch(url); if (!response.ok) throw new Error('Could not load ' + url); return response.json(); }
function downloadText(contents, extension, type) {
  const url = URL.createObjectURL(new Blob([contents], {type}));
  const link = document.createElement('a'); link.href = url; link.download = 'sourceloop-' + (lastResult?.run_id || 'report') + '.' + extension; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function exportResult(format) {
  if (lastResult?.mode === 'live' && lastResult.history_saved !== false) {
    try {
      const response = await fetch(`/api/history/${encodeURIComponent(lastResult.run_id)}/export/${format}`);
      if (response.ok) {
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement('a'); link.href = url; link.download = `sourceloop-${lastResult.run_id}.${format}`; link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        return;
      }
    } catch {}
  }
  if (format === 'md') downloadText(reportMarkdown(lastResult), 'md', 'text/markdown;charset=utf-8');
  else window.print();
}
function reportMarkdown(result) {
  const lines = ['# SourceLoop report', '', `Date: ${result.created_at || 'Demo'}`, `Search: ${result.search_enabled ? 'On' : 'Off'}`, '', '## Text checked', '', result.input || '', ''];
  for (const claim of result.claims || []) {
    const decision = find(result.final, claim.id);
    lines.push(`## ${claim.id}: ${claim.text}`, '', `Verdict: ${verdictLabel(decision?.verdict)}`, '', decision?.reason || '', '');
    if (decision?.evidence?.length) lines.push('### Evidence', '', ...decision.evidence.map(e => `- ${e.source_id}: “${e.quote}”`), '');
    if (decision?.evidence_chain?.length) lines.push('### Evidence chain', '', ...decision.evidence_chain.map((step, i) => `${i + 1}. ${step}`), '');
    if (decision?.limitations?.length) lines.push('### Limitations', '', ...decision.limitations.map(x => `- ${x}`), '');
    for (const id of claim.source_ids || []) {
      const source = (result.sources || []).find(s => s.id === id);
      if (source) lines.push(`- ${id}: ${source.title || source.url} — ${source.url} (${source.via || 'live'})`);
    }
    lines.push('');
  }
  lines.push('## Notes', '', ...(result.warnings || []).map(w => `- ${w}`), '');
  return lines.join('\n');
}
async function openHistory() {
  if (busy) return;
  showView('history'); $('historyMsg').textContent = 'Loading history…';
  try {
    const {items} = await readJSON('/api/history');
    $('historyMsg').textContent = `${items.length} saved check${items.length === 1 ? '' : 's'}`;
    $('historyList').innerHTML = items.length ? items.map(item => {
      const id = encodeURIComponent(item.run_id);
      return `<article class="history-item"><div><p class="history-meta">${esc(item.created_at ? new Date(item.created_at).toLocaleString() : '')} · ${item.claims} claims · Search ${item.search_enabled ? 'on' : 'off'}</p>
        <h2>Original input</h2><p class="history-input">${esc(item.input || '')}</p>
        <div class="history-output"><b>Results</b>${(item.outcomes || []).map(outcome => `<p><span class="mono">${esc(outcome.claim_id)}</span> ${badge(outcome.verdict)} <span>${esc(outcome.text)}</span></p>`).join('') || '<p>No claims recorded.</p>'}</div></div>
        <div class="history-actions"><button class="btn btn-primary btn-sm" type="button" data-run="${esc(item.run_id)}">Open report</button>
        <a class="btn btn-outline btn-sm" href="/api/history/${id}/export/pdf" download>Download PDF</a>
        <a class="btn btn-outline btn-sm" href="/api/history/${id}/export/md" download>Download Markdown</a></div></article>`;
    }).join('') : '<div class="box">No saved checks yet. Complete a check to see its input and results here.</div>';
  } catch (error) { $('historyMsg').textContent = error.message; }
}
$('historyBtn').onclick = openHistory;
$('evalBtn').onclick = openEvaluation;
$('mobileEval').onclick = openEvaluation;
$('evalHomeBtn').onclick = goHome;
$('mobileHistory').onclick = openHistory;
$('mobileCheck').onclick = goHome;
$('mobileReport').onclick = () => { if (lastResult && !busy) showView('work'); };
$('historyHomeBtn').onclick = goHome;
$('clearHistoryBtn').onclick = async () => {
  if (!confirm('Delete all saved checks on this computer? This cannot be undone.')) return;
  const response = await fetch('/api/history/clear', {method:'POST', headers:{'X-SourceLoop':'1'}});
  if (!response.ok) { $('historyMsg').textContent = 'Could not clear history.'; return; }
  await openHistory();
};
$('historyList').onclick = async event => {
  const button = event.target.closest('[data-run]'); if (!button) return;
  try {
    const result = await readJSON('/api/history/' + button.dataset.run);
    stageLog = []; stopClock(); showView('work'); resetSteps('idle'); $('clock').textContent = '';
    $('progressMsg').textContent = 'Saved result'; $('errorBox').hidden = true; $('liveFeed').hidden = true;
    $('inputPreview').textContent = result.input; render(result);
  } catch (error) { $('historyMsg').textContent = error.message; }
};
/* ---------- Evaluation ---------- */
const pct = v => v === null || v === undefined ? '—' : Math.round(v * 100) + '%';
const CAT_ORDER = ['academic', 'company', 'government', 'news', 'web', 'all'];
function evalRows(summary, setting, system) {
  return summary.filter(s => s.setting === setting && s.system === system)
    .sort((a, b) => CAT_ORDER.indexOf(a.category) - CAT_ORDER.indexOf(b.category));
}
function evalPick(summary, setting, system, category = 'all') {
  return summary.find(s => s.setting === setting && s.system === system && s.category === category);
}
function diffCell(a, b, higherIsBetter = true) {
  if (a === null || a === undefined || b === null || b === undefined) return '<td class="num">—</td>';
  const d = Math.round((a - b) * 100);
  const cls = d === 0 ? '' : ((d > 0) === higherIsBetter ? 'good' : 'bad');
  return `<td class="num ${cls}">${d > 0 ? '+' : ''}${d} pts</td>`;
}
// The search setting may have been measured cheaply (retrieval only, no model calls) instead of the full pipeline.
const mainSystem = (summary, setting) => evalRows(summary, setting, 'pipeline').length ? 'pipeline' : 'retrieval';
function evalTable(summary, setting, columns) {
  const pipe = evalRows(summary, setting, mainSystem(summary, setting));
  if (!pipe.length) return '<p class="fineprint">This setting was not run.</p>';
  return `<div class="tbl-wrap"><table class="calls"><thead><tr><th>Content type</th><th class="num">Cases</th>${columns.map(c => `<th class="num">${c.label}</th>`).join('')}</tr></thead><tbody>
    ${pipe.map(p => {
      const base = evalPick(summary, setting, 'baseline', p.category);
      return `<tr class="${p.category === 'all' ? 'all' : ''}"><td class="cat">${p.category === 'all' ? 'All' : esc(p.category)}</td><td class="num">${p.cases}</td>${columns.map(c => c.cell(p, base)).join('')}</tr>`;
    }).join('')}</tbody></table></div>`;
}
function evalCasesTable(rows) {
  const by = {};
  for (const r of rows) (by[r.id] ||= {case:r})[`${r.setting}-${r.system}`] = r;
  const cell = r => !r ? '<td>—</td>' : r.predicted === 'not_judged' ? `<td>${r.sources_read ? `${plural(r.sources_read, 'source')}${r.found_reference_domain ? ' · <span class="ok-mark">same site</span>' : ''}` : '<span class="no-mark">none found</span>'}</td>` : `<td>${r.predicted === 'error' ? '<span class="no-mark">error</span>' : badge(r.predicted)} <span class="${r.correct ? 'ok-mark' : 'no-mark'}" aria-label="${r.correct ? 'correct' : 'wrong'}">${r.correct ? '✓' : '✕'}</span></td>`;
  return `<div class="tbl-wrap"><table class="calls eval-cases"><thead><tr><th>ID</th><th>Type</th><th>Claim</th><th>Expected</th><th>Pipeline · link</th><th>Baseline · link</th><th>Pipeline · search</th></tr></thead><tbody>
    ${Object.values(by).sort((a, b) => a.case.id.localeCompare(b.case.id)).map(x => `<tr><td class="mono">${esc(x.case.id)}</td><td class="cat">${esc(x.case.category)}</td>
      <td>${esc(x.case.claim)}<br><a href="${esc(safeURL(x.case.reference_url))}" target="_blank" rel="noopener noreferrer" class="fineprint">${esc(x.case.reference_url.replace(/^https?:\/\//, '').slice(0, 60))}</a></td>
      <td>${badge(x.case.expected)}</td>${cell(x['cited-pipeline'])}${cell(x['cited-baseline'])}${cell(x['search-pipeline'] || x['search-retrieval'])}</tr>`).join('')}
  </tbody></table></div>`;
}
function renderEvaluation(data) {
  const s = data.summary || [];
  const cited = evalPick(s, 'cited', 'pipeline'), citedBase = evalPick(s, 'cited', 'baseline');
  const search = evalPick(s, 'search', mainSystem(s, 'search'));
  const models = Object.entries(data.models || {}).map(([r, m]) => `${r}: ${m}`).join(' · ');
  const tile = (value, label, note) => `<div class="stat"><b>${value}</b><span>${label}</span>${note ? `<small>${note}</small>` : ''}</div>`;
  $('evalBody').innerHTML = `
    ${data.note ? `<div class="notes" role="note">${esc(data.note)}</div>` : ''}
    <p class="report-meta"><span>Run ${esc(new Date(data.created_at).toLocaleString())}</span><span>${plural(data.cases, 'labeled case')}</span><span>${plural(data.runs, 'run')}</span><span>${esc(models)}</span></p>
    <div class="stats">
      ${tile(pct(cited?.accuracy), 'Verdict accuracy with links', citedBase ? `Single-model baseline ${pct(citedBase.accuracy)}` : '')}
      ${tile(pct(cited?.source_found_rate), 'Cited sources read', 'HTML, PDF and PubMed')}
      ${tile(pct(search?.source_found_rate), 'Sources found by search', search ? `Same site as reference: ${pct(search.reference_domain_rate)}` : 'Search setting not run')}
      ${tile(pct(cited?.false_support_rate), 'False “Supported”', citedBase ? `Baseline ${pct(citedBase.false_support_rate)} · lower is better` : 'Lower is better')}
    </div>
    <section class="box"><h2>Can it read and judge cited sources?</h2><p class="eval-q">The claim is submitted with its source link. Compared with one model reviewing alone.</p>
      ${evalTable(s, 'cited', [
        {label:'Source read', cell:p => `<td class="num">${pct(p.source_found_rate)}</td>`},
        {label:'Accuracy', cell:p => `<td class="num">${pct(p.accuracy)}</td>`},
        {label:'Baseline', cell:(p, b) => `<td class="num">${pct(b?.accuracy)}</td>`},
        {label:'Δ vs baseline', cell:(p, b) => diffCell(p.accuracy, b?.accuracy)},
        {label:'False “Supported”', cell:p => `<td class="num">${pct(p.false_support_rate)}</td>`},
        {label:'Avg time', cell:p => `<td class="num">${p.avg_seconds ?? '—'}s</td>`},
        {label:'Avg calls', cell:p => `<td class="num">${p.avg_calls ?? '—'}</td>`},
      ])}</section>
    <section class="box"><h2>Can it find sources on its own?</h2><p class="eval-q">The same claims without any link, with search turned on. “Same site” means search reached the site we used as the reference; “Same content type” means it found, for example, an academic source for an academic claim.${mainSystem(s, 'search') === 'retrieval' ? ' Measured on retrieval only (no model review), so accuracy is not reported here.' : ''}</p>
      ${evalTable(s, 'search', [
        {label:'Found a source', cell:p => `<td class="num">${pct(p.source_found_rate)}</td>`},
        {label:'Same site', cell:p => `<td class="num">${pct(p.reference_domain_rate)}</td>`},
        {label:'Same content type', cell:p => `<td class="num">${pct(p.kind_match_rate)}</td>`},
        {label:'Accuracy', cell:p => `<td class="num">${pct(p.accuracy)}</td>`},
        {label:'Baseline', cell:(p, b) => `<td class="num">${pct(b?.accuracy)}</td>`},
        {label:'False “Supported”', cell:p => `<td class="num">${pct(p.false_support_rate)}</td>`},
        {label:'Avg time', cell:p => `<td class="num">${p.avg_seconds ?? '—'}s</td>`},
      ])}</section>
    <section class="box"><h2>Every case</h2><p class="eval-q">Expected verdicts were labeled by reading the source. ✓ means the final verdict matched the label.</p>
      <details class="more"><summary>Show ${plural(new Set((data.rows || []).map(r => r.id)).size, 'case')}</summary>${evalCasesTable(data.rows || [])}</details></section>
    <section class="box"><h2>How to read these numbers</h2><ul class="limits">
      <li>Small test set (${esc(data.cases)} claims) written and labeled by the team, so treat differences of a few points as noise.</li>
      <li>${data.distinct_models < 3 ? 'All three reviewers used the same model, so this measures the review process, not independent model families.' : 'The reviewers used different models.'}</li>
      <li>A sentence split into several claims is scored by its weakest part. “Unresolved” counts as wrong.</li>
      <li>Re-run with <span class="mono">.venv/bin/python eval/run_eval.py</span>; this page shows the latest run.</li></ul></section>`;
}
async function openEvaluation() {
  if (busy) return;
  showView('eval'); $('evalMsg').textContent = 'Loading evaluation…'; $('evalBody').replaceChildren();
  try {
    const data = await readJSON('/api/eval');
    if (!data.available) { $('evalMsg').textContent = 'No evaluation has been run yet. Run .venv/bin/python eval/run_eval.py on the server.'; return; }
    $('evalMsg').textContent = '';
    renderEvaluation(data);
  } catch (error) { $('evalMsg').textContent = error.message; }
}

function detailMessage(detail) {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return 'Input rejected: ' + detail.map(d => d.msg).filter(Boolean).join('; ');
  return '';
}
$('input').addEventListener('input', updateInput);
$('input').addEventListener('keydown', event => { if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !$('runBtn').disabled) { event.preventDefault(); runCheck(); } });
$('sampleBtn').onclick = async () => {
  try { const example = await readJSON('/api/example'); $('input').value = example.text; updateInput(); $('input').focus(); }
  catch (error) { composeMessage('error', `<p>${esc(error.message)}</p>`); }
};
async function openDemo() {
  if (busy) return;
  try {
    const result = await readJSON('/api/offline-example');
    stageLog = []; stopClock();
    showView('work');
    resetSteps('idle'); $('clock').textContent = '';
    $('progressMsg').textContent = 'Demo result. Nothing was run.';
    $('errorBox').hidden = true; $('liveFeed').hidden = true;
    $('inputPreview').textContent = result.input;
    render(result);
  } catch (error) { composeMessage('error', `<p>${esc(error.message)}</p>`); }
}
$('demoBtn').onclick = openDemo;
$('demoLink').onclick = openDemo;
$('newBtn').onclick = goHome;
$('homeBtn').onclick = goHome;
$('runBtn').onclick = () => runCheck();
$('stopBtn').onclick = () => controller?.abort();

async function runCheck(sourceTexts = {}) {
  if (busy) return;
  const input = $('input').value.trim();
  if (input.length < 10) return;
  stageLog = []; lastResult = null; $('mobileReport').disabled = true;
  showView('work');
  resetSteps(); STAGES.forEach(s => setStage(s.key, 'pending'));
  $('errorBox').hidden = true; $('report').hidden = true; $('report').replaceChildren();
  $('claimNavPanel').hidden = true;
  $('feed').replaceChildren(); $('liveFeed').hidden = false;
  $('liveFeed').querySelector('.spinner').hidden = false;
  $('feedTitleText').textContent = 'Checking…';
  $('inputPreview').textContent = input;
  $('progressMsg').textContent = 'Sending your text to the local server…';
  setBusy(true); startClock();
  controller = new AbortController(); let completed = false;
  try {
    const response = await fetch('/api/check', {method:'POST', headers:{'Content-Type':'application/json', 'X-SourceLoop':'1'}, body:JSON.stringify({text:input, source_texts:sourceTexts, search_enabled:$('searchEnabled').checked}), signal:controller.signal});
    if (!response.ok) {
      let message = `The server rejected the request (HTTP ${response.status}).`;
      try { message = detailMessage((await response.json()).detail) || message; } catch {}
      if (response.status === 429) message = 'Server busy. ' + message + ' Your text is still in the box.';
      throw new Error(message);
    }
    const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = '';
    function consume(line) {
      if (!line.trim()) return;
      const event = JSON.parse(line);
      lastSignal = Date.now();
      if (event.type === 'progress') progress(event);
      if (event.type === 'error') throw new Error(event.message);
      if (event.type === 'result') {
        completed = true; stopClock();
        $('progressMsg').textContent = `Finished in ${clock((Date.now() - startedAt) / 1000)}.`;
        $('liveFeed').hidden = true;
        render(event.result);
      }
    }
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, {stream:true});
      let index;
      while ((index = buffer.indexOf('\n')) >= 0) { consume(buffer.slice(0, index)); buffer = buffer.slice(index + 1); }
    }
    buffer += decoder.decode(); if (buffer.trim()) consume(buffer);
    if (!completed) throw new Error('The connection closed before the final result.');
  } catch (error) {
    controller?.abort();
    const stopped = error.name === 'AbortError';
    showError(stopped ? 'The server was asked to cancel. Requests a provider already accepted may still be billed.' : error.message, stopped);
    $('progressMsg').textContent = stopped ? 'Stopped.' : 'Did not finish.';
  } finally { controller = null; stopClock(); setBusy(false); }
}

/* ---------- Desktop widget ---------- */
// widget.py loads this page with ?widget=1 and exposes clipboard/screen capture as window.pywebview.api.
function captureMessage(kind, html) {
  $('captureMsg').className = 'capture-msg ' + kind;
  $('captureMsg').innerHTML = html;
}
function fillInput(payload, label) {
  $('input').value = payload.text;
  updateInput();
  $('input').focus();
  const note = [label, plural(payload.links, 'source link') + ' found', payload.truncated ? 'trimmed to 12,000 characters' : ''].filter(Boolean).join(' · ');
  captureMessage(payload.links && !payload.warning ? 'ok' : 'warn', esc(note) + (payload.warning ? '. ' + esc(payload.warning) : ''));
}
async function pasteClipboard() {
  if (!widgetAPI || busy) return;
  const payload = await widgetAPI.read_clipboard(false);
  if (!payload?.text) { captureMessage('warn', 'The clipboard has no text. Click Copy under the AI answer first.'); return; }
  fillInput(payload, 'Pasted from clipboard');
}
async function captureScreen() {
  if (!widgetAPI || busy) return;
  captureMessage('', 'Drag around the answer. Press Space to pick a whole window, Esc to cancel.');
  const result = await widgetAPI.capture_screen();
  if (result?.error) captureMessage('error', esc(result.error));
  else if (!result || result.cancelled) captureMessage('', esc(widgetHint));
  else fillInput(result, 'Read from screen');
}
// Called when the widget is shown or focused: offer an answer copied since the last look.
async function checkClipboard() {
  if (!widgetAPI || busy || $('composeView').hidden) return;
  const payload = await widgetAPI.read_clipboard(true);
  if (!payload?.looks_like_answer || payload.text === $('input').value.trim()) return;
  if (!$('input').value.trim()) { fillInput(payload, 'Filled from your clipboard'); return; }
  captureMessage('', `New copied text (${esc(plural(payload.links, 'link'))}). <button type="button" id="useCopied">Use it instead</button>`);
  $('useCopied').onclick = () => fillInput(payload, 'Pasted from clipboard');
}
async function startWidget() {
  if (widgetAPI || !window.pywebview?.api?.status) return;
  widgetAPI = window.pywebview.api;
  const status = await widgetAPI.status();
  widgetHint = `Click Copy under an AI answer${status.hotkey ? `, then press ${status.hotkey}` : ''}. Copied links are kept.`;
  $('captureBar').hidden = false;
  $('widgetControls').hidden = false;
  $('screenBtn').hidden = !status.ocr;
  $('hideBtn').hidden = !status.hotkey;
  $('hideBtn').title = `Hide (${status.hotkey} brings it back)`;
  $('pinBtn').setAttribute('aria-pressed', String(status.pinned));
  captureMessage('', esc(widgetHint));
  window.sourceloopShown = checkClipboard;
  window.addEventListener('focus', checkClipboard);
  checkClipboard();
}
if (new URLSearchParams(location.search).has('widget')) {
  document.documentElement.classList.add('widget');
  window.addEventListener('pywebviewready', startWidget);
  startWidget();
}
$('clipBtn').onclick = pasteClipboard;
$('screenBtn').onclick = captureScreen;
$('hideBtn').onclick = () => widgetAPI?.hide();
$('pinBtn').onclick = async () => $('pinBtn').setAttribute('aria-pressed', String(await widgetAPI.set_pinned($('pinBtn').getAttribute('aria-pressed') !== 'true')));
$('expandBtn').onclick = async () => $('expandBtn').setAttribute('aria-pressed', String(await widgetAPI.set_expanded($('expandBtn').getAttribute('aria-pressed') !== 'true')));

/* ---------- Start ---------- */
resetSteps();
updateInput();
readJSON('/api/config').then(config => {
  cfg = config;
  const btn = $('statusBtn');
  btn.classList.add(config.ready ? 'ok' : 'off');
  $('statusText').textContent = config.ready ? 'API ready' : 'API not set up';
  $('statusSr').textContent = config.ready ? '' : ' — live checks unavailable';
  const note = !config.ready ? 'Live checks need an API key. Add it to the .env file on this computer, then restart the app.'
    : config.distinct_models < 3 ? `All three roles use ${plural(config.distinct_models, 'model')}. They are separate calls, not independent models.`
    : 'Three different models are configured.';
  $('statusPanel').innerHTML = `<h2>${config.ready ? 'Live API configured' : 'Live API not configured'}</h2>
    ${config.roles.map(r => `<div class="model-row"><b>Reviewer ${esc(r.role)}</b><span class="mono">${esc(r.model)}</span></div>`).join('')}
    <p>${esc(note)} ${config.save_runs ? 'History saving is on: completed results, including your text, are stored on this computer.' : 'History saving is off: completed results will not be stored.'}</p>
    ${config.limits ? `<p>Capacity: ${config.limits.concurrent_checks} checks at once (${config.active_checks} running now) · ${config.limits.checks_per_hour_per_user} per person per hour · ${config.limits.checks_per_day} per day.</p>` : ''}
    <p>Keys stay on the server and never reach this page.</p>`;
  if (!config.ready) composeMessage('warn', '<p><b>Live checks are not set up.</b> Add your API key to the <span class="mono">.env</span> file and restart the app. You can explore a demo result meanwhile.</p><button class="btn btn-outline btn-sm" type="button" data-demo>Open demo</button>');
  $('searchEnabled').disabled = !config.search_available;
  if (!config.search_available) $('searchEnabled').closest('label').querySelector('small').textContent = 'Requires a DeepSeek API key on this computer';
  $('composeMsg').querySelector('[data-demo]')?.addEventListener('click', openDemo);
  updateInput();
}).catch(() => {
  $('statusBtn').classList.add('down'); $('statusText').textContent = 'Offline';
  composeMessage('error', '<p><b>Cannot reach the SourceLoop server.</b> Start it with <span class="mono">.venv/bin/python app.py</span> and reload this page.</p>');
});
