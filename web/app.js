// Talent Market Scout UI: drives the graph over SSE, renders both pauses and the final brief.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const NODE_LABEL = {
  load_prefs: "memory", intake: "intake", clarify: "clarify", plan: "plan", review_plan: "review", fetch_agent: "agent",
  tools: "jobs api", collect: "collect", broaden: "broaden", analyse_batch: "analyse", merge: "merge",
  write_brief: "brief", save_prefs: "memory",
};
let thread = null, lastBrief = null, lastMd = "";

function money(v, cur) {
  if (v == null) return "n/a";
  if (cur === "INR") return `₹${(v / 1e5).toFixed(1)}L`;
  const sym = { USD: "$", GBP: "£", EUR: "€" }[cur] || cur + " ";
  return v >= 10000 ? `${sym}${Math.round(v / 1000).toLocaleString()}k` : `${sym}${Math.round(v).toLocaleString()}`;
}

// ---------- log ----------
function logLine(node, text, cls = "") {
  const log = $("#log");
  if (log.querySelector(".muted")) log.innerHTML = "";
  log.querySelectorAll(".live").forEach((li) => li.classList.remove("live"));
  const li = document.createElement("li");
  li.className = cls || "live";
  li.innerHTML = node ? `<span class="node">${esc(NODE_LABEL[node] || node)}</span> ${esc(text)}` : esc(text);
  log.appendChild(li);
  log.scrollTop = log.scrollHeight;
}
function settleLog() { document.querySelectorAll("#log .live").forEach((li) => li.classList.remove("live")); }

// ---------- SSE over fetch (POST bodies) ----------
async function stream(url, body) {
  $("#go").disabled = true;
  try {
    const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`);
    const reader = res.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        const ev = /event: (.*)/.exec(chunk)?.[1], data = /data: (.*)/s.exec(chunk)?.[1];
        if (ev) handle(ev, JSON.parse(data));
      }
    }
  } catch (e) {
    showError(e.message);
  } finally {
    $("#go").disabled = false;
    settleLog();
  }
}

function handle(ev, d) {
  if (ev === "thread") { thread = d.thread_id; history.replaceState(null, "", `#run=${thread}`); }
  else if (ev === "step") {
    if (!d.lines.length && d.node === "tools") logLine("tools", "fetched results");
    d.lines.forEach((l) => logLine(d.node, l));
  }
  else if (ev === "interrupt") { logLine(null, d.type === "clarify" ? "Paused: waiting for your answers" : "Paused: review the search plan", "pause"); renderPause(d); }
  else if (ev === "done") { renderBrief(d.brief, d.markdown); loadPrefs(); }
  else if (ev === "error") showError(d.message);
}

function showError(msg) {
  logLine(null, msg, "err");
  const p = $("#pause");
  p.hidden = false;
  p.innerHTML = `<div class="error-box"><strong>The run stopped.</strong> ${esc(msg)}<br><span class="small">Progress is checkpointed; fix the cause (keys, network) and start again.</span></div>`;
}

// ---------- start ----------
$("#run-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const request = $("#req").value.trim();
  if (!request) return;
  $("#log").innerHTML = ""; $("#empty").hidden = true; $("#brief").hidden = true; $("#pause").hidden = true;
  logLine(null, `Request: ${request}`);
  stream("/api/runs", { request, user_id: $("#user").value || "default", auto_approve: !$("#review").checked });
});
document.querySelectorAll(".examples .chip").forEach((b) => b.addEventListener("click", () => { $("#req").value = b.textContent; $("#req").focus(); }));

function resume(value) {
  $("#pause").hidden = true;
  logLine(null, "Resuming the same thread");
  stream(`/api/runs/${thread}/resume`, { resume: value });
}

// ---------- pauses ----------
function renderPause(d) {
  const p = $("#pause");
  p.hidden = false;
  if (d.type === "clarify") {
    p.innerHTML = `<form class="pause-card" id="clarify-form">
      <p class="kicker">Human in the loop · round ${d.round}</p>
      <h3>A few details before searching</h3>
      <p class="muted small">The request is ambiguous. Short answers are fine; leave one blank and the agent will state its assumption.</p>
      ${d.questions.map((q, i) => `<label class="q" for="a${i}">${esc(q)}</label><input id="a${i}" autocomplete="off">`).join("")}
      <div class="actions"><button class="primary" type="submit">Continue</button></div></form>`;
    $("#a0")?.focus();
    $("#clarify-form").addEventListener("submit", (e) => {
      e.preventDefault();
      resume({ answers: d.questions.map((_, i) => $(`#a${i}`).value.trim()) });
    });
  } else {
    const pl = d.plan;
    p.innerHTML = `<form class="pause-card" id="plan-form">
      <p class="kicker">Human in the loop · search plan</p>
      <h3>Approve the search before it runs</h3>
      <p class="muted small">${esc(pl.rationale || "Edit titles or scope if the agent misread the role.")}</p>
      <div class="label" style="margin-top:16px">Job titles (one per line, up to 5)</div>
      <textarea id="pl-titles" rows="${Math.max(3, pl.titles.length)}">${esc(pl.titles.join("\n"))}</textarea>
      <div class="grid2">
        <div><div class="label">Location (blank = whole country)</div><input id="pl-loc" value="${esc(pl.location)}"></div>
        <div><div class="label">Posted within</div><select id="pl-days">
          ${[7, 14, 30, 60, 90].map((n) => `<option value="${n}" ${n === pl.max_days_old ? "selected" : ""}>${n} days</option>`).join("")}
        </select></div>
      </div>
      <p class="muted small">Country: ${esc(pl.country.toUpperCase())} · target ${pl.target_postings} postings · fallback area: ${esc(pl.fallback_location || "whole country")}</p>
      <div class="actions"><button class="primary" type="submit">Run search</button>
        <button class="ghost" type="button" id="pl-reset">Reset</button></div></form>`;
    $("#pl-reset").addEventListener("click", () => renderPause(d));
    $("#plan-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const titles = $("#pl-titles").value.split("\n").map((t) => t.trim()).filter(Boolean).slice(0, 5);
      const edited = { titles, location: $("#pl-loc").value.trim(), max_days_old: +$("#pl-days").value };
      const same = JSON.stringify(titles) === JSON.stringify(pl.titles) && edited.location === pl.location && edited.max_days_old === pl.max_days_old;
      resume(same ? { action: "approve" } : { action: "edit", plan: edited });
    });
  }
}

// ---------- brief ----------
function renderBrief(b, md) {
  lastBrief = b; lastMd = md;
  const s = b.stats, sal = s.salary || {}, band = b.recommendations.salary_band, o = b.hiring_outlook, n = b.run_notes;
  const cur = band.currency;
  const oc = o.label === "Hard to fill" ? "o-Hard" : `o-${o.label}`;
  const fig = (v, t) => `<div class="fig"><div class="n">${v}</div><div class="t">${esc(t)}</div></div>`;
  const maxSkill = Math.max(1, ...(s.skills || []).map((x) => x.postings));

  let bandHtml = `<p class="muted">${esc(band.note)}</p>`;
  if (band.low != null && band.high != null) {
    const lo = band.low * 0.8, hi = band.high * 1.2, pct = (v) => ((v - lo) / (hi - lo)) * 100;
    bandHtml = `<div class="band" role="img" aria-label="Middle 50% ${money(band.low, cur)} to ${money(band.high, cur)}, median ${money(band.median, cur)}">
      <div class="band-track"><div class="band-range" style="left:${pct(band.low)}%;width:${pct(band.high) - pct(band.low)}%"></div>
        <div class="band-med" style="left:${pct(band.median)}%"></div></div>
      <div class="band-labels"><span style="left:${pct(band.low)}%">${money(band.low, cur)}</span>
        <span class="med" style="left:${pct(band.median)}%">median ${money(band.median, cur)}</span>
        <span style="left:${pct(band.high)}%">${money(band.high, cur)}</span></div></div>
      <p class="muted small">Annual ${esc(cur)}. ${esc(band.note)} · ${band.sample_size} disclosed salaries · ${sal.excluded_predicted ?? 0} Adzuna estimates excluded${sal.converted_from ? ` · converted from ${esc(sal.converted_from)} at an approximate rate` : ""}.</p>`;
  }

  const el = $("#brief");
  el.hidden = false; $("#pause").hidden = true; $("#empty").hidden = true;
  el.innerHTML = `
    <div class="brief-head">
      <div><p class="kicker">Market brief · ${esc(new Date(n.generated_at).toLocaleString())}</p>
        <h1>${esc(b.role)} <span class="muted">·</span> ${esc(b.location)}</h1></div>
      <div class="stamp ${oc}"><div class="lbl">Hiring outlook</div><div class="val">${esc(o.label)}</div><div class="why">${esc(o.reason)}</div></div>
    </div>
    <p class="summary">${esc(b.summary)}</p>
    <div class="figures">
      ${fig(s.relevant_postings ?? 0, "relevant postings")}
      ${fig(money(sal.median, cur), "median annual pay")}
      ${fig((sal.disclosure_pct ?? 0) + "%", "postings disclose pay")}
      ${fig(s.distinct_employers ?? 0, "distinct employers")}
    </div>

    <h2>Salary band</h2>${bandHtml}

    <div class="cols">
      <section><h2>Most-requested skills</h2>
        ${(s.skills || []).length ? `<ul class="bars">${s.skills.slice(0, 10).map((x) => `<li><span>${esc(x.skill)}</span>
          <span class="bar"><i style="width:${(x.postings / maxSkill) * 100}%"></i></span><span class="v">${x.postings} · ${x.pct}%</span></li>`).join("")}</ul>
          <p class="muted small">Counted once per posting, out of ${s.postings_with_skill_data} analysed; spelling variants merged.</p>` : `<p class="muted">No skill data.</p>`}
      </section>
      <section><h2>Top hiring employers</h2>
        ${(s.top_employers || []).length ? `<ul class="employers">${s.top_employers.map((e) => `<li><span>${esc(e.name)}</span><span class="v">${e.postings}</span></li>`).join("")}</ul>` : `<p class="muted">No employer data.</p>`}
        ${s.recency ? `<p class="muted small">${s.recency.last_7_days} posted in the last 7 days, ${s.recency.last_30_days} in the last 30.</p>` : ""}
      </section>
    </div>

    <h2>Insights</h2>
    ${b.insights.length ? `<table><thead><tr><th>Finding</th><th>Confidence</th><th style="text-align:right">Postings</th></tr></thead><tbody>
      ${b.insights.map((i) => `<tr><td>${esc(i.text)}</td><td><span class="tag ${i.confidence}">${i.confidence}</span></td><td class="n">${i.postings}</td></tr>`).join("")}
    </tbody></table>` : `<p class="muted">No insights: no postings were found.</p>`}
    <p class="legend">High: 30+ postings with consistent data. Medium: 10–29 postings or mixed data. Low: under 10, directional only.</p>

    <h2>Recommendations</h2>
    <div class="recs">
      <div><div class="lbl">Advertise as</div><div class="val">${esc(b.recommendations.job_title)}</div></div>
      <div><div class="lbl">Salary band</div><div class="val">${band.low != null ? `${money(band.low, cur)} – ${money(band.high, cur)}` : "Not enough data"}</div></div>
      <div><div class="lbl">Lead the JD with</div><div class="val">${esc(b.recommendations.top_skills.join(", ") || "n/a")}</div></div>
    </div>

    <details class="notes" open><summary>Run notes</summary>
      <ul>
        <li>${n.postings_fetched} postings fetched, ${s.relevant_postings ?? 0} relevant, ${n.postings_analysed} analysed by the LLM, ${n.search_retries} broadened search(es).</li>
        ${n.search_plan ? `<li>Final search: ${esc(n.search_plan.titles.join(", "))} in “${esc(n.search_plan.location || n.search_plan.country.toUpperCase())}”, last ${n.search_plan.max_days_old} days.</li>` : ""}
        ${n.questions.length ? n.questions.map((q) => `<li>Asked: “${esc(q.question)}” → “${esc(q.answer)}”</li>`).join("") : "<li>No clarifying questions: the request was clear.</li>"}
        ${n.assumptions.map((a) => `<li>Assumption: ${esc(a)}</li>`).join("")}
        ${n.errors.map((e) => `<li class="muted">Handled: ${esc(e)}</li>`).join("")}
        <li class="muted">Outlook rule suggested “${esc(o.rule_suggestion)}”; source ${esc(n.data_source)}.</li>
      </ul>
    </details>
    <div class="toolbar">
      <button class="ghost" id="dl-json" type="button">Download JSON</button>
      <button class="ghost" id="dl-md" type="button">Download Markdown</button>
      <button class="ghost" id="cp-md" type="button">Copy Markdown</button>
    </div>`;
  const slug = `${b.role}-${b.location}`.toLowerCase().replace(/[^a-z0-9]+/g, "-");
  $("#dl-json").onclick = () => download(`${slug}.json`, JSON.stringify(lastBrief, null, 2), "application/json");
  $("#dl-md").onclick = () => download(`${slug}.md`, lastMd, "text/markdown");
  $("#cp-md").onclick = async (e) => { await navigator.clipboard.writeText(lastMd); e.target.textContent = "Copied"; };
  el.scrollIntoView({ behavior: "smooth", block: "start" });
}

function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name; a.click(); URL.revokeObjectURL(a.href);
}

// ---------- memory ----------
async function loadPrefs() {
  const user = $("#user").value || "default";
  const p = await fetch(`/api/prefs/${encodeURIComponent(user)}`).then((r) => r.json()).catch(() => ({}));
  const line = $("#prefs-line");
  if (!p.currency && !(p.recent || []).length) { line.textContent = "Nothing remembered for this user yet."; return; }
  line.innerHTML = `Remembered: ${p.currency ? `currency <strong>${esc(p.currency)}</strong>` : "no currency"}` +
    `${(p.recent || []).length ? ` · recent: ${p.recent.map((r) => `<button class="link small recent" type="button">${esc(r)}</button>`).join(", ")}` : ""}` +
    ` · <button class="link small" id="forget" type="button">forget</button>`;
  line.querySelectorAll(".recent").forEach((b) => (b.onclick = () => ($("#req").value = b.textContent)));
  $("#forget").onclick = async () => { await fetch(`/api/prefs/${encodeURIComponent(user)}`, { method: "DELETE" }); loadPrefs(); };
}
$("#user").addEventListener("change", loadPrefs);

// ---------- graph dialog ----------
$("#show-graph").onclick = async () => {
  const { mermaid } = await fetch("/api/graph").then((r) => r.json());
  $("#graph-src").textContent = mermaid;
  $("#graph-dlg").showModal();
};
$("#close-graph").onclick = () => $("#graph-dlg").close();

// ---------- restore a run after reload ----------
(async function restore() {
  loadPrefs();
  const m = /run=([\w-]+)/.exec(location.hash);
  if (!m) return;
  const r = await fetch(`/api/runs/${m[1]}`);
  if (!r.ok) return;
  const d = await r.json();
  thread = m[1];
  $("#log").innerHTML = "";
  d.trace.forEach((t) => logLine(null, t, " "));
  if (d.brief) renderBrief(d.brief, d.markdown);
  else if (d.interrupt) { $("#empty").hidden = true; renderPause(d.interrupt); }
})();
