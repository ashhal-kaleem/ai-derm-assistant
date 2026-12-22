// Motion layer.
//
// Adds the .js class (so the reveal animations only apply when this script
// actually runs), staggers the elements marked data-reveal, and drives the
// progress bar during the analyse wait. Removing this file leaves a working,
// fully readable site.
(function () {
  "use strict";

  var root = document.documentElement;
  root.classList.add("js");

  var REDUCED =
    window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function stagger(selector) {
    var nodes = document.querySelectorAll(selector);
    for (var i = 0; i < nodes.length; i += 1) {
      nodes[i].style.setProperty("--d", String(i));
    }
  }

  // Order matters: this is the order the eye should travel down the page.
  stagger(
    "[data-reveal], .line-mask, header > *, main > *, .scan-grid > *, .clin-grid > *"
  );

  // The analyse wait. There is no real progress to report, so the bar eases
  // toward 92% and stays there until the request finishes or fails.
  window.DermassistProgress = {
    start: function (bar) {
      if (!bar || REDUCED) return function () {};
      var fill = bar.firstElementChild;
      bar.classList.remove("hidden");
      var steps = [18, 38, 57, 71, 82, 88, 92];
      var i = 0;
      fill.style.width = steps[0] + "%";
      var timer = setInterval(function () {
        i = Math.min(i + 1, steps.length - 1);
        fill.style.width = steps[i] + "%";
      }, 1900);
      return function stop() {
        clearInterval(timer);
        bar.classList.add("hidden");
        fill.style.width = "0%";
      };
    },
  };
})();
