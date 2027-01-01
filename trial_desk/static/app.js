const $ = q => document.querySelector(q);
const PHASES = { EARLY_PHASE1: "Early phase 1", PHASE1: "Phase 1", PHASE2: "Phase 2", PHASE3: "Phase 3", PHASE4: "Phase 4" };
const STATUS = { RECRUITING: "Recruiting", NOT_YET_RECRUITING: "Not yet recruiting", ACTIVE_NOT_RECRUITING: "Running, closed to new people", COMPLETED: "Completed", ENROLLING_BY_INVITATION: "By invitation", TERMINATED: "Stopped early", WITHDRAWN: "Withdrawn", SUSPENDED: "Paused" };
const KINDS = { DRUG: "Drug", BIOLOGICAL: "Biological", DEVICE: "Device", PROCEDURE: "Procedure", BEHAVIORAL: "Behavioural", GENETIC: "Genetic", DIETARY_SUPPLEMENT: "Supplement", RADIATION: "Radiation", DIAGNOSTIC_TEST: "Diagnostic test" };
const EXAMPLES = ["Cystic fibrosis trials near Lyon for a 12-year-old", "Phase 3 breast cancer trials in Spain", "Type 1 diabetes device trials near Boston", "Recruiting migraine trials near London"];
const state = { view: null, data: null, history: [], session: null, busy: false, shown: 20, pins: [], last: null, panel: null, request: 0, restoring: false };
const saved = new Map();
let focusAfterBack = null;

function snapshot() {
  return { view: state.view, data: state.data, history: state.history.slice(), session: state.session, last: state.last, shown: state.shown, thread: $("#thread").innerHTML };
}
function remember(mode = "push", panel = null) {
  if (state.restoring) return;
  const key = `${Date.now()}-${Math.random()}`;
  const value = snapshot(); saved.set(key, value); keep("trial-desk:" + key, JSON.stringify(value));
  history[mode + "State"]({ key, panel }, "", state.view ? "#" + encodeURIComponent(JSON.stringify(state.view)) : "./");
  state.panel = panel;
}
function keep(key, text) {  // a long conversation can fill the storage, so the oldest steps go first
  const old = Object.keys(sessionStorage).filter(k => k.startsWith("trial-desk:")).sort();
  for (;;) try { return sessionStorage.setItem(key, text); } catch { if (!old.length) return; sessionStorage.removeItem(old.shift()); }
}
function tab(name) {  // on a phone the chat and the results take turns
  document.body.dataset.tab = name;
  document.querySelectorAll("#tabs button").forEach(b => b.setAttribute("aria-pressed", b.dataset.tab === name));
  if (name === "results" && state.data) { map.resize(); draw(); }
}
const latest = () => document.querySelector(".turn:last-child")?.scrollIntoView({ block: "start" });
function see(data) {
  return data.studies?.length ? el("button", { class: "see", onclick: () => tab("results") }, `See ${data.total.toLocaleString("en-GB")} ${data.total === 1 ? "trial" : "trials"}`) : null;
}
function rebind() {
  document.querySelectorAll(".turn .see").forEach(button => button.onclick = () => tab("results"));
  document.querySelectorAll(".turn .cite").forEach(button => {
    const id = button.dataset.id;
    button.onclick = () => open(id); button.onmouseenter = () => highlight(id); button.onmouseleave = () => highlight();
  });
}
function restore(value) {
  state.restoring = true;
  state.view = value.view; state.data = value.data; state.history = (value.history || []).slice(); state.session = value.session || null; state.last = value.last || null; state.shown = value.shown || 20;
  $("#thread").innerHTML = value.thread || ""; rebind(); closePanel(false); $("#suggest").replaceChildren();
  if (state.data) { document.body.classList.remove("start"); filters(); list(); draw(); $("#cover").replaceChildren(); state.cover = state.data.total > 30 ? cover(state.data) : null; }
  else { document.body.classList.add("start"); $("#filters").replaceChildren(); $("#cover").replaceChildren(); $("#results").replaceChildren(); }
  latest(); state.restoring = false;
}

function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) k.startsWith("on") ? node[k] = v : node.setAttribute(k, v);
  node.append(...kids.flat().filter(k => k != null));
  return node;
}
async function post(path, body) {
  let reply, data;
  try { reply = await fetch(path, { method: "POST", body: JSON.stringify(body) }); data = await reply.json(); }
  catch { throw new Error("The page could not reach its server. Try again."); }
  if (!reply.ok) throw new Error(data.message);
  return data;
}
const number = id => (state.data?.studies.findIndex(s => s.nct_id === id) ?? -1) + 1;
const ages = s => s.min_age && s.max_age ? `${s.min_age} to ${s.max_age}` : s.min_age ? `${s.min_age} and older` : s.max_age ? `Up to ${s.max_age}` : "Any age";
const phase = s => s.phases.map(p => PHASES[p]).filter(Boolean).join(", ");
function sitesHere(s) {  // with a country filter, only the sites in that country
  const country = state.view?.country?.toLowerCase(), own = s.sites.filter(x => x[3]?.toLowerCase() === country);
  return own.length ? own : s.sites;
}
function where(s) {
  if (s.near) return `${s.near.city}, ${s.near.km < 1 ? "in the city" : s.near.km + " km away"}${s.near.open ? "" : ", this site is not recruiting now"}`;
  const sites = sitesHere(s), all = [...new Set(sites.map(x => x[3]))];
  return !all.length ? "Location not stated" : all.length > 2 ? `${sites.length} sites in ${all.length} countries` : sites.length === 1 ? `${sites[0][2]}, ${all[0]}` : `${sites.length} sites in ${all.join(" and ")}`;
}

/* Conversation */
async function stream(path, body, each) {  // the server sends one event for each step
  let reply;
  try { reply = await fetch(path, { method: "POST", body: JSON.stringify(body) }); } catch { throw new Error("The page could not reach its server. Try again."); }
  if (!reply.ok) throw new Error((await reply.json()).message);
  const reader = reply.body.getReader(), decoder = new TextDecoder(); let rest = "", last;
  for (;;) {
    const { done, value } = await reader.read(); if (done) break;
    const parts = (rest + decoder.decode(value, { stream: true })).split("\n\n"); rest = parts.pop();
    for (const part of parts) { last = JSON.parse(part.slice(6)); if (last.error) throw new Error(last.error); each(last); }
  }
  if (!last?.outcome) throw new Error("The answer stopped early. Try again.");
  return last;
}
async function ask(text) {
  if (state.busy) return;
  if (state.last === text + JSON.stringify(state.view)) { closePanel(); tab("chat"); return latest(); }  // already answered
  state.busy = true; document.querySelectorAll(".ask button").forEach(b => b.disabled = true);
  document.body.classList.remove("start"); map.resize(); closePanel(); tab("chat"); $("#suggest").replaceChildren();
  const steps = el("ul", { class: "steps" }), wait = el("p", { class: "wait" }, "Reading your question"), body = el("div", {}, steps, wait);
  const turn = el("article", { class: "turn" }, el("h2", {}, text), body);
  $("#thread").append(turn); latest();
  const finish = (...nodes) => { body.replaceChildren(...(steps.children.length ? [steps] : []), ...nodes.filter(Boolean)); latest(); };
  try {
    const data = await stream("api/ask", { question: text, history: state.history.slice(-4), view: state.view, session: state.session }, e => {
      if (e.doing) wait.textContent = e.doing;
      if (e.done) { steps.append(el("li", {}, e.total == null ? e.done : `${e.done}: ${e.total.toLocaleString("en-GB")} ${e.total === 1 ? "trial" : "trials"}`)); wait.textContent = "Checking the results"; }
    });
    state.session = data.session || null;
    state.history.push({ question: text, answer: (data.text || data.message || "").slice(0, 900) });
    if (data.outcome === "refused") finish(el("p", {}, data.message));
    else {
      if (data.studies) show(data, false);
      if (data.nct_id) highlight(data.nct_id);
      state.last = text + JSON.stringify(state.view);
      finish(...(data.text ? written(data, data.nct_id) : [el("p", { class: data.studies?.length ? "small" : "" }, data.studies && !data.studies.length ? "No trial matches all of that." : "No written answer this time. The trials are in the list.")]), see(data));
    }
    remember();
  } catch (e) { finish(el("p", {}, e.message)); remember(); }
  state.busy = false; document.querySelectorAll(".ask button").forEach(b => b.disabled = false);
}
function cite(id) {
  const n = number(id);
  return el("button", { class: "cite", "data-id": id, title: state.data?.studies[n - 1]?.title || id, onclick: () => open(id), onmouseenter: () => highlight(id), onmouseleave: () => highlight() }, n ? String(n) : id);
}
function written(a, id, inPanel) {  // the model's text, always labelled; one trial is cited once, in the label
  if (!a.text) return [];
  const closed = id && !["RECRUITING", "NOT_YET_RECRUITING", "ENROLLING_BY_INVITATION"].includes(a.status);
  return [closed ? el("p", { class: "closed" }, `This trial is not taking new people. Its status is: ${(STATUS[a.status] || a.status).toLowerCase()}.`) : null,
    ...prose(id ? a.text.replace(/\s*\[NCT\d{8}\]/g, "") : a.text),
    el("p", { class: "ai" }, "Written by AI from ", ...(inPanel ? ["this trial's record"] : id ? ["the record of trial ", cite(id)] : ["the trial records"]), ". It can be wrong, so check the official record.")].filter(Boolean);
}
function prose(text) {
  const inline = line => line.split(/\[?(NCT\d{8})\]?/).map((part, i) => i % 2 ? cite(part) : part.replace(/^[\],;\s]+$/, " ").replace(/\[$/, ""));
  text = text.replace(/\s*((?:\[NCT\d{8}\][,;\s]*)+)([.,;])/g, "$2 $1").replace(/ +\[NCT/g, "\u00a0[NCT");  // full stop first, and no citation alone on a line
  const out = [];
  for (const line of text.split("\n").map(l => l.trim()).filter(Boolean)) {
    if (/^[-*•] /.test(line)) { if (out.at(-1)?.tagName !== "UL") out.push(el("ul")); out.at(-1).append(el("li", {}, inline(line.slice(2)))); }
    else out.push(el("p", {}, inline(line)));
  }
  return out;
}

async function narrow(label, patch) {  // a choice under a broad search: no model is needed to read it
  if (state.busy) return;
  state.busy = true; document.querySelectorAll(".ask button").forEach(b => b.disabled = true);
  const before = state.data, body = el("div", {}, el("p", { class: "wait" }, "Reading the trials"));
  $("#suggest").replaceChildren(); $("#thread").append(el("article", { class: "turn" }, el("h2", {}, label), body)); latest();
  await change(patch, false);
  if (state.data === before) body.replaceChildren(el("p", {}, "That search did not run. Try again."));
  else if (!state.data.studies.length) body.replaceChildren(el("p", {}, "No trial matches all of that."));
  else try {
    const a = await post("api/answer", { question: label, view: state.view, session: state.session, history: state.history.slice(-4) });
    state.session = a.session || state.session; state.history.push({ question: label, answer: (a.text || "").slice(0, 900) });
    body.replaceChildren(...written(a), see(state.data));
  } catch (e) { body.replaceChildren(el("p", { class: "small" }, `No written answer: ${e.message}`), see(state.data)); }
  latest(); remember();
  state.busy = false; document.querySelectorAll(".ask button").forEach(b => b.disabled = false);
}

/* Filters */
async function change(patch, navigate = true) {
  const view = { ...state.view, ...patch };
  for (const k of Object.keys(view)) if (view[k] == null || view[k] === "") delete view[k];
  if (!view.city) { delete view.city_country; delete view.within_km; }
  $("#results").style.opacity = .5;
  try { show(await post("api/search", { view }), navigate); } catch (e) { filters(); $("#results").prepend(el("p", { class: "count", role: "alert" }, e.message.replace("the plan has no filter, so it would match every study", "Add a filter before searching"))); }
  $("#results").style.opacity = 1;
}
function filters() {
  const v = state.view, box = $("#filters"); box.replaceChildren();
  const clear = keys => el("button", { "aria-label": "Remove", onclick: () => change(Object.fromEntries(keys.map(k => [k, null]))) }, "×");
  const text = (label, key, drop = [key], convert = x => x) => {
    if (v[key] == null) return;
    const input = el("input", { value: v[key], "aria-label": label, onchange: () => change(Object.fromEntries([...drop.map(k => [k, null]), [key, convert(input.value.trim())]])) });
    input.style.setProperty("--w", `${String(v[key]).length + 1}ch`);
    box.append(el("div", { class: "f set" }, el("span", {}, label), input, clear(drop)));
  };
  const pick = (label, key, options, wrap = x => x) => {
    const now = [v[key] ?? ""].flat().join(), known = now in options || !now;
    const select = el("select", { "aria-label": label, onchange: () => change({ [key]: select.value ? wrap(select.value) : null }) }, key === "within_km" ? null : el("option", { value: "" }, label), known ? null : el("option", { value: now }, now.split(",").map(x => options[x] || x).join(", ")), Object.entries(options).map(([k, t]) => el("option", { value: k }, t)));
    select.value = now; box.append(el("div", { class: `f nox${now ? " set" : ""}` }, select));
  };
  text("Condition", "condition"); text("Treatment", "intervention"); text("Mentions", "words"); text("Sponsor", "sponsor"); text("Country", "country");
  text("Near", "city", ["city", "city_country"]);
  if (v.city) pick("Distance", "within_km", Object.fromEntries([...new Set([50, 100, 200, 300, 500, 1000, v.within_km])].sort((a, b) => a - b).map(k => [k, `within ${k} km`])), Number);
  text("Age", "age", ["age"], x => x === "" ? null : Number(x));
  pick("Any status", "status", STATUS, x => [x]); pick("Any phase", "phase", PHASES, x => [x]); pick("Any kind of treatment", "treatment_type", KINDS);
  const dates = [v.start_from && `from ${v.start_from}`, v.start_to && `to ${v.start_to}`].filter(Boolean).join(" ");
  if (dates) box.append(el("div", { class: "f set" }, el("span", {}, "Started"), dates, clear(["start_from", "start_to"])));
  if (v.study_type) box.append(el("div", { class: "f set" }, v.study_type.toLowerCase().replace("_", " "), clear(["study_type"])));
}

/* Results */
function show(data, navigate = true) {
  state.view = data.view; state.data = data; state.shown = 20;
  document.querySelectorAll(".turn .cite").forEach(c => c.textContent = number(c.dataset.id) || c.dataset.id);  // the list changed, so the numbers do too
  filters(); list(); draw(); $("#found").scrollTop = 0;
  $("#suggest").replaceChildren(); $("#cover").replaceChildren(); state.cover = data.total > 30 ? cover(data) : null;
  if (navigate) remember();
}
async function cover(data) {  // what a broad search covers, and one question to narrow it
  let c;
  try { c = await post("api/cover", { view: data.view }); } catch { return; }
  if (state.data !== data) return;
  const bars = (title, rows, names, pick) => {
    rows = rows.filter(([k]) => names[k]); if (rows.length < 2) return null;
    const most = Math.max(...rows.map(r => r[1]));
    return el("div", { class: "bars" }, el("h3", {}, title), rows.map(([k, n]) => {
      const bar = el("i"); bar.style.width = `${n / most * 100}%`;
      return el("button", { onclick: () => change(pick(k)), title: `Show only: ${names[k]}` }, el("span", {}, names[k]), el("b", {}, bar), el("em", {}, n.toLocaleString("en-GB")));
    }));
  };
  const box = $("#cover"), suggest = $("#suggest"); suggest.replaceChildren();
  if (c.ask === "condition") suggest.append(el("div", { class: "narrow" }, el("h3", {}, "Which one are you interested in?"), el("div", { class: "options" }, c.options.map(o => el("button", { class: "pill", onclick: () => narrow(o.label, o.view) }, `${o.label} (${o.total.toLocaleString("en-GB")})`)))));
  if (c.ask === "place") {
    const input = el("input", { "aria-label": "City", placeholder: "City", maxlength: "60" });
    suggest.append(el("form", { class: "narrow", onsubmit: e => { e.preventDefault(); if (input.value.trim()) narrow(`Near ${input.value.trim()}`, { city: input.value.trim(), city_country: null, within_km: 200 }); } }, el("h3", {}, "Where are you?"), el("div", { class: "options" }, input, el("button", { class: "pill" }, "Show the nearest"))));
  }
  const charts = [data.view.treatment_type ? null : bars("What they test", c.kinds, KINDS, k => ({ treatment_type: k })), data.view.phase ? null : bars("Phase", c.phases, PHASES, k => ({ phase: [k] }))].filter(Boolean);
  if (charts.length) box.append(el("div", { class: "charts" }, charts));
  if (c.read < c.total) box.append(el("p", { class: "small" }, `Bars cover the first ${c.read.toLocaleString("en-GB")} trials.`));
}
function list() {
  const { studies, total, place, instead } = state.data, box = $("#results");
  if (!studies.length) {
    box.replaceChildren(el("p", { class: "count" }, instead.length ? "Change one thing to find some:" : "Nothing matches these filters."), el("div", { class: "options" }, instead.map(i => el("button", { class: "pill", onclick: () => change({ ...Object.fromEntries(Object.keys(state.view).map(k => [k, null])), ...i.view }) }, `${i.label} (${i.total.toLocaleString("en-GB")})`))));
    return;
  }
  const order = place ? "nearest open site first" : state.view.condition || state.view.intervention || state.view.words ? "best match first" : "largest first";
  box.replaceChildren(el("p", { class: "count" }, `${total.toLocaleString("en-GB")} ${total === 1 ? "trial" : "trials"}, ${order}${total > studies.length ? `. The first ${studies.length} are here` : ""}`),
    ...studies.slice(0, state.shown).map((s, i) => el("button", { class: "card", "data-id": s.nct_id, onclick: () => open(s.nct_id), onmouseenter: () => highlight(s.nct_id), onmouseleave: () => highlight() },
      el("span", { class: "cite" }, String(i + 1)), el("h3", {}, s.title), el("div", { class: "near" }, where(s)),
      el("div", { class: "small" }, [ages(s), phase(s), s.treatments[0]?.length < 50 ? s.treatments[0] : null, STATUS[s.status] || s.status].filter(Boolean).map(t => el("span", {}, t))))));
  if (studies.length > state.shown) box.append(el("button", { class: "more", onclick: () => { state.shown += 20; list(); } }, "Show more"));
}

/* Study panel */
async function open(id, navigate = true) {
  if (navigate) remember("push", id);
  const request = ++state.request, panel = $("#panel"); state.panel = id; state.focus = document.activeElement; panel.hidden = false; panel.scrollTop = 0; highlight(id);
  const close = el("button", { class: "close", onclick: () => closePanel(true) }, "Close");
  panel.replaceChildren(close, el("p", { class: "wait" }, "Loading the record")); close.focus();
  try {
    const reply = await fetch(`api/study/${id}`), s = await reply.json();
    if (request !== state.request || state.panel !== id) return;
    if (!reply.ok) throw new Error(s.message);
    const at = state.data?.place, far = x => at && x.geoPoint ? Math.hypot(x.geoPoint.lat - at.lat, (x.geoPoint.lon - at.lon) * Math.cos(at.lat * Math.PI / 180)) : 1e9;
    const sites = [...s.sites].sort((a, b) => far(a) - far(b)), line = x => el("li", {}, [x.facility, x.city, x.country].filter(Boolean).join(", "));
    panel.replaceChildren(...[close, el("p", { class: "small" }, `${STATUS[s.status] || s.status} · ${ages(s)}`), el("h2", {}, s.title),
      el("div", { class: "acts" }, el("button", { onclick: e => involve(id, e.target) }, "What would it involve?"), el("a", { href: s.url, target: "_blank", rel: "noopener" }, "Official record")), el("div", { id: "involve", "aria-live": "polite" }),
      el("h3", {}, "Summary"), el("p", { class: "text" }, s.summary),
      s.interventions.length ? [el("h3", {}, "What is tested"), el("ul", {}, s.interventions.map(i => el("li", {}, i.name)))] : null,
      s.criteria ? [el("h3", {}, "Who can take part"), el("details", {}, el("summary", {}, "Read the full criteria"), el("p", { class: "text" }, s.criteria))] : null,
      sites.length ? [el("h3", {}, at ? `Sites, nearest to ${at.city} first` : "Sites"), el("ul", {}, sites.slice(0, 6).map(line)), sites.length > 6 ? el("details", {}, el("summary", {}, `All ${sites.length} sites`), el("ul", {}, sites.slice(6).map(line))) : null] : null].flat().filter(Boolean));
  } catch (e) { if (request === state.request && state.panel === id) panel.replaceChildren(close, el("p", {}, e.message)); }
}
async function involve(id, button) {  // the answer stays with the trial, so the search results do not move
  const box = $("#involve"); button.disabled = true;
  box.replaceChildren(el("p", { class: "wait" }, "Reading the record"));
  try {
    const a = await post("api/answer", { question: `What would taking part in ${id} involve?`, view: state.view, nct_id: id });
    if (!a.text) throw new Error("the model did not give a usable answer. Try again.");
    box.replaceChildren(...written(a, id, true));
  } catch (e) { box.replaceChildren(el("p", { class: "small" }, `No written answer: ${e.message}`)); button.disabled = false; }
}
function closePanel(navigate = false) {
  const was = state.panel; state.panel = null; state.request++; $("#panel").hidden = true; highlight();
  if (navigate && was) { focusAfterBack = state.focus?.dataset.id || null; history.back(); }
  else if (state.focus?.isConnected) state.focus.focus();
}

/* Map */
const map = new maplibregl.Map({ container: "map", style: "map.json", center: [5, 35], zoom: 1.3, attributionControl: { compact: true } });
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
let ready = false;
const circle = (at, km) => ({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [Array.from({ length: 65 }, (_, i) => { const a = i / 32 * Math.PI; return [at.lon + km / (111.3 * Math.cos(at.lat * Math.PI / 180)) * Math.cos(a), at.lat + km / 111.3 * Math.sin(a)]; })] } });
const none = { type: "FeatureCollection", features: [] };
map.on("style.load", () => {
  map.addSource("area", { type: "geojson", data: none }); map.addSource("sites", { type: "geojson", data: none });
  map.addLayer({ id: "area", type: "fill", source: "area", paint: { "fill-color": "#1557e6", "fill-opacity": .07, "fill-outline-color": "#1557e6" } });
  map.addLayer({ id: "sites", type: "circle", source: "sites", paint: { "circle-color": "#1557e6", "circle-radius": 5, "circle-opacity": .75, "circle-stroke-width": 1.5, "circle-stroke-color": "#fff" } });
  map.addLayer({ id: "chosen", type: "circle", source: "sites", filter: ["==", ["get", "id"], ""], paint: { "circle-color": "#e6245c", "circle-radius": 7, "circle-stroke-width": 2, "circle-stroke-color": "#fff" } });
  map.on("click", "sites", e => open(e.features[0].properties.id));
  map.on("mouseenter", "sites", () => map.getCanvas().style.cursor = "pointer"); map.on("mouseleave", "sites", () => map.getCanvas().style.cursor = "");
  ready = true; if (state.data) draw();
});
function draw() {
  map.resize();  // the map starts inside a hidden section, so it has no size until the first result
  state.pins.forEach(p => p.remove()); state.pins = [];
  const { studies, place } = state.data;
  $("#legend").textContent = studies.length ? (place ? "Numbers match the list. Dots are other sites" : "Each dot is a study site") : "";
  if (ready) {
    map.getSource("sites").setData({ type: "FeatureCollection", features: studies.flatMap(s => sitesHere(s).map(x => ({ type: "Feature", properties: { id: s.nct_id }, geometry: { type: "Point", coordinates: [x[0], x[1]] } }))) });
    map.getSource("area").setData(place ? circle(place, state.view.within_km) : none);
  }
  const bounds = new maplibregl.LngLatBounds();
  if (place) {
    state.pins.push(new maplibregl.Marker({ element: el("div", { class: "home", title: place.city }) }).setLngLat([place.lon, place.lat]).addTo(map));
    const spots = new Map();
    studies.slice(0, 10).forEach((s, i) => { if (s.near) { const k = `${s.near.lon},${s.near.lat}`; spots.set(k, [...(spots.get(k) || []), [i + 1, s.nct_id]]); } });
    for (const [k, on] of spots) {
      const at = k.split(",").map(Number), ids = on.map(x => x[1]);
      state.pins.push(new maplibregl.Marker({ element: el("button", { class: "pin", "data-ids": ids.join(" "), title: "Open", onclick: () => open(ids[0]) }, on.map(x => x[0]).join(", ")), offset: [0, -20] }).setLngLat(at).addTo(map));
      bounds.extend(at);
    }
    bounds.extend([place.lon, place.lat]);
  } else studies.forEach(s => sitesHere(s).forEach(x => bounds.extend([x[0], x[1]])));
  if (!bounds.isEmpty()) map.fitBounds(bounds, { padding: 70, maxZoom: 9, duration: 700 });
}
function highlight(id) {
  if (ready) map.setFilter("chosen", ["==", ["get", "id"], id || ""]);
  document.querySelectorAll("[data-id]").forEach(n => n.classList.toggle("on", !!id && n.dataset.id === id));
  document.querySelectorAll(".pin").forEach(n => n.classList.toggle("on", !!id && n.dataset.ids.split(" ").includes(id)));
}

/* Start */
document.querySelectorAll("#tabs button").forEach(b => b.onclick = () => tab(b.dataset.tab)); tab("chat");
document.querySelectorAll(".ask").forEach(f => f.onsubmit = e => { e.preventDefault(); const input = f.querySelector("input"), text = input.value.trim(); if (text.length > 2 && !state.busy) { input.value = ""; ask(text); } });
$("#examples").append(...EXAMPLES.map(t => el("button", { class: "pill", onclick: () => ask(t) }, t)));
document.addEventListener("keydown", e => { if (e.key === "Escape" && state.panel) closePanel(true); });
addEventListener("popstate", async e => {
  const stored = e.state?.key && (saved.get(e.state.key) || JSON.parse(sessionStorage.getItem("trial-desk:" + e.state.key) || "null"));
  if (stored) restore(stored); else restore({ view: null, data: null, history: [], last: null, shown: 20, thread: "" });
  if (e.state?.panel) await open(e.state.panel, false);
  else if (focusAfterBack) { document.querySelector(`[data-id="${focusAfterBack}"]`)?.focus(); focusAfterBack = null; }
});
(async function start() {
  const stored = history.state?.key && (saved.get(history.state.key) || JSON.parse(sessionStorage.getItem("trial-desk:" + history.state.key) || "null"));
  if (stored) { restore(stored); if (history.state.panel) await open(history.state.panel, false); return; }
  if (location.hash.length > 1) try {
    state.view = JSON.parse(decodeURIComponent(location.hash.slice(1))); document.body.classList.remove("start"); await change({}, false); remember("replace");
  } catch { restore({ view: null, data: null, history: [], thread: "" }); remember("replace"); }
  else remember("replace");
})();
