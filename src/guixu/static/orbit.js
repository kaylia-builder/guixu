// Original projected wireframe, painted only when the banner changes size.
(() => {
  const canvas = document.getElementById("orbit");
  const ctx = canvas.getContext("2d");
  const tau = Math.PI * 2;
  function draw() {
    const { width: w, height: h } = canvas.getBoundingClientRect();
    const d = Math.min(devicePixelRatio, 2);
    canvas.width = Math.round(w * d);
    canvas.height = Math.round(h * d);
    const compact = matchMedia("(max-width:680px)").matches;
    const scale = compact ? Math.min(0.34, w / 312) : Math.min(w / 489, h / 330);
    ctx.setTransform(d * scale, 0, 0, d * scale, w * 0.5 * d, h * 0.51 * d);
    let seed = 19;
    const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    const line = (pts, color, thickness = 1) => {
      ctx.beginPath();
      for (const [x, y] of pts) ctx.lineTo(x, y);
      ctx.lineWidth = thickness;
      ctx.strokeStyle = color;
      ctx.stroke();
    };
    function glow(x, y, r, color) {
      const g = ctx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, color);
      g.addColorStop(1, "rgba(0,190,128,0)");
      ctx.fillStyle = g;
      ctx.fillRect(x - r, y - r, r * 2, r * 2);
    }
    if (!compact) {
      for (let i = 0; i < 560; i++) {
        const x = rand() * 680 - 378,
          y = rand() * 470 - 235;
        const s = rand() < 0.93 ? 1 : 2;
        ctx.fillStyle = "rgba(158,255,216," + rand() * 0.48 + ")";
        ctx.fillRect(x, y, s, s);
      }
      for (const [x, y] of [
        [-212, -94],
        [142, -113],
        [214, 75],
        [-241, 82],
        [-80, 147],
      ]) {
        line(
          [
            [x - 4, y],
            [x + 4, y],
          ],
          "#7affc594",
        );
        line(
          [
            [x, y - 4],
            [x, y + 4],
          ],
          "#7affc594",
        );
      }
    }
    glow(0, 0, 184, "#36ffc048");
    // Tilted concentric contours around an open center.
    const project = (angle, r, lift) => {
      const x = Math.cos(angle) * r;
      const y = Math.sin(angle) * r * 0.45 + Math.sin(angle * 2 + 0.3) * lift;
      return [x + 0.23 * y, y - 0.25 * x + 13];
    };
    for (let j = 0; j < 86; j++) {
      const f = j / 85,
        pts = [];
      const r = 96 + f * 181;
      for (let i = 0; i <= 240; i++) {
        const t = (i * tau) / 240;
        pts.push(project(t, r, 31 * Math.sin(5 * f + t) + 11 * Math.cos(2 * t + f)));
      }
      line(pts, `rgba(94,252,196,${0.1 + 0.43 * Math.pow(1 - f, 2)})`, 0.7);
    }
    for (let j = 0; j < 3; j++) {
      const points = [];
      for (let i = 0; i <= 200; i++) points.push(project((tau * i) / 200, 157 + j * 82, 0));
      ctx.setLineDash(j === 1 ? [2, 6] : []);
      line(points, "#afffe47a", 0.85);
      ctx.setLineDash([]);
    }
    for (const [a, r] of [
      [0.65, 157],
      [3.14, 157],
      [5.14, 239],
      [2.09, 239],
      [3.91, 239],
      [1.07, 321],
    ]) {
      const [x, y] = project(a, r, 0);
      glow(x, y, 16, "#52ffcfb0");
      ctx.fillStyle = "#caffec";
      ctx.beginPath();
      ctx.arc(x, y, 2.6, 0, tau);
      ctx.fill();
    }
    ctx.save();
    ctx.scale(1, 0.22);
    glow(0, 456, 97, "#56ffccc0");
    ctx.restore();
    // The light and dark facets share one silhouette, with a gap at the belt.
    function facet(pts, a, b) {
      const g = ctx.createLinearGradient(...pts[0], ...pts[1]);
      g.addColorStop(0, a);
      g.addColorStop(1, b);
      ctx.beginPath();
      for (const [x, y] of pts) ctx.lineTo(x, y);
      ctx.closePath();
      ctx.fillStyle = g;
      ctx.fill();
      ctx.strokeStyle = "#cdfdeca8";
      ctx.lineWidth = 0.9;
      ctx.stroke();
    }
    const top = [0, -122],
      left = [-66, -10],
      mid = [0, -39],
      right = [66, -10],
      center = [0, 27];
    facet([top, left, mid], "#f2fff8", "#64eab1");
    facet([top, right, mid], "#9fffe2", "#099573");
    facet([mid, left, center], "#116953", "#4cc79e");
    facet([mid, right, center], "#012e2b", "#078663");
    facet(
      [
        [-66, 2],
        [0, 99],
        [0, 41],
      ],
      "#dcffed",
      "#53d9aa",
    );
    facet(
      [
        [66, 2],
        [0, 99],
        [0, 41],
      ],
      "#32cf98",
      "#017057",
    );
    line([left, top, right], "#ecfff7", 1.2);
  }
  new ResizeObserver(draw).observe(canvas);
})();
