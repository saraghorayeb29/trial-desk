const $ = id => document.getElementById(id);
const STATUS = { RECRUITING:"Recruiting", NOT_YET_RECRUITING:"Not yet recruiting", ENROLLING_BY_INVITATION:"By invitation", ACTIVE_NOT_RECRUITING:"Active, not recruiting",
  COMPLETED:"Completed", TERMINATED:"Terminated", WITHDRAWN:"Withdrawn", SUSPENDED:"Suspended", UNKNOWN:"Unknown" };
const PHASE = { EARLY_PHASE1:"Early phase 1", PHASE1:"Phase 1", PHASE2:"Phase 2", PHASE3:"Phase 3", PHASE4:"Phase 4", NA:"Not applicable" };
const TYPE = { INTERVENTIONAL:"Interventional", OBSERVATIONAL:"Observational", EXPANDED_ACCESS:"Expanded access" };
const FIELDS = [["condition", "Condition"], ["intervention", "Treatment"], ["sponsor", "Sponsor"], ["country", "Country"], ["status", "Status", STATUS],
  ["phase", "Phase", PHASE], ["study_type", "Study type", TYPE], ["start_from", "Starts from", "date"], ["start_to", "Starts by", "date"]];
const GROUPS = [["Open or opening", "--open", ["RECRUITING", "NOT_YET_RECRUITING", "ENROLLING_BY_INVITATION"]], ["Under way", "--running", ["ACTIVE_NOT_RECRUITING"]],
  ["Completed", "--done", ["COMPLETED"]], ["Stopped", "--stopped", ["TERMINATED", "WITHDRAWN", "SUSPENDED"]], ["Unknown or other", "--other", []]];
const LANES = ["Phase 4", "Phase 3", "Phase 2", "Phase 1", "No phase"];
const EXAMPLES = ["How many recruiting trials for cystic fibrosis?", "Show 10 completed phase 3 trials for malaria", "How many observational studies of asthma since 2022?"];
const SORTS = { "Best match":null, "Largest":(a, b) => (b.enrollment ?? -1) - (a.enrollment ?? -1), "Newest":(a, b) => (b.start_date || "").localeCompare(a.start_date || "") };
const FIRST = { operation:"count", condition:"cystic fibrosis" };
const css = getComputedStyle(document.documentElement), colour = name => css.getPropertyValue(name).trim();
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;

let plan = {}, data = null, sort = "Best match", visible = 20, dots = [], hovered = null, request = 0, frame = 0;

const number = n => n.toLocaleString("en-GB");
const groupOf = status => GROUPS.find(g => g[2].includes(status)) || GROUPS[4];
const word = (map, v) => map[v] || v[0] + v.slice(1).toLowerCase().replaceAll("_", " ");
const phases = s => s.phases.filter(p => p !== "NA").map(p => word(PHASE, p)).join(", ") || "No phase";
const month = d => d ? new Date(d.length === 7 ? d + "-01" : d).toLocaleDateString("en-GB", { month:"short", year:"numeric", timeZone:"UTC" }) : "No start date";
const people = s => s.enrollment == null ? "Size not stated" : `${number(s.enrollment)} ${s.enrollment === 1 ? "person" : "people"}`;

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) k.startsWith("on") ? node[k] = v : node.setAttribute(k, v);
  node.append(...children.filter(c => c != null));
  return node;
}
function dot(status) { const d = el("span", { class:"dot" }); d.style.setProperty("--c", `var(${groupOf(status)[1]})`); return d; }

// One request at a time: a newer search replaces the answer of an older one.
async function load(path, body) {
  const mine = ++request;
  document.body.classList.add("busy"); $("progress").hidden = false; $("notice").hidden = true;
  let answer;
  try {
    const response = await fetch(path, { method:"POST", headers:{ "Content-Type":"application/json" }, body:JSON.stringify(body) });
    answer = await response.json();
  } catch { answer = { message:"The page could not reach its server. Try again." }; }
  if (mine !== request) return;
  document.body.classList.remove("busy"); $("progress").hidden = true;
  if (answer.outcome !== "answered") {
    $("results").hidden = true; $("notice").hidden = false; $("notice").textContent = answer.message;
    return;
  }
  data = answer; plan = answer.plan; sort = "Best match"; visible = plan.operation === "list" ? plan.limit : 20;
  history.replaceState(null, "", "#" + encodeURIComponent(JSON.stringify(tidy(plan))));
  show();
}
const tidy = p => Object.fromEntries(Object.entries(p).filter(([, v]) => v != null && v !== "" && !(Array.isArray(v) && !v.length)));
function change(changes) {
  const next = tidy({ ...plan, operation:"count", ...changes });
  if (JSON.stringify(next) === JSON.stringify(tidy({ ...plan, operation:"count" }))) return;
  if (!FIELDS.some(([key]) => next[key])) { $("notice").hidden = false; $("notice").textContent = "Keep at least one filter."; showFilters(); return; }
  load("api/search", { plan:next });
}

function showFilters() {
  $("filters").replaceChildren(...FIELDS.map(([key, name, kind]) => {
    const value = [].concat(plan[key] ?? []), id = "f-" + key;
    let control;
    if (typeof kind === "object") {
      control = el("select", { id }, el("option", { value:"" }, "Any"), ...Object.entries(kind).map(([v, text]) => el("option", { value:v }, text)));
      if (value.length > 1) control.append(el("option", { value:"several" }, value.map(v => kind[v]).join(" or ")));
      control.value = value.length > 1 ? "several" : value[0] || "";
      control.onchange = () => change({ [key]:!control.value ? null : key === "study_type" ? control.value : [control.value] });
    } else {
      control = el("input", { id, type:kind || "text", maxlength:80, placeholder:"Any", autocomplete:"off" });
      control.value = value[0] || "";
      control.onchange = () => change({ [key]:control.value.trim() });
    }
    const clear = value.length ? el("button", { type:"button", "aria-label":`Clear ${name}`, onclick:() => change({ [key]:null }) }, "×") : null;
    return el("div", { class:value.length ? "field on" : "field" }, el("label", { for:id }, name), control, clear);
  }), el("button", { type:"button", class:"all", onclick:() => { $("filters").classList.toggle("open"); showFilters(); } }, $("filters").classList.contains("open") ? "Fewer filters" : "More filters"));
}

function show() {
  const { total, studies, source } = data;
  showFilters();
  $("results").hidden = false;
  $("total").textContent = number(total);
  $("unit").textContent = total === 1 ? "matching study" : "matching studies";
  $("source").href = source;
  $("legend").replaceChildren(...GROUPS.map(([name, c, statuses]) => {
    const count = studies.filter(s => groupOf(s.status)[0] === name).length;
    if (!count) return null;
    const mark = el("i"); mark.style.setProperty("--c", `var(${c})`);
    const inside = [mark, el("span", {}, name), el("b", {}, number(count))];
    return statuses.length ? el("button", { title:`Show only: ${name}`, onclick:() => change({ status:statuses }) }, ...inside) : el("div", {}, ...inside);
  }).filter(Boolean));
  const undated = studies.filter(s => !s.start_date).length;
  $("note").textContent = ["Each dot is one study. A larger dot has more participants.",
    studies.length < total ? `The chart, list and counts cover the ${number(studies.length)} ${plan.condition || plan.intervention ? "best matches" : "largest studies"}.` : "",
    undated ? `${number(undated)} without a start date ${undated === 1 ? "is" : "are"} in the list only.` : ""].filter(Boolean).join(" ");
  $("chart").setAttribute("aria-label", `${number(studies.length)} studies by start date and phase. The list below holds the same studies.`);
  showList(); showCountries(); layout(); animate();
}

function showList() {
  $("sort").replaceChildren(...Object.keys(SORTS).map(name => el("button", { "aria-pressed":name === sort, onclick:() => { sort = name; showList(); } }, name)));
  const ordered = SORTS[sort] ? [...data.studies].sort(SORTS[sort]) : data.studies;
  $("list").replaceChildren(...ordered.slice(0, visible).map(s => el("li", {}, el("button", { class:"row", onclick:() => openStudy(s) },
    el("span", {}, el("span", { class:"name" }, s.title), el("small", {}, [s.sponsor, s.countries.length > 3 ? `${s.countries.length} countries` : s.countries.join(", ")].filter(Boolean).join(" · "))),
    el("span", {}, dot(s.status), word(STATUS, s.status), el("small", {}, phases(s))),
    el("span", { class:"start" }, month(s.start_date)), el("span", { class:"num" }, people(s))))));
  $("more").hidden = visible >= data.studies.length;
}
$("more").onclick = () => { visible += 20; showList(); };

function showCountries() {
  const counts = new Map();
  for (const s of data.studies) for (const c of s.countries) counts.set(c, (counts.get(c) || 0) + 1);
  const top = [...counts].sort((a, b) => b[1] - a[1]).slice(0, 10);
  $("countries").replaceChildren(...top.map(([name, count]) => {
    const bar = el("span"); bar.style.width = `${100 * count / top[0][1]}%`;
    return el("button", { class:"country", title:`Show only: ${name}`, onclick:() => change({ country:name }) }, el("span", {}, name), el("b", {}, number(count)), bar);
  }));
  if (!top.length) $("countries").textContent = "No study states a country.";
}

// Chart: start date across, phase down. A combined phase 1 and 2 study sits between the two rows.
const laneOf = s => {
  const rows = s.phases.map(p => ({ PHASE4:0, PHASE3:1, PHASE2:2, PHASE1:3, EARLY_PHASE1:3 })[p]).filter(r => r != null);
  return rows.length ? rows : [4];
};
const time = d => Date.parse(d.length === 7 ? d + "-01" : d);
const spread = id => { let h = 2166136261; for (const c of id) h = Math.imul(h ^ c.charCodeAt(0), 16777619); h ^= h >>> 13; h = Math.imul(h, 1540483477); return ((h ^ h >>> 15) >>> 0) / 4294967295 - .5; };
let scene = null;
function layout() {
  const canvas = $("chart"), width = canvas.clientWidth, height = canvas.clientHeight, ratio = devicePixelRatio || 1;
  if (!width || !data) return;
  canvas.width = width * ratio; canvas.height = height * ratio;
  const dated = data.studies.filter(s => s.start_date), left = 74, right = width - 14, bottom = height - 30;
  const times = dated.map(s => time(s.start_date)).sort((a, b) => a - b);
  const year = 31557600000, start = (times[Math.floor(times.length * .01)] ?? Date.now()) - year / 4, end = Math.max(times.at(-1) ?? 0, Date.now()) + year / 3;
  const x = t => left + 8 + (Math.max(t, start) - start) / (end - start) * (right - left - 8);
  const counts = LANES.map((_, i) => dated.filter(s => laneOf(s).includes(i)).length);
  const weights = counts.map(c => 1 + Math.sqrt(c) / 6), sum = weights.reduce((a, b) => a + b);
  let y = 6;
  const lanes = LANES.map((name, i) => { const size = weights[i] / sum * (bottom - 6), lane = { name, top:y, size, middle:y + size / 2 }; y += size; return lane; });
  dots = dated.map(s => {
    const rows = laneOf(s), size = Math.min(...rows.map(r => lanes[r].size));
    return { s, x:x(time(s.start_date)), y:rows.reduce((a, r) => a + lanes[r].middle, 0) / rows.length + spread(s.nct_id) * size * .8,
      r:Math.min(15, 2.2 + Math.sqrt(s.enrollment || 0) / 11), c:colour(groupOf(s.status)[1]) };
  }).sort((a, b) => b.r - a.r);
  scene = { ratio, width, height, left, right, bottom, lanes, x, start, end, early:times.length && times[0] < start };
}
function draw(progress = 1) {
  if (!scene) return;
  const g = $("chart").getContext("2d"), { ratio, width, height, left, right, bottom, lanes, x, start, end, early } = scene;
  g.setTransform(ratio, 0, 0, ratio, 0, 0); g.clearRect(0, 0, width, height);
  g.font = '14px "Instrument Sans", sans-serif'; g.textBaseline = "middle"; g.lineWidth = 1;
  for (const lane of lanes) {
    g.strokeStyle = colour("--line"); g.beginPath(); g.moveTo(0, Math.round(lane.top + lane.size) + .5); g.lineTo(right, Math.round(lane.top + lane.size) + .5); g.stroke();
    g.fillStyle = colour("--muted"); g.textAlign = "left"; g.fillText(lane.name, 0, lane.middle);
  }
  const first = new Date(start).getUTCFullYear() + 1, last = new Date(end).getUTCFullYear(), step = [1, 2, 5, 10, 20].find(n => (last - first) / n <= width / 95) || 25;
  g.textAlign = "center";
  for (let year = Math.ceil(first / step) * step; year <= last; year += step) {
    const at = x(Date.UTC(year, 0, 1)); if (at > right - 14) break;
    g.strokeStyle = "#1a1e26"; g.beginPath(); g.moveTo(at, 6); g.lineTo(at, bottom); g.stroke();
    g.fillStyle = colour("--muted"); g.fillText(year, at, height - 12);
  }
  if (early) { g.textAlign = "left"; g.fillStyle = colour("--muted"); g.fillText("Earlier", left - 34, height - 12); }
  const now = Math.round(x(Date.now())) + .5;
  g.strokeStyle = colour("--edge"); g.setLineDash([3, 4]); g.beginPath(); g.moveTo(now, 6); g.lineTo(now, bottom); g.stroke(); g.setLineDash([]);
  for (const d of dots) {
    const share = Math.max(0, Math.min(1, progress * 1.6 - .6 * (d.x - left) / (right - left)));
    g.globalAlpha = hovered && hovered !== d ? .3 : .78; g.fillStyle = d.c;
    g.beginPath(); g.arc(d.x, d.y, d.r * (1 - (1 - share) ** 3), 0, 7); g.fill();
  }
  g.globalAlpha = 1;
  if (hovered) { g.fillStyle = hovered.c; g.strokeStyle = "#fff"; g.lineWidth = 2; g.beginPath(); g.arc(hovered.x, hovered.y, hovered.r + 2, 0, 7); g.fill(); g.stroke(); }
}
function animate() {
  cancelAnimationFrame(frame); hovered = null; $("tip").hidden = true;
  if (calm) return draw();
  const began = performance.now();
  const tick = now => { const p = Math.min(1, (now - began) / 800); draw(p); if (p < 1) frame = requestAnimationFrame(tick); };
  frame = requestAnimationFrame(tick);
}
function nearest(event) {
  const box = $("chart").getBoundingClientRect(), px = event.clientX - box.left, py = event.clientY - box.top;
  let best = null, distance = Infinity;
  for (const d of dots) { const gap = Math.hypot(d.x - px, d.y - py) - d.r; if (gap < 7 && gap < distance) { best = d; distance = gap; } }
  return best;
}
$("chart").onpointermove = event => {
  const found = nearest(event);
  $("chart").style.cursor = found ? "pointer" : "default";
  if (found === hovered) return;
  cancelAnimationFrame(frame); hovered = found; draw();
  const tip = $("tip"); tip.hidden = !found;
  if (!found) return;
  tip.replaceChildren(el("strong", {}, found.s.title), `${word(STATUS, found.s.status)} · ${phases(found.s)}`, el("br"), `${month(found.s.start_date)} · ${people(found.s)}`);
  const canvas = $("chart"), x = canvas.offsetLeft + found.x, y = canvas.offsetTop + found.y;
  tip.style.left = Math.max(0, Math.min(x + 18 + tip.offsetWidth > canvas.offsetLeft + canvas.clientWidth ? x - tip.offsetWidth - 18 : x + 18, canvas.offsetLeft + canvas.clientWidth - tip.offsetWidth)) + "px";
  tip.style.top = Math.max(0, Math.min(y - 30, canvas.offsetTop + canvas.clientHeight - tip.offsetHeight)) + "px";
};
$("chart").onpointerleave = () => { if (hovered) { hovered = null; $("tip").hidden = true; draw(); } };
$("chart").onclick = event => { const found = nearest(event); if (found) openStudy(found.s); };
new ResizeObserver(() => { hovered = null; $("tip").hidden = true; layout(); draw(); }).observe($("chart"));

// The registry writes long text as plain lines, with "* " for list items.
function prose(text) {
  const out = []; let list = null;
  for (const line of text.replace(/\\([<>\[\]*~_^])/g, "$1").split("\n").map(l => l.trim()).filter(Boolean)) {
    const item = line.match(/^(?:[*-]|\d+\.)\s+(.*)/);
    if (item) { if (!list) out.push(list = el("ul")); list.append(el("li", {}, item[1])); }
    else { list = null; out.push(el("p", {}, line)); }
  }
  return out;
}
async function openStudy(s) {
  const box = $("study"), body = el("div", { class:"sheet" }, el("div", {}, dot(s.status), " ", word(STATUS, s.status)), el("h2", { id:"study-title" }, s.title),
    el("p", {}, [s.sponsor, phases(s), month(s.start_date), people(s)].filter(Boolean).join(" · ")),
    el("a", { class:"registry", href:"https://clinicaltrials.gov/study/" + s.nct_id, target:"_blank", rel:"noopener" }, "Open on ClinicalTrials.gov"));
  box.replaceChildren(el("header", {}, el("span", {}, s.nct_id), el("button", { class:"close", onclick:() => box.close() }, "Close")), body);
  const waiting = el("p", {}, "Loading the full record…"); body.append(waiting);
  if (!box.open) box.showModal();
  box.scrollTop = 0;
  let d;
  try {
    const response = await fetch("api/study/" + s.nct_id); d = await response.json();
    if (!response.ok) throw new Error(d.message);
  } catch (error) { waiting.textContent = error instanceof TypeError ? "The full record did not load. Try again." : error.message; return; }
  waiting.remove();
  const section = (title, ...content) => content.length && body.append(el("h3", {}, title), ...content);
  const items = values => values.length ? [el("ul", {}, ...values.map(v => el("li", {}, v)))] : [];
  section("Summary", ...prose(d.summary));
  section("Conditions", ...(d.conditions.length ? [el("p", {}, d.conditions.slice(0, 12).join(", ") + (d.conditions.length > 12 ? ` and ${d.conditions.length - 12} more` : ""))] : []));
  section("Treatments", ...items(d.interventions.map(i => i.type ? `${i.name} (${i.type.toLowerCase().replaceAll("_", " ")})` : i.name)));
  section("Main outcomes", ...items(d.outcomes));
  const age = d.min_age && d.max_age ? `${d.min_age} to ${d.max_age}` : d.min_age ? `${d.min_age} and older` : d.max_age ? `Up to ${d.max_age}` : "";
  section("Who can take part", ...(age || d.sex ? [el("p", {}, [age, { ALL:"All sexes", FEMALE:"Female", MALE:"Male" }[d.sex]].filter(Boolean).join(" · "))] : []), ...prose(d.criteria));
  const places = Map.groupBy(d.sites, p => p.country || "Country not stated");
  section("Locations", ...[...places].sort((a, b) => b[1].length - a[1].length).map(([country, list]) =>
    el("details", {}, el("summary", {}, `${country} (${list.length})`), ...items(list.map(p => [p.facility, p.city].filter(Boolean).join(", ") + (p.status ? `: ${word(STATUS, p.status).toLowerCase()}` : ""))))));
}
$("study").onclick = event => { if (event.target === $("study")) $("study").close(); };

const ask = question => load("api/ask", { question });
$("ask").onsubmit = event => { event.preventDefault(); ask($("question").value); };
$("filters").onsubmit = event => { event.preventDefault(); document.activeElement.blur(); };
$("examples").append(...EXAMPLES.map(text => el("button", { onclick:() => { $("question").value = text; ask(text); } }, text)));

// A search lives in the address, so a copied link opens the same filters.
let opening = FIRST;
try { if (location.hash.length > 1) opening = JSON.parse(decodeURIComponent(location.hash.slice(1))); } catch { /* a broken link opens the example */ }
showFilters();
document.fonts.load('14px "Instrument Sans"').finally(() => load("api/search", { plan:opening }));
