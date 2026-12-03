/* ScholarSearch interface. Plain JavaScript, no build step.
   Rule: text from the index is only ever inserted as text nodes (never as HTML). */
"use strict";

const SERIES = ["#1b365d", "#8c2d3a", "#2f7f86", "#b7791f", "#5b6676", "#6b4e8a", "#6b7f3a", "#8a5a44"];
const ARXIV = "https://arxiv.org/";
const MODES = ["keyword", "vector", "hybrid"];
const EXAMPLES = [
  { kind: "Exact term", text: "BERT", mode: "keyword" },
  { kind: "Plain language", text: "making neural networks small enough to run on phones", mode: "vector" },
  { kind: "Mixed", text: "LLM hallucination detection", mode: "hybrid" },
];

const state = {
  q: "", mode: "keyword", page: 1, view: "results", trendBy: "groups",
  groups: new Set(), categories: new Set(), authors: new Set(), yearFrom: "", yearTo: "", embedded: false,
  options: { groups: [], categories: [] },
  facets: null, response: null, openSection: "groups",
  warmed: new Set(), // modes that have answered once (the embedding model is loaded)
};

const $ = (id) => document.getElementById(id);

/* ---------------------------------------------------------------- DOM helpers */
function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key in el && !key.startsWith("aria")) el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child !== null && child !== undefined && child !== false) el.append(child);
  }
  return el;
}

function svg(tag, attrs, ...children) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  el.append(...children);
  return el;
}

const fmt = (n) => Number(n).toLocaleString("en-US");

/** The search marks matches with <em>…</em>. Rebuild them as <mark> elements; everything else stays text. */
function highlighted(snippet) {
  const out = [];
  let marked = false;
  for (const part of snippet.split(/(<em>|<\/em>)/)) {
    if (part === "<em>") marked = true;
    else if (part === "</em>") marked = false;
    else if (part) out.push(marked ? h("mark", null, part) : document.createTextNode(part));
  }
  return out;
}

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, 2200);
}

/* ---------------------------------------------------------------- requests */
const controllers = {};
const pending = new Set();

async function getJSON(channel, url) {
  controllers[channel]?.abort(); // a newer request on the same channel replaces the older one
  const controller = new AbortController();
  controllers[channel] = controller;
  if (channel !== "suggest") { pending.add(channel); $("progress").hidden = false; }
  try {
    const response = await fetch(url, { signal: controller.signal, headers: { Accept: "application/json" } });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.message || `Request failed (${response.status})`);
    return body;
  } finally {
    if (controllers[channel] === controller) {
      pending.delete(channel);
      if (!pending.size) $("progress").hidden = true;
    }
  }
}

function filterParams(params = new URLSearchParams()) {
  for (const g of state.groups) params.append("group", g);
  for (const c of state.categories) params.append("category", c);
  for (const a of state.authors) params.append("author", a);
  if (state.yearFrom) params.set("year_from", state.yearFrom);
  if (state.yearTo) params.set("year_to", state.yearTo);
  if (state.embedded) params.set("only_embedded", "1");
  return params;
}

const filterCount = () => state.groups.size + state.categories.size + state.authors.size
  + (state.yearFrom || state.yearTo ? 1 : 0) + (state.embedded ? 1 : 0);

/* ---------------------------------------------------------------- URL: every search can be shared and Back works */
function writeURL(replace) {
  const params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.mode !== "keyword") params.set("mode", state.mode);
  if (state.page > 1) params.set("page", state.page);
  if (state.view !== "results") params.set("view", state.view);
  filterParams(params);
  const url = params.toString() ? `?${params}` : location.pathname;
  history[replace ? "replaceState" : "pushState"](null, "", url);
}

function readURL() {
  const p = new URLSearchParams(location.search);
  state.q = (p.get("q") || "").slice(0, 500);
  state.mode = MODES.includes(p.get("mode")) ? p.get("mode") : "keyword";
  state.page = Math.min(10, Math.max(1, parseInt(p.get("page"), 10) || 1));
  state.view = p.get("view") === "trends" ? "trends" : "results";
  state.groups = new Set(p.getAll("group"));
  state.categories = new Set(p.getAll("category"));
  state.authors = new Set(p.getAll("author"));
  state.yearFrom = p.get("year_from") || "";
  state.yearTo = p.get("year_to") || "";
  state.embedded = p.get("only_embedded") === "1";
}

/* ---------------------------------------------------------------- actions */
function submit(q, mode) {
  state.q = q.trim();
  if (mode) state.mode = mode;
  state.page = 1;
  state.view = "results";
  state.facets = null;
  writeURL(false);
  refresh();
}

function filtersChanged() {
  state.page = 1;
  writeURL(false);
  refresh();
}

function goToPage(page) {
  state.page = page;
  writeURL(false);
  runSearch();
}

function setView(view) {
  state.view = view;
  writeURL(false);
  renderChrome();
  if (view === "trends") runTrends();
  else renderPager();
}

function clearFilters() {
  state.groups.clear(); state.categories.clear(); state.authors.clear();
  state.yearFrom = state.yearTo = ""; state.embedded = false;
  filtersChanged();
}

function toggle(set, value) {
  if (set.has(value)) set.delete(value); else set.add(value);
  filtersChanged();
}

function refresh() {
  renderChrome();
  renderFilters();
  runSearch();
  if (state.view === "trends") runTrends();
}

/* ---------------------------------------------------------------- search */
async function runSearch() {
  const box = $("results");
  closeSuggestions();
  if (!state.q) {
    controllers.search?.abort();
    state.response = null; state.facets = null;
    box.replaceChildren(welcome());
    $("summary").textContent = "";
    renderPager(); renderFilters();
    return;
  }
  const mode = state.mode;
  showSkeletons(box);
  $("content").scrollTop = 0;
  $("summary").textContent = "Searching…";
  $("pager").classList.add("busy");
  for (const b of $("pager").querySelectorAll("button")) b.disabled = true;
  const slow = mode !== "keyword" && !state.warmed.has(mode) && setTimeout(() => {
    box.prepend(h("div", { class: "notice", role: "status" }, h("span", { class: "spinner" }),
      "Loading the language model. This happens once, on the first vector or hybrid search, and can take a minute."));
  }, 2500);

  const params = filterParams(new URLSearchParams({ q: state.q, mode, page: state.page }));
  try {
    const data = await getJSON("search", `/api/search?${params}`);
    state.response = data;
    if (data.facets) state.facets = data.facets; else if (mode === "vector") state.facets = null;
    state.warmed.add(mode);
    if (mode === "hybrid") state.warmed.add("vector"); else if (mode === "vector") state.warmed.add("hybrid");
    renderResults(data);
  } catch (error) {
    if (error.name === "AbortError") return;
    state.response = null;
    $("summary").textContent = "";
    box.replaceChildren(h("div", { class: "state" },
      h("h2", null, "The search did not complete"),
      h("p", null, error.message),
      h("button", { class: "btn btn-primary", type: "button", onclick: runSearch }, "Try again")));
  } finally {
    clearTimeout(slow);
  }
  renderPager();
  renderFilters();
}

function showSkeletons(box) {
  const bones = () => h("li", { class: "skeleton" }, h("div", { class: "bone title" }), h("div", { class: "bone short" }),
    h("div", { class: "bone" }), h("div", { class: "bone mid" }));
  box.replaceChildren(h("ul", { class: "list", "aria-busy": "true", "aria-label": "Loading results" }, bones(), bones(), bones(), bones()));
}

function welcome() {
  return h("div", { class: "state" },
    h("h1", null, "Search the arXiv literature"),
    h("p", null, "Find papers by the words they use, by what they mean, or both. Refine with the filters, and follow any result to related work."),
    h("div", { class: "examples" }, EXAMPLES.map((ex) =>
      h("button", { class: "example", type: "button", onclick: () => { $("q").value = ex.text; submit(ex.text, ex.mode); } },
        h("span", { class: "eyebrow" }, ex.kind), h("span", { class: "text" }, ex.text),
        h("span", { class: "mode-note" }, `Runs in ${ex.mode} mode`)))));
}

function renderResults(data) {
  const box = $("results");
  const summary = $("summary");
  const first = (data.page - 1) * data.per_page + 1;
  summary.replaceChildren(h("strong", null, data.total_label),
    data.hits.length ? ` · showing ${first}–${first + data.hits.length - 1}` : "", ` · ${fmt(data.took_ms)} ms`);
  if (!data.hits.length) {
    box.replaceChildren(h("div", { class: "state" },
      h("h2", null, "No papers found"),
      h("p", null, filterCount() ? "Nothing matches this query with these filters." : "Try other words, or the vector mode, which matches meaning rather than spelling."),
      filterCount() ? h("button", { class: "btn btn-primary", type: "button", onclick: clearFilters }, "Clear filters") : null));
    return;
  }
  box.replaceChildren(h("ol", { class: "list", start: first }, data.hits.map((hit, i) => paperCard(hit, first + i))));
}

function authorLine(names) {
  const line = h("p", { class: "authors" });
  const short = names.slice(0, 8).join(", ");
  line.append(short);
  if (names.length > 8) {
    const more = h("button", { class: "btn-link btn", type: "button" }, `+${names.length - 8} more`);
    more.addEventListener("click", () => { line.replaceChildren(names.join(", ")); });
    line.append(more);
  }
  return line;
}

function paperCard(hit, rank) {
  const id = hit.arxiv_id;
  const card = h("li", { class: "paper" });
  const related = h("button", { class: "btn btn-small", type: "button", onclick: () => openRelated(hit, card, related) }, "Related papers");
  card.append(h("div", { class: "rank", "aria-hidden": "true" }, String(rank)), h("div", null,
    h("h3", null, h("a", { href: `${ARXIV}abs/${encodeURI(id)}`, target: "_blank", rel: "noopener noreferrer" }, hit.title)),
    hit.authors.length ? authorLine(hit.authors) : null,
    h("div", { class: "meta" },
      h("button", { class: "tag", type: "button", title: `Filter by ${hit.primary_category}`, onclick: () => { state.categories.add(hit.primary_category); filtersChanged(); } }, hit.primary_category),
      h("span", null, String(hit.year)), h("span", null, `arXiv:${id}`)),
    hit.snippet ? h("p", { class: "snippet" }, highlighted(hit.snippet)) : null,
    h("div", { class: "actions" }, related,
      h("a", { class: "btn btn-small", href: `${ARXIV}pdf/${encodeURI(id)}`, target: "_blank", rel: "noopener noreferrer" }, "PDF"),
      h("button", { class: "btn btn-small", type: "button", onclick: () => copy(id) }, "Copy ID"))));
  return card;
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(`Copied ${text}`); }
  catch { toast("Copying is blocked in this browser"); }
}

/* ---------------------------------------------------------------- pagination */
function pageList(current, total) {
  const wanted = new Set([1, total, current - 1, current, current + 1]);
  const pages = [...wanted].filter((p) => p >= 1 && p <= total).sort((a, b) => a - b);
  const out = [];
  pages.forEach((p, i) => { if (i && p - pages[i - 1] > 1) out.push("…"); out.push(p); });
  return out;
}

function renderPager() {
  const pager = $("pager");
  const data = state.response;
  pager.classList.remove("busy");
  if (state.view !== "results" || !data || !data.hits.length || (data.page === 1 && !data.has_next)) { pager.hidden = true; return; }
  pager.hidden = false;
  const button = (label, page, extra = {}) => h("button", { class: "btn btn-small", type: "button", onclick: () => goToPage(page), ...extra }, label);
  const items = [button("← Previous", data.page - 1, { disabled: data.page === 1 })];
  for (const p of pageList(data.page, data.total_pages)) {
    items.push(p === "…" ? h("span", { "aria-hidden": "true" }, "…")
      : button(String(p), p, { class: "btn btn-small page-number", "aria-current": p === data.page ? "page" : null, "aria-label": `Page ${p}` }));
  }
  if (!data.pages_exact) items.push(h("span", { "aria-hidden": "true" }, "…"));
  items.push(button("Next →", data.page + 1, { disabled: !data.has_next }));
  if (data.page === data.total_pages && data.total > data.max_results && data.mode === "keyword") {
    items.push(h("span", { class: "position" }, `Showing the top ${data.max_results}. Refine the search to see others.`));
  }
  pager.replaceChildren(...items);
}

/* ---------------------------------------------------------------- header, toolbar, chips */
function renderChrome() {
  if (document.activeElement !== $("q")) $("q").value = state.q;
  for (const b of $("modes").children) {
    const on = b.dataset.mode === state.mode;
    b.setAttribute("aria-checked", on);
    b.tabIndex = on ? 0 : -1;
  }
  for (const view of ["results", "trends"]) {
    $(`tab-${view}`).setAttribute("aria-selected", state.view === view);
    $(view).hidden = state.view !== view;
  }
  $("summary").hidden = state.view !== "results";
  if (state.view !== "results") $("pager").hidden = true;
  $("only-embedded").checked = state.embedded;
  const count = filterCount();
  $("filter-count").hidden = !count;
  $("filter-count").textContent = count;
  $("clear-filters").disabled = !count;
  document.title = state.q ? `${state.q} — ScholarSearch` : "ScholarSearch — arXiv literature search";

  const chips = [];
  const chip = (label, remove) => h("span", { class: "chip" }, label,
    h("button", { type: "button", "aria-label": `Remove filter ${label}`, onclick: remove }, "×"));
  for (const g of state.groups) chips.push(chip(groupName(g), () => toggle(state.groups, g)));
  for (const c of state.categories) chips.push(chip(c, () => toggle(state.categories, c)));
  for (const a of state.authors) chips.push(chip(a, () => toggle(state.authors, a)));
  if (state.yearFrom || state.yearTo) {
    const label = state.yearFrom === state.yearTo ? state.yearFrom : `${state.yearFrom || "…"}–${state.yearTo || "…"}`;
    chips.push(chip(label, () => { state.yearFrom = state.yearTo = ""; filtersChanged(); }));
  }
  if (state.embedded) chips.push(chip("With embeddings", () => { state.embedded = false; filtersChanged(); }));
  $("chips").replaceChildren(...chips);
}

/* ---------------------------------------------------------------- filter panel: one section open at a time, so it fits the window */
const groupName = (code) => state.options.groups.find((g) => g.code === code)?.name || code;
const counts = (facet) => new Map((state.facets?.[facet] || []).map((f) => [f.key, f.count]));

function checklist(values, selected, countMap, labelFor) {
  const max = Math.max(1, ...values.map((v) => countMap.get(v) || 0));
  return h("ul", { class: "options" }, values.map((value) => {
    const n = countMap.get(value);
    const input = h("input", { type: "checkbox", checked: selected.has(value), onchange: () => toggle(selected, value) });
    input.dataset.key = value;
    const bar = n ? h("span", { class: "bar" }) : null;
    if (bar) bar.style.width = `${Math.max(3, Math.round((n / max) * 70))}%`;
    return h("li", { class: "option" }, h("label", { title: labelFor(value) }, input,
      h("span", { class: "name" }, labelFor(value)), n !== undefined ? h("span", { class: "count" }, fmt(n)) : null, bar));
  }));
}

function countsNote() {
  if (!state.q) return "Counts appear after a search.";
  if (state.mode === "vector") return "Counts are available in keyword and hybrid mode.";
  if (state.mode === "hybrid") return "Counts cover all keyword matches.";
  return "Counts cover all matches.";
}

function groupsPanel() {
  const countMap = counts("groups");
  const codes = state.options.groups.map((g) => g.code);
  if (countMap.size) codes.sort((a, b) => (countMap.get(b) || 0) - (countMap.get(a) || 0));
  return [h("p", { class: "section-note" }, countsNote()), checklist(codes, state.groups, countMap, groupName)];
}

function categoriesPanel() {
  const countMap = counts("primary_category");
  const all = [...new Set([...state.categories, ...countMap.keys(), ...state.options.categories])];
  const list = h("div", { class: "section-panel", style: null });
  list.style.padding = "0";
  const find = h("input", { class: "field", type: "search", placeholder: "Find a category, e.g. cs.CL", "aria-label": "Find a category" });
  const draw = () => {
    const needle = find.value.trim().toLowerCase();
    const shown = all.filter((c) => c.toLowerCase().includes(needle));
    const extra = [];
    const typed = find.value.trim();
    if (/^[A-Za-z][A-Za-z-]*\.[A-Za-z-]+$/.test(typed) && !all.some((c) => c.toLowerCase() === needle)) {
      extra.push(h("button", { class: "btn btn-small", type: "button", onclick: () => { state.categories.add(typed); filtersChanged(); } }, `Filter by ${typed}`));
    }
    list.replaceChildren(shown.length ? checklist(shown, state.categories, countMap, (c) => c) : h("p", { class: "section-note" }, "No listed category matches."), ...extra);
  };
  find.addEventListener("input", draw);
  draw();
  return [find, list];
}

function yearPanel() {
  const from = h("input", { class: "field", type: "number", min: 1900, max: 2100, id: "year-from", value: state.yearFrom, placeholder: "Any" });
  const to = h("input", { class: "field", type: "number", min: 1900, max: 2100, id: "year-to", value: state.yearTo, placeholder: "Any" });
  const apply = (event) => {
    event.preventDefault();
    const a = from.value.trim(), b = to.value.trim();
    if (a && b && Number(a) > Number(b)) { toast("“From” is after “To”"); return; }
    state.yearFrom = a; state.yearTo = b; filtersChanged();
  };
  const form = h("form", { class: "year-row", onsubmit: apply },
    h("div", null, h("label", { for: "year-from" }, "From"), from),
    h("div", null, h("label", { for: "year-to" }, "To"), to),
    h("button", { class: "btn", type: "submit" }, "Apply"));
  const parts = [form];
  const years = (state.facets?.year || []).map((f) => ({ year: Number(f.key), count: f.count })).slice(-30);
  if (years.length) {
    const max = Math.max(...years.map((y) => y.count));
    parts.push(h("div", { class: "histogram", role: "group", "aria-label": "Matches per year; choose a bar to filter" }, years.map(({ year, count }) => {
      const on = String(year) === state.yearFrom && String(year) === state.yearTo;
      const bar = h("span");
      bar.style.height = `${Math.max(3, (count / max) * 100)}%`;
      return h("button", { type: "button", class: on ? "on" : "", title: `${year}: ${fmt(count)}`, "aria-label": `${year}, ${fmt(count)} matches`,
        onclick: () => { state.yearFrom = state.yearTo = on ? "" : String(year); filtersChanged(); } }, bar);
    })), h("div", { class: "histogram-axis" }, h("span", null, String(years[0].year)), h("span", null, String(years.at(-1).year))));
  } else {
    parts.push(h("p", { class: "section-note" }, countsNote()));
  }
  return parts;
}

function authorsPanel() {
  const countMap = counts("authors");
  const all = [...new Set([...state.authors, ...countMap.keys()])];
  const input = h("input", { class: "field", type: "text", placeholder: "Add an author’s full name", "aria-label": "Add an author" });
  const form = h("form", { onsubmit: (event) => { event.preventDefault(); const name = input.value.trim(); if (name) { state.authors.add(name); filtersChanged(); } } }, input);
  return [form, all.length ? checklist(all, state.authors, countMap, (a) => a)
    : h("p", { class: "section-note" }, "Type a name and press Enter. Frequent authors are listed after a keyword search.")];
}

const SECTIONS = [
  { id: "groups", label: "Field", build: groupsPanel, selected: () => state.groups.size },
  { id: "categories", label: "Category", build: categoriesPanel, selected: () => state.categories.size },
  { id: "year", label: "Year", build: yearPanel, selected: () => (state.yearFrom || state.yearTo ? 1 : 0) },
  { id: "authors", label: "Authors", build: authorsPanel, selected: () => state.authors.size },
];

function renderFilters() {
  const host = $("filter-sections");
  const focused = host.contains(document.activeElement) ? { section: document.activeElement.closest(".section")?.dataset.id, key: document.activeElement.dataset.key } : null;
  const scrolled = host.querySelector(".section.open .options")?.scrollTop || 0;
  host.replaceChildren(...SECTIONS.map((section) => {
    const open = state.openSection === section.id;
    const n = section.selected();
    const head = h("button", { class: "section-head", type: "button", "aria-expanded": String(open), "aria-controls": `panel-${section.id}`,
      onclick: () => { state.openSection = open ? null : section.id; renderFilters(); $("filter-sections").querySelector(`[data-id="${section.id}"] .section-head`)?.focus(); } },
      h("span", { class: "label" }, section.label), n ? h("span", { class: "badge" }, String(n)) : null,
      svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: "m6 9 6 6 6-6" })));
    const wrap = h("div", { class: `section${open ? " open" : ""}` }, head, open ? h("div", { class: "section-panel", id: `panel-${section.id}` }, section.build()) : null);
    wrap.dataset.id = section.id;
    return wrap;
  }));
  const list = host.querySelector(".section.open .options");
  if (list) list.scrollTop = scrolled;
  if (focused?.key) [...host.querySelectorAll(`[data-id="${focused.section}"] input`)].find((i) => i.dataset.key === focused.key)?.focus();
}

/* ---------------------------------------------------------------- autocomplete (as you type) */
let suggestions = [], active = -1, debounce = 0;

function closeSuggestions() {
  clearTimeout(debounce);
  controllers.suggest?.abort();
  $("suggestions").hidden = true;
  $("q").setAttribute("aria-expanded", "false");
  $("q").removeAttribute("aria-activedescendant");
  active = -1;
}

function drawSuggestions() {
  const list = $("suggestions");
  if (!suggestions.length) { closeSuggestions(); return; }
  list.replaceChildren(...suggestions.map((s, i) => h("li", { role: "option", id: `sg-${i}`, "aria-selected": String(i === active),
    onmousedown: (event) => { event.preventDefault(); choose(i); } }, h("span", null, s.title), h("span", { class: "year" }, s.year ? String(s.year) : ""))),
    h("li", { class: "hint", "aria-hidden": "true" }, "↑ ↓ to move · Enter to search · Esc to close"));
  list.hidden = false;
  $("q").setAttribute("aria-expanded", "true");
  if (active >= 0) $("q").setAttribute("aria-activedescendant", `sg-${active}`);
}

function choose(i) {
  const title = suggestions[i].title;
  $("q").value = title;
  submit(title);
}

function onType() {
  clearTimeout(debounce);
  const text = $("q").value.trim();
  if (text.length < 2) { suggestions = []; closeSuggestions(); return; }
  debounce = setTimeout(async () => {
    try {
      const data = await getJSON("suggest", `/api/suggest?${filterParams(new URLSearchParams({ q: text }))}`);
      if ($("q").value.trim() !== text || document.activeElement !== $("q")) return;
      suggestions = data.suggestions; active = -1; drawSuggestions();
    } catch { /* suggestions are optional */ }
  }, 180);
}

function onSearchKey(event) {
  const open = !$("suggestions").hidden;
  if (event.key === "Escape") { closeSuggestions(); return; }
  if (!open) return;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const step = event.key === "ArrowDown" ? 1 : -1;
    active = (active + step + suggestions.length + 1) % (suggestions.length + 1);
    if (active === suggestions.length) active = -1;
    drawSuggestions();
    if (active < 0) $("q").removeAttribute("aria-activedescendant");
  } else if (event.key === "Enter" && active >= 0) {
    event.preventDefault();
    choose(active);
  }
}

/* ---------------------------------------------------------------- drawers */
let returnFocus = null;

function openFilters() { $("filters").classList.add("open"); $("scrim").hidden = false; $("open-filters").setAttribute("aria-expanded", "true"); $("close-filters").focus(); }
function closeFilters() { if (!$("filters").classList.contains("open")) return; $("filters").classList.remove("open"); $("open-filters").setAttribute("aria-expanded", "false"); if (!$("drawer").classList.contains("open")) $("scrim").hidden = true; $("open-filters").focus(); }

function closeDrawer() {
  if (!$("drawer").classList.contains("open")) return;
  controllers.related?.abort();
  $("drawer").classList.remove("open");
  $("drawer").setAttribute("aria-hidden", "true");
  $("scrim").hidden = true;
  document.querySelector(".paper.active")?.classList.remove("active");
  returnFocus?.focus();
}

/** Related papers open beside the results: the search is not run again and the reader keeps their place. */
async function openRelated(hit, card, trigger) {
  returnFocus = trigger;
  document.querySelector(".paper.active")?.classList.remove("active");
  card.classList.add("active");
  $("drawer-title").textContent = hit.title;
  const body = $("drawer-body");
  body.replaceChildren(h("div", { class: "notice", role: "status" }, h("span", { class: "spinner" }), "Finding similar papers…"));
  $("drawer").classList.add("open");
  $("drawer").setAttribute("aria-hidden", "false");
  $("scrim").hidden = false;
  $("close-drawer").focus();
  try {
    const data = await getJSON("related", `/api/related/${encodeURI(hit.arxiv_id)}`);
    body.replaceChildren(data.hits.length ? h("ul", { class: "related" }, data.hits.map((r) => h("li", null,
      h("a", { href: `${ARXIV}abs/${encodeURI(r.arxiv_id)}`, target: "_blank", rel: "noopener noreferrer" }, r.title),
      h("div", { class: "meta" }, h("span", { class: "tag" }, r.primary_category), h("span", null, String(r.year))))))
      : h("p", { class: "section-note" }, "No related papers found for this paper."));
  } catch (error) {
    if (error.name !== "AbortError") body.replaceChildren(h("p", { class: "section-note" }, error.message));
  }
}

/* ---------------------------------------------------------------- trends */
const hiddenSeries = new Set();
const TREND_LABELS = { groups: "Field", primary_category: "Category", archives: "Archive" };

async function runTrends() {
  const box = $("trends");
  const head = h("div", { class: "panel-head" },
    h("div", null, h("h2", null, "Publication trends"), h("p", { class: "section-note" }, "Papers per year across the collection, narrowed by the filters (not by the query).")),
    h("div", { class: "segmented", role: "group", "aria-label": "Break down by" }, Object.entries(TREND_LABELS).map(([value, label]) =>
      h("button", { type: "button", "aria-pressed": String(state.trendBy === value), onclick: () => { state.trendBy = value; hiddenSeries.clear(); runTrends(); } }, label))));
  const body = h("div", null, h("div", { class: "notice", role: "status" }, h("span", { class: "spinner" }), "Counting papers per year…"));
  box.replaceChildren(h("div", { class: "panel" }, head, body));
  try {
    const data = await getJSON("trends", `/api/trends?${filterParams(new URLSearchParams({ by: state.trendBy }))}`);
    drawTrends(body, data);
  } catch (error) {
    if (error.name !== "AbortError") body.replaceChildren(h("p", { class: "section-note" }, error.message));
  }
}

function drawTrends(body, data) {
  const names = Object.keys(data.series);
  if (!data.years.length || !names.length) { body.replaceChildren(h("p", { class: "section-note" }, "No papers match these filters.")); return; }
  const label = (key) => (data.by === "groups" ? groupName(key) : key);
  const color = (key) => SERIES[names.indexOf(key) % SERIES.length];
  const chart = h("div", { class: "chart" });
  const tooltip = h("div", { class: "tooltip", hidden: true });

  const draw = () => {
    const W = 860, H = 340, L = 52, R = 12, T = 10, B = 28;
    const shown = names.filter((n) => !hiddenSeries.has(n));
    const peak = Math.max(1, ...shown.flatMap((n) => data.series[n]));
    const step = [1, 1.5, 2, 2.5, 3, 4, 5, 7.5, 10].map((m) => m * 10 ** Math.floor(Math.log10(peak / 4))).find((s) => s * 4 >= peak) || peak / 4;
    const top = step * 4;
    const x = (i) => L + (i * (W - L - R)) / Math.max(1, data.years.length - 1);
    const y = (v) => T + (1 - v / top) * (H - T - B);
    const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Papers per year by ${TREND_LABELS[data.by].toLowerCase()}` });
    for (let i = 0; i <= 4; i++) {
      const v = step * i;
      const text = svg("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end", class: "axis" });
      text.textContent = v >= 1000 ? `${+(v / 1000).toFixed(1)}k` : String(Math.round(v));
      root.append(svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid" }), text);
    }
    const every = Math.max(1, Math.ceil(data.years.length / 9));
    data.years.forEach((year, i) => {
      if (i % every) return;
      const text = svg("text", { x: x(i), y: H - 8, "text-anchor": "middle", class: "axis" });
      text.textContent = year;
      root.append(text);
    });
    for (const name of shown) {
      root.append(svg("path", { class: "line", stroke: color(name), d: data.series[name].map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join("") }));
    }
    const cursor = svg("line", { class: "cursor", y1: T, y2: H - B, x1: -10, x2: -10 });
    root.append(cursor);
    root.addEventListener("pointermove", (event) => {
      const box = root.getBoundingClientRect();
      const px = ((event.clientX - box.left) / box.width) * W;
      const i = Math.min(data.years.length - 1, Math.max(0, Math.round(((px - L) / (W - L - R)) * (data.years.length - 1))));
      cursor.setAttribute("x1", x(i)); cursor.setAttribute("x2", x(i));
      tooltip.replaceChildren(h("strong", null, String(data.years[i])), ...shown.map((n) => {
        const swatch = h("span", { class: "swatch" });
        swatch.style.background = color(n);
        return h("div", null, swatch, label(n), h("span", { class: "value" }, fmt(data.series[n][i])));
      }));
      tooltip.hidden = false;
      const left = (x(i) / W) * box.width;
      tooltip.style.left = `${left > box.width / 2 ? left - tooltip.offsetWidth - 14 : left + 14}px`;
      tooltip.style.top = "8px";
    });
    root.addEventListener("pointerleave", () => { tooltip.hidden = true; cursor.setAttribute("x1", -10); cursor.setAttribute("x2", -10); });
    chart.replaceChildren(root, tooltip);
  };

  const legend = h("div", { class: "legend", "aria-label": "Show or hide series" }, names.map((name) => {
    const swatch = h("span", { class: "swatch" });
    swatch.style.background = color(name);
    const button = h("button", { type: "button", "aria-pressed": String(!hiddenSeries.has(name)) }, swatch, label(name));
    button.addEventListener("click", () => {
      if (hiddenSeries.has(name)) hiddenSeries.delete(name); else hiddenSeries.add(name);
      button.setAttribute("aria-pressed", String(!hiddenSeries.has(name)));
      draw();
    });
    return button;
  }));
  const table = h("details", null, h("summary", null, "Show the numbers"), h("div", { class: "table-wrap" }, h("table", null,
    h("thead", null, h("tr", null, h("th", null, "Year"), names.map((n) => h("th", null, label(n))))),
    h("tbody", null, data.years.map((year, i) => h("tr", null, h("td", null, String(year)), names.map((n) => h("td", null, fmt(data.series[n][i]))))).reverse()))));
  draw();
  body.replaceChildren(chart, legend, table);
}

/* ---------------------------------------------------------------- start */
function start() {
  $("search-form").addEventListener("submit", (event) => { event.preventDefault(); const q = $("q").value; $("q").blur(); submit(q); });
  $("q").addEventListener("input", onType);
  $("q").addEventListener("keydown", onSearchKey);
  $("q").addEventListener("blur", closeSuggestions);
  $("modes").addEventListener("click", (event) => {
    const mode = event.target.closest("button")?.dataset.mode;
    if (!mode || mode === state.mode) return;
    state.mode = mode; state.page = 1; state.facets = null;
    writeURL(false); refresh();
  });
  $("modes").addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    const next = MODES[(MODES.indexOf(state.mode) + (event.key === "ArrowRight" ? 1 : 2)) % 3];
    const button = $("modes").querySelector(`[data-mode="${next}"]`);
    button.click(); button.focus();
  });
  for (const view of ["results", "trends"]) $(`tab-${view}`).addEventListener("click", () => setView(view));
  $("home").addEventListener("click", (event) => { event.preventDefault(); state.groups.clear(); state.categories.clear(); state.authors.clear(); state.yearFrom = state.yearTo = ""; state.embedded = false; $("q").value = ""; submit("", "keyword"); });
  $("clear-filters").addEventListener("click", clearFilters);
  $("only-embedded").addEventListener("change", (event) => { state.embedded = event.target.checked; filtersChanged(); });
  $("open-filters").addEventListener("click", openFilters);
  $("close-filters").addEventListener("click", closeFilters);
  $("close-drawer").addEventListener("click", closeDrawer);
  $("scrim").addEventListener("click", () => { closeDrawer(); closeFilters(); });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { closeDrawer(); closeFilters(); }
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
    if (event.key === "/" && !typing) { event.preventDefault(); $("q").focus(); $("q").select(); }
  });
  addEventListener("popstate", () => { readURL(); closeDrawer(); state.facets = null; refresh(); });

  readURL();
  $("q").value = state.q;
  writeURL(true);
  refresh(); // the page is usable at once; options and health arrive when they arrive

  getJSON("options", "/api/options").then((options) => { state.options = options; renderFilters(); renderChrome(); })
    .catch(() => { /* the panel still offers year, author and typed categories */ });
  fetch("/api/health").then((r) => r.json()).then((health) => {
    if (health.ok) return;
    $("banner").textContent = "The search cluster is not reachable. Start Elasticsearch, then reload this page.";
    $("banner").hidden = false;
  }).catch(() => {});
}

start();
