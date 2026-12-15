/* FridayOS showcase behaviours. Progressive enhancement: page is complete
   without JS except parallax/typewriter flourishes. */
(function () {
  "use strict";
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ── Reveal on scroll ── */
  var revealEls = document.querySelectorAll("[data-reveal]");
  if ("IntersectionObserver" in window && !reduced) {
    var revealIO = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) { en.target.classList.add("in"); revealIO.unobserve(en.target); }
      });
    }, { threshold: 0.12, rootMargin: "0px 0px -6% 0px" });
    revealEls.forEach(function (el) { revealIO.observe(el); });
  } else {
    revealEls.forEach(function (el) { el.classList.add("in"); });
  }

  /* ── Parallax: translate [data-plx] layers against viewport centre ── */
  var layers = reduced ? [] : Array.prototype.slice.call(document.querySelectorAll("[data-plx]"));
  if (layers.length) {
    var ticking = false;
    var update = function () {
      ticking = false;
      var vh = window.innerHeight;
      layers.forEach(function (el) {
        var r = el.getBoundingClientRect();
        if (r.bottom < -100 || r.top > vh + 100) return;
        var off = (r.top + r.height / 2 - vh / 2) * parseFloat(el.dataset.plx || "0.08");
        el.style.transform = "translate3d(0," + off.toFixed(1) + "px,0)";
      });
    };
    var onScroll = function () {
      if (!ticking) { ticking = true; window.requestAnimationFrame(update); }
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    update();
  }

  /* ── Sticky phone screenshots synced to story steps ── */
  var shots = document.querySelectorAll(".story .phone .screen");
  var steps = document.querySelectorAll(".step[data-shot]");
  if (shots.length && steps.length && "IntersectionObserver" in window) {
    var setActive = function (idx) {
      shots.forEach(function (s, i) { s.classList.toggle("on", i === idx); });
      steps.forEach(function (st, i) { st.classList.toggle("active", i === idx); });
    };
    var stepIO = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) setActive(parseInt(en.target.dataset.shot, 10) || 0);
      });
    }, { rootMargin: "-42% 0px -42% 0px" });
    steps.forEach(function (st) { stepIO.observe(st); });
  }

  /* ── Spotlight mock: typewriter cycling canned questions ── */
  var pairs = [
    ["summarise this document", "TL;DR — three action items, one deadline on Friday. The full summary is in your chat."],
    ["15% * 48200", "7,230"],
    ["what's my net worth this month?", "Up a little vs last month (demo data) — cash, investments and retirement, all in Networth."],
    ["hey friday, porch light off", "Porch light off — heard and spoken by the local model, nothing sent to a cloud."],
    ["launch the budget app", "Opening Actual Budget…"]
  ];
  var qEl = document.getElementById("spotQ");
  var aEl = document.getElementById("spotA");
  var aText = document.getElementById("spotAText");
  if (qEl && aEl && aText && !reduced) {
    var idx = 0, running = false, timers = [];
    var later = function (fn, ms) { timers.push(setTimeout(fn, ms)); };
    var stop = function () { timers.forEach(clearTimeout); timers = []; running = false; };
    var cycle = function () {
      if (!running) return;
      var pair = pairs[idx % pairs.length];
      aEl.classList.remove("show");
      qEl.textContent = "";
      var i = 0;
      var type = function () {
        if (!running) return;
        qEl.textContent = pair[0].slice(0, ++i);
        if (i < pair[0].length) later(type, 42);
        else later(function () {
          if (!running) return;
          aText.textContent = pair[1];
          aEl.classList.add("show");
          idx++;
          later(cycle, 3400);
        }, 420);
      };
      type();
    };
    var spotIO = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting && !running) { running = true; cycle(); }
        else if (!en.isIntersecting && running) stop();
      });
    }, { threshold: 0.35 });
    spotIO.observe(qEl);
  } else if (aEl) {
    aEl.classList.add("show");
  }
})();
