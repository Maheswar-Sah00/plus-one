/* Plus One: pixel art drawn in code.
   - pxIcon(name): crisp 16x16 SVG icons from character maps
   - mountSky(el, preset): silver (or night-graphite) pixel clouds on a low-res canvas, drifting
   If web/img/sky-clouds-wide.png exists, the hero uses that painting instead. */
(function () {
  "use strict";

  // Icon colours come from the theme (--px-*), so icons follow the black/white toggle.
  const PAL = {};
  "kbcwpaorRgGyYsml".split("").forEach(ch => (PAL[ch] = `var(--px-${ch})`));

  const MAPS = {
    envelope: [
      "................", "................", "................",
      ".bbbbbbbbbbbbbb.", ".bbccccccccccbb.", ".bcbccccccccbcb.", ".bccbccccccbccb.",
      ".bcccbccccbcccb.", ".bccccbbbbccccb.", ".bccccccccccccb.", ".bppccccccccppb.",
      ".bppppppppppppb.", ".bbbbbbbbbbbbbb.", "................", "................", "................",
    ],
    calendar: [
      "................", "....b......b....", ".bbbbbbbbbbbbbb.", ".boooooooooooob.",
      ".boooooooooooob.", ".bbbbbbbbbbbbbb.", ".bccccccccccccb.", ".bcmmcmmcmmcmmb.",
      ".bccccccccccccb.", ".bcmmcggcmmcmmb.", ".bccccccccccccb.", ".bcmmcmmcmmcccb.",
      ".bccccccccccccb.", ".bbbbbbbbbbbbbb.", "................", "................",
    ],
    check: [
      "................", "..gggggggggggg..", ".gggggggggggggg.", ".ggggggggggwwgg.",
      ".gggggggggwwggg.", ".ggggggggwwgggg.", ".gggwgggwwggggg.", ".gggwwgwwgggggg.",
      ".ggggwwwggggggg.", ".gggggwgggggggg.", ".gggggggggggggg.", ".gggggggggggggg.",
      "..gggggggggggg..", "..GGGGGGGGGGGG..", "................", "................",
    ],
    stop: [
      "................", ".....rrrrrr.....", "....rrrrrrrr....", "...rrrrrrrrrr...",
      "..rrrrrrrrrrrr..", "..rrrrrrrrrrrr..", "..rrwwwwwwwwrr..", "..rrwwwwwwwwrr..",
      "..rrrrrrrrrrrr..", "..rrrrrrrrrrrr..", "...rrrrrrrrrr...", "....rrrrrrrr....",
      ".....RRRRRR.....", "................", "................", "................",
    ],
    lock: [
      "................", "......bbbb......", ".....b....b.....", "....b......b....",
      "....b......b....", "....b......b....", "..bbbbbbbbbbbb..", "..bYYYYYYYYYYb..",
      "..bYYYYkkYYYYb..", "..bYYYYkkYYYYb..", "..bYYYYYkYYYYb..", "..bYYYYYYYYYYb..",
      "..bbbbbbbbbbbb..", "................", "................", "................",
    ],
    sprite: [
      "................", ".bbbbbbbbbbbbbb.", ".bkkkkkkkkkkkkb.", ".bkgkkkkkkkkkkb.",
      ".bkkgkkkkkkkkkb.", ".bkgkkggggkkkkb.", ".bkkkkkkkkkkkkb.", ".bbbbbbbbbbbbbb.",
      ".bssssssssssssb.", ".bssssssosssssb.", ".bbbbbbbbbbbbbb.", "....bbbbbbbb....",
      "................", "................", "................", "................",
    ],
    bell: [
      "................", ".......bb.......", "......bYYb......", ".....bYYYYb.....",
      "....bYYYYYYb....", "....bYYYYYYb....", "....bYYYYYYb....", "...bYYYYYYYYb...",
      "...bYYYYYYYYb...", "..bYYYYYYYYYYb..", "..bbbbbbbbbbbb..", "......bbbb......",
      ".......bb.......", "................", "................", "................",
    ],
    key: [
      "................", "................", "..bbbb..........", ".bYYYYb.........",
      "bYYbbYYb........", "bYb..bYbbbbbbbb.", "bYb..bYYYYYYYYYb", "bYYbbYYbbbbYbYb.",
      ".bYYYYb....b.b..", "..bbbb..........", "................", "................",
      "................", "................", "................", "................",
    ],
    cursor: [
      "k...............", "kk..............", "kwk.............", "kwwk............",
      "kwwwk...........", "kwwwwk..........", "kwwwwwk.........", "kwwwwwwk........",
      "kwwwwwwwk.......", "kwwwwkkkkk......", "kwwkwwk.........", "kwk.kwwk........",
      "kk...kwwk.......", "k.....kwk.......", "......kk........", "................",
    ],
  };

  // icons drawn from geometry
  function circleMap(fn) {
    const rows = [];
    for (let y = 0; y < 16; y++) {
      let s = "";
      for (let x = 0; x < 16; x++) s += fn(x + 0.5, y + 0.5) || ".";
      rows.push(s);
    }
    return rows;
  }
  MAPS.clock = circleMap((x, y) => {
    const d = Math.hypot(x - 8, y - 8);
    if (d > 7.2) return null;
    if (d > 6.1) return "b";
    if (Math.abs(x - 8.5) < 0.6 && Math.abs(y - 8.5) < 0.6) return "o";
    if (Math.abs(x - 8.5) < 0.6 && y > 3.5 && y < 9) return "k";
    if (Math.abs(y - 8.5) < 0.6 && x > 8 && x < 12) return "k";
    return y > 11 ? "p" : "c";
  });
  MAPS.moon = circleMap((x, y) => {
    const d = Math.hypot(x - 7.5, y - 8.5), d2 = Math.hypot(x - 10.5, y - 6);
    if (d < 6.6 && d2 > 5.4) return d > 5.6 || y > 12 ? "Y" : "y";
    if ((x > 11 && x < 14.5 && (y > 1.5 && y < 2.5 || y > 4.5 && y < 5.5)) || (y > 2.5 && y < 4.5 && Math.abs(x - (16 - y)) < 0.8)) return "b";
    return null;
  });
  MAPS.plus = circleMap((x, y) => {
    const d = Math.hypot(x - 8, y - 8);
    if (d > 7.3) return null;
    if ((Math.abs(x - 8) < 1.1 && Math.abs(y - 8) < 4.2) || (Math.abs(y - 8) < 1.1 && Math.abs(x - 8) < 4.2)) return "w";
    return y > 11.5 ? "r" : "o";
  });
  MAPS.dot = circleMap((x, y) => (Math.hypot(x - 8, y - 8) < 4 ? "g" : null));

  const cache = {};
  function pxIcon(name, cls) {
    const key = name + "|" + (cls || "");
    if (cache[key]) return cache[key];
    const map = MAPS[name];
    if (!map) return "";
    let rects = "";
    map.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const ch = row[x];
        if (ch === "." || !PAL[ch]) { x++; continue; }
        let run = 1;
        while (row[x + run] === ch) run++;
        rects += `<rect x="${x}" y="${y}" width="${run}" height="1" style="fill:${PAL[ch]}"/>`;
        x += run;
      }
    });
    const svg = `<svg class="px ${cls || ""}" viewBox="0 0 16 16" shape-rendering="crispEdges" aria-hidden="true">${rects}</svg>`;
    cache[key] = svg;
    return svg;
  }

  // ---------- pixel clouds ----------
  const BAYER = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]];
  // shadow -> highlight, read from the theme (--cloud-0..4): silver by day, graphite at night
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const tones = () => [0, 1, 2, 3, 4].map(i => hex(css(`--cloud-${i}`) || "#E6E6EA"));
  let TONES = tones();
  function hex(h) { return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)]; }
  function rng(seed) { return function () { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

  // A cloud cluster as an offscreen canvas, sized to its own bounds so no puff is clipped.
  // w,h: footprint in art pixels; peak 0..1 = where the tallest puff sits; flat = sits on the floor.
  function makeCluster(w, h, seed, peak, flat, tones) {
    const TN = tones || TONES;
    const R = rng(seed), C = [];
    const n = Math.max(3, Math.round(w / (h * 0.62)));
    for (let i = 0; i < n; i++) {
      const t = n === 1 ? 0.5 : i / (n - 1);
      const prof = Math.max(0.3, 1 - Math.abs(t - peak) * 1.3);
      const r = h * (0.2 + 0.32 * prof) * (0.88 + R() * 0.24);
      const cx = w * t + (R() - 0.5) * r * 0.4;
      C.push({ cx, cy: h - r * 0.8, r });
      if (prof > 0.6) C.push({ cx: cx + (R() - 0.5) * r * 0.6, cy: h - r * 1.3, r: r * (0.52 + R() * 0.14) });
    }
    // a floor of overlapping puffs so the bottom is soft, not a rectangle
    for (let x = 0; x <= w; x += h * 0.22) C.push({ cx: x, cy: h - h * 0.08, r: h * (0.2 + R() * 0.06) });
    const pad = 1;
    const x0 = Math.floor(Math.min(...C.map(c => c.cx - c.r))) - pad, x1 = Math.ceil(Math.max(...C.map(c => c.cx + c.r))) + pad;
    const y0 = Math.floor(Math.min(...C.map(c => c.cy - c.r))) - pad, y1 = flat ? h : Math.ceil(Math.max(...C.map(c => c.cy + c.r))) + pad;
    const W = x1 - x0, H = y1 - y0;
    const cv = document.createElement("canvas");
    cv.width = W; cv.height = H;
    const ctx = cv.getContext("2d"), img = ctx.createImageData(W, H), D = img.data;
    const inside = (x, y) => { for (const c of C) if ((x - c.cx) ** 2 + (y - c.cy) ** 2 < c.r * c.r) return true; return false; };
    const inC = (c, x, y) => (x - c.cx) ** 2 + (y - c.cy) ** 2 < c.r * c.r;
    for (let yy = 0; yy < H; yy++) for (let xx = 0; xx < W; xx++) {
      const px = xx + x0 + 0.5, py = yy + y0 + 0.5;
      // painter's order: the lowest puff covering this pixel is in front
      let F = null;
      for (const c of C) if (inC(c, px, py) && (!F || c.cy > F.cy)) F = c;
      if (!F) continue;
      const nx = (px - F.cx) / F.r, ny = (py - F.cy) / F.r;
      let lum = 0.6 + 0.5 * (-0.45 * nx - 0.9 * ny);
      lum -= Math.max(0, (py - h * 0.5) / h) * 0.6;        // underside falls into shadow
      if (!inC(F, px, py - 1.3)) lum += 0.38;              // sunlit rim on each puff's top edge
      if (!inside(px, py - 1.3)) lum += 0.12;              // brightest along the outer silhouette
      const th = (BAYER[yy & 3][xx & 3] / 16 - 0.5) * 0.21;
      const lv = Math.max(0, Math.min(4, Math.floor(lum * 4.2 + th + 0.5)));
      const col = TN[lv], i = (yy * W + xx) * 4;
      D[i] = col[0]; D[i + 1] = col[1]; D[i + 2] = col[2]; D[i + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
    cv._ox = x0; cv._oy = y0; // where the footprint origin sits inside this canvas
    return cv;
  }

  // Scene presets: clusters as fractions of the canvas (art pixels computed on mount)
  const PRESETS = {
    // listed back to front
    // clouds sit in the bottom corners (tall at the edges, ~a third of that in the middle)
    hero: { px: 4, sparkles: 4, clusters: [
      { x: 0.14, w: 0.07, h: 0.12, peak: 0.5, y: 0.18, drift: 1 },
      { x: 0.82, w: 0.06, h: 0.1, peak: 0.5, y: 0.1, drift: 1 },
      { x: -0.06, w: 0.3, h: 0.92, peak: 0.12, bob: 1 },
      { x: 0.76, w: 0.32, h: 0.96, peak: 0.88, bob: 1 },
      { x: 0.2, w: 0.3, h: 0.34, peak: 0.3, drift: 1 },
      { x: 0.5, w: 0.32, h: 0.3, peak: 0.7, drift: 1 },
    ] },
    card: { px: 3, sparkles: 2, clusters: [
      { x: 0.28, w: 0.44, h: 0.5, peak: 0.5, drift: 1 },
      { x: -0.1, w: 0.44, h: 0.9, peak: 0.3, bob: 1 },
      { x: 0.66, w: 0.46, h: 0.78, peak: 0.72, bob: 1 },
    ] },
    footer: { px: 4, sparkles: 4, clusters: [
      { x: 0.2, w: 0.32, h: 0.55, peak: 0.5, drift: 1 },
      { x: 0.46, w: 0.3, h: 0.66, peak: 0.5, drift: 1 },
      { x: -0.06, w: 0.32, h: 0.95, peak: 0.3, bob: 1 },
      { x: 0.74, w: 0.34, h: 0.95, peak: 0.7, bob: 1 },
    ] },
  };

  const reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;

  function mountSky(host, presetName, seed) {
    const P = PRESETS[presetName] || PRESETS.card;
    const canvas = document.createElement("canvas");
    canvas.className = "sky-canvas";
    host.appendChild(canvas);
    const ctx = canvas.getContext("2d");
    let W = 0, H = 0, parts = [], sparks = [], visible = true, raf = 0, last = 0;

    function build() {
      const r = host.getBoundingClientRect();
      W = Math.max(40, Math.ceil(r.width / P.px));
      H = Math.max(20, Math.ceil(r.height / P.px));
      canvas.width = W; canvas.height = H;
      const R = rng(seed || 7);
      parts = P.clusters.map((c, i) => {
        const cw = Math.round(W * c.w), ch = Math.max(4, Math.round(H * c.h)), floor = c.y == null;
        const cv = makeCluster(cw, ch, (seed || 7) * 31 + i * 97, c.peak, floor, TONES);
        return { cv, x: W * c.x, y: floor ? H - ch : H * c.y, bob: c.bob, drift: c.drift, ph: R() * 6.28, sp: 0.5 + R() * 0.7, w: cv.width };
      });
      // sparkles stay in the side margins, away from the copy
      sparks = Array.from({ length: P.sparkles }, (_, i) => ({ x: Math.floor((i % 2 ? 0.8 + R() * 0.18 : 0.02 + R() * 0.18) * W), y: Math.floor((0.05 + R() * 0.45) * H), ph: R() * 6.28 }));
      draw(0);
    }

    function draw(t) {
      ctx.clearRect(0, 0, W, H);
      ctx.imageSmoothingEnabled = false;
      const s = t / 1000;
      // back-to-front: floating puffs first, floor banks last
      for (const p of parts) {
        let x = p.x, y = p.y;
        if (!reduce) {
          if (p.drift) { const span = W + p.w; x = ((p.x + s * p.sp) % span + span) % span; if (x > W) x -= span; }
          if (p.bob) y = p.y + Math.round(Math.sin(s * 0.5 + p.ph) * 1.2);
        }
        ctx.drawImage(p.cv, Math.round(x + p.cv._ox), Math.round(y + p.cv._oy));
      }
      for (const sp of sparks) {
        const on = reduce ? 1 : (Math.sin(s * 1.7 + sp.ph) + 1) / 2;
        if (on < 0.35) continue;
        ctx.fillStyle = on > 0.8 ? css("--spark-a") : css("--spark-b");
        ctx.fillRect(sp.x, sp.y - 1, 1, 3); ctx.fillRect(sp.x - 1, sp.y, 3, 1);
      }
    }

    function loop(t) {
      raf = 0;
      if (!visible || reduce) return;
      if (t - last > 83) { last = t; draw(t); } // ~12 fps, like hand-animated pixel art
      raf = requestAnimationFrame(loop);
    }

    new IntersectionObserver(es => {
      visible = es[0].isIntersecting;
      if (visible && !raf) raf = requestAnimationFrame(loop);
    }).observe(host);
    let rt = 0;
    new ResizeObserver(() => { clearTimeout(rt); rt = setTimeout(build, 120); }).observe(host);
    window.addEventListener("themechange", () => { TONES = tones(); build(); });
    build();
  }

  // Use the painted art if the user has dropped it into web/img
  function tryArt(host, src, then) {
    const im = new Image();
    im.onload = () => { host.classList.add("has-art"); host.style.backgroundImage = `url("${src}")`; then && then(true); };
    im.onerror = () => then && then(false);
    im.src = src;
  }

  window.PX = { pxIcon, mountSky, tryArt };
})();
