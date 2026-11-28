/* ER diagram from source-derived Django models. */
(function () {
  const host = document.getElementById("er");
  if (!host || !window.cytoscape) return;
  const data = JSON.parse(document.getElementById(host.dataset.src).textContent);
  const css = getComputedStyle(document.documentElement), v = n => css.getPropertyValue(n).trim();
  const els = [];
  const names = new Set();
  data.models.forEach(m => {
    names.add(m.name);
    const fields = m.fields.map(f => (f.relation ? "→ " : "  ") + f.name + " : " + f.type).join("\n");
    els.push({ data: { id: m.name, label: m.name + "\n" + "─".repeat(Math.min(22, m.name.length + 6)) + "\n" + fields } });
  });
  data.relations.forEach(r => {
    if (!r.dst) { names.add("ext"); return; }
    els.push({ data: { id: "r" + r.id, source: r.src, target: r.dst.split(".").pop(), label: r.label.split(":")[0], conf: r.confidence } });
  });
  cytoscape({ container: host, elements: els.filter(e => !e.data.source || (names.has(e.data.source) && names.has(e.data.target))), wheelSensitivity: 0.25,
    style: [
      { selector: "node", style: { shape: "round-rectangle", "corner-radius": 14, "background-color": v("--solid-2"), "border-color": v("--c3"), "border-width": 1.5,
        "underlay-color": v("--c3"), "underlay-opacity": 0.12, "underlay-padding": 6, "underlay-shape": "round-rectangle",
        label: "data(label)", "text-wrap": "wrap", "text-valign": "center", "text-halign": "center", color: v("--text"), "font-family": "JetBrains Mono, monospace",
        "font-size": 10.5, width: "label", height: "label", padding: "12px", "text-justification": "left" } },
      { selector: "edge", style: { "curve-style": "bezier", "line-color": v("--c1"), "target-arrow-color": v("--c1"), "target-arrow-shape": "triangle", "opacity": 0.7, width: 1.8,
        label: "data(label)", "font-size": 9, color: v("--muted"), "text-background-color": v("--solid"), "text-background-opacity": 0.95, "text-background-padding": 3, "text-background-shape": "round-rectangle", "font-family": "'Plus Jakarta Sans', sans-serif", "font-weight": 600 } },
      { selector: "edge[conf='high']", style: { "line-style": "dashed" } },
    ],
    layout: { name: "breadthfirst", directed: true, spacingFactor: 1.4, padding: 30 } });
})();
