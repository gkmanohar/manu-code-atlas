/* Read-only source viewer (CodeMirror 5) with relation markers and graph/source navigation. */
(function () {
  "use strict";
  const A = window.Atlas, el = A.el;
  const host = document.getElementById("code");
  if (!host || !window.CodeMirror) return;
  const MODES = { python: "python", javascript: "javascript", typescript: { name: "javascript", typescript: true }, json: { name: "javascript", json: true },
    html: "htmlmixed", css: "css", markdown: "markdown", java: "text/x-java", c: "text/x-csrc", cpp: "text/x-c++src", csharp: "text/x-csharp",
    go: "go", rust: "rust", php: "php", kotlin: "text/x-kotlin" };
  const COLORS = { verified: "--verified", high: "--high", low: "--low", unresolved: "--unresolved" };
  const css = getComputedStyle(document.documentElement);
  const scanQ = host.dataset.scan ? "&scan=" + host.dataset.scan : "";
  let cm = null, byLine = {};

  function goLine(n) {
    if (!cm || !n) return;
    const line = Math.max(0, parseInt(n, 10) - 1);
    cm.setCursor({ line, ch: 0 });
    cm.scrollIntoView({ line, ch: 0 }, 160);
    cm.getAllMarks().forEach(m => m.clear());
    cm.eachLine(l => cm.removeLineClass(l, "background", "cm-hl-line"));
    cm.addLineClass(line, "background", "cm-hl-line");
    showLine(line + 1);
  }

  function showLine(n) {
    const box = document.getElementById("line-rels");
    if (!box) return;
    const rels = byLine[n] || [];
    box.innerHTML = "";
    if (!rels.length) { box.textContent = "No relations start on line " + n + "."; return; }
    rels.forEach(r => {
      const tgt = r.dst_path ? el("a", { href: host.dataset.explorer + "?file=" + encodeURIComponent(r.dst_path) + (r.dst_line ? "&line=" + r.dst_line : "") + scanQ, class: "path", text: r.target })
                             : el("span", { class: "path", text: r.target });
      box.appendChild(el("div", { class: "rel" }, [el("div", { class: "rel-h" }, [A.badge(r.kind, ""), A.badge(r.confidence)]), tgt]));
    });
  }

  A.getJSON(host.dataset.src).then(data => {
    if (data.changed_since_scan) document.getElementById("changed-note").style.display = "";
    cm = CodeMirror(host, { value: data.text, mode: MODES[data.language] || null, readOnly: true, lineNumbers: true, theme: "atlas",
      gutters: ["rels", "CodeMirror-linenumbers"], viewportMargin: 50, lineWrapping: false });
    cm.setSize("100%", "100%");
    data.marks.forEach(m => { (byLine[m.line] = byLine[m.line] || []).push(m); });
    Object.entries(byLine).forEach(([ln, rels]) => {
      const worst = rels.map(r => r.confidence).sort((a, b) => ["verified", "high", "low", "unresolved"].indexOf(b) - ["verified", "high", "low", "unresolved"].indexOf(a))[0];
      const dot = el("div", { class: "rel-marker", title: rels.map(r => r.kind + " → " + r.target + " (" + r.confidence + ")").join("\n") });
      dot.style.background = css.getPropertyValue(COLORS[worst] || "--faint");
      cm.setGutterMarker(parseInt(ln, 10) - 1, "rels", dot);
    });
    cm.on("gutterClick", (_cm, line) => goLine(line + 1));
    cm.on("cursorActivity", () => showLine(cm.getCursor().line + 1));
    if (host.dataset.line) setTimeout(() => goLine(host.dataset.line), 30);
  }).catch(e => { host.appendChild(el("div", { class: "empty", text: "Cannot display this file: " + e.message })); });

  document.querySelectorAll("[data-line]").forEach(a => {
    if (a === host) return;
    a.addEventListener("click", e => { e.preventDefault(); goLine(a.dataset.line); });
  });
})();
