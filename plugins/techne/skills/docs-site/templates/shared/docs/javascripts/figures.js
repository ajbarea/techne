// Figures drawn by docs_hooks/mermaid_svg.py: plays a figure's pulse (figures.css) each
// time the figure comes into view and resets it when the figure leaves, in browsers
// without CSS scroll-triggered animations (where they exist, figures.css does this alone).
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

  // The pulse animations of one figure.
  function runs(figure) {
    var list = figure.getAnimations ? figure.getAnimations({ subtree: true }) : [];
    return list.filter(function (a) {
      return a.animationName === "fig-pulse";
    });
  }

  // Run the pulse from its start, unless it is already running or has run this visit.
  function play(figure) {
    if (figure.dataset.pulse) return;
    figure.dataset.pulse = "played";
    var list = runs(figure);
    for (var i = 0; i < list.length; i++) {
      list[i].currentTime = 0;
      list[i].play();
    }
  }

  // Back to the start, paused, so the next visit plays it whole.
  function reset(figure) {
    delete figure.dataset.pulse;
    var list = runs(figure);
    for (var i = 0; i < list.length; i++) {
      list[i].pause();
      list[i].currentTime = 0;
    }
  }

  // A figure plays when most of it is in view, or when it fills most of the viewport (a
  // figure taller than the screen), and resets once none of it is.
  function init() {
    if (observer) observer.disconnect();
    observer = null;
    var still = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
    var css = window.CSS && CSS.supports && CSS.supports("timeline-trigger: --t view()");
    if (still || css || !("IntersectionObserver" in window)) return;
    var figures = document.querySelectorAll(".md-typeset figure.mermaid-svg[data-motion]");
    if (!figures.length) return;
    observer = new IntersectionObserver(
      function (entries) {
        for (var i = 0; i < entries.length; i++) {
          var e = entries[i];
          var height = e.rootBounds ? e.rootBounds.height : window.innerHeight;
          if (e.intersectionRatio >= 0.6 || e.intersectionRect.height >= 0.6 * height) {
            play(e.target);
          } else if (!e.isIntersecting) {
            reset(e.target);
          }
        }
      },
      { threshold: STEPS },
    );
    for (var i = 0; i < figures.length; i++) observer.observe(figures[i]);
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
