/* Interactive graph workspace (Code Map, Architecture, Universe mini-map) built on Cytoscape.js. */
(function () {
  "use strict";
  const A = window.Atlas, el = A.el;
  const $ = (s) => document.querySelector(s);
  const container = document.getElementById("cy");
  if (!container || !window.cytoscape) return;

  const ws = document.getElementById("gws");
  const mini = container.dataset.mini === "1";
  const cfg = ws ? ws.dataset : container.dataset;
  const scanQ = cfg.scan ? "&scan=" + encodeURIComponent(cfg.scan) : "";
  const css = () => getComputedStyle(document.documentElement);
  const v = (n) => css().getPropertyValue(n).trim();
  const CONF = () => ({ verified: v("--verified"), high: v("--high"), low: v("--low"), unresolved: v("--unresolved") });
  let labels = {};      // custom labels (architecture)
  let current = null;   // currently loaded params
  let lastData = null;

  // light → base → shade stops give each node a glossy, lit-from-top-left look
  const GLOSS = { "#5B6CFF": "#C7CDFF #5B6CFF #3A45C8", "#F5B231": "#FFE4A6 #F5B231 #D8761E", "#8E6CF5": "#E0D6FF #8E6CF5 #5A3CC4", "#17A2B8": "#BFEFF7 #17A2B8 #0B6B7D",
    "#9AA0B5": "#E6E8F0 #9AA0B5 #6B7088", "#2EB88A": "#C6F2E0 #2EB88A #138260", "#4F9BFF": "#D3E6FF #4F9BFF #2A66C8",
    "#F07A9B": "#FFD6E2 #F07A9B #B8406A", "#E8A23A": "#FFE2B4 #E8A23A #B86C12" };
  function style() {
    const font = "'Plus Jakarta Sans', sans-serif";
    return [
      { selector: "node", style: {
        "background-color": "data(color)", "label": "data(label)", "color": v("--text"), "font-size": 10.5, "font-family": font, "font-weight": 600,
        "text-valign": "bottom", "text-margin-y": 6, "width": "data(size)", "height": "data(size)",
        "border-width": 3, "border-color": v("--solid-2"), "border-opacity": 0.95,
        "underlay-color": "data(color)", "underlay-opacity": 0.16, "underlay-padding": 7, "underlay-shape": "ellipse",
        "text-outline-color": v("--solid"), "text-outline-width": 2.5, "text-outline-opacity": 0.9, "min-zoomed-font-size": 6 } },
      ...Object.entries(GLOSS).map(([c, g]) => ({ selector: `node[color='${c}']`, style: {
        "background-fill": "linear-gradient", "background-gradient-direction": "to-bottom-right",
        "background-gradient-stop-colors": g, "background-gradient-stop-positions": "0 45 100" } })),
      { selector: "node[type='package']", style: {
        "background-fill": "solid", "shape": "round-rectangle", "corner-radius": 14, "font-size": 12, "font-weight": 700, "text-valign": "center", "text-margin-y": 0,
        "width": "label", "height": 36, "padding": "14px", "background-opacity": 0.16, "border-width": 1.5, "border-color": "data(color)",
        "underlay-opacity": 0, "text-outline-width": 0 } },
      { selector: "node[type='external']", style: { "shape": "round-diamond", "background-color": v("--c8"), "underlay-opacity": 0.1 } },
      { selector: "node[type='class'], node[type='interface']", style: { "shape": "round-rectangle", "corner-radius": 8, "underlay-shape": "round-rectangle" } },
      { selector: "node[type='component']", style: { "shape": "round-hexagon", "underlay-shape": "round-rectangle" } },
      { selector: "node[?in_cycle]", style: { "border-color": v("--red"), "border-width": 3, "underlay-color": v("--red"), "underlay-opacity": 0.2 } },
      { selector: "node[?focus]", style: { "border-color": v("--cta-2"), "border-width": 4, "underlay-color": v("--cta-2"), "underlay-opacity": 0.3, "underlay-padding": 10 } },
      { selector: "edge", style: {
        "width": "mapData(count, 1, 30, 1.4, 6)", "line-color": "data(color)", "target-arrow-color": "data(color)",
        "target-arrow-shape": "triangle", "arrow-scale": 0.85, "curve-style": "bezier", "opacity": 0.6, "line-cap": "round",
        "label": "data(label)", "font-size": 9, "font-family": font, "font-weight": 600, "color": v("--muted"),
        "text-background-color": v("--solid"), "text-background-opacity": 0.92, "text-background-padding": 3, "text-background-shape": "round-rectangle" } },
      { selector: "edge[kind='inherits'], edge[kind='implements']", style: { "target-arrow-shape": "triangle-backcurve", "line-style": "solid", "target-arrow-fill": "hollow" } },
      { selector: "edge[kind='calls']", style: { "line-style": "solid" } },
      { selector: "edge[kind='references']", style: { "line-style": "dotted" } },
      { selector: "edge[kind='db_relation']", style: { "line-style": "dashed", "target-arrow-shape": "tee" } },
      { selector: "edge[confidence='unresolved']", style: { "line-style": "dashed" } },
      { selector: "[diff='added']", style: { "border-color": v("--green"), "line-color": v("--green"), "target-arrow-color": v("--green"), "border-width": 3 } },
      { selector: "[diff='removed']", style: { "border-color": v("--red"), "line-color": v("--red"), "target-arrow-color": v("--red"), "line-style": "dashed", "opacity": 0.6 } },
      { selector: ".faded", style: { "opacity": 0.08 } },
      { selector: ".hidden", style: { "display": "none" } },
      { selector: ".hl", style: { "opacity": 1, "z-index": 10 } },
      { selector: "edge.hl-out", style: { "line-color": v("--accent"), "target-arrow-color": v("--accent"), "opacity": 1, "width": 3 } },
      { selector: "edge.hl-in", style: { "line-color": v("--violet"), "target-arrow-color": v("--violet"), "opacity": 1, "width": 3 } },
      { selector: "node:selected", style: { "border-color": v("--accent"), "border-width": 4, "underlay-color": v("--accent"), "underlay-opacity": 0.28, "underlay-padding": 10 } },
      { selector: "edge:selected", style: { "line-color": v("--accent"), "target-arrow-color": v("--accent"), "opacity": 1, "width": 3.5 } },
    ];
  }

  const cy = cytoscape({ container, elements: [], style: style(), wheelSensitivity: 0.25, minZoom: 0.05, maxZoom: 4 });
  window.AtlasGraph = cy;  // exposed for keyboard/automation access
  document.addEventListener("atlas:theme", () => {
    const C = CONF();
    cy.edges().forEach(e => e.data("color", e.data("external") ? v("--faint") : (C[e.data("confidence")] || v("--faint"))));
    cy.style(style());
  });

  function params() {
    if (mini) return { level: "package", depth: container.dataset.depth || 1, kinds: "imports,reexports", conf: "low" };
    const kinds = Array.from(document.querySelectorAll("#g-kinds input:checked")).map(i => i.value).join(",");
    return {
      level: $("#g-level").value, depth: $("#g-depth").value, prefix: $("#g-prefix").value.trim(),
      focus: $("#g-focus").value.trim(), hops: $("#g-hops").value, kinds, conf: $("#g-conf").value,
      lang: $("#g-lang").value, external: $("#g-external").checked ? "1" : "", compare: $("#g-compare") ? $("#g-compare").value : "",
    };
  }
  function setParams(p) {
    if (mini) return;
    for (const [k, id] of [["level", "#g-level"], ["depth", "#g-depth"], ["prefix", "#g-prefix"], ["focus", "#g-focus"], ["hops", "#g-hops"], ["conf", "#g-conf"], ["lang", "#g-lang"]]) {
      if (p[k] !== undefined && $(id)) $(id).value = p[k];
    }
    if (p.kinds !== undefined) document.querySelectorAll("#g-kinds input").forEach(i => { i.checked = p.kinds.split(",").includes(i.value); });
    if ($("#g-external")) $("#g-external").checked = p.external === "1";
    $("#g-depth-wrap").style.display = $("#g-level").value === "package" ? "" : "none";
  }

  async function load(layoutPositions) {
    const p = params();
    current = p;
    const qs = Object.entries(p).filter(([, val]) => val !== "" && val !== undefined).map(([k, val]) => k + "=" + encodeURIComponent(val)).join("&");
    const base = cfg.endpoint + (cfg.endpoint.includes("?") ? "&" : "?");
    container.style.opacity = 0.4;
    let data;
    try { data = await A.getJSON(base + qs + scanQ); }
    catch (e) { container.style.opacity = 1; notes(["Could not load graph: " + e.message]); return; }
    lastData = data;
    const C = CONF();
    data.elements.forEach(e => {
      if (e.data.source) e.data.color = e.data.external ? v("--faint") : (C[e.data.confidence] || v("--faint"));
      if (labels[e.data.id]) e.data.label = labels[e.data.id];
    });
    cy.elements().remove();
    cy.add(data.elements);
    const n = cy.nodes().length;
    const msgs = (data.notes || []).slice();
    if (!n) msgs.push("No nodes match these filters.");
    msgs.unshift(n + " nodes · " + cy.edges().length + " edges");
    notes(msgs);
    container.style.opacity = 1;
    if (layoutPositions && Object.keys(layoutPositions).length) {
      cy.nodes().forEach(nd => { const pos = layoutPositions[nd.id()]; if (pos) nd.position(pos); });
      cy.layout({ name: "preset", fit: true, padding: 30 }).run();
      if (cy.zoom() > 1.4) { cy.zoom(1.4); cy.center(); }
    } else runLayout();
  }

  function runLayout() {
    const name = mini ? "cose" : $("#g-layout").value;
    const opts = { name, animate: false, fit: true, padding: 30 };
    if (name === "cose") Object.assign(opts, { nodeRepulsion: 9000, idealEdgeLength: 90, nodeOverlap: 12, numIter: 1200, randomize: false });
    if (name === "breadthfirst") Object.assign(opts, { directed: true, spacingFactor: 1.15 });
    if (name === "concentric") Object.assign(opts, { concentric: n => n.degree(), levelWidth: () => 2, minNodeSpacing: 18 });
    const lay = cy.layout(opts);
    lay.one("layoutstop", () => { if (cy.zoom() > 1.4) { cy.zoom(1.4); cy.center(); } });
    lay.run();
  }

  function notes(msgs) {
    const box = $("#g-notes");
    if (!box) return;
    box.innerHTML = "";
    msgs.forEach(m => box.appendChild(el("span", { class: "chip", text: m })));
  }

  // ------------------------------------------------------------------ inspector
  const insp = document.getElementById("inspector");
  const explorerLink = (path, line) => cfg.explorer + "?file=" + encodeURIComponent(path) + (line ? "&line=" + line : "") + scanQ;
  const impactLink = (path, sym) => cfg.impact + "?file=" + encodeURIComponent(path) + (sym ? "&symbol=" + encodeURIComponent(sym) : "") + scanQ;

  function relCard(r, direction) {
    const tgtLabel = r.dst_symbol || r.dst_path || r.target_text || "?";
    const head = el("div", { class: "rel-h" }, [A.badge(r.kind, ""), A.badge(r.confidence)]);
    if (r.scope && r.scope !== "internal") head.appendChild(A.badge(r.scope, ""));
    const lines = [];
    if (direction === "in") {
      lines.push(el("div", { class: "small" }, ["from ", el("a", { href: explorerLink(r.src_path, r.line), class: "path", text: (r.src_symbol ? r.src_symbol + " · " : "") + r.src_path + ":" + r.line })]));
    } else {
      lines.push(el("div", { class: "small" }, ["→ ", r.dst_path ? el("a", { href: explorerLink(r.dst_path, r.dst_line), class: "path", text: tgtLabel + (r.dst_path ? " · " + r.dst_path : "") }) : el("span", { class: "path", text: tgtLabel })]));
      lines.push(el("div", { class: "small faint" }, ["at ", el("a", { href: explorerLink(r.src_path, r.line), text: r.src_path + ":" + r.line })]));
    }
    return el("div", { class: "rel" }, [head, ...lines, el("div", { class: "evidence", text: r.evidence || "(no source line)" }),
      el("div", { class: "why", text: r.reason + "  ·  " + r.method })]);
  }

  function section(title, nodes) {
    const s = el("div", { class: "insp-sec" }, [el("h3", { text: title })]);
    nodes.forEach(n => s.appendChild(n));
    return s;
  }

  async function inspectNode(n) {
    if (!insp) return;
    const d = n.data();
    insp.innerHTML = "";
    if (d.type === "package") {
      insp.appendChild(el("div", {}, [el("h2", { text: d.label }), el("p", { class: "muted small", text: d.files + " analyzed files · " + d.loc + " lines · mostly " + d.lang })]));
      const out = n.outgoers("edge"), inc = n.incomers("edge");
      insp.appendChild(el("dl", { class: "kv" }, [el("dt", { text: "Depends on" }), el("dd", { text: out.length + " folders" }), el("dt", { text: "Used by" }), el("dd", { text: inc.length + " folders" }),
        el("dt", { text: "In a cycle" }), el("dd", { text: d.in_cycle ? "yes" : "no" })]));
      insp.appendChild(el("div", { class: "row", style: "margin:12px 0" }, [
        el("button", { class: "btn sm primary", type: "button", text: "Open files in this folder", onclick: () => drill(d.label) }),
        el("a", { class: "btn sm", href: impactLink(d.label === "(root)" ? "" : d.label + "/"), text: "Impact of this folder" })]));
      const list = section("Strongest dependencies", out.sort((a, b) => b.data("count") - a.data("count")).slice(0, 12).map(e =>
        el("div", { class: "row small", style: "justify-content:space-between" }, [el("span", { class: "path", text: "→ " + e.target().data("label") }), el("span", { class: "muted", text: e.data("count") + " relations" })])));
      insp.appendChild(list);
      return;
    }
    if (d.type === "external") {
      insp.appendChild(el("div", {}, [el("h2", { text: d.label }), el("p", { class: "muted", text: "External package (outside the project). Imported by " + n.incomers("node").length + " shown files." })]));
      return;
    }
    const isSym = d.id.startsWith("sym:");
    const path = d.path, sym = isSym ? d.id.slice(4).split("::")[1] : null;
    insp.appendChild(el("div", { class: "insp-empty", text: "Loading…" }));
    let info;
    try { info = await A.getJSON(cfg.node + "?path=" + encodeURIComponent(path) + (sym && sym !== "<module>" ? "&symbol=" + encodeURIComponent(sym) : "") + scanQ); }
    catch (e) { insp.innerHTML = ""; insp.appendChild(el("div", { class: "insp-empty", text: "Could not load details." })); return; }
    insp.innerHTML = "";
    const title = sym && sym !== "<module>" ? sym : path.split("/").pop();
    insp.appendChild(el("div", {}, [el("h2", { text: title }), el("div", { class: "path muted", text: path + (info.line ? ":" + info.line : "") })]));
    insp.appendChild(el("div", { class: "row", style: "margin:10px 0" }, [
      el("a", { class: "btn sm primary", href: explorerLink(path, info.line), text: "Open source" }),
      el("a", { class: "btn sm", href: impactLink(path, sym && sym !== "<module>" ? sym : ""), text: "Impact analysis" }),
      el("button", { class: "btn sm", type: "button", text: "Focus here", onclick: () => focusOn(d.id) })]));
    const m = info.metrics || {};
    const kv = el("dl", { class: "kv" });
    const add = (k, val) => { if (val !== undefined && val !== null && val !== "") { kv.appendChild(el("dt", { text: k })); kv.appendChild(el("dd", { text: String(val) })); } };
    add("Kind", info.kind || info.language); add("Parse status", info.status); add("Lines", info.loc || m.length); add("SLOC", info.sloc);
    add("McCabe complexity", m.complexity !== undefined ? m.complexity : m.max_complexity); add("Max nesting", m.nesting !== undefined ? m.nesting : m.max_nesting);
    add("Parameters", m.params); add("Imported by (files)", m.fan_in); add("Imports (files)", m.fan_out);
    if (info.bases && info.bases.length) add("Bases / implements", info.bases.join(", "));
    if (info.decorators && info.decorators.length) add("Decorators", info.decorators.join(", "));
    insp.appendChild(kv);
    insp.appendChild(el("p", { class: "small faint", style: "margin-top:8px", text: info.counts.incoming + " incoming · " + info.counts.outgoing + " outgoing relations (showing up to 150 each)" }));
    if (info.incoming.length) insp.appendChild(section("Used by (incoming)", info.incoming.map(r => relCard(r, "in"))));
    if (info.outgoing.length) insp.appendChild(section("Depends on (outgoing)", info.outgoing.map(r => relCard(r, "out"))));
  }

  async function inspectEdge(e) {
    if (!insp) return;
    const ids = e.data("relation_ids") || [];
    insp.innerHTML = "";
    insp.appendChild(el("h2", { text: e.source().data("label") + " → " + e.target().data("label") }));
    const kinds = e.data("kinds") || (e.data("kind") ? { [e.data("kind")]: 1 } : {});
    insp.appendChild(el("p", { class: "muted small", text: (e.data("count") || ids.length) + " relation(s): " + Object.entries(kinds).map(([k, n]) => k + " ×" + n).join(", ") }));
    if (!ids.length) { insp.appendChild(el("p", { class: "muted", text: e.data("external") ? "Import of an external package." : "No evidence ids attached." })); return; }
    try {
      const data = await A.getJSON(cfg.rels + "?ids=" + ids.join(",") + scanQ);
      insp.appendChild(section("Evidence (first " + data.relations.length + ")", data.relations.map(r => relCard(r, "out"))));
    } catch (err) { insp.appendChild(el("p", { class: "muted", text: "Could not load evidence." })); }
  }

  // ------------------------------------------------------------------ interactions
  function highlight(n) {
    cy.elements().removeClass("faded hl hl-out hl-in hidden");
    if (!n) return;
    const hood = n.closedNeighborhood();
    const hide = $("#g-hide") && $("#g-hide").checked;
    cy.elements().not(hood).addClass(hide ? "hidden" : "faded");
    hood.addClass("hl");
    n.outgoers("edge").addClass("hl-out");
    n.incomers("edge").addClass("hl-in");
  }
  let selectedNode = null;
  cy.on("tap", "node", (evt) => { selectedNode = evt.target; highlight(evt.target); inspectNode(evt.target); if ($("#g-label")) $("#g-label").value = evt.target.data("label"); });
  cy.on("tap", "edge", (evt) => { highlight(null); inspectEdge(evt.target); });
  cy.on("tap", (evt) => { if (evt.target === cy) { selectedNode = null; highlight(null); } });
  cy.on("dbltap", "node", (evt) => {
    const d = evt.target.data();
    if (mini) { location.href = (cfg.endpoint.replace(/api\/graph\/.*$/, "map/")) + "?level=file&prefix=" + encodeURIComponent(d.label); return; }
    if (d.type === "package") drill(d.label);
    else if (d.type !== "external") focusOn(d.id);
  });

  function drill(prefix) {
    $("#g-level").value = "file"; $("#g-prefix").value = prefix === "(root)" ? "(root)" : prefix; $("#g-focus").value = "";
    $("#g-depth-wrap").style.display = "none";
    load();
  }
  function focusOn(id) {
    if (id.startsWith("file:")) { $("#g-level").value = "file"; $("#g-focus").value = id.slice(5); }
    else if (id.startsWith("sym:")) { $("#g-level").value = "symbol"; $("#g-focus").value = id.slice(4); }
    $("#g-prefix").value = "";
    load();
  }

  if (!mini) {
    ["#g-level", "#g-depth", "#g-hops", "#g-conf", "#g-lang", "#g-external", "#g-compare"].forEach(s => { const x = $(s); if (x) x.addEventListener("change", () => { $("#g-depth-wrap").style.display = $("#g-level").value === "package" ? "" : "none"; load(); }); });
    document.querySelectorAll("#g-kinds input").forEach(i => i.addEventListener("change", () => load()));
    $("#g-prefix").addEventListener("change", () => load());
    $("#g-layout").addEventListener("change", runLayout);
    $("#g-hide").addEventListener("change", () => highlight(selectedNode));
    $("#g-clear-focus").addEventListener("click", () => { $("#g-focus").value = ""; $("#g-prefix").value = ""; load(); });
    // focus search with suggestions
    const fi = $("#g-focus"), dl = $("#g-focus-list");
    let t = null;
    fi.addEventListener("input", () => {
      clearTimeout(t);
      t = setTimeout(async () => {
        if (fi.value.length < 2) return;
        try {
          const res = (await A.getJSON(cfg.search + "?q=" + encodeURIComponent(fi.value) + scanQ)).results;
          dl.innerHTML = "";
          res.forEach(r => dl.appendChild(el("option", { value: r.type === "file" ? r.path : r.path + "::" + r.label })));
        } catch (e) {}
      }, 200);
    });
    fi.addEventListener("change", () => {
      const val = fi.value.trim();
      if (val.includes("::")) $("#g-level").value = "symbol";
      else if (val && $("#g-level").value === "package") $("#g-level").value = "file";
      load();
    });
    $("#g-fit").addEventListener("click", () => cy.fit(undefined, 30));
    $("#g-png").addEventListener("click", () => {
      const uri = cy.png({ full: true, scale: 2, bg: v("--solid") });
      const a = el("a", { href: uri, download: "atlas-graph.png" }); document.body.appendChild(a); a.click(); a.remove();
    });
    $("#g-json").addEventListener("click", () => {
      const blob = new Blob([JSON.stringify({ params: current, elements: cy.elements().jsons() }, null, 1)], { type: "application/json" });
      const a = el("a", { href: URL.createObjectURL(blob), download: "atlas-graph.json" }); document.body.appendChild(a); a.click(); a.remove();
    });
    $("#g-save").addEventListener("click", async () => {
      const positions = {};
      cy.nodes().forEach(n => { positions[n.id()] = n.position(); });
      try {
        const r = await A.postJSON(cfg.layouts, { name: $("#g-layout-name").value || "Layout", view: cfg.view, params: current, positions, labels });
        const box = $("#g-saved");
        if (box.querySelector("p")) box.innerHTML = "";
        const a = el("a", { href: "#", "data-layout": r.id, text: r.name });
        box.prepend(el("div", { class: "row small" }, [a]));
        bindLayout(a);
        A.toast("Layout saved.");
      } catch (e) { A.toast("Could not save layout: " + e.message); }
    });
    const bindLayout = (a) => a.addEventListener("click", async (e) => {
      e.preventDefault();
      try {
        const lay = await A.getJSON(cfg.layouts + a.dataset.layout + "/");
        labels = lay.labels || {};
        setParams(lay.params || {});
        load(lay.positions);
      } catch (err) { A.toast("Could not load layout."); }
    });
    document.querySelectorAll("[data-layout]").forEach(bindLayout);
    if ($("#g-label-set")) $("#g-label-set").addEventListener("click", () => {
      if (!selectedNode) return A.toast("Select a node first.");
      const val = $("#g-label").value.trim();
      labels[selectedNode.id()] = val; selectedNode.data("label", val);
    });
    // architecture presets
    const presets = {
      package: { level: "package", depth: "1", kinds: "imports,reexports", conf: "low", layout: "breadthfirst" },
      module: { level: "file", kinds: "imports,reexports", conf: "low", layout: "cose" },
      class: { level: "symbol", kinds: "inherits,implements,db_relation", conf: "low", layout: "breadthfirst" },
      call: { level: "symbol", kinds: "calls", conf: "high", layout: "cose" },
      component: { level: "symbol", kinds: "routes_to,calls,db_relation", conf: "low", layout: "breadthfirst" },
    };
    document.querySelectorAll("#arch-tabs a").forEach(a => a.addEventListener("click", (e) => {
      e.preventDefault();
      document.querySelectorAll("#arch-tabs a").forEach(x => x.classList.toggle("on", x === a));
      const p = presets[a.dataset.preset];
      setParams({ ...p, prefix: "", focus: "" });
      $("#g-layout").value = p.layout;
      load();
    }));
    // initial state from URL
    setParams({ level: cfg.initLevel || "package", prefix: cfg.initPrefix || "", focus: cfg.initFocus || "" });
    if (cfg.arch) { setParams(presets.package); $("#g-layout").value = "breadthfirst"; }
  }
  load();
})();
