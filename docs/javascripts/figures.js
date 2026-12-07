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
  // Every 5%: a figure taller than the viewport never reaches a ratio of 0.6, so its
  // callback has to fire on the way for the fill check to see it.
  var STEPS = [];
  for (var t = 0; t <= 20; t++) STEPS.push(t / 20);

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

  // A drawing plays when most of it is in view, or when it fills most of the viewport (a
  // figure taller than the screen), and resets once none of it is. Each drawing is watched
  // on its own: the twin a resize reveals then plays too, and a drawing that is not shown
  // (display:none, a closed details or tab) never counts as seen.
  function init() {
    if (observer) observer.disconnect();
    observer = null;
    var still = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (still || !("IntersectionObserver" in window)) return;
    var figures = document.querySelectorAll(".md-typeset figure.mermaid-svg[data-motion]");
    if (!figures.length) return;
    observer = new IntersectionObserver(
      function (entries) {
        for (var i = 0; i < entries.length; i++) {
          var e = entries[i];
          var height = e.rootBounds ? e.rootBounds.height : window.innerHeight;
          var shown = e.isIntersecting && height > 0 && e.intersectionRect.height > 0;
          if (shown && (e.intersectionRatio >= 0.6 || e.intersectionRect.height >= 0.6 * height)) {
            play(e.target);
          } else if (!e.isIntersecting) {
            reset(e.target);
          }
        }
      },
      { threshold: STEPS },
    );
    for (var i = 0; i < figures.length; i++) {
      var drawings = figures[i].querySelectorAll(":scope > svg");
      for (var j = 0; j < drawings.length; j++) observer.observe(drawings[j]);
    }
  }

  // Zensical's instant navigation swaps the page without a reload; document$ fires for each.
  if (window.document$ && typeof window.document$.subscribe === "function") {
    window.document$.subscribe(init);
  } else if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
