/* Living Evidence dashboard: search, filters, the question page and exports.
   Vanilla JS, no dependencies, no requests. The first part (LE) works on plain data and
   is tested in Node; the second part draws it. The state of the index page is its address. */
(function () {
  "use strict";

  var KINDS = ["HR", "RR", "OR", "IRR"];
  var MANY = ["population", "comparison", "outcome", "outcome_type", "ratio"];
  var SEARCHED = MANY.concat(["drug", "q"]);
  var NAMES = { population: "Population", drug: "Drug", comparison: "Comparison", outcome: "Outcome", outcome_type: "Outcome type",
    ratio: "Ratio", q: "Words", analysis: "Analysis", adjusted: "Adjustment", design: "Design", year: "Year" };
  var ANALYSES = [["", "One per study (main results)"], ["main", "Main analyses"], ["sensitivity", "Sensitivity analyses"],
    ["subgroup", "Subgroup analyses"], ["all", "All analyses"]];
  var ROLLUP = "with-tirzepatide";

  /* ---- numbers and words ---- */
  function fmt(v) {
    if (v === null || v === undefined || isNaN(v)) return "—";
    var a = Math.abs(v), places = a >= 100 ? 0 : a >= 10 ? 1 : 2;
    if (a > 0 && a < 0.01) return String(Number(v.toPrecision(2)));
    /* Half goes up, as in the papers: 1.065 is 1.07, though a float holds a little less. */
    return (Math.sign(v) * Number(Math.round(Number(a + "e" + places)) + "e-" + places)).toFixed(places);
  }
  function count(n) { return n.toLocaleString("en-US"); }
  function plural(n, one, many) { return count(n) + " " + (n === 1 ? one : many || one + "s"); }
  function normal(text) {
    return (text || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }

  /* ---- the state and its address ---- */
  function empty() {
    return { q: "", population: [], drug: "any", comparison: [], outcome: [], outcome_type: [], ratio: [], analysis: "",
      adjusted: false, design: "", year: "", single: false, noratio: false, mixed: false, sort: "" };
  }
  function values(data, key) { return key === "ratio" ? KINDS.map(function (k) { return { token: k.toLowerCase(), label: k }; }) : data.vocabulary[key] || []; }
  function fromQuery(data, query) {
    var state = empty(), given = new URLSearchParams(query || "");
    MANY.forEach(function (key) {
      var known = values(data, key).map(function (v) { return v.token; });
      (given.get(key) || "").split(",").forEach(function (token) {
        var at = known.indexOf(token);
        if (at >= 0 && state[key].indexOf(at) < 0) state[key].push(at);
      });
    });
    var drug = given.get("drug");
    if (drug && (drug === ROLLUP ? data.rollup : values(data, "drug").some(function (v) { return v.token === drug; }))) state.drug = drug;
    ["single", "noratio", "mixed", "adjusted"].forEach(function (key) { state[key] = given.get(key) === "1"; });
    if (ANALYSES.some(function (a) { return a[0] === given.get("analysis"); })) state.analysis = given.get("analysis");
    if (data.designs.some(function (d) { return d[0] === given.get("design"); })) state.design = given.get("design");
    if (/^\d{4}$/.test(given.get("year") || "")) state.year = given.get("year");
    if (given.get("sort") === "outcome") state.sort = "outcome";
    state.q = (given.get("q") || "").slice(0, 200);
    return state;
  }
  function toQuery(data, state) {
    var parts = [], put = function (key, value) { if (value) parts.push(key + "=" + encodeURIComponent(value).replace(/%2C/g, ",").replace(/%20/g, "+")); };
    put("q", state.q);
    put("population", state.population.map(function (i) { return values(data, "population")[i].token; }).join(","));
    put("drug", state.drug === "any" ? "" : state.drug);
    ["comparison", "outcome", "outcome_type", "ratio"].forEach(function (key) {
      put(key, state[key].map(function (i) { return values(data, key)[i].token; }).join(","));
    });
    ["analysis", "design", "year", "sort"].forEach(function (key) { put(key, state[key]); });
    ["adjusted", "single", "noratio", "mixed"].forEach(function (key) { put(key, state[key] ? "1" : ""); });
    return parts.length ? "?" + parts.join("&") : "";
  }

  /* ---- search: words are read by a list of phrases, longest first. No model. ---- */
  function parse(data, text) {
    var rest = " " + normal(text) + " ", found = { population: [], comparison: [], outcome: [], outcome_type: [], ratio: [], drug: "any", q: "" };
    data.phrases.forEach(function (entry) {
      var phrase = " " + entry[0] + " ", key = entry[1];
      if (rest.indexOf(phrase) < 0 || (key === "drug" && found.drug !== "any")) return;
      rest = rest.split(phrase).join(" \u0001 ");
      if (key === "drug") { found.drug = values(data, "drug")[entry[2][0]].token; return; }
      entry[2].forEach(function (place) { if (found[key].indexOf(place) < 0) found[key].push(place); });
    });
    data.filler.forEach(function (word) {
      var phrase = " " + word + " ";
      while (rest.indexOf(phrase) >= 0) rest = rest.replace(phrase, " ");
    });
    found.q = rest.replace(/\u0001/g, " ").replace(/\s+/g, " ").trim();
    return found;
  }

  /* ---- which questions are listed, and what each row says ---- */
  function textOf(data, q) {
    if (!q.text) {
      q.text = " " + normal([q.o, q.v, q.a].join(" ") + " " + q.s.map(function (i) {
        return data.studies[i][0] + " " + data.studies[i][3];
      }).join(" ")) + " ";
    }
    return q.text;
  }
  function passes(data, q, state) {
    var any = function (chosen, has) { return !chosen.length || chosen.some(has); };
    return any(state.population, function (i) { return q.p === i; }) && any(state.outcome, function (i) { return q.g === i; }) &&
      any(state.outcome_type, function (i) { return q.t === i; }) && any(state.comparison, function (i) { return q.c.indexOf(i) >= 0; }) &&
      (!state.q || normal(state.q).split(" ").every(function (word) { return textOf(data, q).indexOf(" " + word) >= 0; }));
  }
  /* The question's studies and estimates under the filters that act inside a question.
     Null when nothing of it is left. */
  function measure(data, q, state) {
    var fits = function (i) {
      var s = data.studies[i];
      return (!state.design || s[2] === state.design) && (!state.year || (s[1] && s[1] >= Number(state.year)));
    };
    var studies = q.s.filter(fits);
    if (!studies.length) return null;
    var by = {};
    q.e.forEach(function (e) {              /* [study, kind, value, analysis, adjusted, picked] */
      if (!fits(e[0]) || (state.ratio.length && state.ratio.indexOf(e[1]) < 0) || (state.adjusted && !e[4])) return;
      if (state.analysis === "" ? !e[5] : state.analysis !== "all" && e[3] !== state.analysis) return;
      var kind = by[e[1]] = by[e[1]] || { studies: [], values: [] };
      if (kind.studies.indexOf(e[0]) < 0) kind.studies.push(e[0]);
      kind.values.push(e[2]);
    });
    var kinds = Object.keys(by).map(Number).sort(function (a, b) { return by[b].studies.length - by[a].studies.length || a - b; });
    if (!kinds.length && q.e.length) return null;
    if (!kinds.length && (state.ratio.length || state.analysis || state.adjusted)) return null;
    return { q: q, n: studies.length, best: kinds.length ? by[kinds[0]].studies.length : 0,
      kinds: kinds.map(function (k) { return { kind: KINDS[k], n: by[k].studies.length, values: by[k].values }; }) };
  }
  function shown(row, role, flags) {
    return (role === 1 || flags.mixed) && (row.best > 1 || (row.best === 1 ? flags.single : flags.noratio));
  }
  function view(data, state) {
    var measured = [], also = {};
    data.questions.forEach(function (q) {
      var role = q.l[state.drug];
      if (!role || !passes(data, q, state)) return;
      var row = measure(data, q, state);
      if (row) { row.role = role; measured.push(row); }
    });
    ["single", "noratio", "mixed"].forEach(function (flag) {
      var on = Object.assign({}, state), off = Object.assign({}, state);
      on[flag] = true; off[flag] = false;
      also[flag] = measured.filter(function (r) { return shown(r, r.role, on) && !shown(r, r.role, off); }).length;
    });
    var rows = measured.filter(function (r) { return shown(r, r.role, state); });
    rows.sort(state.sort === "outcome" ? function (a, b) { return a.q.r - b.q.r; }
      : function (a, b) { return b.n - a.n || b.best - a.best || a.q.r - b.q.r; });
    return { rows: rows, also: also };
  }
  /* How many listed questions each value of a filter would leave, the other filters kept. */
  function tally(data, state, key) {
    var free = Object.assign({}, state), counts = {};
    free[key] = [];
    view(data, free).rows.forEach(function (row) {
      var has = key === "population" ? [row.q.p] : key === "outcome" ? [row.q.g] : key === "outcome_type" ? [row.q.t]
        : key === "comparison" ? row.q.c : row.kinds.map(function (k) { return KINDS.indexOf(k.kind); });
      has.forEach(function (i) { counts[i] = (counts[i] || 0) + 1; });
    });
    return counts;
  }
  function words(row) {
    var kinds = row.kinds, of = function (n) { return row.n === 1 ? "1 study" : n + " of " + row.n + " studies"; };
    if (!kinds.length) return { main: "No ratio", sub: row.q.m || "Results in words", kind: "", values: [] };
    if (row.best === 1 && kinds.length > 1) {
      return { main: "Different ratios", sub: kinds.map(function (k) { return k.kind + " (" + k.n + ")"; }).join(" · "), kind: "", values: [] };
    }
    var first = kinds[0], low = Math.min.apply(null, first.values), high = Math.max.apply(null, first.values);
    var more = kinds.slice(1).map(function (k) { return "+ " + k.kind + " (" + k.n + ")"; }).join(" ");
    return { main: first.kind + " " + (fmt(low) === fmt(high) ? fmt(low) : fmt(low) + " – " + fmt(high)),
      sub: of(first.n) + (more ? " " + more : ""), kind: first.kind, values: first.values };
  }
  function csv(rows) {
    return "\ufeff" + rows.map(function (row) {
      return row.map(function (cell) {
        var text = cell === null || cell === undefined ? "" : String(cell);
        if (/^[=+@\t]/.test(text) || (/^-/.test(text) && isNaN(Number(text)))) text = "'" + text;
        return /[",\n\r]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
      }).join(",");
    }).join("\r\n") + "\r\n";
  }

  var LE = { KINDS: KINDS, fmt: fmt, normal: normal, empty: empty, fromQuery: fromQuery, toQuery: toQuery, parse: parse, view: view,
    tally: tally, words: words, csv: csv };
  if (typeof module !== "undefined" && module.exports) { module.exports = LE; return; }

  /* ================================ the pages ================================ */
  var body = document.body, plot = window.LEPlot;
  var one = function (selector, root) { return (root || document).querySelector(selector); };
  var all = function (selector, root) { return Array.prototype.slice.call((root || document).querySelectorAll(selector)); };
  function make(tag, className, text) {
    var e = document.createElement(tag);
    if (className) e.className = className;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function store(value) {                   /* per tab, only where the reader was */
    try {
      if (value === undefined) return JSON.parse(sessionStorage.getItem(body.dataset.memory) || "null");
      sessionStorage.setItem(body.dataset.memory, JSON.stringify(value));
    } catch (err) { return null; }
    return null;
  }
  function save(name, content, type) {
    var url = URL.createObjectURL(content instanceof Blob ? content : new Blob([content], { type: type }));
    var a = make("a"); a.href = url; a.download = name; body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }
  function toast(text) {
    var old = one(".toast"); if (old) old.remove();
    var t = make("div", "toast", text); t.setAttribute("role", "status"); body.appendChild(t);
    setTimeout(function () { t.remove(); }, 2400);
  }
  function copy(text, said) {
    var done = function () { toast(said); };
    var byHand = function () {
      var area = make("textarea"); area.value = text; area.style.position = "fixed"; area.style.opacity = "0";
      body.appendChild(area); area.select();
      try { document.execCommand("copy"); done(); } catch (err) { window.prompt("Copy this:", text); }
      area.remove();
    };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, byHand); else byHand();
  }

  /* ---- menus: one open at a time; Escape and a click elsewhere close it ---- */
  function closeMenus(except, focus) {
    all(".menu-wrap > .menu").forEach(function (menu) {
      if (menu === except || menu.hidden) return;
      var button = one("button", menu.parentNode);
      menu.hidden = true; button.setAttribute("aria-expanded", "false");
      if (focus) button.focus();
    });
  }
  function startMenus(root) {
    all(".menu-wrap", root).forEach(function (wrap) {
      var button = one("button", wrap), menu = one(".menu", wrap);
      button.addEventListener("click", function () {
        var open = menu.hidden;
        closeMenus(menu); menu.hidden = !open; button.setAttribute("aria-expanded", String(open));
        if (open) { var first = one("input:checked, input, button", menu); if (first) first.focus(); }
      });
      menu.addEventListener("keydown", function (e) {
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        var items = all("input, button", menu), at = items.indexOf(document.activeElement);
        if (at < 0 || document.activeElement.type === "radio") return;     /* radios move by themselves */
        e.preventDefault(); items[(at + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
      });
    });
  }
  document.addEventListener("click", function (e) { if (!e.target.closest(".menu-wrap")) closeMenus(); });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    if (one(".menu-wrap > .menu:not([hidden])")) { closeMenus(null, true); return; }
    var sheet = one(".filters.is-open"); if (sheet) openSheet(false);
  });
  function option(type, name, label, checked, n, change) {
    var row = make("label", n === 0 && !checked ? "is-empty" : ""), box = make("input");
    box.type = type; box.name = name; box.checked = checked;
    box.addEventListener("change", function () { change(box.checked); });
    row.appendChild(box); row.appendChild(make("span", "", label));
    if (n !== null && n !== undefined) row.appendChild(make("span", "n", count(n)));
    return row;
  }
  function openSheet(open) {
    var sheet = one("#filters"), button = one("#open-filters");
    if (!sheet) return;
    sheet.classList.toggle("is-open", open); body.classList.toggle("has-sheet", open);
    button.setAttribute("aria-expanded", String(open));
    if (open) one("[data-close-sheet]", sheet).focus(); else button.focus();
  }

  /* ---- the index page ---- */
  function startIndex(root) {
    var data = JSON.parse(one("#index-data", root).textContent), PAGE = data.page_size;
    var state = fromQuery(data, location.search), limit = PAGE, typed = false, current = null;
    var input = one("#q", root), list = one("#rows", root), blank = one("#row", root).content.querySelector("tr");
    input.value = state.q;

    var remembered = store(), back = remembered && remembered.query === toQuery(data, state) &&
      (remembered.back || (performance.getEntriesByType && (performance.getEntriesByType("navigation")[0] || {}).type === "back_forward"));
    if (back) limit = remembered.limit || PAGE;
    if (remembered) { remembered.back = false; store(remembered); }

    function address(slug) { return body.dataset.question.replace("%7Bslug%7D", slug).replace("{slug}", slug); }
    function keep() {
      store({ query: toQuery(data, state), limit: limit, scroll: window.scrollY,
        items: current.rows.map(function (r) { return [r.q.k, r.q.h]; }) });
    }
    function fill(row) {
      var tr = blank.cloneNode(true), said = words(row), link = one(".q-title", tr), strip = one(".strip", tr);
      tr.dataset.slug = row.q.k; link.href = address(row.q.k);
      one(".o", tr).textContent = row.q.o; one(".cmp", tr).textContent = row.q.v; one(".q-sub", tr).textContent = row.q.a;
      one(".n", tr).textContent = row.n; one(".est .main", tr).textContent = said.main; one(".est .sub", tr).textContent = said.sub;
      if (said.values.length) {
        one("svg", strip).setAttribute("data-kind", said.kind); one("svg", strip).setAttribute("data-values", said.values.join(","));
      } else strip.textContent = "";
      return tr;
    }
    function change(part, quiet) {
      Object.keys(part).forEach(function (key) { state[key] = part[key]; });
      limit = PAGE;
      if (!quiet) { input.value = state.q; typed = false; }
      var query = toQuery(data, state);
      try { history.pushState(null, "", query || location.pathname); } catch (err) { /* a page opened from disk */ }
      draw();
    }
    function chips() {
      var box = one("#readas", root), found = [], remove = function (key, i) {
        return function () { var part = {}; part[key] = state[key].filter(function (x) { return x !== i; }); change(part); };
      };
      MANY.forEach(function (key) { state[key].forEach(function (i) { found.push([key, values(data, key)[i].label, remove(key, i)]); }); });
      if (state.drug === ROLLUP) found.push(["drug", data.rollup, function () { change({ drug: "any" }); }]);
      else if (state.drug !== "any") found.push(["drug", values(data, "drug").filter(function (v) { return v.token === state.drug; })[0].label, function () { change({ drug: "any" }); }]);
      if (state.q) found.push(["q", state.q, function () { change({ q: "" }); }]);
      if (state.analysis) found.push(["analysis", ANALYSES.filter(function (a) { return a[0] === state.analysis; })[0][1], function () { change({ analysis: "" }); }]);
      if (state.adjusted) found.push(["adjusted", "Adjusted only", function () { change({ adjusted: false }); }]);
      if (state.design) found.push(["design", data.designs.filter(function (d) { return d[0] === state.design; })[0][1], function () { change({ design: "" }); }]);
      if (state.year) found.push(["year", state.year + " or later", function () { change({ year: "" }); }]);
      box.textContent = ""; box.hidden = !found.length; one("#try", root).hidden = !!found.length;
      if (!found.length) return;
      box.appendChild(make("span", "lbl", typed ? "Read as" : "Filters"));
      found.forEach(function (chip) {
        var c = one("#chip", root).content.firstElementChild.cloneNode(true), button = one("button", c);
        one(".k", c).textContent = NAMES[chip[0]] + ":"; one(".v", c).textContent = chip[1];
        button.setAttribute("aria-label", "Remove " + NAMES[chip[0]].toLowerCase() + " " + chip[1]);
        button.addEventListener("click", function () { chip[2](); input.focus({ preventScroll: true }); });
        box.appendChild(c);
      });
      var clear = make("a", "", "Clear"); clear.href = body.dataset.index; clear.style.padding = "8px 4px";
      clear.addEventListener("click", clearAll); box.appendChild(clear);
    }
    function clearAll(e) {
      e.preventDefault();
      change(Object.assign(empty(), { sort: state.sort, single: state.single, noratio: state.noratio, mixed: state.mixed })); input.focus();
    }
    function menu(key) { return one("#menu-" + key, root); }
    function label(key, text, set) {
      var button = one('[data-menu="' + key + '"] > button', root);
      one(".v", button).textContent = text; button.classList.toggle("is-set", !!set);
    }
    function many(key, target, all_) {
      var counts = tally(data, state, key);
      values(data, key).forEach(function (value, i) {
        var on = state[key].indexOf(i) >= 0;
        if (!counts[i] && !on && key !== "ratio") return;      /* nothing to find there now */
        target.appendChild(option("checkbox", key, value.label, on, counts[i] || 0, function (checked) {
          var part = {}; part[key] = checked ? state[key].concat([i]) : state[key].filter(function (x) { return x !== i; });
          change(part);
        }));
      });
      var names = state[key].map(function (i) { return values(data, key)[i].label; });
      return names.length ? (names.length > 2 ? names.length + " chosen" : names.join(", ")) : all_;
    }
    function group(target, text) { target.appendChild(make("div", "overline group", text)); }
    function menus() {
      var focused = document.activeElement && document.activeElement.closest(".menu"), at = -1;
      if (focused) at = all("input, button", focused).indexOf(document.activeElement);
      ["population", "drug", "comparison", "outcome", "ratio", "more", "sort"].forEach(function (key) { menu(key).textContent = ""; });
      label("population", many("population", menu("population"), "All"), state.population.length);
      label("comparison", many("comparison", menu("comparison"), "All"), state.comparison.length);
      group(menu("outcome"), "Type of outcome");
      var types = many("outcome_type", menu("outcome"), "");
      menu("outcome").appendChild(make("hr")); group(menu("outcome"), "Cancer");
      var outcomes = many("outcome", menu("outcome"), "");
      label("outcome", [outcomes, types].filter(Boolean).join("; ") || "All", outcomes || types);
      label("ratio", many("ratio", menu("ratio"), KINDS.join(", ")), state.ratio.length);

      var drugs = menu("drug"), wide = state.drug === ROLLUP, plain = state.drug === "any" || wide;
      var pickDrug = function (token) { return function (on) { if (on) change({ drug: token }); }; };
      drugs.appendChild(option("radio", "drug", "Any " + data.arm, plain, null, pickDrug(wide ? ROLLUP : "any")));
      if (values(data, "drug").length) { drugs.appendChild(make("hr")); group(drugs, "Single drugs"); }
      values(data, "drug").forEach(function (value) {
        drugs.appendChild(option("radio", "drug", value.label, state.drug === value.token, null, pickDrug(value.token)));
      });
      if (data.rollup) {
        drugs.appendChild(make("hr"));
        var box = option("checkbox", "with", "Count tirzepatide as a GLP-1 RA", wide, null, function (on) { change({ drug: on ? ROLLUP : "any" }); });
        one("input", box).disabled = !plain; drugs.appendChild(box);
        drugs.appendChild(make("div", "hint", "Tirzepatide is its own class (GIP and GLP-1). Single-drug lists show only questions where a study reported that drug on its own."));
      }
      var named = values(data, "drug").filter(function (v) { return v.token === state.drug; })[0];
      label("drug", named ? named.label : "Any " + data.arm + (wide ? " or tirzepatide" : ""), !plain || wide);

      var more = menu("more");
      group(more, "Analysis");
      ANALYSES.forEach(function (a) { more.appendChild(option("radio", "analysis", a[1], state.analysis === a[0], null, function (on) { if (on) change({ analysis: a[0] }); })); });
      more.appendChild(option("checkbox", "adjusted", "Adjusted estimates only", state.adjusted, null, function (on) { change({ adjusted: on }); }));
      more.appendChild(make("hr")); group(more, "Study design");
      [["", "Any design"]].concat(data.designs).forEach(function (d) { more.appendChild(option("radio", "design", d[1], state.design === d[0], null, function (on) { if (on) change({ design: d[0] }); })); });
      more.appendChild(make("hr")); group(more, "Published");
      [["", "Any year"]].concat(data.years.map(function (y) { return [String(y), y + " or later"]; })).forEach(function (y) {
        more.appendChild(option("radio", "year", y[1], state.year === y[0], null, function (on) { if (on) change({ year: y[0] }); }));
      });
      var set = [state.analysis, state.adjusted, state.design, state.year].filter(Boolean).length;
      label("more", set ? "(" + set + ")" : "", set);

      [["", "Most studies"], ["outcome", "Outcome, A to Z"]].forEach(function (s) {
        menu("sort").appendChild(option("radio", "sort", s[1], state.sort === s[0], null, function (on) { if (on) change({ sort: s[0] }, true); }));
      });
      label("sort", state.sort ? "Outcome, A to Z" : "Most studies", false);
      if (focused && at >= 0) { var again = all("input, button", focused)[at]; if (again) again.focus({ preventScroll: true }); }
    }
    function draw() {
      current = view(data, state);
      var rows = current.rows, filtered = SEARCHED.concat(["analysis", "adjusted", "design", "year"]).some(function (key) {
        return Array.isArray(state[key]) ? state[key].length : key === "drug" ? state.drug !== "any" : state[key];
      });
      list.textContent = "";
      rows.slice(0, limit).forEach(function (row) { list.appendChild(fill(row)); });
      plot.drawAll(list);
      one("#results-title", root).textContent = filtered ? plural(rows.length, "question matches", "questions match") : plural(rows.length, "question");
      one("#results-note", root).textContent = (state.sort ? "By outcome." : "Most studies first.") + " Bars run from the lowest to the highest estimate; 1 = no difference.";
      one("#empty", root).hidden = rows.length > 0; one(".qt", root).hidden = !rows.length;
      var offer = ["single", "noratio", "mixed"].some(function (flag) { return current.also[flag] && !state[flag]; });
      one("#empty-hint", root).textContent = offer ? "The boxes under “Also show” hold more. Or remove a term above, or" : "Remove a term above, or";
      var left = rows.length - limit, more = one("#more", root);
      more.hidden = left <= 0;
      if (left > 0) one("button", more).textContent = "Show " + plural(Math.min(left, PAGE), "more question");
      ["single", "noratio", "mixed"].forEach(function (flag) {
        var box = one('[data-toggle="' + flag + '"]', root), input_ = one("input", box);
        one(".count", box).textContent = count(current.also[flag]);
        input_.checked = state[flag]; input_.disabled = !current.also[flag] && !state[flag];
      });
      one(".sheet-foot .btn", root).textContent = "Show " + plural(rows.length, "question");
      chips(); menus(); keep();
    }

    one("#search-form", root).addEventListener("submit", function (e) {
      e.preventDefault(); typed = true;
      var said = input.value, found = parse(data, said);
      if (found.drug === "any" && state.drug === ROLLUP) found.drug = ROLLUP;
      change(found, true); input.value = said;
    });
    all("[data-try]", root).forEach(function (a) {
      a.addEventListener("click", function (e) { e.preventDefault(); typed = true; change(parse(data, a.dataset.try), true); input.value = a.dataset.try; });
    });
    ["single", "noratio", "mixed"].forEach(function (flag) {
      one('[data-toggle="' + flag + '"] input', root).addEventListener("change", function (e) { var part = {}; part[flag] = e.target.checked; change(part, true); });
    });
    one("#clear-all", root).addEventListener("click", clearAll);
    one("#more button", root).addEventListener("click", function () {
      var from = limit; limit += PAGE;
      current.rows.slice(from, limit).forEach(function (row) { var tr = fill(row); list.appendChild(tr); plot.drawAll(tr); });
      var left = current.rows.length - limit, more = one("#more", root); more.hidden = left <= 0;
      if (left > 0) one("button", more).textContent = "Show " + plural(Math.min(left, PAGE), "more question");
      var next = all(".q-title", list)[from]; if (next) next.focus({ preventScroll: true });
      keep();
    });
    list.addEventListener("click", function (e) {
      keep();
      if (e.target.closest("a") || String(window.getSelection())) return;
      var row = e.target.closest("tr"), link = row && one(".q-title", row);
      if (link) { if (e.metaKey || e.ctrlKey) window.open(link.href, "_blank"); else link.click(); }
    });
    one("#export", root).addEventListener("click", function () {
      var base = new URL(body.dataset.question.replace("%7Bslug%7D", "{slug}").replace("{slug}", "SLUG"), location.href).href;
      save("questions.csv", csv([["question", "outcome", "comparison", "outcome type and people", "studies", "ratio", "studies with this ratio",
        "lowest", "highest", "other ratios", "page"]].concat(current.rows.map(function (row) {
        var first = row.kinds[0];
        return [row.q.h, row.q.o, row.q.v, row.q.a, row.n, first ? first.kind : "", first ? first.n : 0,
          first ? Math.min.apply(null, first.values) : "", first ? Math.max.apply(null, first.values) : "",
          row.kinds.slice(1).map(function (k) { return k.kind + " (" + k.n + ")"; }).join("; "), base.replace("SLUG", row.q.k)];
      }))), "text/csv;charset=utf-8");
    });
    one("#open-filters", root).addEventListener("click", function () { openSheet(true); });
    all("[data-close-sheet]", root).forEach(function (b) { b.addEventListener("click", function () { openSheet(false); }); });
    window.addEventListener("popstate", function () {
      if (!document.contains(root)) return;
      state = fromQuery(data, location.search); input.value = state.q; typed = false; limit = PAGE; draw();
    });
    window.addEventListener("le:query", function (e) { state = fromQuery(data, e.detail); input.value = state.q; typed = false; limit = PAGE; draw(); });
    window.addEventListener("pagehide", function () { if (document.contains(root)) keep(); });
    var toScroll = back ? remembered.scroll : 0;
    draw();
    if (toScroll) requestAnimationFrame(function () { window.scrollTo(0, toScroll); });
  }

  /* ---- the question page ---- */
  function startQuestion(root) {
    var slug = root.dataset.slug, remembered = store();
    /* Where the reader came from: their list, its order and its filters. */
    if (remembered && remembered.items) {
      var at = remembered.items.map(function (i) { return i[0]; }).indexOf(slug);
      var address = function (item) { return body.dataset.question.replace("%7Bslug%7D", item[0]).replace("{slug}", item[0]); };
      var link = one("#back", root);
      link.href = body.dataset.index + (remembered.query || "");
      link.addEventListener("click", function () { remembered.back = true; store(remembered); });
      if (at >= 0) {
        one("#pager", root).hidden = false;
        one("#pager .pos", root).textContent = (at + 1) + " of " + remembered.items.length;
        [["#previous", at - 1, "Previous"], ["#next", at + 1, "Next"]].forEach(function (step) {
          var a = one(step[0], root), item = remembered.items[step[1]];
          if (item) { a.href = address(item); a.removeAttribute("aria-disabled"); a.setAttribute("aria-label", step[2] + " question: " + item[1]); }
          else { a.removeAttribute("href"); a.setAttribute("aria-disabled", "true"); a.removeAttribute("aria-label"); }
        });
      }
    }
    var title = one("h1", root).textContent, citation = one("#citation", root).textContent.trim();
    var here = function () { return one("#le-pages") ? location.href : location.href.split("#")[0]; };
    all("[data-copy]", root).forEach(function (b) {
      b.addEventListener("click", function () {
        if (b.dataset.copy === "link") copy(here(), "Link copied");
        else copy(citation + (body.dataset.mode === "public" && /^https?:/.test(here()) ? " " + here() : ""), "Citation copied");
      });
    });
    var tabs = all(".tab", root);
    if (!tabs.length) return;
    var state = { sort: "est", analysis: "pick", adjusted: false }, kind = tabs[0].id.slice(4);
    var SORTS = [["est", "Estimate"], ["year", "Year, newest first"], ["size", "Sample size, largest first"]];
    var CHOICES = [["pick", "Main results"], ["main", "Main analyses"], ["sensitivity", "Sensitivity analyses"], ["subgroup", "Subgroup analyses"],
      ["unclear", "Analyses of unclear type"], ["all", "All results"]];
    var panelOf = function (k) { return one("#panel-" + k, root); };
    var fits = function (tr, analysis) {
      return (analysis === "pick" ? tr.dataset.picked === "1" : analysis === "all" || tr.dataset.analysis === analysis) &&
        (!state.adjusted || tr.dataset.adjusted === "1");
    };
    var visible = function (k) { return all("tbody tr", panelOf(k)).filter(function (tr) { return !tr.hidden; }); };
    function select(n, user) {
      all("tbody tr", root).forEach(function (tr) {
        var on = tr.dataset.row === String(n);
        tr.classList.toggle("is-selected", on); one(".study", tr).setAttribute("aria-pressed", String(on));
      });
      all(".source", root).forEach(function (s) { s.hidden = s.dataset.row !== String(n); });
      if (user && window.matchMedia("(max-width: 1100px)").matches) {
        var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        one("#panel", root).scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
      }
    }
    function arrange() {
      tabs.forEach(function (tab) {
        var k = tab.id.slice(4), box = panelOf(k), rows = all("tbody tr", box), number = function (tr, key) { return tr.dataset[key] ? Number(tr.dataset[key]) : -1; };
        rows.sort(function (a, b) {
          return state.sort === "est" ? number(a, "est") - number(b, "est") : number(b, state.sort) - number(a, state.sort) || number(a, "est") - number(b, "est");
        });
        rows.forEach(function (tr) { tr.hidden = !fits(tr, state.analysis); tr.parentNode.appendChild(tr); });
        var left = visible(k);
        one(".none-left", box).hidden = left.length > 0;
        tab.textContent = box.dataset.kindName + " · " + left.length;
        plot.drawAll(box);
      });
      var now = visible(kind), chosen = one("tr.is-selected", root);
      if (now.length && now.indexOf(chosen) < 0) select(now[0].dataset.row);
      menus();
    }
    function menus() {
      var focused = document.activeElement && document.activeElement.closest(".menu"), name = document.activeElement && document.activeElement.dataset.v;
      var fill = function (key, choices, chosen, set) {
        var menu = one("#menu-" + key, root); menu.textContent = "";
        choices.forEach(function (c) {
          var row = option("radio", key, c[1], c[0] === chosen, c[2], function (on) { if (on) set(c[0]); });
          one("input", row).dataset.v = c[0]; menu.appendChild(row);
          if (focused === menu && name === c[0]) one("input", row).focus();
        });
        one('[data-menu="' + key + '"] .v', root).textContent = choices.filter(function (c) { return c[0] === chosen; })[0][1].split(",")[0];
      };
      fill("rows-sort", SORTS, state.sort, function (v) { state.sort = v; arrange(); });
      fill("rows-analysis", CHOICES.map(function (c) {
        return c.concat([all("tbody tr", panelOf(kind)).filter(function (tr) { return fits(tr, c[0]); }).length]);
      }).filter(function (c) { return c[2] || c[0] === "pick" || c[0] === state.analysis; }), state.analysis, function (v) { state.analysis = v; arrange(); });
    }
    function open(tab, focus) {
      kind = tab.id.slice(4);
      tabs.forEach(function (t) {
        var on = t === tab;
        t.setAttribute("aria-selected", String(on)); t.tabIndex = on ? 0 : -1; panelOf(t.id.slice(4)).hidden = !on;
      });
      all("[data-fact]", root).forEach(function (f) { f.hidden = f.dataset.fact !== kind; });
      if (focus) tab.focus();
      plot.drawAll(panelOf(kind)); arrange();
    }
    tabs.forEach(function (tab, i) {
      tab.addEventListener("click", function () { open(tab, true); });
      tab.addEventListener("keydown", function (e) {
        var to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
        if (to === undefined) return;
        e.preventDefault(); open(tabs[(to + tabs.length) % tabs.length], true);
      });
    });
    all("tbody tr", root).forEach(function (tr) {
      tr.style.cursor = "pointer";
      tr.addEventListener("click", function () { if (!String(window.getSelection())) select(tr.dataset.row, true); });
    });
    one("#adjusted", root).addEventListener("change", function (e) { state.adjusted = e.target.checked; arrange(); });
    all("[data-export]", root).forEach(function (b) {
      b.addEventListener("click", function () {
        closeMenus(null, true);
        if (b.dataset.export === "csv") save(slug + ".csv", table(), "text/csv;charset=utf-8");
        else if (b.dataset.export === "svg") save(slug + ".svg", drawing(), "image/svg+xml");
        else picture(function (png) { save(slug + ".png", png); });
      });
    });
    function table() {
      var fields = ["pmid", "doi", "title", "population", "data", "design", "size", "analysis", "where", "abstract"];
      return csv([["question", "study", "ratio", "estimate", "ci_low", "ci_high", "labels", "year"].concat(fields, ["notes"])].concat(visible(kind).map(function (tr) {
        var source = one("#source-" + tr.dataset.row, root), plotted = one(".le-forest", tr).dataset;
        return [title, one(".study", tr).textContent, kind, plotted.est, plotted.lo || "", plotted.hi || "",
          all(".label", tr).map(function (l) { return l.textContent; }).join("; "), tr.dataset.year].concat(fields.map(function (f) {
          var e = one('[data-f="' + f + '"]', source); return e ? e.dataset.v || e.textContent : "";
        }), [all('[data-f="note"]', source).map(function (n) { return n.textContent; }).join(" ")]);
      })));
    }
    /* The plot as one drawing: names and numbers as text beside the same marks as on the page. */
    function drawing() {
      var rows = visible(kind), W = 960, left = 420, wide = 480, top = 96, step = 34, H = top + rows.length * step + 56;
      var esc = function (t) { return String(t).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
      var x = function (v) { return left + plot.x(v, wide); }, D = plot.DOMAIN, out = [];
      var text = function (at, y, t, more) { out.push('<text x="' + at + '" y="' + y + '" ' + (more || "") + ">" + esc(t) + "</text>"); };
      var arm = one("svg[data-le-axis]", root).dataset.arm || document.documentElement.dataset.arm;
      text(24, 32, title, 'font-size="18" font-weight="600"');
      text(24, 54, panelOf(kind).dataset.kindName + "s with 95% intervals, one row per result. Not pooled.", 'fill="#5B6F7D"');
      plot.TICKS.forEach(function (t) {
        out.push('<path d="M' + x(t) + " " + (top - 8) + "V" + (H - 48) + '" stroke="' + (t === 1 ? "#8A9BA8" : "#EDF1F4") + '"' + (t === 1 ? ' stroke-dasharray="3 3"' : "") + "/>");
        text(x(t), top - 14, t, 'text-anchor="middle" fill="#5B6F7D"');
      });
      text(x(1) - 8, H - 30, "← lower with " + arm, 'text-anchor="end" fill="#5B6F7D"'); text(x(1) + 8, H - 30, "higher →", 'fill="#5B6F7D"');
      rows.forEach(function (tr, i) {
        var y = top + i * step + 14, p = one(".le-forest", tr).dataset, est = Number(p.est), lo = Number(p.lo), hi = Number(p.hi);
        text(24, y + 4, one(".study", tr).textContent + (tr.dataset.pmid ? " (PMID " + tr.dataset.pmid + ")" : ""));
        text(left - 24, y + 4, fmt(est) + (p.lo ? " (" + fmt(lo) + "–" + fmt(hi) + ")" : " (CI not reported)"), 'text-anchor="end"');
        if (p.lo) {
          out.push('<path d="M' + (lo < D[0] ? left + 7 : x(lo)) + " " + y + "H" + (hi > D[1] ? left + wide - 7 : x(hi)) + '" stroke="#112E45" stroke-width="2"/>');
          if (lo < D[0]) out.push('<path d="M' + left + " " + y + "l7 -4v8z" + '" fill="#112E45"/>');
          if (hi > D[1]) out.push('<path d="M' + (left + wide) + " " + y + "l-7 -4v8z" + '" fill="#112E45"/>');
        }
        if (est < D[0]) out.push('<path d="M' + left + " " + y + "l10 -6v12z" + '" fill="#112E45"/>');
        else if (est > D[1]) out.push('<path d="M' + (left + wide) + " " + y + "l-10 -6v12z" + '" fill="#112E45"/>');
        else out.push('<circle cx="' + x(est) + '" cy="' + y + '" r="5" fill="#112E45" stroke="#fff" stroke-width="1.5"/>');
      });
      text(24, H - 8, citation, 'font-size="11" fill="#5B6F7D"');
      return '<svg xmlns="http://www.w3.org/2000/svg" width="' + W + '" height="' + H + '" viewBox="0 0 ' + W + " " + H +
        '" font-family="Hanken Grotesk, Helvetica, Arial, sans-serif" font-size="14" fill="#112E45"><rect width="' + W + '" height="' + H + '" fill="#fff"/>' + out.join("") + "</svg>";
    }
    function picture(done) {
      var image = new Image(), url = URL.createObjectURL(new Blob([drawing()], { type: "image/svg+xml" }));
      image.onload = function () {
        var canvas = make("canvas"); canvas.width = image.width * 2; canvas.height = image.height * 2;
        var c = canvas.getContext("2d"); c.scale(2, 2); c.drawImage(image, 0, 0); URL.revokeObjectURL(url); canvas.toBlob(done, "image/png");
      };
      image.src = url;
    }
    var asked = /(?:^|&|#)study=(\d+)/.exec(location.hash.split("?").pop()), wanted = asked && one('tr[data-pmid="' + asked[1] + '"]', root);
    if (wanted) open(one("#tab-" + wanted.closest("[data-kind]").dataset.kind, root));
    arrange();
    select((wanted && !wanted.hidden ? wanted : visible(kind)[0] || one("tbody tr", root)).dataset.row);
  }

  function start(root) {
    startMenus(root);
    var page = one("[data-page]", root), name = page && page.dataset.page;
    if (name === "index") startIndex(page);
    else if (name === "question") startQuestion(page);
    else all("[data-copy]", root).forEach(function (b) {
      b.addEventListener("click", function () { copy(one("#citation", root).textContent.trim(), "Citation copied"); });
    });
  }

  /* The dashboard as one file: the other pages are inside it and open by the part after #. */
  function startFile() {
    var island = one("#le-pages"), home = one("#page"), index = Array.prototype.slice.call(home.childNodes), pages = null, on = "";
    function unpack() {
      if (pages) return Promise.resolve(pages);
      var raw = Uint8Array.from(atob(island.textContent.trim()), function (c) { return c.charCodeAt(0); });
      return new Response(new Blob([raw]).stream().pipeThrough(new DecompressionStream("gzip"))).json().then(function (found) { pages = found; return pages; });
    }
    function go() {
      var path = location.hash.slice(1).split("#")[0];
      if (path === on) return;
      on = path;
      if (!/^\/(q|about)/.test(path)) {
        home.replaceChildren.apply(home, index); plot.drawAll(home);
        if (path.indexOf("?") >= 0) window.dispatchEvent(new CustomEvent("le:query", { detail: path.split("?")[1] }));
        window.dispatchEvent(new CustomEvent("le:page"));
        return;
      }
      unpack().then(function (found) {
        home.innerHTML = found[path.split("?")[0]] || '<main class="wrap"><p class="message">This page is not in the file.</p></main>';
        start(home); plot.drawAll(home); window.scrollTo(0, 0);
        window.dispatchEvent(new CustomEvent("le:page"));
      });
    }
    window.addEventListener("hashchange", go); go();
  }
  /* In the local app: whether anything changed since the dashboard was built. Asked for after
     the page is there, because working it out can take a few seconds. */
  function notices(at) {
    var line = function (text) { var p = make("p", "notice", text); p.setAttribute("role", "status"); return p; };
    var slow = setTimeout(function () { at.replaceChildren(line("Checking whether these questions are up to date…")); }, 700);
    fetch(at.dataset.src).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }).then(function (found) {
      clearTimeout(slow);
      at.replaceChildren.apply(at, found.map(function (n) {
        var p = line(n.text + " ");
        if (n.link) { var a = make("a", "", n.name); a.href = n.link; p.appendChild(a); }
        return p;
      }));
    }).catch(function () {
      clearTimeout(slow); at.replaceChildren(line("Could not check whether these questions are up to date. Reload the page to try again."));
    });
  }
  if (one("#notices")) notices(one("#notices"));
  start(one("#page"));
  if (one("#le-pages")) startFile();
})();
