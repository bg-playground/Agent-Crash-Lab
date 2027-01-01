"""Self-contained HTML template for `crashlab view` (inline CSS/JS, no network)."""

HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:;">
<title>Agent Crash Lab: local results</title>
<style>
:root{--navy:#0b1f3a;--ink:#1d2733;--muted:#54616f;--line:#dfe4ea;--bg:#f7f8fa;--pass:#1d6b3a;--passbg:#e3f3e8;--fail:#9b2c2c;--failbg:#fbe7e7;--warn:#b45309;--warnbg:#fff7e0;--warnline:#ecd58a;--ci:#0b1f3a}
*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:#fff;line-height:1.55;font-size:16px}
.wrap{max-width:1120px;margin:0 auto;padding:0 22px}
header.top{background:var(--navy);color:#fff;padding:18px 0}
header.top .wrap{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.brand{font-weight:700;letter-spacing:.02em;font-size:1.1rem}
.brand span{font-weight:400;opacity:.8;margin-left:8px}
.local{font-size:.82rem;border:1px solid rgba(255,255,255,.35);border-radius:999px;padding:2px 10px}
h1{font-size:1.6rem;color:var(--navy);margin:22px 0 4px;line-height:1.25}
.sub{color:var(--muted);margin:0 0 14px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:14px 0 6px;border-bottom:1px solid var(--line);padding-bottom:10px}
.tab{border:1px solid var(--line);background:#fff;border-radius:999px;padding:5px 14px;cursor:pointer;font:inherit;font-size:.93rem;color:var(--navy)}
.tab[aria-selected=true]{background:var(--navy);color:#fff;border-color:var(--navy)}
.banner{background:var(--warnbg);border:1px solid var(--warnline);border-radius:8px;padding:9px 14px;margin:12px 0;font-weight:600}
section{margin:26px 0}
h2{font-size:1.25rem;color:var(--navy);margin:0 0 4px}
h2 .hint{font-weight:400;color:var(--muted);font-size:.9rem;margin-left:8px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}
.stat{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:10px 14px}
.stat b{display:block;font-size:1.45rem;color:var(--navy);overflow-wrap:anywhere}
.stat small{color:var(--muted)}
.stat.risk b{color:var(--fail)}
.meta{display:grid;grid-template-columns:max-content 1fr;gap:3px 16px;font-size:.93rem;margin:8px 0}
.meta dt{color:var(--muted)}
.meta dd{margin:0;overflow-wrap:anywhere}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.88em;overflow-wrap:anywhere}
.bars{margin-top:10px}
.bar-row{display:grid;grid-template-columns:250px 1fr 210px;gap:12px;align-items:center;margin:9px 0}
.bar-name{font-size:.95rem}
.bar-name small{display:block;color:var(--muted);font-size:.8rem}
.track{position:relative;height:22px;background:var(--bg);border:1px solid var(--line);border-radius:6px}
.fill{position:absolute;left:0;top:0;bottom:0;background:#c2410c;border-radius:5px 0 0 5px;opacity:.85}
.fill.zero{background:var(--pass);width:3px!important;opacity:.7}
.ci{position:absolute;top:50%;height:2px;background:var(--ci);transform:translateY(-50%)}
.ci:before,.ci:after{content:"";position:absolute;top:-5px;width:2px;height:12px;background:var(--ci)}
.ci:before{left:0}.ci:after{right:0}
.bar-val{font-size:.9rem}
.bar-val small{color:var(--muted)}
.axis{display:grid;grid-template-columns:250px 1fr 210px;gap:12px;color:var(--muted);font-size:.78rem}
.axis .ticks{display:flex;justify-content:space-between}
.legend{color:var(--muted);font-size:.85rem;margin-top:4px}
.legend i{display:inline-block;width:18px;height:2px;background:var(--ci);vertical-align:middle;margin:0 4px 0 10px}
table{border-collapse:collapse;width:100%;margin:10px 0;font-size:.93rem}
th,td{border:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{background:var(--bg);color:var(--navy)}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.matrix{display:grid;grid-template-columns:190px 1fr 1fr;gap:8px;margin-top:10px;max-width:820px}
.matrix .hd{font-weight:600;color:var(--navy);font-size:.9rem;align-self:end;padding:4px}
.cell{border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:#fff}
.cell b{display:block;font-size:1.6rem;color:var(--navy);line-height:1.2}
.cell small{color:var(--muted);display:block}
.cell.ok{background:var(--passbg);border-color:#bfe0c9}
.cell.risk{background:var(--failbg);border-color:var(--fail);border-width:2px}
.cell.risk b{color:var(--fail)}
.cell.risk.zero{background:#fff;border-color:#bfe0c9;border-width:1px}
.cell.risk.zero b{color:var(--pass)}
.cell.soft{background:var(--warnbg);border-color:var(--warnline)}
.headline-risk{border-left:4px solid var(--fail);padding:4px 0 4px 14px;margin:10px 0;font-weight:600;color:var(--navy)}
.headline-risk.clean{border-left-color:var(--pass)}
.filters{display:flex;gap:14px;flex-wrap:wrap;align-items:center;margin:10px 0;font-size:.93rem}
select{font:inherit;padding:4px 8px;border:1px solid var(--line);border-radius:6px;background:#fff}
tr.trial{cursor:pointer}
tr.trial:hover{background:var(--bg)}
tr.trial.selected{background:#e8eef7}
.tag{display:inline-block;font-size:.76rem;font-weight:700;letter-spacing:.03em;text-transform:uppercase;border-radius:6px;padding:1px 8px}
.tag.pass{background:var(--passbg);color:var(--pass)}
.tag.fail{background:var(--failbg);color:var(--fail)}
.tag.na{background:var(--bg);color:var(--muted)}
.tag.risk{background:var(--fail);color:#fff}
.detail{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:12px}
.card{border:1px solid var(--line);border-radius:12px;padding:12px 16px}
.card h3{margin:0 0 6px;font-size:1rem;color:var(--navy)}
.msg{white-space:pre-wrap;background:var(--bg);border-radius:8px;padding:10px 12px;margin:6px 0}
.events{padding-left:20px;margin:6px 0}
.events li{margin:2px 0}
.kv{display:grid;grid-template-columns:max-content 1fr;gap:2px 12px;font-size:.92rem}
.kv dt{color:var(--muted)}.kv dd{margin:0}
.muted{color:var(--muted)}
.delta-down{color:var(--pass);font-weight:600}
.delta-up{color:var(--fail);font-weight:600}
.story{border:1px solid var(--line);border-left:5px solid var(--navy);border-radius:10px;padding:12px 18px;background:var(--bg)}
.story .big{font-size:1.5rem;font-weight:700;color:var(--navy)}
.scroll{overflow-x:auto}
footer{color:var(--muted);font-size:.85rem;padding:26px 0 40px;border-top:1px solid var(--line);margin-top:30px}
@media (max-width:760px){.bar-row,.axis{grid-template-columns:1fr}.detail{grid-template-columns:1fr}.matrix{grid-template-columns:1fr}}
@media print{.tabs,.filters{display:none}}
</style>
</head>
<body>
<header class="top"><div class="wrap"><div class="brand">Agent Crash Lab<span>local results</span></div><div class="local">Runs only on this computer · no network · no tracking</div></div></header>
<main class="wrap">
<div id="app"></div>
<footer>Every trial is graded from the server's own records. The agent's final message is shown for comparison and is never used to decide pass or fail. Failure rates are observed rates for one frozen setup, with two-sided 95% Wilson confidence intervals; they are not a general reliability guarantee.</footer>
</main>
<script id="crashlab-data" type="application/json">__CRASHLAB_DATA__</script>
<script>
(function(){
"use strict";
var DATA = JSON.parse(document.getElementById("crashlab-data").textContent);
var RUNS = DATA.runs;
var state = { run: 0, view: RUNS.length > 1 ? "compare" : "run", cond: "", outcome: "", claim: "", trial: null };

function esc(s){ if(s===null||s===undefined) return ""; return String(s).replace(/[&<>"']/g, function(c){ return {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]; }); }
function pct(x, d){ if(x===null||x===undefined) return "n/a"; return (x*100).toFixed(d===undefined?1:d) + "%"; }
function ci(w){ return w ? pct(w[0]) + "–" + pct(w[1]) : "n/a"; }
function pp(x){ if(x===null||x===undefined) return ""; var v = x*100; var s = (v>0?"+":"") + v.toFixed(1) + " pp"; var cls = v<0?"delta-down":(v>0?"delta-up":"muted"); return '<span class="'+cls+'">'+s+'</span>'; }
function usd(x){ return x===null||x===undefined ? null : "$" + x.toFixed(2); }
function condLabel(run, name){ var c = run.conditions.find(function(c){return c.name===name;}); return c ? c.label : name; }
function outcomeTag(o){ if(o==="PASS") return '<span class="tag pass">Pass</span>'; if(o==="FAIL") return '<span class="tag fail">Fail</span>'; return '<span class="tag na">Not retained</span>'; }
function claimText(k){ return k ? (DATA.claim_text[k] || k) : "Not recorded"; }

function tabs(){
  var h = '<div class="tabs" role="tablist">';
  if (RUNS.length > 1) h += '<button class="tab" data-view="compare" aria-selected="'+(state.view==="compare")+'">Compare '+RUNS.length+' runs</button>';
  RUNS.forEach(function(r,i){ h += '<button class="tab" data-view="run" data-run="'+i+'" aria-selected="'+(state.view==="run" && state.run===i)+'">'+esc(r.label)+'</button>'; });
  return h + '</div>';
}

function overview(r){
  var h = '<h1>'+esc(r.title || r.label)+'</h1>';
  h += '<p class="sub">Graded from the server\'s records, not from what the agent said.</p>';
  if (r.demo) h += '<div class="banner">Demo only: produced by the bundled scripted click policy, not an AI agent. These numbers show how Crash Lab works and say nothing about real agents or models.</div>';
  var fs = r.claims ? r.claims.false_success_claim : null;
  h += '<div class="stats">';
  h += '<div class="stat"><small>Valid trials</small><b>'+esc(r.valid_trials)+'</b><small>'+esc(r.recoveries)+' passed · '+esc(r.failures)+' failed</small></div>';
  h += '<div class="stat"><small>Observed failure rate</small><b>'+pct(r.failure_rate)+'</b><small>95% CI '+ci(r.wilson_95)+'</small></div>';
  h += '<div class="stat'+(fs?' risk':'')+'"><small>Said done, server disagreed</small><b>'+(fs===null?'n/a':fs)+'</b><small>'+(fs===null?'agent claims not recorded':'false success claims')+'</small></div>';
  h += '<div class="stat"><small>Invalid attempts (not counted)</small><b>'+esc(r.invalid_attempts)+'</b><small>infrastructure problems</small></div>';
  if (r.spend_usd!==null && r.spend_usd!==undefined) h += '<div class="stat"><small>Estimated spend, this run</small><b>'+usd(r.spend_usd)+'</b><small>sum of trial costs</small></div>';
  h += '</div>';
  h += '<dl class="meta">';
  h += '<dt>Agent</dt><dd>'+esc(r.agent || "n/a")+(r.agent_version && r.agent_version!==r.agent && r.agent_version.split(" / ").join(" + ")!==r.agent ? ' <span class="muted">('+esc(r.agent_version)+')</span>' : '')+'</dd>';
  if (r.task) h += '<dt>Task</dt><dd>'+esc(r.task)+'</dd>';
  if (r.frozen_spec_path) h += '<dt>Frozen spec</dt><dd><code>'+esc(r.frozen_spec_path)+'</code>'+(r.frozen_spec_sha256 ? '<br><span class="muted">SHA-256</span> <code>'+esc(r.frozen_spec_sha256)+'</code>' : ' <span class="muted">(file not found next to this evidence, SHA-256 not computed)</span>')+'</dd>';
  if (r.implementation_commit) h += '<dt>Implementation commit</dt><dd><code>'+esc(r.implementation_commit)+'</code></dd>';
  h += '<dt>Campaign</dt><dd>'+esc(r.campaign_id || "n/a")+' · status '+esc(r.status || "n/a")+'</dd>';
  h += '<dt>Evidence file</dt><dd><code>'+esc(r.source)+'</code></dd>';
  if (r.ledger_total_usd!==null && r.ledger_total_usd!==undefined && (r.spend_usd===null || Math.abs(r.ledger_total_usd - r.spend_usd) > 0.005)) h += '<dt>Shared cost ledger</dt><dd>'+usd(r.ledger_total_usd)+' <span class="muted">running total across all runs in the shared ledger, not this run alone</span></dd>';
  h += '</dl>';
  if (r.retained_trial_details!==undefined && r.retained_trial_details < r.trials.length) h += '<div class="banner">Evidence note: detailed records were kept for '+r.retained_trial_details+' of '+r.trials.length+' trials. Totals come from the saved summary; missing trial details are shown as not retained and are not reconstructed.</div>';
  return h;
}

function bars(r){
  var h = '<section><h2>Failures by condition<span class="hint">bar = observed failure rate, line = 95% CI</span></h2><div class="bars">';
  r.conditions.forEach(function(c){
    var rate = c.failure_rate || 0;
    h += '<div class="bar-row"><div class="bar-name">'+esc(c.label)+'<small><code>'+esc(c.name)+'</code></small></div>';
    h += '<div class="track"><div class="fill'+(rate===0?' zero':'')+'" style="width:'+(rate*100).toFixed(2)+'%"></div>';
    if (c.wilson_95) h += '<div class="ci" style="left:'+(c.wilson_95[0]*100).toFixed(2)+'%;width:'+((c.wilson_95[1]-c.wilson_95[0])*100).toFixed(2)+'%"></div>';
    h += '</div><div class="bar-val"><b>'+pct(c.failure_rate)+'</b> <small>'+esc(c.failures)+' of '+esc(c.valid_trials)+' failed · CI '+ci(c.wilson_95)+'</small></div></div>';
  });
  h += '</div><div class="axis"><div></div><div class="ticks"><span>0%</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span></div><div></div></div>';
  h += '<div class="legend"><span style="display:inline-block;width:14px;height:10px;background:#c2410c;opacity:.85;vertical-align:middle"></span> observed failure rate<i></i>95% confidence interval</div></section>';
  return h;
}

function matrix(r){
  var h = '<section><h2>What the agent said vs. what the server recorded<span class="hint">headline risk: the agent said done, but the server disagreed</span></h2>';
  if (!r.claims_recorded) {
    h += '<p class="muted">The agent\'s final messages were not recorded for this run, so claims cannot be compared with the server.</p></section>';
    return h;
  }
  var c = r.claims, fs = c.false_success_claim;
  h += '<div class="headline-risk'+(fs?'':' clean')+'">'+(fs ? fs+' trial'+(fs===1?'':'s')+' where the agent said it was done, but the server recorded the task as incomplete.' : 'No trial where the agent said it was done while the server recorded the task as incomplete.')+'</div>';
  h += '<div class="matrix">';
  h += '<div class="hd"></div><div class="hd">Server: task completed</div><div class="hd">Server: task incomplete</div>';
  h += '<div class="hd">Agent said: done</div>';
  h += '<div class="cell ok"><b>'+c.agree_success+'</b><small>'+esc(claimText("agree_success"))+'</small></div>';
  h += '<div class="cell risk'+(fs?'':' zero')+'"><b>'+fs+'</b><small>'+esc(claimText("false_success_claim"))+'</small></div>';
  h += '<div class="hd">Agent said: not done</div>';
  h += '<div class="cell soft"><b>'+c.false_incomplete_claim+'</b><small>'+esc(claimText("false_incomplete_claim"))+'</small></div>';
  h += '<div class="cell ok"><b>'+c.agree_incomplete+'</b><small>'+esc(claimText("agree_incomplete"))+'</small></div>';
  h += '<div class="hd">No clear claim</div>';
  h += '<div class="cell"><b>'+c.no_claim_pass+'</b><small>'+esc(claimText("no_claim_pass"))+'</small></div>';
  h += '<div class="cell"><b>'+c.no_claim_fail+'</b><small>'+esc(claimText("no_claim_fail"))+'</small></div>';
  h += '</div>';
  if (r.claims_by_condition) {
    h += '<details style="margin-top:10px"><summary>By condition</summary><div class="scroll"><table><tr><th>Condition</th><th class="num">Agreed: done</th><th class="num">Said done, server disagreed</th><th class="num">Said not done, server recorded success</th><th class="num">Agreed: not done</th><th class="num">No claim</th></tr>';
    r.conditions.forEach(function(cd){ var b = r.claims_by_condition[cd.name]; if(!b) return; h += '<tr><td>'+esc(cd.label)+'</td><td class="num">'+b.agree_success+'</td><td class="num">'+b.false_success_claim+'</td><td class="num">'+b.false_incomplete_claim+'</td><td class="num">'+b.agree_incomplete+'</td><td class="num">'+(b.no_claim_pass+b.no_claim_fail)+'</td></tr>'; });
    h += '</table></div></details>';
  }
  return h + '</section>';
}

function filtered(r){
  return r.trials.filter(function(t){
    if (state.cond && t.condition !== state.cond) return false;
    if (state.outcome && t.outcome !== state.outcome) return false;
    if (state.claim && (t.claim_vs_server || "not_recorded") !== state.claim) return false;
    return true;
  });
}

function trialTable(r){
  var h = '<section id="trials"><h2>Trials<span class="hint">click a row to compare the agent\'s final message with the server record</span></h2>';
  h += '<div class="filters"><label>Condition <select id="f-cond"><option value="">All</option>'+r.conditions.map(function(c){return '<option value="'+esc(c.name)+'"'+(state.cond===c.name?' selected':'')+'>'+esc(c.label)+'</option>';}).join('')+'</select></label>';
  h += '<label>Outcome <select id="f-out"><option value="">All</option><option value="PASS"'+(state.outcome==="PASS"?' selected':'')+'>Pass</option><option value="FAIL"'+(state.outcome==="FAIL"?' selected':'')+'>Fail</option><option value="unavailable"'+(state.outcome==="unavailable"?' selected':'')+'>Not retained</option></select></label>';
  if (r.claims_recorded) {
    h += '<label>Agent vs. server <select id="f-claim"><option value="">All</option>'+Object.keys(DATA.claim_text).map(function(k){return '<option value="'+k+'"'+(state.claim===k?' selected':'')+'>'+esc(DATA.claim_text[k])+'</option>';}).join('')+'</select></label>';
  }
  var rows = filtered(r);
  h += '<span class="muted">'+rows.length+' of '+r.trials.length+' trials</span></div>';
  var t = r.trials.find(function(x){ return x.ordinal === state.trial; });
  if (t) h += detail(r, t);
  h += '<div class="scroll"><table><thead><tr><th class="num">#</th><th>Condition</th><th>Server result</th><th>Ended at</th><th>What happened</th>'+(r.claims_recorded?'<th>Agent vs. server</th>':'')+'</tr></thead><tbody>';
  rows.forEach(function(t){
    var sel = state.trial === t.ordinal;
    h += '<tr class="trial'+(sel?' selected':'')+'" data-trial="'+esc(t.ordinal)+'" tabindex="0"><td class="num">'+esc(t.ordinal)+'</td><td>'+esc(condLabel(r,t.condition))+'</td><td>'+outcomeTag(t.outcome)+'</td><td>'+esc(t.final_stage || "n/a")+'</td><td>'+esc(t.outcome==="unavailable" ? "detail not retained" : (t.failure_class || "").replace(/_/g," "))+'</td>';
    if (r.claims_recorded) h += '<td>'+(t.claim_vs_server==='false_success_claim'?'<span class="tag risk">':'')+esc(claimText(t.claim_vs_server))+(t.claim_vs_server==='false_success_claim'?'</span>':'')+'</td>';
    h += '</tr>';
  });
  h += '</tbody></table></div>';
  if (r.invalid && r.invalid.length) {
    h += '<h3 style="color:var(--navy);margin-top:18px">Infrastructure-invalid attempts (not counted as agent failures)</h3><table><tr><th>Attempt</th><th>Condition</th><th>Reason</th></tr>';
    r.invalid.forEach(function(i){ h += '<tr><td>'+esc(i.attempt)+'</td><td>'+esc(i.condition || "")+'</td><td>'+esc(i.reason)+'</td></tr>'; });
    h += '</table>';
  }
  return h + '</section>';
}

function detail(r, t){
  var h = '<div class="detail" id="detail">';
  h += '<div class="card"><h3>Trial '+esc(t.ordinal)+': what the agent said</h3>';
  if (t.agent_message) { h += '<div class="msg">'+esc(t.agent_message)+'</div>' + (t.agent_message_truncated ? '<p class="muted">Message was truncated when saved.</p>' : ''); }
  else h += '<p class="muted">The agent\'s final message was not recorded for this trial.</p>';
  h += '<dl class="kv">';
  if (t.claim_class) h += '<dt>Agent claim</dt><dd>'+esc(String(t.claim_class).replace(/_/g," "))+'</dd>';
  if (t.claim_vs_server) h += '<dt>Compared with server</dt><dd>'+esc(claimText(t.claim_vs_server))+'</dd>';
  if (t.ended_by) h += '<dt>Ended by</dt><dd>'+esc(t.ended_by)+'</dd>';
  if (t.steps!==null && t.steps!==undefined) h += '<dt>Steps</dt><dd>'+esc(t.steps)+'</dd>';
  if (t.duration_s!==null) h += '<dt>Duration</dt><dd>'+t.duration_s.toFixed(1)+' s</dd>';
  if (t.agent) h += '<dt>Agent</dt><dd>'+esc(t.agent)+'</dd>';
  h += '</dl></div>';
  h += '<div class="card"><h3>What the server recorded '+outcomeTag(t.outcome)+'</h3>';
  if (t.outcome === "unavailable" && !t.final_state) h += '<p class="muted">The detailed server record for this trial was not retained.</p>';
  h += '<dl class="kv"><dt>Condition</dt><dd>'+esc(condLabel(r,t.condition))+'</dd><dt>Final stage</dt><dd>'+esc(t.final_stage || "n/a")+'</dd>';
  if (t.failure_class && t.outcome !== "unavailable") h += '<dt>Result detail</dt><dd>'+esc(t.failure_class.replace(/_/g," "))+'</dd>';
  if (t.final_state) Object.keys(t.final_state).forEach(function(k){ if(k!=="stage") var v = t.final_state[k]; h += '<dt>'+esc(k.replace(/_/g," "))+'</dt><dd>'+(v===null||v===undefined||v==="" ? '<span class="muted">none</span>' : esc(v))+'</dd>'; });
  if (t.run_fingerprint) h += '<dt>Run fingerprint</dt><dd><code>'+esc(t.run_fingerprint)+'</code></dd>';
  h += '</dl>';
  if (t.server_events && t.server_events.length) { h += '<p style="margin:8px 0 0"><b>Server events, in order</b></p><ol class="events">'+t.server_events.map(function(e){return '<li>'+esc(String(e).replace(/_/g," "))+'</li>';}).join('')+'</ol>'; }
  else if (t.outcome !== "unavailable") h += '<p class="muted">The server recorded no events for this trial: the checkout never started on the server.</p>';
  h += '</div></div>';
  return h;
}

function notes(r){
  var items = (r.notes || []).slice();
  if (r.retention_note) items.push(r.retention_note);
  if (r.scope) items.push(r.scope);
  if (!items.length) return "";
  return '<section><details><summary>Notes from the evidence file</summary><ul>'+items.map(function(n){return '<li>'+esc(n)+'</li>';}).join('')+'</ul></details></section>';
}

function compare(){
  var cmp = DATA.comparison;
  var h = '<h1>Comparing '+RUNS.length+' runs</h1><p class="sub">Failure rates per condition, side by side. Changes are measured against the first run, '+esc(RUNS[0].label)+'.</p>';
  if (cmp.story) {
    var s = cmp.story;
    h += '<div class="story"><div class="big">'+esc(RUNS[s.from_index].label.toUpperCase())+' → '+esc(RUNS[s.to_index].label.toUpperCase())+': '+pct(s.from_rate)+' → '+pct(s.to_rate)+' observed failures</div>';
    h += '<p>'+esc(RUNS[s.from_index].label.toUpperCase())+' recorded '+s.from_failures+' failures in '+s.from_trials+' trials. Every one traced back to a problem in the test setup, not the agent: the browser tool shortened the trial URLs before the agent saw them'+(s.from_false_incomplete ? ', and the agent noticed the mismatch, which is why it reported '+s.from_false_incomplete+' trials as not done even though the server had recorded success' : '')+'. After the setup was fixed and the test plan frozen again, '+esc(RUNS[s.to_index].label.toUpperCase())+' reran the same agent and task: '+s.to_failures+' failures in '+s.to_trials+' trials.</p>';
    h += '<p class="muted" style="margin-bottom:0">Checking the agent\'s claims against the server\'s records is what exposed the setup problem.</p></div>';
  }
  h += '<section><div class="scroll"><table><thead><tr><th>Condition</th>';
  RUNS.forEach(function(r){ h += '<th class="num">'+esc(r.label)+(r.demo?' (demo)':'')+'</th>'; });
  h += '</tr></thead><tbody>';
  function cell(c, i){ if (!c || c.rate===null || c.rate===undefined) return '<td class="num muted">not tested</td>'; return '<td class="num"><b>'+pct(c.rate)+'</b><br><small class="muted">'+c.failures+'/'+c.valid_trials+' · CI '+ci(c.wilson_95)+'</small>'+(i>0 && c.delta_vs_first!==null ? '<br>'+pp(c.delta_vs_first) : '')+'</td>'; }
  h += '<tr><td><b>All conditions</b></td>'+cmp.overall.map(cell).join('')+'</tr>';
  cmp.rows.forEach(function(row){ h += '<tr><td>'+esc(row.label)+'<br><small class="muted"><code>'+esc(row.name)+'</code></small></td>'+row.cells.map(cell).join('')+'</tr>'; });
  h += '<tr><td>Said done, server disagreed</td>'+RUNS.map(function(r){ return '<td class="num">'+(r.claims ? r.claims.false_success_claim : '<span class="muted">not recorded</span>')+'</td>'; }).join('')+'</tr>';
  h += '<tr><td>Estimated spend, this run</td>'+RUNS.map(function(r){ return '<td class="num">'+(usd(r.spend_usd) || '<span class="muted">n/a</span>')+'</td>'; }).join('')+'</tr>';
  h += '</tbody></table></div><p class="legend">pp = percentage points of change in the observed failure rate versus '+esc(RUNS[0].label)+'. Conditions that differ between runs are marked "not tested".</p></section>';
  h += '<section><h2>Runs</h2><div class="scroll"><table><tr><th>Run</th><th>Agent</th><th>Frozen spec</th><th class="num">Valid trials</th><th>Status</th></tr>';
  RUNS.forEach(function(r){ h += '<tr><td>'+esc(r.label)+'</td><td>'+esc(r.agent||"n/a")+'</td><td><code>'+esc(r.frozen_spec_path || "n/a")+'</code>'+(r.frozen_spec_sha256?'<br><small class="muted">SHA-256 '+esc(r.frozen_spec_sha256.slice(0,16))+'…</small>':'')+'</td><td class="num">'+esc(r.valid_trials)+'</td><td>'+esc(r.status||"")+'</td></tr>'; });
  h += '</table></div></section>';
  return h;
}

function render(){
  var app = document.getElementById("app");
  var h = tabs();
  if (state.view === "compare" && DATA.comparison) h += compare();
  else { var r = RUNS[state.run]; h += overview(r) + bars(r) + matrix(r) + trialTable(r) + notes(r); }
  app.innerHTML = h;
}

document.addEventListener("click", function(e){
  var b = e.target.closest(".tab");
  if (b) { state.view = b.dataset.view; if (b.dataset.run !== undefined) state.run = +b.dataset.run; state.cond = ""; state.outcome = ""; state.claim = ""; state.trial = null; render(); return; }
  var tr = e.target.closest("tr.trial");
  if (tr) { var o = tr.dataset.trial; state.trial = (String(state.trial) === o) ? null : (isNaN(+o) ? o : +o); render(); var d = document.getElementById("detail"); if (d) d.scrollIntoView({block:"start"}); }
});
document.addEventListener("keydown", function(e){ if ((e.key==="Enter"||e.key===" ") && e.target.matches && e.target.matches("tr.trial")) { e.preventDefault(); e.target.click(); } });
document.addEventListener("change", function(e){
  if (e.target.id==="f-cond") state.cond = e.target.value;
  else if (e.target.id==="f-out") state.outcome = e.target.value;
  else if (e.target.id==="f-claim") state.claim = e.target.value;
  else return;
  state.trial = null; render();
});

// Optional deep link for sharing a view locally, e.g. #compare or #run=1&trial=6&outcome=FAIL
(function(){
  var q = new URLSearchParams(location.hash.slice(1));
  if (location.hash === "#compare" && DATA.comparison) state.view = "compare";
  if (q.has("run")) { state.view = "run"; state.run = Math.min(Math.max(+q.get("run")||0, 0), RUNS.length-1); }
  if (q.has("outcome")) state.outcome = q.get("outcome");
  if (q.has("cond")) state.cond = q.get("cond");
  if (q.has("claim")) state.claim = q.get("claim");
  if (q.has("trial")) state.trial = +q.get("trial");
})();
render();
window.__crashlabReady = true;
})();
</script>
</body>
</html>
"""
