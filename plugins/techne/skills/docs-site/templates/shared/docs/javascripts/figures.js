// Figures drawn by docs_hooks/mermaid_svg.py: plays a figure's pulse (figures.css) each
// time the figure comes into view and resets it when the figure leaves. It drives the
// pulse in every browser; figures.css's CSS scroll trigger serves only readers without
// scripts, as it re-checks on scroll alone and so misses a figure a tab or a details reveals.
//
// The canonical copy is in techne (plugins/techne/skills/docs-site/templates/shared/);
// edit it there and run the docs-site sync, never in a site.
(function () {
  "use strict";
  var observer = null;
  var resize = null;
  var sizes = new Map();
  // Drawings on screen that have not played yet, measured on each scroll, resize or layout frame.
  var watching = new Set();
  var queued = false;
  // The observer also calls back at every 10% of a drawing's visible area; a wide drawing's
  // visible area changes by less than 10% as its height comes into view, so toggle and
  // ResizeObserver also schedule a check when layout moves with no scroll.
  var STEPS = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1];

  // The pulse animations of one drawing (a figure holds one, or a wide one and its twin
  // turned down the page, of which the container query shows one).
  function runs(drawing) {
    var list = drawing.getAnimations ? drawing.getAnimations({ subtree: true }) : [];
    return list.filter(function (a) {
      return a.animationName === "fig-pulse";
    });
  }

  // Run the pulse from its start, unless it is already running or has run this visit.
  function play(drawing) {
    if (drawing.dataset.pulse) return;
    drawing.dataset.pulse = "played";
    var list = runs(drawing);
    for (var i = 0; i < list.length; i++) {
      list[i].currentTime = 0;
      list[i].play();
    }
  }

  // Back to the start, paused, so the next visit plays it whole.
  function reset(drawing) {
    delete drawing.dataset.pulse;
    var list = runs(drawing);
    for (var i = 0; i < list.length; i++) {
      list[i].pause();
      list[i].currentTime = 0;
    }
  }

  // A drawing plays once 60% of its height is in view (60% of the viewport's, for one taller
  // than the screen). Height alone counts: a drawing wider than its column scrolls sideways
  // inside the figure, so its visible area may never grow large. The observer only says
  // when a drawing comes on screen or leaves it (and resets it then); while it is on screen
  // and has not played, its height is measured on every scroll and resize frame.
  function seen(drawing) {
    var box = drawing.getBoundingClientRect();
    var view = window.innerHeight;
    var need = 0.6 * Math.min(box.height, view);
    var shown = Math.min(box.bottom, view) - Math.max(box.top, 0);
    return need > 0 && shown >= need;
  }

  function check() {
    queued = false;
    watching.forEach(function (drawing) {
      if (seen(drawing)) {
        watching.delete(drawing);
        play(drawing);
      }
    });
  }

  function schedule() {
    if (!queued && watching.size) {
      queued = true;
      requestAnimationFrame(check);
    }
  }

  // Each drawing is watched on its own: the twin a resize reveals then plays too, and a
  // drawing that is not shown (display:none, a closed details or tab) never intersects.
  function init() {
    if (observer) observer.disconnect();
    if (resize) resize.disconnect();
    observer = null;
    resize = null;
    sizes.clear();
    watching.clear();
    var still = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (still || !("IntersectionObserver" in window)) return;
    var figures = document.querySelectorAll(".md-typeset figure.mermaid-svg[data-motion]");
    if (!figures.length) return;
    observer = new IntersectionObserver(function (entries) {
      for (var i = 0; i < entries.length; i++) {
        var e = entries[i];
        if (e.isIntersecting) {
          if (!e.target.dataset.pulse) watching.add(e.target);
        } else {
          watching.delete(e.target);
          reset(e.target);
        }
      }
      schedule();
    }, { threshold: STEPS });
    var targets = new Set();
    if (document.body) targets.add(document.body);
    for (var i = 0; i < figures.length; i++) {
      var box = figures[i].closest(".md-typeset");
      if (box) targets.add(box);
      var drawings = figures[i].querySelectorAll(":scope > svg");
      for (var j = 0; j < drawings.length; j++) observer.observe(drawings[j]);
    }
    if ("ResizeObserver" in window) {
      resize = new ResizeObserver(function (entries) {
        var changed = false;
        for (var i = 0; i < entries.length; i++) {
          var e = entries[i];
          var rect = e.contentRect;
          var prev = sizes.get(e.target);
          if (!prev || prev.w !== rect.width || prev.h !== rect.height) {
            sizes.set(e.target, { w: rect.width, h: rect.height });
            if (prev) changed = true;
          }
        }
        if (changed) schedule();
      });
      targets.forEach(function (el) {
        resize.observe(el);
      });
    }
  }

  window.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("resize", schedule, { passive: true });
  // toggle on <details> does not bubble, so listen in the capture phase.
  document.addEventListener("toggle", schedule, { capture: true, passive: true });

  // Zensical's instant navigation swaps the page without a reload; document$ fires for each.
  if (window.document$ && typeof window.document$.subscribe === "function") {
    window.document$.subscribe(init);
  } else if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
