/* The guided tours: "How to read" on the dashboard, and in the public demo also "How this
   review was built" on the step pages. Every word is in site/tour.json, and data-tour="name"
   in the templates marks what a stop points at. No dependencies, no requests. */
(function () {
  "use strict";
  var GAP = 12, PAD = 6;

  /* ---- where things go: plain numbers, tested in Node ---- */
  function between(v, low, high) { return Math.max(low, Math.min(v, high)); }
  /* The box stands beside the highlighted part and is always whole inside the window. */
  function layout(hole, size, view) {
    var left = between(hole.left, GAP, view.width - size.width - GAP), top = between(hole.top, GAP, view.height - size.height - GAP);
    var below = hole.top + hole.height + GAP, right = hole.left + hole.width + GAP;
    if (below + size.height + GAP <= view.height) return { side: "below", left: left, top: Math.max(GAP, below) };
    if (hole.top - GAP - size.height >= GAP) return { side: "above", left: left, top: Math.min(hole.top - GAP - size.height, view.height - size.height - GAP) };
    if (right + size.width + GAP <= view.width) return { side: "right", left: right, top: top };
    if (hole.left - GAP - size.width >= GAP) return { side: "left", left: hole.left - GAP - size.width, top: top };
    return { side: "over", left: view.width - size.width - GAP, top: view.height - size.height - GAP };
  }
  /* How much of a tall part to highlight, so that the box fits next to it. */
  function shown(part, size, view) {
    var beside = view.width - part.left - part.width >= size.width + 2 * GAP || part.left >= size.width + 2 * GAP;
    var most = beside ? view.height - 2 * GAP : view.height - size.height - 3 * GAP;
    return { left: part.left, top: part.top, width: part.width, height: Math.max(24, Math.min(part.height, most)) };
  }
  (typeof globalThis !== "undefined" ? globalThis : window).LETour = { layout: layout, shown: shown };
  if (typeof document === "undefined") return;

  var island = document.getElementById("le-tour");
  if (!island) return;
  var tour = JSON.parse(island.textContent), words = tour.buttons, KEY = "le:tour:" + tour.name;
  var run = null, card = null, waiting = false;
  tour.stops.forEach(function (stop, i) { stop.n = i + 1; });

  function make(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text) el.textContent = text;
    return el;
  }
  function button(cls, text, act) {
    var b = make("button", "tour-btn " + cls, text);
    b.type = "button"; b.addEventListener("click", act);
    return b;
  }
  function find(name) {
    return Array.prototype.filter.call(document.querySelectorAll('[data-tour="' + name + '"]'), function (el) {
      return el.getClientRects().length > 0;
    })[0];
  }
  /* The page the reader is on. In the dashboard's single file it changes without a load. */
  function here() {
    if (tour.whole) return tour.here;
    var page = document.querySelector("#page [data-page]");
    return page ? page.dataset.page : "";
  }

  /* ---- what the browser remembers ---- */
  /* Without storage the offer would come back on every page, so it is not made at all. */
  function seen() { try { return !!localStorage.getItem(KEY); } catch (err) { return true; } }
  function remember() { try { localStorage.setItem(KEY, "seen"); return true; } catch (err) { return false; } }

  /* ---- from page to page ---- */
  function address(stop) {
    if (tour.whole) return tour.base + (stop.page ? "/" + stop.page : "");
    var link = stop.page === "index" ? document.getElementById("back") : find("open");
    return link ? link.href : "";
  }
  function leave(stop) {
    var to = address(stop);
    if (!to) { close(true); return; }
    close(false);
    location.href = to.replace(/#tour=\d+$/, "") + "#tour=" + stop.n;
  }
  function arrive() {
    if (run) close(false);
    var on = here(), at = /#tour=(\d+)$/.exec(location.hash), stop = at && tour.stops[at[1] - 1];
    Array.prototype.forEach.call(document.querySelectorAll("[data-tour-start]"), function (b) {
      b.hidden = !tour.whole && !tour.stops.some(function (s) { return s.page === on; });
    });
    if (!at) { offer(on); return; }
    if (!stop || stop.page !== on) return;                       /* the single file is still opening the page */
    try { history.replaceState(history.state, "", location.href.replace(/#tour=\d+$/, "")); } catch (err) { /* a page opened from disk */ }
    begin(stop.n, true);
  }

  /* ---- the offer on the first visit ---- */
  function offer(on) {
    if (card || seen() || !tour.stops.some(function (s) { return tour.whole || s.page === on; }) || !remember()) return;
    card = make("section", "tour-offer");
    card.setAttribute("aria-label", tour.offer.title);
    card.appendChild(make("p", "tour-title", tour.offer.title));
    card.appendChild(make("p", "tour-text", tour.offer.text));
    var row = make("div", "tour-row");
    row.appendChild(button("tour-main", words.start, function () { start(); }));
    row.appendChild(button("", words.skip, away));
    card.appendChild(row);
    card.addEventListener("keydown", function (e) { if (e.key === "Escape") away(); });
    document.body.appendChild(card);
  }
  function away() { if (card) card.remove(); card = null; }

  /* ---- the tour itself ---- */
  function start() {
    var on = here();
    if (tour.whole) { if (tour.stops[0].page === on) begin(1, true); else leave(tour.stops[0]); return; }
    var first = tour.stops.filter(function (s) { return s.page === on; })[0];
    if (first) begin(first.n, on === "index");
  }
  function begin(n, whole) {
    var on = here(), from = document.activeElement;
    away(); remember();
    if (!tour.whole && on === "index" && !find("open")) whole = false;       /* no question to go on to */
    var stops = tour.stops.filter(function (s) { return s.page === on ? find(s.at) : whole; });
    var at = stops.indexOf(stops.filter(function (s) { return s.n >= n && s.page === on; })[0]);
    if (at < 0) return;
    run = { stops: stops, at: at, from: from && from !== document.body ? from : null };
    draw(); show(); run.next.focus({ preventScroll: true });
  }
  function draw() {
    var layer = make("div", "tour-layer"), box = make("div", "tour-box"), said = make("div"), row = make("div", "tour-row");
    run.layer = layer; run.box = box;
    run.hole = layer.appendChild(make("div", "tour-hole"));
    box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true");
    box.setAttribute("aria-labelledby", "tour-title"); box.setAttribute("aria-describedby", "tour-text");
    said.setAttribute("aria-live", "polite");
    run.count = said.appendChild(make("p", "tour-count"));
    run.title = said.appendChild(make("h2", "tour-title")); run.title.id = "tour-title";
    run.text = said.appendChild(make("p", "tour-text")); run.text.id = "tour-text";
    run.close = row.appendChild(button("tour-close", words.close, function () { close(true); }));
    run.back = row.appendChild(button("", words.back, function () { move(-1); }));
    run.next = row.appendChild(button("tour-main", words.next, function () { move(1); }));
    box.appendChild(said); box.appendChild(row); layer.appendChild(box);
    document.body.appendChild(layer);
    run.watch = window.ResizeObserver ? new ResizeObserver(later) : null;
    if (run.watch) run.watch.observe(document.body);
  }
  function show() {
    var stop = run.stops[run.at], last = run.at === run.stops.length - 1;
    run.part = find(stop.at);
    if (!run.part) { close(true); return; }
    run.count.textContent = words.count.replace("{n}", run.at + 1).replace("{all}", run.stops.length);
    run.title.textContent = stop.title; run.text.textContent = stop.text;
    run.next.textContent = last ? words.done : words.next;
    if (run.at === 0 && document.activeElement === run.back) run.next.focus({ preventScroll: true });
    run.back.disabled = run.at === 0;
    /* Scroll only when the part and the box do not both fit as the page is. */
    var part = around(), size = measure(), view = window_(), hole = shown(part, size, view), spot = layout(hole, size, view);
    if (hole.top < 0 || hole.top + hole.height > view.height || spot.side === "over") {
      var both = hole.height + (spot.side === "left" || spot.side === "right" ? 0 : GAP + size.height);
      window.scrollBy(0, hole.top - Math.max(GAP, (view.height - both) / 2));
    }
    place();
  }
  function around() {
    var r = run.part.getBoundingClientRect();
    return { left: r.left - PAD, top: r.top - PAD, width: r.width + 2 * PAD, height: r.height + 2 * PAD };
  }
  function measure() { return { width: run.box.offsetWidth, height: run.box.offsetHeight }; }
  function window_() { return { width: document.documentElement.clientWidth, height: window.innerHeight }; }
  function place() {
    if (!run) return;
    if (!document.contains(run.part)) { run.part = find(run.stops[run.at].at); if (!run.part) { close(true); return; } }
    var size = measure(), view = window_(), hole = shown(around(), size, view), spot = layout(hole, size, view);
    ["left", "top", "width", "height"].forEach(function (side) { run.hole.style[side] = hole[side] + "px"; });
    run.box.style.left = spot.left + "px"; run.box.style.top = spot.top + "px";
  }
  function later() {
    if (waiting) return;
    waiting = true; requestAnimationFrame(function () { waiting = false; place(); });
  }
  function move(by) {
    var to = run.at + by;
    if (to < 0) return;
    if (to >= run.stops.length) { close(true); return; }
    if (run.stops[to].page !== here()) { leave(run.stops[to]); return; }
    run.at = to; show();
  }
  function close(back) {
    if (!run) return;
    var from = run.from, start_ = document.querySelector("[data-tour-start]:not([hidden])");
    if (run.watch) run.watch.disconnect();
    run.layer.remove(); run = null;
    if (!back) return;
    var to = from && document.contains(from) && from.getClientRects().length ? from : start_;
    if (to) to.focus({ preventScroll: true });
  }

  /* The keys belong to the tour while it is open: Esc closes, the arrows move, Tab stays inside. */
  window.addEventListener("keydown", function (e) {
    if (!run || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === "Escape") close(true);
    else if (e.key === "ArrowRight") move(1);
    else if (e.key === "ArrowLeft") move(-1);
    else if (e.key === "Tab") {
      var inside = [run.close, run.back, run.next].filter(function (b) { return !b.disabled; });
      var at = inside.indexOf(document.activeElement) + (e.shiftKey ? -1 : 1);
      inside[(at + inside.length) % inside.length].focus({ preventScroll: true });
    } else return;
    e.preventDefault(); e.stopPropagation();
  }, true);
  document.addEventListener("focusin", function (e) {
    if (run && !run.layer.contains(e.target)) run.next.focus({ preventScroll: true });
  });
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-tour-start]");
    if (b) { b.focus({ preventScroll: true }); start(); }
  });
  window.addEventListener("scroll", later, true);
  window.addEventListener("resize", later);
  window.addEventListener("le:page", arrive);
  window.addEventListener("hashchange", function () { if (/#tour=\d+$/.test(location.hash)) arrive(); });
  arrive();
})();
