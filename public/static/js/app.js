/* MANU Code Atlas — shared UI: theme, jobs panel, global search, helpers. No inline scripts (CSP). */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  window.Atlas = window.Atlas || {};
  const A = window.Atlas;

  A.el = function (tag, attrs, children) {
    const n = document.createElement(tag);
    for (const k in attrs || {}) {
      if (k === "text") n.textContent = attrs[k];
      else if (k === "class") n.className = attrs[k];
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== null && attrs[k] !== undefined) n.setAttribute(k, attrs[k]);
    }
    (children || []).forEach(c => n.appendChild(typeof c === "string" ? document.createTextNode(c) : c));
    return n;
  };
  A.csrf = function () { const i = $("#csrf-holder input[name=csrfmiddlewaretoken]"); return i ? i.value : ""; };
  A.getJSON = async function (url) {
    const r = await fetch(url, { credentials: "same-origin", headers: { "Accept": "application/json" } });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
  };
  A.postJSON = async function (url, body) {
    const r = await fetch(url, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": A.csrf() }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
  };
  A.badge = function (text, cls) { return A.el("span", { class: "badge " + (cls || text), text: text }); };
  A.toast = function (msg, actionLabel, action) {
    const t = A.el("div", { class: "toast", role: "status" }, [A.el("span", { text: msg })]);
    if (actionLabel) t.appendChild(A.el("button", { class: "btn sm primary", text: actionLabel, onclick: action }));
    t.appendChild(A.el("button", { class: "btn sm", text: "×", "aria-label": "Dismiss", onclick: () => t.remove() }));
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 12000);
  };

  // theme (Light / Dark segmented switch)
  function markTheme() {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    $$("[data-theme-set]").forEach(b => { b.classList.toggle("on", b.dataset.themeSet === cur); b.setAttribute("aria-pressed", b.dataset.themeSet === cur ? "true" : "false"); });
  }
  $$("[data-theme-set]").forEach(b => b.addEventListener("click", () => {
    const cur = b.dataset.themeSet;
    document.documentElement.setAttribute("data-theme", cur);
    try { localStorage.setItem("atlas-theme", cur); } catch (e) {}
    markTheme();
    document.dispatchEvent(new CustomEvent("atlas:theme", { detail: cur }));
  }));
  markTheme();

  // auto-submit selects
  $$("select[data-autosubmit]").forEach(s => s.addEventListener("change", () => s.form.submit()));
  // confirm buttons
  $$("[data-confirm]").forEach(b => b.addEventListener("click", e => { if (!confirm(b.dataset.confirm)) e.preventDefault(); }));

  // jobs panel
  const bottom = $("#bottom");
  if (bottom) {
    const head = $("#bottom-h"), body = $("#jobs-body"), count = $("#jobs-count");
    const toggle = () => { bottom.classList.toggle("open"); head.setAttribute("aria-expanded", bottom.classList.contains("open")); };
    head.addEventListener("click", toggle);
    head.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
    let wasActive = bottom.dataset.active === "1";
    if (wasActive) bottom.classList.add("open");
    const poll = async () => {
      let delay = 8000;
      try {
        const q = bottom.dataset.project ? "?project=" + bottom.dataset.project : "";
        const data = await A.getJSON(bottom.dataset.endpoint + q);
        body.innerHTML = "";
        let active = 0, failed = 0;
        data.jobs.forEach(j => {
          if (j.status === "queued" || j.status === "running") active++;
          if (j.status === "failed") failed++;
          const bar = A.el("div", { class: "bar" }, [A.el("i", { style: "width:" + j.progress + "%" })]);
          const row = A.el("div", { class: "job" }, [
            A.badge(j.status), A.el("span", { text: j.kind + (j.scan ? " #" + j.scan : "") + " · " + j.project }),
            bar, A.el("span", { class: "muted", text: j.error || j.message || "" }),
            (j.status === "queued" || j.status === "running")
              ? A.el("form", { method: "post", action: "/jobs/" + j.id + "/cancel/" }, [
                  A.el("input", { type: "hidden", name: "csrfmiddlewaretoken", value: A.csrf() }),
                  A.el("input", { type: "hidden", name: "next", value: location.pathname + location.search }),
                  A.el("button", { class: "btn sm", type: "submit", text: "Cancel" })])
              : (j.status === "failed" || j.status === "cancelled")
                ? A.el("form", { method: "post", action: "/jobs/" + j.id + "/retry/" }, [
                    A.el("input", { type: "hidden", name: "csrfmiddlewaretoken", value: A.csrf() }),
                    A.el("input", { type: "hidden", name: "next", value: location.pathname + location.search }),
                    A.el("button", { class: "btn sm", type: "submit", text: "Retry" })])
                : A.el("span")
          ]);
          body.appendChild(row);
        });
        if (!data.jobs.length) body.appendChild(A.el("div", { class: "muted", text: "No jobs yet." }));
        const queuedOnly = data.jobs.some(j => j.status === "queued") && !data.jobs.some(j => j.status === "running");
        const noWorker = data.worker === false && queuedOnly;
        bottom.classList.toggle("no-worker", noWorker);
        count.textContent = noWorker ? "waiting: worker not running" : (active ? active + " running" : (failed ? failed + " failed recently" : "idle"));
        if (noWorker && !document.querySelector("[data-scan-wait]") && !bottom.classList.contains("open")) { bottom.classList.add("open"); head.setAttribute("aria-expanded", "true"); }
        if (noWorker && !document.querySelector("[data-scan-wait]") && !body.querySelector(".worker-help")) body.prepend(A.el("div", { class: "alert warning worker-help",
          text: "No background worker is running, so scans stay queued. Restart Atlas, or run \"python manage.py atlas_worker\" in a second terminal." }));
        if (wasActive && !active) {
          if (!document.querySelector("[data-scan-wait]")) A.toast("Scan finished.", "Show results", () => location.reload());
        }
        wasActive = active > 0;
        delay = active ? 1500 : 8000;
      } catch (e) { count.textContent = "unavailable"; }
      setTimeout(poll, delay);
    };
    poll();
  }

  // global search
  const gs = $("#gsearch"), gr = $("#gsearch-results");
  if (gs) {
    let timer = null, sel = -1, items = [];
    const sep = gs.dataset.endpoint.includes("?") ? "&" : "?";
    const go = (it) => {
      if (!it) { location.href = gs.dataset.symbols + "?q=" + encodeURIComponent(gs.value); return; }
      if (it.type === "file") location.href = gs.dataset.explorer + "?file=" + encodeURIComponent(it.path);
      else location.href = gs.dataset.symbols + "?q=" + encodeURIComponent(gs.value) + "&id=" + it.symbol_id;
    };
    const render = () => {
      gr.innerHTML = "";
      items.forEach((it, i) => {
        const a = A.el("a", { href: "#", class: i === sel ? "sel" : "", role: "option" },
          [A.el("span", { class: "kind-ico k-" + it.type, text: ({ file: "F", class: "C", function: "ƒ", method: "m", component: "◇", interface: "I" })[it.type] || "·" }),
           " " + it.label, A.el("small", { text: it.path + (it.line ? ":" + it.line : "") + " · " + it.match })]);
        a.addEventListener("click", e => { e.preventDefault(); go(it); });
        gr.appendChild(a);
      });
      gr.style.display = items.length ? "block" : "none";
    };
    gs.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        if (gs.value.trim().length < 2) { items = []; render(); return; }
        try { items = (await A.getJSON(gs.dataset.endpoint + sep + "q=" + encodeURIComponent(gs.value.trim()))).results; sel = -1; render(); } catch (e) {}
      }, 160);
    });
    gs.addEventListener("keydown", e => {
      if (e.key === "ArrowDown") { sel = Math.min(items.length - 1, sel + 1); render(); e.preventDefault(); }
      else if (e.key === "ArrowUp") { sel = Math.max(-1, sel - 1); render(); e.preventDefault(); }
      else if (e.key === "Enter") { go(items[sel]); e.preventDefault(); }
      else if (e.key === "Escape") { gr.style.display = "none"; }
    });
    document.addEventListener("click", e => { if (!gr.contains(e.target) && e.target !== gs) gr.style.display = "none"; });
    document.addEventListener("keydown", e => {
      if (e.key === "/" && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") { e.preventDefault(); gs.focus(); }
    });
  }

  // charts (Chart.js loaded on pages that need it). Colours come from CSS variables so both themes match.
  const charts = [];
  A.charts = function () {
    if (!window.Chart) return;
    const css = getComputedStyle(document.documentElement);
    const v = (n) => css.getPropertyValue(n).trim();
    Chart.defaults.color = v("--faint");
    Chart.defaults.borderColor = v("--sep");
    Chart.defaults.font.family = "'Plus Jakarta Sans', sans-serif";
    Chart.defaults.font.weight = 600;
    Chart.defaults.plugins.tooltip.backgroundColor = v("--solid");
    Chart.defaults.plugins.tooltip.titleColor = v("--text");
    Chart.defaults.plugins.tooltip.bodyColor = v("--muted");
    Chart.defaults.plugins.tooltip.borderColor = v("--rim");
    Chart.defaults.plugins.tooltip.borderWidth = 1;
    Chart.defaults.plugins.tooltip.cornerRadius = 12;
    Chart.defaults.plugins.tooltip.padding = 10;
    const palette = ["--c1", "--c2", "--c3", "--c4", "--c5", "--c6", "--c7", "--c8"].map(v);
    const named = { verified: v("--verified"), high: v("--high"), low: v("--low"), unresolved: v("--unresolved"),
      python: v("--c1"), typescript: v("--c3"), javascript: v("--c2") };
    $$("canvas[data-chart]").forEach(c => {
      if (c.dataset.done) return;
      c.dataset.done = "1";
      const data = JSON.parse(document.getElementById(c.dataset.source).textContent);
      const labels = Object.keys(data), values = Object.values(data);
      const doughnut = c.dataset.chart === "doughnut";
      const colors = labels.map((l, i) => named[l] || palette[i % palette.length]);
      charts.push(new Chart(c, {
        type: c.dataset.chart,
        data: { labels, datasets: [{ data: values, backgroundColor: colors, borderWidth: 0, borderRadius: doughnut ? 8 : 10,
          borderSkipped: false, spacing: doughnut ? 3 : 0, maxBarThickness: 26, hoverOffset: 6 }] },
        options: { responsive: true, maintainAspectRatio: false,
          plugins: { legend: { display: doughnut, position: "right", labels: { usePointStyle: true, pointStyle: "circle", boxWidth: 8, padding: 14, color: v("--muted") } } },
          scales: doughnut ? {} : { y: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: v("--sep") }, border: { display: false } },
                                    x: { grid: { display: false }, border: { display: false } } },
          cutout: "70%" }
      }));
    });
  };
  document.addEventListener("atlas:theme", () => {
    charts.splice(0).forEach(ch => { ch.canvas.dataset.done = ""; ch.destroy(); });
    A.charts();
  });
  if (document.readyState !== "loading") A.charts(); else document.addEventListener("DOMContentLoaded", A.charts);
})();

// Live scan progress on the waiting page: polls the jobs API, updates stages, opens results when done.
(function () {
  const box = document.querySelector("[data-scan-wait]");
  if (!box) return;
  const pctEl = box.querySelector("[data-sw-pct]"), msgEl = box.querySelector("[data-sw-msg]"),
        bar = box.querySelector("[data-sw-bar]"), note = box.querySelector("[data-sw-note]"),
        steps = [...box.querySelectorAll(".sw-steps li")], jobId = +box.dataset.job;
  let queuedSince = Date.now(), shown = -1;
  const paint = (p, msg) => {
    if (p !== shown) { pctEl.textContent = p; bar.firstElementChild.style.width = p + "%"; bar.setAttribute("aria-valuenow", p); shown = p; }
    if (msg) msgEl.textContent = msg;
    let cur = 0; steps.forEach((li, i) => { if (p >= +li.dataset.from) cur = i; });
    steps.forEach((li, i) => { li.classList.toggle("done", i < cur || p >= 100); li.classList.toggle("now", i === cur && p < 100); });
  };
  const tick = async () => {
    let delay = 700;
    try {
      const r = await fetch(box.dataset.endpoint, { headers: { "Accept": "application/json" }, credentials: "same-origin" });
      const data = await r.json();
      const job = data.jobs.find(j => j.id === jobId) || data.jobs[0];
      if (!job) { location.reload(); return; }
      if (job.status === "succeeded") { paint(100, "Done. Opening the results"); box.classList.add("ok"); setTimeout(() => location.reload(), 700); return; }
      if (job.status === "failed" || job.status === "cancelled") {
        box.classList.add("bad"); msgEl.textContent = job.status === "failed" ? "The scan failed: " + (job.error || "unknown error") : "The scan was cancelled.";
        note.hidden = false; note.textContent = "Use Rescan in the top bar to try again."; return;
      }
      paint(job.progress || 0, job.message || (job.status === "queued" ? "Waiting for the background worker" : ""));
      if (job.status === "queued" && data.worker === false && Date.now() - queuedSince > 4000) {
        note.hidden = false;
        note.textContent = "No background worker is running, so the scan cannot start. Restart Atlas with \"python manage.py atlas_serve\", or run \"python manage.py atlas_worker\" in a second terminal.";
      } else if (job.status !== "queued") { note.hidden = true; }
    } catch (e) { delay = 2000; }
    setTimeout(tick, delay);
  };
  tick();
})();

// Opening animation: plays once per browser session, click or key skips it.
(function () {
  const root = document.documentElement, intro = document.getElementById("intro");
  if (!intro || !root.classList.contains("intro-on")) return;
  let done = false;
  const finish = () => {
    if (done) return; done = true;
    try { sessionStorage.setItem("atlas-intro", "1"); } catch (e) {}
    root.classList.add("intro-out");
    setTimeout(() => root.classList.remove("intro-on", "intro-out"), 700);
  };
  setTimeout(finish, 2100);
  intro.addEventListener("click", finish);
  document.addEventListener("keydown", finish, { once: true });
})();
