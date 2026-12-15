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

  /* ── Hero→story phone morph ──
     One fixed clone of the story phone starts exactly over the hero phone
     and, while scrolling into Just talk, travels into the sticky story slot
     — the same screen moving between sections. The path is axis-separated:
     first it settles down at the right (hero side, clear of the section
     text), then it slides left into the slot. The real phones stay in flow
     underneath, hidden by html.morph-on. Progress follows the story phone's
     rise to its sticky top (108px), so the morph phone roughly hovers in
     place during the handover, then locks on. */
  var heroPhone = document.querySelector(".phone-hero");
  var storyPhone = document.querySelector(".story .phone");
  var wideMq = window.matchMedia("(min-width: 921px)");
  if (!reduced && heroPhone && storyPhone) {
    var morph = storyPhone.cloneNode(true);
    morph.removeAttribute("data-plx");
    morph.removeAttribute("style");
    morph.classList.add("morph-phone");
    morph.setAttribute("aria-hidden", "true");
    document.body.appendChild(morph);
    var morphShots = morph.querySelectorAll(".screen");
    var numSteps = steps ? steps.length : 0;
    var setMorphShot = function (idx) {
      morphShots.forEach(function (s, i) { s.classList.toggle("on", i === idx); });
    };
    setMorphShot(0);
    if (numSteps && "IntersectionObserver" in window) {
      var morphIO = new IntersectionObserver(function (entries) {
        entries.forEach(function (en) {
          if (en.isIntersecting) setMorphShot(parseInt(en.target.dataset.shot, 10) || 0);
        });
      }, { rootMargin: "-42% 0px -42% 0px" });
      steps.forEach(function (st) { morphIO.observe(st); });
    }
    var morphTicking = false;
    var placeMorph = function () {
      morphTicking = false;
      var on = wideMq.matches;
      document.documentElement.classList.toggle("morph-on", on);
      morph.style.display = on ? "" : "none";
      if (!on) return;
      var a = heroPhone.getBoundingClientRect();
      var b = storyPhone.getBoundingClientRect();
      var vh = window.innerHeight;
      var p = Math.min(1, Math.max(0, (vh - b.top) / Math.max(1, vh - 108)));
      var py = Math.min(1, p / 0.55);
      var px = Math.max(0, Math.min(1, (p - 0.55) / 0.45));
      morph.style.width = (a.width + (b.width - a.width) * py) + "px";
      morph.style.transform = "translate3d(" +
        (a.left + (b.left - a.left) * px) + "px," +
        (a.top + (b.top - a.top) * py) + "px,0)";
    };
    var onMorphScroll = function () {
      if (!morphTicking) { morphTicking = true; window.requestAnimationFrame(placeMorph); }
    };
    window.addEventListener("scroll", onMorphScroll, { passive: true });
    window.addEventListener("resize", onMorphScroll, { passive: true });
    window.addEventListener("load", onMorphScroll);
    placeMorph();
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
