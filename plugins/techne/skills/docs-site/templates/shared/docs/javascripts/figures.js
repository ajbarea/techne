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
  // Every 5%, so the height check runs often as a drawing comes in: a tall or a clipped
  // drawing never reaches a visible area of 60%.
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

  // A drawing plays once 60% of its height is in view (60% of the viewport's, for one taller
  // than the screen), and resets once none of it is. Height alone counts: a drawing wider
  // than its column scrolls sideways inside the figure, so its visible area may never reach
  // 60%. Each drawing is watched on its own: the twin a resize reveals then plays too, and
  // a drawing that is not shown (display:none, a closed details or tab) never counts.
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
          var need = 0.6 * Math.min(e.boundingClientRect.height, height);
          if (e.isIntersecting && need > 0 && e.intersectionRect.height >= need) {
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
