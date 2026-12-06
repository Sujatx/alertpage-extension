"""The animated "how Argus scores one lead" figure of the report: plain HTML + SVG + a little JavaScript.

The weights and leads are invented for illustration (the caption says so). Print, PDF and reduced-motion
readers get the finished picture: every stage visible, no animation.
"""

ANIMATION_CSS = """
.arg-anim { margin: 0; }
.arg-anim .controls { display: flex; flex-wrap: wrap; gap: var(--s2); margin-bottom: var(--s3); align-items: center; }
.arg-anim button { font: 500 13px/1 var(--sans); color: var(--body); background: var(--chip); border: 1px solid var(--card-line);
  border-radius: 999px; padding: 8px 14px; cursor: pointer; }
.arg-anim button[aria-pressed="true"] { color: var(--heading); border-color: var(--heading); }
.arg-anim button.replay { margin-left: auto; }
.arg-anim svg { width: 100%; height: auto; display: block; overflow: visible; }
.arg-anim svg text { font-family: var(--sans); fill: var(--body); font-size: 12px; }
.arg-anim .head { fill: var(--muted); font-size: 11px; letter-spacing: 0.04em; text-transform: uppercase; }
.arg-anim .lead-box { fill: var(--card); stroke: var(--card-line); }
.arg-anim tspan.hl-on { fill: var(--heading); font-weight: 600; text-decoration: underline; }
.arg-anim .chip { fill: var(--chip); stroke: var(--card-line); }
.arg-anim .chip.w { stroke: #BF9506; } .arg-anim .chip.c { stroke: #8C8882; }
.arg-anim .wt { fill: var(--heading); font-weight: 600; text-anchor: end; }
.arg-anim .toward-spam { stroke: #E5484D; } .arg-anim .toward-real { stroke: #5BA84E; }
.arg-anim .ps { fill: #E5484D; } .arg-anim .pr { fill: #5BA84E; }
.arg-anim .node { fill: var(--card); stroke: var(--heading); stroke-width: 1.5; }
.arg-anim .big { fill: var(--heading); font-size: 15px; font-weight: 600; }
.arg-anim .axis { stroke: var(--muted); stroke-width: 1; fill: none; } .arg-anim .curve { stroke: var(--heading); stroke-width: 2; fill: none; }
.arg-anim .cut { stroke: #C9A24A; stroke-dasharray: 4 3; stroke-width: 1.5; } .arg-anim .guide { stroke: var(--muted); stroke-dasharray: 2 3; }
.arg-anim .dot { fill: var(--heading); stroke: var(--bg); stroke-width: 2; }
.arg-anim .out { fill: var(--card); stroke: var(--muted); } .arg-anim .out.ok { fill: rgba(91, 168, 78, 0.16); stroke: #5BA84E; } .arg-anim .out.spam { fill: rgba(229, 72, 77, 0.16); stroke: #E5484D; }
.arg-anim .key { color: var(--muted); font-size: 12.5px; margin: var(--s3) 0 0; }
.arg-anim .key i { display: inline-block; width: 22px; height: 0; border-top: 3px solid; vertical-align: middle; margin: 0 6px 0 0; }
@media print { .arg-anim button { display: none; } }
"""

ANIMATION_HTML = r"""<div class="arg-anim" id="argus-anim">
<div class="controls" role="group" aria-label="Example lead">
<button type="button" data-ex="alarm" aria-pressed="true">Alarm test</button>
<button type="button" data-ex="mid" aria-pressed="false">Unclear lead</button>
<button type="button" data-ex="fire" aria-pressed="false">Structure fire</button>
<button type="button" class="replay">Replay</button>
</div>
<svg viewBox="0 0 720 470" role="img" aria-label="Pipeline: lead text becomes word and context features, each with a weight; the weights are added, turned into a score between 0 and 1, and compared with a cutoff to decide whether the lead gets a likely spam label."></svg>
<noscript><p>This figure is animated and needs JavaScript.</p></noscript>
<p class="key"><i style="border-color:#E5484D"></i>weight below 0 pushes toward spam
&nbsp;&nbsp;<i style="border-color:#5BA84E"></i>weight above 0 pushes toward needs attention</p>
</div>
<script>
(function () {
  var root = document.getElementById("argus-anim");
  if (!root) return;
  var START = -0.8, CUT = 0.10; // START is the model's starting value (bias)
  var EX = {
    alarm: {
      lines: [[["Fire ", -1], ["alarm", 0], [" company reports", -1]], [["false", 2], [" alarm ", -1], ["test", 1], [" at a", -1]],
              [["residential", 3], [" address, no", -1]], [["smoke seen.", -1]]],
      feats: [["alarm", "w", -1.6], ["test", "w", -1.2], ["false", "w", -0.9], ["residential", "w", -0.2],
              ["same source 6× in 24 h", "c", -1.1], ["same county 3× in 24 h", "c", -0.6]]
    },
    mid: {
      lines: [[["Caller smells ", -1], ["gas", 0], [" ", -1], ["odor", 1]], [["near a school, ", -1], ["smoke", 2], [" not", -1]], [["confirmed.", -1]]],
      feats: [["gas", "w", 0.3], ["odor", "w", -0.4], ["smoke", "w", 0.9],
              ["same source 1× in 24 h", "c", -0.3], ["same county 2× in 24 h", "c", -0.5]]
    },
    fire: {
      lines: [[["Caller reports a ", -1], ["structure", 0]], [["fire", 1], [" with heavy ", -1], ["smoke", 2]],
              [["showing", 3], [" from the second", -1]], [["floor.", -1]]],
      feats: [["structure", "w", 1.3], ["fire", "w", 1.1], ["smoke", "w", 0.9], ["showing", "w", 0.7],
              ["same source 0× in 24 h", "c", 0.5], ["same county 0× in 24 h", "c", 0.3]]
    }
  };
  var svg = root.querySelector("svg"), timers = [], raf = 0, current = "alarm", M = null;
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function sig(z) { return 1 / (1 + Math.exp(-z)); }
  function sgn(w) { return (w < 0 ? "−" : "+") + Math.abs(w).toFixed(1); }
  function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;"); }
  function $(sel) { return svg.querySelectorAll(sel); }
  function fx(el, frames, delay, dur) { return el.animate(frames, { delay: delay, duration: dur, fill: "both", easing: "ease-out" }); }
  function later(fn, ms) { timers.push(setTimeout(fn, ms)); }
  function scoreText(p) { return "score " + (p < 0.01 ? "<0.01" : p.toFixed(2)); }

  // Draws the finished picture (everything visible); play() then animates it from the start.
  function draw(key) {
    var ex = EX[key], rows = ex.feats, y0 = 40, dy = 34, node = { x: 590, y: y0 + (rows.length - 1) * dy / 2 + 10 };
    var z = START + rows.reduce(function (a, f) { return a + f[2]; }, 0), p = sig(z), spam = p < CUT;
    var cx = 270, cy = 330, cw = 250, ch = 110, X = function (v) { return cx + (v + 8) / 16 * cw; }, Y = function (v) { return cy + ch - v * ch; };
    M = { rows: rows, node: node, z: z, p: p, X: X, Y: Y, zc: Math.max(-8, Math.min(8, z)) };
    var h = '<text class="head" x="14" y="14">1 Lead text</text><text class="head a-h2" x="250" y="14">2 Features</text>' +
      '<text class="head a-h3" x="440" y="14">3 Weights</text><text class="head a-h4" x="560" y="14">4 Add up</text>';
    h += '<rect class="lead-box" x="10" y="26" width="214" height="' + (ex.lines.length * 20 + 20) + '" rx="8"/>';
    ex.lines.forEach(function (line, i) {
      h += '<text x="20" y="' + (50 + i * 20) + '">' + line.map(function (seg) {
        return '<tspan' + (seg[1] >= 0 ? ' data-hl="' + seg[1] + '" class="hl-on"' : "") + ">" + esc(seg[0]) + "</tspan>";
      }).join("") + "</text>";
    });
    rows.forEach(function (f, i) {
      var y = y0 + i * dy, w = f[2], cls = w < 0 ? "toward-spam" : "toward-real";
      h += '<g class="a-chip" data-i="' + i + '"><rect class="chip ' + f[1] + '" x="250" y="' + (y - 13) + '" width="190" height="26" rx="13"/>' +
        '<text x="262" y="' + (y + 4) + '">' + esc((f[1] === "w" ? "word: " : "") + f[0]) + "</text></g>" +
        '<text class="wt a-wt" data-i="' + i + '" x="432" y="' + (y + 4) + '">' + sgn(w) + "</text>" +
        '<line class="a-line ' + cls + '" data-i="' + i + '" x1="444" y1="' + y + '" x2="' + (node.x - 30) + '" y2="' + node.y +
        '" pathLength="1" stroke-dasharray="1 1" stroke-width="' + (1 + Math.abs(w) * 2.4).toFixed(1) + '" stroke-linecap="round"/>' +
        '<circle class="a-pulse ' + (w < 0 ? "ps" : "pr") + '" data-i="' + i + '" cx="444" cy="' + y + '" r="5" opacity="0"/>';
    });
    h += '<g class="a-sum"><circle class="node" cx="' + node.x + '" cy="' + node.y + '" r="28" style="transform-box:fill-box;transform-origin:center"/>' +
      '<text class="big" x="' + node.x + '" y="' + (node.y + 6) + '" text-anchor="middle">Σ</text>' +
      '<text x="' + node.x + '" y="' + (node.y + 50) + '" text-anchor="middle">start ' + sgn(START) + "</text>" +
      '<text class="big a-tot" x="' + node.x + '" y="' + (node.y + 70) + '" text-anchor="middle">total ' + sgn(z) + "</text></g>";
    var d = ""; for (var v = -8; v <= 8.01; v += 0.5) d += (d ? "L" : "M") + X(v).toFixed(1) + " " + Y(sig(v)).toFixed(1);
    h += '<text class="head a-h5" x="' + cx + '" y="' + (cy - 14) + '">5 Score between 0 and 1</text>' +
      '<text class="head a-h6" x="540" y="' + (cy - 14) + '">6 Label</text>' +
      '<g class="a-axes"><path class="axis" d="M' + cx + " " + (cy + ch) + "H" + (cx + cw) + "M" + cx + " " + cy + "V" + (cy + ch) + '"/>' +
      '<text x="' + cx + '" y="' + (cy + ch + 16) + '">total</text><text x="' + (cx + cw) + '" y="' + (cy + ch + 16) + '" text-anchor="end">→ higher</text></g>' +
      '<path class="curve a-curve" d="' + d + '" pathLength="1" stroke-dasharray="1 1"/>' +
      '<g class="a-cut"><line class="cut" x1="' + cx + '" x2="' + (cx + cw) + '" y1="' + Y(CUT) + '" y2="' + Y(CUT) + '"/>' +
      '<text x="' + (cx + cw + 6) + '" y="' + (Y(CUT) + 4) + '" style="fill:#C9A24A">cutoff ' + CUT.toFixed(2) + "</text></g>" +
      '<g class="a-dot"><line class="guide" x1="' + X(M.zc) + '" x2="' + X(M.zc) + '" y1="' + Y(p) + '" y2="' + (cy + ch) + '"/>' +
      '<circle class="dot" cx="' + X(M.zc) + '" cy="' + Y(p) + '" r="6"/>' +
      '<text class="big a-score" x="' + (cx + 10) + '" y="' + (cy + 16) + '">' + scoreText(p) + "</text></g>" +
      '<g class="a-out" style="transform-box:fill-box;transform-origin:center"><rect class="out ' + (spam ? "spam" : "ok") + '" x="540" y="' + (cy + 20) + '" width="176" height="62" rx="10"/>' +
      (spam
        ? '<path d="M557 ' + (cy + 62) + 'L566 ' + (cy + 40) + 'L575 ' + (cy + 62) + 'Z" fill="none" stroke="#E5484D" stroke-width="2" stroke-linejoin="round"/><path d="M566 ' + (cy + 47) + 'V' + (cy + 55) + '" stroke="#E5484D" stroke-width="2" stroke-linecap="round"/><circle cx="566" cy="' + (cy + 59) + '" r="1.3" fill="#E5484D"/>'
        : '<circle cx="566" cy="' + (cy + 51) + '" r="11" fill="#5BA84E"/><path d="M560 ' + (cy + 51) + 'L564.500 ' + (cy + 55.500) + 'L572 ' + (cy + 46.500) + '" fill="none" stroke="#fff" stroke-width="2.200" stroke-linecap="round" stroke-linejoin="round"/>') +
      '<text class="big" x="592" y="' + (cy + 47) + '">' + (spam ? "likely spam" : "not flagged") + "</text>" +
      '<text x="592" y="' + (cy + 67) + '">' + (spam ? "below " : "above ") + CUT.toFixed(2) + " cutoff</text></g>";
    svg.innerHTML = h;
  }

  function stop() { timers.forEach(clearTimeout); timers = []; cancelAnimationFrame(raf); }
  function play() {
    stop(); draw(current);
    if (reduced) return;
    var n = M.rows.length, FADE = [{ opacity: 0 }, { opacity: 1 }], t = 0;
    var tot = svg.querySelector(".a-tot"), dot = svg.querySelector(".a-dot"), score = svg.querySelector(".a-score");
    // 1. lead text sits still; its feature words light up as their chips arrive
    $("[data-hl]").forEach(function (el) { el.classList.remove("hl-on"); });
    fx(svg.querySelector(".a-h2"), FADE, 200, 300);
    $(".a-chip").forEach(function (el, i) {
      var at = 300 + i * 200;
      fx(el, [{ opacity: 0, transform: "translateX(-18px)" }, { opacity: 1, transform: "none" }], at, 450);
      later(function () { $('[data-hl="' + i + '"]').forEach(function (w) { w.classList.add("hl-on"); }); }, at);
    });
    // 2. each weight line is drawn, then a pulse carries the weight to the sum
    t = 300 + n * 200 + 400;
    fx(svg.querySelector(".a-h3"), FADE, t - 100, 300); fx(svg.querySelector(".a-h4"), FADE, t - 100, 300);
    fx(svg.querySelector(".a-sum"), FADE, t - 100, 400);
    tot.textContent = "total " + sgn(START);
    var running = START, arrive = 0;
    M.rows.forEach(function (f, i) {
      var at = t + i * 450, line = svg.querySelector('.a-line[data-i="' + i + '"]'), pulse = svg.querySelector('.a-pulse[data-i="' + i + '"]');
      fx(line, [{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }], at, 400);
      fx(svg.querySelector('.a-wt[data-i="' + i + '"]'), FADE, at, 300);
      var dx = M.node.x - 30 - 444, dy = M.node.y - (40 + i * 34);
      pulse.animate([{ opacity: 1, transform: "translate(0,0)" }, { opacity: 1, transform: "translate(" + dx + "px," + dy + "px)", offset: 0.9 },
                     { opacity: 0, transform: "translate(" + dx + "px," + dy + "px)" }], { delay: at + 400, duration: 450, fill: "forwards", easing: "ease-in" });
      later(function () {
        running += f[2]; tot.textContent = "total " + sgn(running);
        svg.querySelector(".a-sum .node").animate([{ transform: "scale(1)" }, { transform: "scale(1.14)" }, { transform: "scale(1)" }], 300);
      }, at + 850);
      arrive = at + 850;
    });
    // 3. the total goes through the S-shaped curve; the dot slides along it and the score counts up
    t = arrive + 500;
    ["a-h5", "a-axes", "a-cut"].forEach(function (c) { fx(svg.querySelector("." + c), FADE, t, 400); });
    fx(svg.querySelector(".a-curve"), [{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }], t, 1000);
    var dotEl = dot.querySelector(".dot"), guide = dot.querySelector(".guide");
    dot.style.opacity = 0;
    later(function () {
      dot.style.opacity = 1; var t0 = performance.now(), D = 1600, from = -8;
      (function step(now) {
        var k = Math.min(1, (now - t0) / D), e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2, v = from + (M.zc - from) * e, pv = sig(v);
        dotEl.setAttribute("cx", M.X(v)); dotEl.setAttribute("cy", M.Y(pv));
        guide.setAttribute("x1", M.X(v)); guide.setAttribute("x2", M.X(v)); guide.setAttribute("y1", M.Y(pv));
        score.textContent = scoreText(pv);
        if (k < 1) raf = requestAnimationFrame(step);
      })(t0);
    }, t + 1000);
    // 4. the label
    fx(svg.querySelector(".a-h6"), FADE, t + 2700, 300);
    fx(svg.querySelector(".a-out"), [{ opacity: 0, transform: "scale(0.85)" }, { opacity: 1, transform: "scale(1)" }], t + 2800, 500);
  }
  function pick(key) {
    current = key;
    root.querySelectorAll("[data-ex]").forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-ex") === key); });
    play();
  }
  root.querySelectorAll("[data-ex]").forEach(function (b) { b.addEventListener("click", function () { pick(b.getAttribute("data-ex")); }); });
  root.querySelector(".replay").addEventListener("click", play);
  window.addEventListener("beforeprint", function () { stop(); draw(current); });
  window.addEventListener("afterprint", play);
  pick(current);
})();
</script>"""
