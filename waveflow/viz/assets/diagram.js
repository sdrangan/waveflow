/* waveflow.viz block-diagram page (plans/block_diagram.md §6). Part of Waveflow.
 *
 * Reads the JSON in #wf-data (written by waveflow/viz/render.py): the graph, the view of every level
 * (each wire's ends already projected onto that level's boxes by waveflow.viz.graph.view), and the
 * kinds in use.  Draws one level at a time, laid out by ELK (the global `ELK` from elk.bundled.js).
 *
 * For tests and scripting, window.wfDiagram exposes open(id), up(), state(), svgText(); after each
 * drawing the body carries data-level (the level's node id) and data-renders (a counter).
 */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  function $(id) { return document.getElementById(id); }

  function fail(msg) {
    var el = $("wf-error");
    el.textContent = msg;
    el.hidden = false;
    document.body.dataset.error = msg;
  }
  window.addEventListener("error", function (e) { fail("Error: " + e.message); });

  var DATA;
  try { DATA = JSON.parse($("wf-data").textContent); } catch (e) { fail("Bad diagram data: " + e); return; }
  var G = DATA.graph, VIEWS = DATA.views || {}, KINDS = DATA.kinds || {node: {}, edge: {}};
  var ROLES = DATA.roles || {};
  var elk;
  try { elk = new ELK(); } catch (e) { fail("The layout engine did not load: " + e); return; }

  // -- index ---------------------------------------------------------------------------------------
  var nodes = {}, parentOf = {}, edges = {}, ports = {};
  (function index(n, p) {
    nodes[n.id] = n;
    parentOf[n.id] = p;
    (n.ports || []).forEach(function (q) { ports[q.id] = q; });
    (n.edges || []).forEach(function (e) {
      edges[e.id] = e;
      (e.parts || []).forEach(function (q) { edges[q.id] = q; });
    });
    (n.children || []).forEach(function (c) { index(c, n.id); });
  })(G.root, null);
  var groups = G.groups || [];

  var current = G.root.id, hiddenRoles = {}, pinned = null, renders = 0, laidOut = null;
  var view = {x: 0, y: 0, k: 1};

  // -- small helpers -------------------------------------------------------------------------------
  function el(tag, attrs, parent) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) { if (attrs[k] !== undefined && attrs[k] !== null) e.setAttribute(k, attrs[k]); }
    if (parent) parent.appendChild(e);
    return e;
  }
  function text(parent, x, y, s, cls, anchor) {
    var t = el("text", {x: x, y: y, "class": cls, "text-anchor": anchor || "start"}, parent);
    t.textContent = s;
    return t;
  }
  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c];
    });
  }
  function hasKids(n) { return !!(n && n.children && n.children.length); }
  function roleVar(role, tint) { return "var(--" + (role || "other") + (tint ? "-t" : "") + ")"; }
  function kindLabel(n) {
    var s = n.kind.replace(/_/g, " ");
    if (n.attrs && n.attrs["class"] && n.attrs["class"] !== n.name) s += " \u00b7 " + n.attrs["class"];
    if (n.attrs && n.attrs.sketch_name) s += " \u00b7 sketch: " + n.attrs.sketch_name;
    return s;
  }
  function maxLen(list) { return list.reduce(function (m, p) { return Math.max(m, p.name.length); }, 0); }

  // -- the level model: what ELK lays out ----------------------------------------------------------
  function levelModel(id) {
    var node = nodes[id];
    var visible = hasKids(node) ? node.children.filter(function (c) { return !hiddenRoles[c.role]; })
                                : [node];
    var names = {};
    visible.forEach(function (c) { names[c.name] = c; });
    var vedges = (VIEWS[id] || []).filter(function (ve) {
      return (ve.src.child === null || names[ve.src.child]) && (ve.dst.child === null || names[ve.dst.child]);
    });
    var cports = {};
    visible.forEach(function (c) { cports[c.name] = []; });
    function addPort(child, name, side, portId) {
      var list = cports[child];
      if (!list || list.some(function (p) { return p.name === name; })) return;
      list.push({name: name, side: side, portId: portId});
    }
    vedges.forEach(function (ve) {
      if (ve.src.child !== null) addPort(ve.src.child, ve.src.port, "EAST", ve.src.port_id);
      if (ve.dst.child !== null) addPort(ve.dst.child, ve.dst.port, "WEST", ve.dst.port_id);
    });
    visible.forEach(function (c) {
      if (!hasKids(c)) {
        (c.ports || []).forEach(function (p) {
          addPort(c.name, p.name, p.direction === "in" ? "WEST" : "EAST", p.id);
        });
      } else {
        var b = (c.attrs || {}).boundary || {};
        Object.keys(b).forEach(function (name) {
          var inner = ports[b[name]];
          addPort(c.name, name, inner && inner.direction === "in" ? "WEST" : "EAST", b[name]);
        });
      }
    });
    var terms = {}, termOrder = [];
    vedges.forEach(function (ve) {
      [["src", true], ["dst", false]].forEach(function (pair) {
        var end = ve[pair[0]];
        if (end.child === null && !terms[end.port]) {
          terms[end.port] = {name: end.port, source: pair[1], portId: end.port_id};
          termOrder.push(end.port);
        }
      });
    });
    return {node: node, visible: visible, vedges: vedges, cports: cports,
            terms: termOrder.map(function (k) { return terms[k]; })};
  }

  var TOP = 42, STEP = 18;   // first port's y, and the pitch between ports
  function portAt(c, p, x, y) {
    return {id: "p:" + c.name + "::" + p.name, width: 8, height: 8, x: x, y: y,
            layoutOptions: {"elk.port.side": p.side}};
  }

  function elkGraph(m) {
    var children = m.visible.map(function (c) {
      var plist = m.cports[c.name];
      var west = plist.filter(function (p) { return p.side === "WEST"; });
      var east = plist.filter(function (p) { return p.side === "EAST"; });
      var title = Math.max(c.name.length * 8 + (hasKids(c) ? 52 : 0), kindLabel(c).length * 6.6);
      var w = Math.max(120, title + 30, (maxLen(west) + maxLen(east)) * 6.4 + 44);
      var h = Math.max(54, TOP + Math.max(west.length, east.length) * STEP + 4);
      return {
        id: "n:" + c.name, width: Math.ceil(w), height: Math.ceil(h),
        // Ports at fixed positions under the title band (ELK's own placement ignores the band):
        // inputs down the west side, outputs down the east, in the order the level lists them.
        layoutOptions: {"elk.portConstraints": "FIXED_POS"},
        ports: west.map(function (p, i) { return portAt(c, p, -8, TOP + i * STEP); }).concat(
               east.map(function (p, i) { return portAt(c, p, Math.ceil(w), TOP + i * STEP); }))
      };
    });
    m.terms.forEach(function (t) {
      children.push({
        id: "t:" + t.name, width: Math.ceil(t.name.length * 6.6 + 26), height: 24,
        layoutOptions: {"elk.portConstraints": "FIXED_SIDE",
                        "elk.layered.layering.layerConstraint": t.source ? "FIRST" : "LAST"},
        ports: [{id: "tp:" + t.name, width: 1, height: 1,
                 layoutOptions: {"elk.port.side": t.source ? "EAST" : "WEST"}}]
      });
    });
    function end(e) { return e.child === null ? "tp:" + e.port : "p:" + e.child + "::" + e.port; }
    return {
      id: "root",
      layoutOptions: {
        "elk.algorithm": "layered", "elk.direction": "RIGHT", "elk.edgeRouting": "ORTHOGONAL",
        "elk.layered.spacing.nodeNodeBetweenLayers": "70", "elk.spacing.nodeNode": "36",
        "elk.spacing.edgeNode": "18", "elk.spacing.edgeEdge": "10",
        "elk.layered.spacing.edgeNodeBetweenLayers": "16", "elk.layered.feedbackEdges": "true",
        "elk.padding": "[top=40,left=30,bottom=30,right=30]"
      },
      children: children,
      edges: m.vedges.map(function (ve, i) {
        return {id: "e:" + i, sources: [end(ve.src)], targets: [end(ve.dst)]};
      })
    };
  }

  // -- drawing -------------------------------------------------------------------------------------
  function draw(res, m) {
    var svg = $("wf-svg-root");
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    var vp = el("g", {id: "wf-viewport"}, svg);
    var boxes = {};
    (res.children || []).forEach(function (c) { boxes[c.id] = c; });

    // groups (the DUT boundary) round the members shown at this level
    groups.forEach(function (gr) {
      var mem = m.visible.filter(function (c) { return gr.members.indexOf(c.id) >= 0; });
      if (!mem.length) return;
      var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      mem.forEach(function (c) {
        var b = boxes["n:" + c.name];
        x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y);
        x1 = Math.max(x1, b.x + b.width); y1 = Math.max(y1, b.y + b.height);
      });
      var g = el("g", {"class": "wf-group"}, vp);
      el("rect", {x: x0 - 14, y: y0 - 24, width: x1 - x0 + 28, height: y1 - y0 + 38, rx: 10}, g);
      text(g, x0 - 8, y0 - 30, gr.label);
    });

    // wires
    m.vedges.forEach(function (ve, i) {
      var r = (res.edges || [])[i], e = edges[ve.edge];
      if (!r || !r.sections || !r.sections.length) return;
      var g = el("g", {"class": "wf-edge k-" + e.kind + diffClass(e), "data-edge": e.id}, vp);
      var color = "var(--e-" + e.kind + ", var(--edge))";
      r.sections.forEach(function (s) {
        var pts = [s.startPoint].concat(s.bendPoints || [], [s.endPoint]);
        var d = pts.map(function (p, j) { return (j ? "L" : "M") + p.x.toFixed(1) + " " + p.y.toFixed(1); }).join(" ");
        el("path", {d: d, "class": "wire", style: "stroke:" + color}, g);
        el("path", {d: d, "class": "hit"}, g);
        var a = pts[pts.length - 2], b = pts[pts.length - 1];
        var ang = Math.atan2(b.y - a.y, b.x - a.x), L = 8, W = 4;
        var p1 = [b.x - L * Math.cos(ang) + W * Math.sin(ang), b.y - L * Math.sin(ang) - W * Math.cos(ang)];
        var p2 = [b.x - L * Math.cos(ang) - W * Math.sin(ang), b.y - L * Math.sin(ang) + W * Math.cos(ang)];
        el("path", {d: "M" + b.x + " " + b.y + " L" + p1.join(" ") + " L" + p2.join(" ") + " Z",
                    "class": "head", style: "fill:" + color}, g);
      });
      hover(g, function () { return edgeCard(e, ve); });
    });

    // blocks
    m.visible.forEach(function (c) {
      var b = boxes["n:" + c.name];
      var shape = (((KINDS.node || {})[c.kind] || {}).style || {}).shape || "box";
      var isHub = !!(c.attrs && c.attrs.hub);
      var cls = "wf-node role-" + c.role + (hasKids(c) && c !== m.node ? " composite" : "") + (isHub ? " hub" : "") + diffClass(c);
      var g = el("g", {"class": cls, "data-node": c.id, transform: "translate(" + b.x + "," + b.y + ")"}, vp);
      var rx = {terminal: 12, antenna: 12, cloud: 22, host: 4, cpu: 4, memory: 2, adaptor: 0, small: 6}[shape];
      el("rect", {"class": "body", width: b.width, height: b.height, rx: rx === undefined ? 6 : rx,
                  style: "fill:" + (isHub ? "var(--panel)" : roleVar(c.role, true)) +
                         ";stroke:" + (isHub ? "var(--e-crossbar)" : roleVar(c.role, false))}, g);
      if (shape === "memory") el("line", {x1: 0, y1: 6, x2: b.width, y2: 6, style: "stroke:" + roleVar(c.role)}, g);
      text(g, 10, 18, c.name, "name");
      text(g, 10, 31, kindLabel(c), "kind");
      if (hasKids(c) && c !== m.node) text(g, b.width - 8, 17, "open \u25b8", "open", "end");
      (b.ports || []).forEach(function (p) {
        var name = p.id.split("::").slice(1).join("::");
        var pg = el("g", {"class": "wf-port"}, g);
        el("rect", {x: p.x, y: p.y, width: p.width, height: p.height}, pg);
        var west = p.x < b.width / 2;
        text(pg, west ? p.x + 12 : p.x - 4, p.y + 7, name, "", west ? "start" : "end");
      });
      // A second click (or tap) within 400 ms opens a composite: see hover()'s click handler.
      hover(g, function () { return nodeCard(c); });
    });

    // boundary terminals
    m.terms.forEach(function (t) {
      var b = boxes["t:" + t.name];
      var g = el("g", {"class": "wf-term", "data-term": t.name, transform: "translate(" + b.x + "," + b.y + ")"}, vp);
      el("rect", {width: b.width, height: b.height, rx: 11}, g);
      text(g, b.width / 2, 16, t.name, "", "middle");
      hover(g, function () {
        return "<h4>" + esc(t.name) + "</h4><div class='sub'>boundary of " + esc(m.node.name) + "</div>" +
               "<table><tr><td>port</td><td><code>" + esc(t.portId) + "</code></td></tr></table>";
      });
    });

    laidOut = {w: res.width || 400, h: res.height || 300};
    applyView();
  }

  // -- hover cards ---------------------------------------------------------------------------------
  function rows(obj, prefix) {
    var out = "";
    Object.keys(obj || {}).forEach(function (k) {
      var v = obj[k];
      if (k === "boundary" || k === "hub" || k === "composite" || k === "resources" ||
          k === "system_estimate" || k === "diff_counts" || k === "estimate") return;
      if (v && typeof v === "object" && !Array.isArray(v)) { out += rows(v, (prefix || "") + k + "."); return; }
      out += "<tr><td>" + esc((prefix || "") + k) + "</td><td><code>" + esc(Array.isArray(v) ? JSON.stringify(v) : v) + "</code></td></tr>";
    });
    return out;
  }
  // Resources: a table of its own, the confidence coloured, the platform last.
  var RES_ORDER = ["lut", "ff", "dsp", "bram", "uram", "srl", "est_clock_ns"];
  function resTable(title, r) {
    if (!r) return "";
    var conf = r.confidence || "";
    var h = "<div class='res'><div class='res-h'>" + esc(title) +
            (conf ? " <span class='conf conf-" + esc(conf) + "'>" + esc(conf.replace(/_/g, " ")) + "</span>" : "") + "</div><table>";
    var nums = RES_ORDER.filter(function (k) { return r[k] !== undefined; });
    if (nums.length) {
      h += "<tr>" + nums.map(function (k) { return "<td class='rk'>" + esc(k === "bram" ? "bram18" : k === "est_clock_ns" ? "clock ns" : k) + "</td>"; }).join("") + "</tr>";
      h += "<tr>" + nums.map(function (k) { return "<td class='rv'>" + esc(r[k]) + "</td>"; }).join("") + "</tr>";
    }
    h += "</table><table>";
    Object.keys(r).forEach(function (k) {
      if (RES_ORDER.indexOf(k) >= 0 || k === "confidence" || k === "platform") return;
      h += "<tr><td>" + esc(k) + "</td><td>" + esc(r[k]) + "</td></tr>";
    });
    if (r.platform) h += "<tr><td>platform</td><td class='plat'>" + esc(r.platform) + "</td></tr>";
    return h + "</table></div>";
  }
  // An agent's estimate a record outranks: shown beside the record, to compare, never added in.
  function agentTable(a) {
    var r = a.resources || {}, est = a.estimate;
    if (!est || r.confidence === "AGENT_ESTIMATE") return "";
    var t = {confidence: "AGENT_ESTIMATE"};
    Object.keys(est).forEach(function (k) { t[k] = est[k]; });
    return resTable("Agent estimate (not used: a record prices this block)", t);
  }
  function nodeCard(c) {
    var k = (KINDS.node || {})[c.kind] || (KINDS.edge || {})[c.kind] || {};
    var sub = c.kind.replace(/_/g, " ") + " \u00b7 " + (ROLES[c.role] || c.role);
    var extra = hasKids(c) ? "<tr><td>contains</td><td>" + c.children.length + " blocks, " +
                (VIEWS[c.id] || []).length + " links</td></tr>" : "";
    return "<h4>" + esc(c.name) + "</h4><div class='sub'>" + esc(sub) + "</div>" +
           (k.description ? "<div class='desc'>" + esc(k.description) + "</div>" : "") +
           (hasKids(c) && c.id !== current ? "<button type='button' class='wf-open' data-open='" + esc(c.id) +
            "'>Open \u25b8</button>" : "") +
           "<table><tr><td>id</td><td><code>" + esc(c.id) + "</code></td></tr>" + extra + rows(c.attrs) + "</table>" +
           resTable("Resources", (c.attrs || {}).resources) +
           agentTable(c.attrs || {}) +
           resTable("System estimate", (c.attrs || {}).system_estimate);
  }
  function edgeCard(e, ve) {
    var k = (KINDS.edge || {})[e.kind] || {};
    var parts = (e.parts || []).map(function (p) {
      return "<tr><td>part</td><td><code>" + esc(p.name) + "</code> (" + esc(p.kind) + ")</td></tr>";
    }).join("");
    return "<h4>" + esc(e.name) + "</h4><div class='sub'>" + esc(e.kind.replace(/_/g, " ")) + "</div>" +
           (k.description ? "<div class='desc'>" + esc(k.description) + "</div>" : "") +
           "<table><tr><td>from</td><td><code>" + esc(e.src) + "</code></td></tr>" +
           "<tr><td>to</td><td><code>" + esc(e.dst) + "</code></td></tr>" + rows(e.attrs) + parts + "</table>" +
           resTable("System estimate", (e.attrs || {}).system_estimate);
  }
  function narrow() { return window.matchMedia("(max-width: 700px)").matches; }
  function placeCard(ev) {
    var card = $("wf-card"), pad = 14;
    if (narrow()) { card.style.left = ""; card.style.top = ""; return; }
    var x = ev.clientX + pad, y = ev.clientY + pad;
    var r = card.getBoundingClientRect();
    if (x + r.width > window.innerWidth) x = ev.clientX - r.width - pad;
    if (y + r.height > window.innerHeight) y = Math.max(4, window.innerHeight - r.height - 4);
    card.style.left = x + "px";
    card.style.top = y + "px";
  }
  function hover(g, html) {
    g.addEventListener("mouseenter", function (ev) {
      if (pinned) return;
      var card = $("wf-card");
      card.innerHTML = html();
      card.hidden = false;
      g.classList.add("on");
      placeCard(ev);
    });
    g.addEventListener("mousemove", function (ev) { if (!pinned) placeCard(ev); });
    g.addEventListener("mouseleave", function () {
      g.classList.remove("on");
      if (!pinned) $("wf-card").hidden = true;
    });
    g.addEventListener("click", function (ev) {
      ev.stopPropagation();
      if (dragMoved) return;
      var card = $("wf-card");
      var now = Date.now(), id = g.dataset.node;
      if (id && lastTap.id === id && now - lastTap.t < 400 && hasKids(nodes[id]) && id !== current) {
        lastTap = {id: null, t: 0};
        open(id);
        return;
      }
      lastTap = {id: id, t: now};
      if (pinned === g) { unpin(); return; }
      unpin();
      card.innerHTML = html();
      card.hidden = false;
      card.classList.add("pinned");
      pinned = g;
      placeCard(ev);
    });
  }
  function unpin() {
    pinned = null;
    var card = $("wf-card");
    card.classList.remove("pinned");
    card.hidden = true;
  }

  // -- pan and zoom --------------------------------------------------------------------------------
  function applyView() {
    var vp = $("wf-viewport");
    if (vp) vp.setAttribute("transform", "translate(" + view.x + "," + view.y + ") scale(" + view.k + ")");
  }
  function fit() {
    if (!laidOut) return;
    var r = $("wf-stage").getBoundingClientRect();
    var k = Math.min((r.width - 20) / laidOut.w, (r.height - 40) / laidOut.h, 1.4);
    view.k = Math.max(k, 0.1);
    view.x = (r.width - laidOut.w * view.k) / 2;
    view.y = Math.max(10, (r.height - laidOut.h * view.k) / 2 - 10);
    applyView();
  }
  var dragMoved = false, lastTap = {id: null, t: 0};
  (function panZoom() {
    var svg = $("wf-svg-root"), pts = {}, start = null;
    function zoomAt(mx, my, k) {
      k = Math.min(Math.max(k, 0.1), 6);
      view.x = mx - (mx - view.x) * (k / view.k);
      view.y = my - (my - view.y) * (k / view.k);
      view.k = k;
      applyView();
    }
    svg.addEventListener("wheel", function (ev) {
      ev.preventDefault();
      var r = svg.getBoundingClientRect();
      zoomAt(ev.clientX - r.left, ev.clientY - r.top, view.k * Math.exp(-ev.deltaY * 0.0015));
    }, {passive: false});
    function snapshot() {
      var ids = Object.keys(pts), r = svg.getBoundingClientRect();
      if (!ids.length) { start = null; return; }
      var a = pts[ids[0]], b = pts[ids[1]] || a;
      start = {mx: (a.x + b.x) / 2 - r.left, my: (a.y + b.y) / 2 - r.top,
               d: Math.hypot(a.x - b.x, a.y - b.y), vx: view.x, vy: view.y, k: view.k, n: ids.length};
    }
    svg.addEventListener("pointerdown", function (ev) {
      if (ev.pointerType === "mouse" && ev.button !== 0) return;
      pts[ev.pointerId] = {x: ev.clientX, y: ev.clientY};
      dragMoved = false;
      snapshot();
      svg.classList.add("dragging");
    });
    window.addEventListener("pointermove", function (ev) {
      if (!pts[ev.pointerId] || !start) return;
      pts[ev.pointerId] = {x: ev.clientX, y: ev.clientY};
      var ids = Object.keys(pts), r = svg.getBoundingClientRect();
      var a = pts[ids[0]], b = pts[ids[1]] || a;
      var mx = (a.x + b.x) / 2 - r.left, my = (a.y + b.y) / 2 - r.top;
      if (Math.abs(mx - start.mx) + Math.abs(my - start.my) > 4 || ids.length > 1) dragMoved = true;
      if (!dragMoved) return;
      var k = start.k;
      if (ids.length > 1 && start.d > 0) k = Math.min(Math.max(start.k * Math.hypot(a.x - b.x, a.y - b.y) / start.d, 0.1), 6);
      // keep the point under the fingers (or the mouse) fixed while panning and zooming
      view.k = k;
      view.x = mx - (start.mx - start.vx) * (k / start.k);
      view.y = my - (start.my - start.vy) * (k / start.k);
      applyView();
    });
    function lift(ev) {
      if (!pts[ev.pointerId]) return;
      delete pts[ev.pointerId];
      snapshot();
      if (!start) svg.classList.remove("dragging");
      setTimeout(function () { if (!start) dragMoved = false; }, 0);
    }
    window.addEventListener("pointerup", lift);
    window.addEventListener("pointercancel", lift);
    svg.addEventListener("click", function () { if (pinned && !dragMoved) unpin(); });
  })();

  // -- chrome: breadcrumb, legend, search ----------------------------------------------------------
  function crumbs() {
    var nav = $("wf-crumbs"), chain = [], id = current;
    while (id !== null && id !== undefined) { chain.unshift(id); id = parentOf[id]; }
    nav.innerHTML = "";
    chain.forEach(function (cid, i) {
      if (i) { var s = document.createElement("span"); s.className = "sep"; s.textContent = "\u203a"; nav.appendChild(s); }
      var label = i === 0 ? (G.title || nodes[cid].name) : nodes[cid].name;
      if (i === chain.length - 1) {
        var here = document.createElement("span"); here.className = "here"; here.textContent = label; nav.appendChild(here);
      } else {
        var a = document.createElement("a"); a.textContent = label; a.dataset.id = cid;
        a.addEventListener("click", function () { open(cid); });
        nav.appendChild(a);
      }
    });
  }
  function diffClass(x) { return x.attrs && x.attrs.diff ? " diff-" + x.attrs.diff : ""; }
  var DIFF_LABELS = {same: "same", renamed: "renamed", changed: "changed", added: "only in the build",
                     removed: "only in the sketch"};
  function legend(m) {
    var box = $("wf-legend"), present = {};
    Object.keys(nodes).forEach(function (id) { if (id !== G.root.id) present[nodes[id].role] = true; });
    var h = "<h3>Roles</h3>";
    Object.keys(ROLES).forEach(function (r) {
      if (!present[r]) return;
      h += "<label><input type='checkbox' data-role='" + r + "'" + (hiddenRoles[r] ? "" : " checked") + ">" +
           "<span class='swatch' style='background:" + roleVar(r, true) + ";border-color:" + roleVar(r) + "'></span>" +
           esc(ROLES[r]) + "</label>";
    });
    var kinds = {};
    m.vedges.forEach(function (ve) { kinds[edges[ve.edge].kind] = true; });
    if (Object.keys(kinds).length) {
      h += "<h3>Links here</h3>";
      Object.keys(kinds).sort().forEach(function (k) {
        var d = ((KINDS.edge || {})[k] || {}).description || "";
        var dash = {irq: "dotted", mm_view: "dotted", routed_credit: "dashed", rf_samples: "dashed"}[k] || "solid";
        h += "<div class='row' title='" + esc(d) + "'><span class='line' style='border-top-style:" + dash +
             ";border-color:var(--e-" + k + ", var(--edge))'></span>" + esc(k.replace(/_/g, " ")) + "</div>";
      });
    }
    var dc = (G.root.attrs || {}).diff_counts;
    if (dc) {
      h += "<h3>Sketch vs build</h3>";
      Object.keys(DIFF_LABELS).forEach(function (s) {
        var nb = (dc.block || {})[s] || 0, nl = (dc.link || {})[s] || 0;
        if (!nb && !nl) return;
        h += "<div class='row'><span class='swatch diff-sw diff-" + s + "'></span>" + esc(DIFF_LABELS[s]) +
             ": " + nb + " block" + (nb === 1 ? "" : "s") + ", " + nl + " link" + (nl === 1 ? "" : "s") + "</div>";
      });
    }
    if ((G.warnings || []).length) {
      h += "<h3>Warnings</h3>";
      G.warnings.forEach(function (w) { h += "<div class='warn'>" + esc(w) + "</div>"; });
    }
    if ((G.unregistered || []).length) {
      h += "<div class='note' title='" + esc(G.unregistered.join(", ")) + "'>" + G.unregistered.length +
           " class(es) drawn as generic boxes (no kind registered)</div>";
    }
    box.innerHTML = h;
    Array.prototype.forEach.call(box.querySelectorAll("input[data-role]"), function (cb) {
      cb.addEventListener("change", function () {
        if (cb.checked) delete hiddenRoles[cb.dataset.role]; else hiddenRoles[cb.dataset.role] = true;
        render(false);
      });
    });
  }
  (function search() {
    var dl = $("wf-names");
    Object.keys(nodes).forEach(function (id) {
      if (id === G.root.id) return;
      var o = document.createElement("option"); o.value = id; dl.appendChild(o);
    });
    $("wf-search").addEventListener("change", function () {
      var q = this.value.trim(), hit = nodes[q];
      if (!hit) {
        Object.keys(nodes).some(function (id) { if (nodes[id].name === q) { hit = nodes[id]; return true; } return false; });
      }
      if (!hit) return;
      var level = parentOf[hit.id] !== null ? parentOf[hit.id] : hit.id;
      open(level).then(function () {
        var g = document.querySelector("[data-node='" + hit.id.replace(/'/g, "\\'") + "']");
        if (g) { g.classList.add("hit"); setTimeout(function () { g.classList.remove("hit"); }, 2500); }
      });
    });
  })();
  $("wf-card").addEventListener("click", function (ev) {
    var b = ev.target.closest ? ev.target.closest("[data-open]") : null;
    if (b) { ev.stopPropagation(); open(b.dataset.open); }
  });
  if (window.matchMedia("(pointer: coarse)").matches) {
    $("wf-hint").textContent = "Tap a block for details. Double-tap, or tap Open, to go inside. Pinch to zoom.";
  }
  $("wf-fit").addEventListener("click", fit);
  $("wf-svg").addEventListener("click", function () {
    var btn = this;
    if (window.self !== window.top && navigator.clipboard) {   // downloads are refused in a sandboxed frame
      navigator.clipboard.writeText(svgText()).then(function () {
        btn.textContent = "Copied"; setTimeout(function () { btn.textContent = "SVG"; }, 1500);
      }, function () { btn.textContent = "Can't copy"; setTimeout(function () { btn.textContent = "SVG"; }, 1500); });
      return;
    }
    var blob = new Blob([svgText()], {type: "image/svg+xml"});
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = (nodes[current].name || "diagram") + ".svg";
    document.body.appendChild(a); a.click(); a.remove();
  });
  window.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") { if (pinned) unpin(); else up(); }
  });
  window.addEventListener("resize", fit);

  function svgText() {
    var src = $("wf-svg-root"), clone = src.cloneNode(true);
    var vp = clone.querySelector("#wf-viewport");
    if (vp) vp.removeAttribute("transform");
    var w = laidOut ? laidOut.w : 400, h = laidOut ? laidOut.h : 300;
    clone.setAttribute("viewBox", "0 0 " + w + " " + h);
    clone.setAttribute("width", w);
    clone.setAttribute("height", h);
    var style = document.createElementNS(NS, "style");
    style.textContent = $("wf-css").textContent;
    clone.insertBefore(style, clone.firstChild);
    var bg = document.createElementNS(NS, "rect");
    bg.setAttribute("width", w); bg.setAttribute("height", h); bg.setAttribute("style", "fill:var(--surface)");
    clone.insertBefore(bg, style.nextSibling);
    return new XMLSerializer().serializeToString(clone);
  }

  // -- navigation ----------------------------------------------------------------------------------
  function render(refit) {
    var m = levelModel(current);
    return elk.layout(elkGraph(m)).then(function (res) {
      draw(res, m);
      crumbs();
      legend(m);
      if (refit) fit();
      renders += 1;
      document.body.dataset.level = current;
      document.body.dataset.renders = String(renders);
    }).catch(function (e) { fail("Layout failed: " + (e && e.message ? e.message : e)); });
  }
  function open(id) {
    if (!nodes[id]) return Promise.resolve();
    if (!hasKids(nodes[id]) && id !== G.root.id) id = parentOf[id];
    unpin();
    current = id;
    return render(true);
  }
  function up() {
    if (parentOf[current] !== null && parentOf[current] !== undefined) return open(parentOf[current]);
    return Promise.resolve();
  }

  window.wfDiagram = {
    open: open, up: up, svgText: svgText,
    state: function () { return {level: current, hidden: Object.keys(hiddenRoles), renders: renders}; }
  };
  document.title = document.title || G.title;
  render(true);
})();
