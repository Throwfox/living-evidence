/* Living Evidence: plotting helpers, from docs/design/dashboard/mock/assets/plot.js.
   Vanilla JS, no dependencies.

   One log-2 scale is used everywhere (index strips and question forest plots),
   so a value sits at the same place on every page:
     domain 1/8 .. 8, the null value 1 in the middle, labelled ticks 0.25 0.5 1 2 4.

   Markup hooks (drawn on DOMContentLoaded and redrawn when their width changes):
     <svg class="le-axis"   data-le-axis></svg>
     <svg class="le-strip"  data-le-strip data-values="0.20,0.89,1.05,1.33" data-kind="HR"></svg>
     <svg class="le-forest" data-le-forest data-est="1.05" data-lo="0.80" data-hi="1.39" data-kind="HR"></svg>

   Each SVG is drawn at its real pixel width, so text and dots keep the same
   size in any column width; only the positions stretch.

   Rules (see design-spec.md, "Charts"):
   - Every marker is the same size: studies are not weighted or pooled.
   - An interval that runs past the scale ends in an arrow at the edge.
   - An estimate outside the scale is drawn as a triangle at the edge; the
     number in the table is the real value.
   - A missing interval draws the estimate only.
   - Different ratio kinds (HR, RR, OR, IRR) are never drawn on one axis.
*/
(function () {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";
  var DOMAIN = [0.125, 8];
  var TICKS = [0.25, 0.5, 1, 2, 4];
  var C = { ink: "#112E45", grid: "#EDF1F4", nul: "#8A9BA8", range: "#C9D6DF", label: "#5B6F7D", white: "#FFFFFF" };

  /* Position of value v on a plot w pixels wide. */
  function x(v, w) {
    var lo = Math.log2(DOMAIN[0]);
    var hi = Math.log2(DOMAIN[1]);
    var t = (Math.log2(v) - lo) / (hi - lo);
    return Math.max(0, Math.min(1, t)) * w;
  }
  function inDomain(v) { return v >= DOMAIN[0] && v <= DOMAIN[1]; }
  function num(s) { var n = parseFloat(s); return isFinite(n) && n > 0 ? n : null; }
  function fmt(v) { return Number(Math.round(Number(v + "e2")) + "e-2").toFixed(2); }
  function el(name, attrs, parent) {
    var e = document.createElementNS(NS, name);
    for (var k in attrs) { if (Object.prototype.hasOwnProperty.call(attrs, k)) e.setAttribute(k, attrs[k]); }
    if (parent) parent.appendChild(e);
    return e;
  }
  function width(svg) { return Math.round(svg.getBoundingClientRect().width) || 240; }
  function reset(svg, w, h) {
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    svg.setAttribute("viewBox", "0 0 " + w + " " + h);
    svg.setAttribute("role", "img");
    svg.setAttribute("focusable", "false");
  }
  function grid(svg, w, h) {
    var d = "";
    TICKS.forEach(function (t) { if (t !== 1) d += "M" + x(t, w) + " 3V" + (h - 3); });
    el("path", { d: d, stroke: C.grid, "stroke-width": 1, fill: "none" }, svg);
    el("path", { d: "M" + x(1, w) + " 0V" + h, stroke: C.nul, "stroke-width": 1, "stroke-dasharray": "2 2" }, svg);
  }
  function triangle(svg, w, side, cy, s) {
    var d = side === "left"
      ? "M0 " + cy + "L" + (s * 1.6) + " " + (cy - s) + "V" + (cy + s) + "Z"
      : "M" + w + " " + cy + "L" + (w - s * 1.6) + " " + (cy - s) + "V" + (cy + s) + "Z";
    el("path", { d: d, fill: C.ink }, svg);
  }

  function drawAxis(svg) {
    var w = width(svg), h = 30;
    reset(svg, w, h);
    /* The arm the ratios are turned to: named by the page, "GLP-1 RA" here. */
    var arm = svg.getAttribute("data-arm") || document.documentElement.getAttribute("data-arm") || "GLP-1 RA";
    svg.setAttribute("aria-label", "Log scale from 0.25 to 4. Left of 1 is lower risk with " + arm + "; right of 1 is higher risk.");
    var g = el("g", { "font-size": 12, fill: C.label, "text-anchor": "middle" }, svg);
    TICKS.forEach(function (t) {
      var tx = el("text", { x: x(t, w), y: 11 }, g);
      if (t === 1) { tx.setAttribute("fill", C.ink); tx.setAttribute("font-weight", 700); }
      tx.textContent = String(t);
    });
    var g2 = el("g", { "font-size": 11, fill: C.label }, svg);
    var a = el("text", { x: x(1, w) - 6, y: 27, "text-anchor": "end" }, g2);
    a.textContent = w >= 300 && arm.length <= 14 ? "\u2190 lower with " + arm : "\u2190 lower";
    var b = el("text", { x: x(1, w) + 6, y: 27 }, g2);
    b.textContent = "higher \u2192";
  }

  /* Index strip: a light band from the lowest to the highest estimate,
     and one dot per study estimate. */
  function drawStrip(svg) {
    var vals = (svg.getAttribute("data-values") || "").split(",").map(num).filter(function (v) { return v !== null; });
    var kind = svg.getAttribute("data-kind") || "Ratio";
    var w = width(svg), h = 24, cy = 12;
    reset(svg, w, h);
    grid(svg, w, h);
    if (!vals.length) { svg.setAttribute("aria-label", "No estimates"); return; }
    var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
    if (vals.length > 1) {
      el("rect", { x: x(mn, w), y: cy - 3, width: Math.max(1, x(mx, w) - x(mn, w)), height: 6, rx: 3, fill: C.range }, svg);
    }
    vals.forEach(function (v) {
      if (inDomain(v)) el("circle", { cx: x(v, w), cy: cy, r: 4, fill: C.ink, stroke: C.white, "stroke-width": 1 }, svg);
      else triangle(svg, w, v < DOMAIN[0] ? "left" : "right", cy, 4.5);
    });
    svg.setAttribute("aria-label", vals.length > 1
      ? kind + "s from " + fmt(mn) + " to " + fmt(mx) + " across " + vals.length + " estimates shown"
      : kind + " " + fmt(mn));
  }

  /* Question forest row: interval line, arrows where it leaves the scale, dot.
     An estimate off the scale becomes a triangle at that edge, which then also
     stands for the interval running past it. */
  function drawForest(svg) {
    var est = num(svg.getAttribute("data-est"));
    var lo = num(svg.getAttribute("data-lo"));
    var hi = num(svg.getAttribute("data-hi"));
    var kind = svg.getAttribute("data-kind") || "Ratio";
    var w = width(svg), h = 28, cy = 14;
    reset(svg, w, h);
    grid(svg, w, h);
    var estOffL = est !== null && est < DOMAIN[0];
    var estOffR = est !== null && est > DOMAIN[1];
    if (lo !== null && hi !== null) {
      var clipL = lo < DOMAIN[0], clipR = hi > DOMAIN[1];
      var x1 = clipL ? (estOffL ? 10 : 7) : x(lo, w);
      var x2 = clipR ? (estOffR ? w - 10 : w - 7) : x(hi, w);
      el("path", { d: "M" + x1 + " " + cy + "H" + x2, stroke: C.ink, "stroke-width": 2, fill: "none" }, svg);
      if (clipL && !estOffL) el("path", { d: "M0 " + cy + "L7 " + (cy - 4) + "V" + (cy + 4) + "Z", fill: C.ink }, svg);
      if (clipR && !estOffR) el("path", { d: "M" + w + " " + cy + "L" + (w - 7) + " " + (cy - 4) + "V" + (cy + 4) + "Z", fill: C.ink }, svg);
    }
    if (est !== null) {
      if (inDomain(est)) el("circle", { cx: x(est, w), cy: cy, r: 5, fill: C.ink, stroke: C.white, "stroke-width": 1.5 }, svg);
      else triangle(svg, w, estOffL ? "left" : "right", cy, 6);
    }
    var label = kind + " " + (est !== null ? fmt(est) : "not reported");
    label += (lo !== null && hi !== null) ? ", 95% interval " + fmt(lo) + " to " + fmt(hi) : ", interval not reported";
    svg.setAttribute("aria-label", label);
  }

  function drawOne(svg) {
    if (svg.hasAttribute("data-le-axis")) drawAxis(svg);
    else if (svg.hasAttribute("data-le-strip")) drawStrip(svg);
    else if (svg.hasAttribute("data-le-forest")) drawForest(svg);
  }
  function drawAll(root) {
    var list = (root || document).querySelectorAll("svg[data-le-axis], svg[data-le-strip], svg[data-le-forest]");
    Array.prototype.forEach.call(list, drawOne);
    if (window.ResizeObserver) {
      var ro = new ResizeObserver(function (entries) {
        entries.forEach(function (en) {
          var w = Math.round(en.contentRect.width);
          if (w && String(w) !== en.target.getAttribute("data-w")) { en.target.setAttribute("data-w", String(w)); drawOne(en.target); }
        });
      });
      Array.prototype.forEach.call(list, function (s) { ro.observe(s); });
    }
  }

  window.LEPlot = { x: x, DOMAIN: DOMAIN, TICKS: TICKS, drawAxis: drawAxis, drawStrip: drawStrip, drawForest: drawForest, drawAll: drawAll };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { drawAll(); });
  else drawAll();
})();
