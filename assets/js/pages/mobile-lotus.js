(() => {
  "use strict";

  const TAU = Math.PI * 2;
  const CAM_DIST = 4.65;
  const WATER_Y = -0.82;

  // Seamless botanical bloom cycle (seconds at 1×, frame-rate independent)
  // Bud pause → stepped unfurl (outer → mid → inner) → sunlit hold → gentle fold
  const PHASES = [
    { name: "bud",   dur: 2.2, from: 0.0, to: 0.0 },
    { name: "open",  dur: 11.5, from: 0.0, to: 1.0 },
    { name: "hold",  dur: 4.5, from: 1.0, to: 1.0 },
    { name: "close", dur: 9.0, from: 1.0, to: 0.0 }
  ];
  const TOTAL_DUR = PHASES.reduce((s, p) => s + p.dur, 0);
  const SPEEDS = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5];

  // Utility: linear RGB interpolation
  const lerp = (a, b, t) => a + (b - a) * t;
  const clamp01 = v => (v < 0 ? 0 : v > 1 ? 1 : v);

  function mixRgb(c1, c2, t) {
    return [
      Math.round(lerp(c1[0], c2[0], t)),
      Math.round(lerp(c1[1], c2[1], t)),
      Math.round(lerp(c1[2], c2[2], t))
    ];
  }

  function rgbStr(c, bright = 1) {
    const r = Math.min(255, Math.max(0, Math.round(c[0] * bright)));
    const g = Math.min(255, Math.max(0, Math.round(c[1] * bright)));
    const b = Math.min(255, Math.max(0, Math.round(c[2] * bright)));
    return `rgb(${r},${g},${b})`;
  }

  // Natural Sacred Lotus (Nelumbo nucifera) botanical color stops
  // Petal base ivory-blush → mid rose pink → upper rich magenta-rose tip
  const PETAL_BASE = [255, 241, 224];
  const PETAL_MID  = [244, 152, 188];
  const PETAL_TIP  = [206, 56, 118];
  const PETAL_INNER_BASE = [255, 247, 214];
  const PETAL_INNER_MID  = [249, 174, 204];
  const PETAL_INNER_TIP  = [224, 88, 142];

  // Sepals (calyx): fresh olive-sage base with faint rose blush at tip
  const SEPAL_BASE = [56, 108, 52];
  const SEPAL_TIP  = [148, 168, 92];

  // Stem & lotus leaves: deep underwater emerald → lush jade → sunlit chartreuse center
  const STEM_BOT   = [26, 78, 50];
  const STEM_TOP   = [94, 152, 78];
  const LEAF_DARK  = [20, 74, 52];
  const LEAF_MID   = [42, 128, 78];
  const LEAF_CORE  = [118, 184, 96];

  // Seed pod & golden stamens
  const POD_GREEN  = [192, 208, 76];
  const STAMEN_GOLD = [255, 212, 72];
  const DEW_CYAN   = [212, 250, 252];

  // Precomputed color LUTs (zero per-frame string allocations for dots)
  const DEPTH_STEPS = 12;
  const U_STEPS = 8;
  const lutPetalOuter = Array.from({ length: U_STEPS }, (_, ui) => {
    const u = ui / (U_STEPS - 1);
    const c = u < 0.45 ? mixRgb(PETAL_BASE, PETAL_MID, u / 0.45) : mixRgb(PETAL_MID, PETAL_TIP, (u - 0.45) / 0.55);
    return Array.from({ length: DEPTH_STEPS }, (_, di) => rgbStr(c, 0.34 + (di / (DEPTH_STEPS - 1)) * 0.72));
  });
  const lutPetalInner = Array.from({ length: U_STEPS }, (_, ui) => {
    const u = ui / (U_STEPS - 1);
    const c = u < 0.48 ? mixRgb(PETAL_INNER_BASE, PETAL_INNER_MID, u / 0.48) : mixRgb(PETAL_INNER_MID, PETAL_INNER_TIP, (u - 0.48) / 0.52);
    return Array.from({ length: DEPTH_STEPS }, (_, di) => rgbStr(c, 0.38 + (di / (DEPTH_STEPS - 1)) * 0.70));
  });
  const lutSepal = Array.from({ length: U_STEPS }, (_, ui) => {
    const c = mixRgb(SEPAL_BASE, SEPAL_TIP, ui / (U_STEPS - 1));
    return Array.from({ length: DEPTH_STEPS }, (_, di) => rgbStr(c, 0.36 + (di / (DEPTH_STEPS - 1)) * 0.72));
  });
  const lutLeaf = Array.from({ length: U_STEPS }, (_, ui) => {
    const u = ui / (U_STEPS - 1);
    const c = u < 0.5 ? mixRgb(LEAF_CORE, LEAF_MID, u / 0.5) : mixRgb(LEAF_MID, LEAF_DARK, (u - 0.5) / 0.5);
    return Array.from({ length: DEPTH_STEPS }, (_, di) => rgbStr(c, 0.38 + (di / (DEPTH_STEPS - 1)) * 0.74));
  });
  const lutStem = Array.from({ length: U_STEPS }, (_, ui) => {
    const c = mixRgb(STEM_TOP, STEM_BOT, ui / (U_STEPS - 1));
    return Array.from({ length: DEPTH_STEPS }, (_, di) => rgbStr(c, 0.38 + (di / (DEPTH_STEPS - 1)) * 0.74));
  });
  const lutGold = Array.from({ length: DEPTH_STEPS }, (_, di) => rgbStr(STAMEN_GOLD, 0.50 + (di / (DEPTH_STEPS - 1)) * 0.58));
  const lutPod  = Array.from({ length: DEPTH_STEPS }, (_, di) => rgbStr(POD_GREEN, 0.46 + (di / (DEPTH_STEPS - 1)) * 0.62));
  const lutDew  = Array.from({ length: DEPTH_STEPS }, (_, di) => rgbStr(DEW_CYAN, 0.62 + (di / (DEPTH_STEPS - 1)) * 0.45));

  // Build unified 3D lotus scene:
  //   tier 0 = outer rose petals (8)
  //   tier 1 = mid blush-pink petals (8)
  //   tier 2 = inner crown petals (6)
  //   tier 3 = seed pod + golden stamens (32)
  //   tier 4 = translucent water ripple rings (2 rings = 52 dots)
  //   tier 5 = green calyx sepals cradling collar (5)
  //   tier 6 = curved volumetric main stem (14 rings × 3 dots = 42)
  //   tier 7 = 3 realistic wavy lotus leaves (2 floating pads + 1 emerging cupped leaf)
  //   tier 8 = curved slender secondary leaf stem (10 levels × 2 dots = 20)
  //   tier 9 = sparkling dew droplets resting on foreground pad (4)
  const dots = [];
  const petalShapes = []; // { tier, ring, vein, baseIdx, tipIdx }
  const leafShapes = [];  // { lfId, centerIdx, rim, veins: [[center, mid, rim]], tint }
  const stemEdges = [];   // [a, b, s, isMain]
  const rippleRings = []; // arrays of indices

  function addPetalRing(tier, count, phase, length, maxWidth, baseR, toDeg, sidePts, veinPts, cup, curl, staggerAmp) {
    const toRad = toDeg * (Math.PI / 180);
    for (let p = 0; p < count; p++) {
      const phi = (p / count) * TAU + phase;
      const pjit = (0.5 + 0.5 * Math.sin(p * 2.399 + tier * 1.1)) * staggerAmp;
      const ring = [];
      const vein = [];

      const push = (u, side, edge) => {
        const idx = dots.length;
        dots.push({
          tier, u, side, phi, baseR, len: length, mw: maxWidth,
          to: toRad, cup, curl, pjit, edge, x: 0, y: 0, z: 0, r: 0, s: 0, lf: -1, sub: 0
        });
        return idx;
      };

      const idxBase = push(0, 0, 1);
      ring.push(idxBase);
      for (let k = 1; k <= sidePts; k++) ring.push(push(k / (sidePts + 1), 1, 1));
      const idxTip = push(1, 0, 1);
      ring.push(idxTip);
      for (let k = sidePts; k >= 1; k--) ring.push(push(k / (sidePts + 1), -1, 1));

      vein.push(idxBase);
      for (let k = 1; k <= veinPts; k++) vein.push(push(k / (veinPts + 1), 0, 0));
      vein.push(idxTip);

      petalShapes.push({ tier, ring, vein, baseIdx: idxBase, tipIdx: idxTip, pIdx: p });
    }
  }

  // 3 staggered concentric lotus petal tiers + 5 green calyx sepals underneath
  addPetalRing(0, 8, 0.0,         1.06, 0.34, 0.072, 74, 6, 3, 0.28, 0.16, 0.08);
  addPetalRing(1, 8, Math.PI / 8, 0.92, 0.28, 0.055, 50, 5, 2, 0.24, 0.12, 0.08);
  addPetalRing(2, 6, Math.PI / 6, 0.74, 0.21, 0.042, 27, 4, 2, 0.18, 0.06, 0.07);
  addPetalRing(5, 5, 0.32,        0.44, 0.145, 0.068, 108, 3, 1, 0.08, 0.06, 0.05);

  // Tier 3: Flat-topped chartreuse seed pod (sub=0) & glowing golden stamens (sub=1)
  const pushCore = (r, phi, y0, sub) => dots.push({
    tier: 3, r, phi, y: y0, sub, edge: 1, u: sub ? 1 : 0, side: 0, baseR: 0, len: 0, mw: 0, to: 0, cup: 0, curl: 0, pjit: 0, x: 0, z: 0, s: 0, lf: -1
  });
  pushCore(0.0, 0.0, 0.155, 0);
  for (let k = 0; k < 6; k++)  pushCore(0.072, (k / 6) * TAU, 0.15, 0);
  for (let k = 0; k < 15; k++) pushCore(0.158, (k / 15) * TAU + 0.11, 0.195, 1);
  for (let k = 0; k < 10; k++) pushCore(0.212, (k / 10) * TAU, 0.26, 1);

  // Tier 4: 2 delicate water surface ripple rings
  [
    { rBase: 0.74, count: 32 },
    { rBase: 1.18, count: 28 }
  ].forEach((rg, ri) => {
    const arr = [];
    for (let k = 0; k < rg.count; k++) {
      arr.push(dots.length);
      dots.push({
        tier: 4, r: rg.rBase, phi: (k / rg.count) * TAU, y: WATER_Y - 0.008, sub: ri,
        edge: 0, u: 0, side: 0, baseR: 0, len: 0, mw: 0, to: 0, cup: 0, curl: 0, pjit: 0, x: 0, z: 0, s: 0, lf: -1
      });
    }
    rippleRings.push(arr);
  });

  // Tier 6: Graceful S-curved main stem (volumetric 3-dot cross-section from collar to water)
  const mainStemRows = 14;
  const mainStemGrid = [];
  for (let k = 0; k < mainStemRows; k++) {
    const s = k / (mainStemRows - 1); // 0 = flower collar, 1 = water surface
    const cyStem = -0.02 - s * (Math.abs(WATER_Y) + 0.06);
    const cxStem = Math.sin(s * Math.PI * 1.15) * 0.072;
    const czStem = -Math.sin(s * Math.PI * 0.9) * 0.036;
    const rad = 0.044 * (1 - 0.16 * s) + (k === 0 ? 0.024 : k === 1 ? 0.01 : 0); // natural receptacle collar flare!
    const row = [];
    for (let j = 0; j < 3; j++) {
      const a = j * (TAU / 3) + s * 0.35;
      const idx = dots.length;
      dots.push({
        tier: 6, s, x: cxStem + Math.cos(a) * rad, y: cyStem, z: czStem + Math.sin(a) * rad,
        u: s, edge: 1, side: 0, phi: a, baseR: 0, len: 0, mw: 0, to: 0, cup: 0, curl: 0, pjit: 0, r: rad, lf: -1, sub: j
      });
      row.push(idx);
    }
    mainStemGrid.push(row);
    if (k > 0) {
      const prev = mainStemGrid[k - 1];
      for (let j = 0; j < 3; j++) stemEdges.push(prev[j], row[j], s, 1);
    }
  }

  // Tier 7: 3 Realistic Wavy Peltate Lotus Leaves (2 floating pads + 1 emerging cupped leaf)
  const LEAF_SPECS = [
    // 0: Large foreground-left floating lily pad
    { cx: -0.78, cy: WATER_Y + 0.015, cz: 0.38, R: 0.60, tx: 0.03, tz: -0.07, notch: -0.35, hasNotch: true, rimPts: 24, cup: 0.042, bright: 1.0, phase: 0.0 },
    // 1: Medium rear-right floating lily pad
    { cx: 0.80,  cy: WATER_Y + 0.02,  cz: -0.26, R: 0.50, tx: -0.03, tz: 0.05, notch: 2.35, hasNotch: false, rimPts: 20, cup: 0.038, bright: 0.84, phase: 1.4 },
    // 2: Young arched cupped lotus leaf emerging on slender curved stem!
    { cx: 0.82,  cy: -0.36,           cz: 0.28,  R: 0.38, tx: -0.20, tz: -0.32, notch: 0, hasNotch: false, rimPts: 18, cup: 0.115, bright: 1.06, phase: 2.7 }
  ];

  LEAF_SPECS.forEach((lf, lfId) => {
    const centerIdx = dots.length;
    dots.push({
      tier: 7, lf: lfId, x: lf.cx, y: lf.cy - 0.016, z: lf.cz, u: 0.0, s: 0,
      edge: 1, side: 0, phi: 0, baseR: 0, len: 0, mw: 0, to: 0, cup: lf.cup, curl: 0, pjit: lf.phase, r: 0, sub: 0
    });
    const rim = [];
    const veins = [];
    for (let k = 0; k < lf.rimPts; k++) {
      const ang = (k / lf.rimPts) * TAU;
      let wave = 1 + 0.052 * Math.sin(ang * 7 + lfId * 1.4) + 0.028 * Math.cos(ang * 11 - lfId);
      if (lf.hasNotch) {
        let da = (ang - lf.notch + Math.PI) % TAU;
        if (da < 0) da += TAU;
        da -= Math.PI;
        if (Math.abs(da) < 0.26) wave *= 0.80 + 0.20 * (Math.abs(da) / 0.26);
      }
      const r = lf.R * wave;
      const lx = r * Math.cos(ang);
      const lz = r * Math.sin(ang);
      const ly = lf.cup + 0.014 * Math.sin(ang * 5 + lfId);
      const ty = ly + lx * lf.tz + lz * lf.tx;
      const rimIdx = dots.length;
      dots.push({
        tier: 7, lf: lfId, x: lf.cx + lx, y: lf.cy + ty, z: lf.cz + lz, u: 1.0, s: 0,
        edge: 1, side: 0, phi: ang, baseR: 0, len: 0, mw: 0, to: 0, cup: lf.cup, curl: 0, pjit: lf.phase, r, sub: 1
      });
      rim.push(rimIdx);

      // Every other rim dot connects a radiating palmate vein through a mid-blade dot
      if (k % 2 === 0) {
        const rm = r * 0.52;
        const mlx = rm * Math.cos(ang);
        const mlz = rm * Math.sin(ang);
        const mly = lf.cup * 0.28 + mlx * lf.tz + mlz * lf.tx;
        const midIdx = dots.length;
        dots.push({
          tier: 7, lf: lfId, x: lf.cx + mlx, y: lf.cy + mly, z: lf.cz + mlz, u: 0.52, s: 0,
          edge: 0, side: 0, phi: ang, baseR: 0, len: 0, mw: 0, to: 0, cup: lf.cup, curl: 0, pjit: lf.phase, r: rm, sub: 2
        });
        veins.push([centerIdx, midIdx, rimIdx]);
      }
    }
    leafShapes.push({ lfId, centerIdx, rim, veins, bright: lf.bright, phase: lf.phase });
  });

  // Tier 8: Graceful curved stem for the arched right-side lotus leaf (2 volumetric strands)
  const sideStemRows = 10;
  const sidePrev = [-1, -1];
  const p0 = [0.04, WATER_Y - 0.04, -0.02];
  const p1 = [0.46, -0.66, 0.12];
  const p2 = [0.82, -0.376, 0.28];
  for (let k = 0; k < sideStemRows; k++) {
    const s = k / (sideStemRows - 1);
    const om = 1 - s;
    const cxS = om * om * p0[0] + 2 * om * s * p1[0] + s * s * p2[0];
    const cyS = om * om * p0[1] + 2 * om * s * p1[1] + s * s * p2[1];
    const czS = om * om * p0[2] + 2 * om * s * p1[2] + s * s * p2[2];
    const rad = 0.020 * (1 - 0.18 * s);
    for (let j = 0; j < 2; j++) {
      const idx = dots.length;
      const off = (j === 0 ? -1 : 1) * rad;
      dots.push({
        tier: 8, s, x: cxS + off * 0.5, y: cyS, z: czS + off * 0.86, u: s,
        edge: 1, side: 0, phi: 0, baseR: 0, len: 0, mw: 0, to: 0, cup: 0, curl: 0, pjit: 2.7, r: rad, lf: 2, sub: j
      });
      if (k > 0) stemEdges.push(sidePrev[j], idx, s, 0);
      sidePrev[j] = idx;
    }
  }

  // Tier 9: 4 sparkling dew droplets sitting naturally on the foreground lotus pad
  const lf0 = LEAF_SPECS[0];
  [
    [-0.18, 0.14], [0.16, -0.16], [-0.26, -0.14], [0.06, 0.24]
  ].forEach(([dx, dz]) => {
    const ly = lf0.cup * 0.42 + dx * lf0.tz + dz * lf0.tx + 0.012;
    dots.push({
      tier: 9, lf: 0, x: lf0.cx + dx, y: lf0.cy + ly, z: lf0.cz + dz, u: 0.4, s: 0,
      edge: 1, side: 0, phi: 0, baseR: 0, len: 0, mw: 0, to: 0, cup: 0, curl: 0, pjit: 0, r: 0, sub: 0
    });
  });

  const N = dots.length;

  // Runtime projection & interactive offset buffers (TypedArrays = zero GC churn)
  const sx = new Float32Array(N);
  const sy = new Float32Array(N);
  const sz = new Float32Array(N);
  const sRad = new Float32Array(N);
  const sAlpha = new Float32Array(N);
  const sDepth = new Float32Array(N);

  const ox = new Float32Array(N);
  const oy = new Float32Array(N);
  const ovx = new Float32Array(N);
  const ovy = new Float32Array(N);

  const order = new Int32Array(N);
  for (let i = 0; i < N; i++) order[i] = i;

  // Unified painter list for translucent fills (leaves + petals/sepals sorted by centroid Z)
  const drawables = [];
  leafShapes.forEach(lf => drawables.push({ kind: "leaf", obj: lf, z: 0 }));
  petalShapes.forEach(pt => drawables.push({ kind: "petal", obj: pt, z: 0 }));

  const hero = document.getElementById("mobileLotusHero");
  const canvas = document.getElementById("mobileLotusCanvas");
  if (!hero || !canvas) return;
  const ctx = canvas.getContext("2d", { alpha: false });
  if (!ctx) return;
  const bgCanvas = document.createElement("canvas");
  const bgCtx = bgCanvas.getContext("2d", { alpha: false });

  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;

  let W = 0, H = 0, dpr = 1, scale = 1, CX = 0, CY = 0;
  let run = true;
  let autoLoop = true;
  let showFill = true;
  let showLinks = true;
  let topView = false;
  let speedIdx = 1;       // default 1×
  let cycleTime = 0.0;
  let bloom = 0.0;
  let yaw = 0.16;         // gentle showcase orbit showing stem + pads + flower
  let tilt = 0.349;       // ~20° 3/4 side view (interpolates smoothly to ~80° top pond view)
  let clock = 0;
  let raf = 0, last = 0;

  // Pointer & ripple state (Push only)
  let mx = -9999, my = -9999, down = false, charge = 0;
  let ripples = [];
  let dockTimer = 0;



  function smootherstep(u) {
    const t = u <= 0 ? 0 : u >= 1 ? 1 : u;
    return t * t * t * (t * (t * 6 - 15) + 10);
  }

  // Pre-bake dark twilight pond backdrop onto offscreen canvas only on resize
  function buildBackdrop() {
    bgCanvas.width = canvas.width;
    bgCanvas.height = canvas.height;
    bgCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    bgCtx.fillStyle = "#000000";
    bgCtx.fillRect(0, 0, W, H);

    // Subtle deep-emerald water glow behind pads
    const gWater = bgCtx.createRadialGradient(CX, CY + scale * 0.55, scale * 0.12, CX, CY + scale * 0.45, scale * 2.2);
    gWater.addColorStop(0, "rgba(18, 66, 56, 0.36)");
    gWater.addColorStop(0.45, "rgba(8, 30, 28, 0.22)");
    gWater.addColorStop(1, "rgba(0, 0, 0, 0)");
    bgCtx.fillStyle = gWater;
    bgCtx.fillRect(0, 0, W, H);

    // Whisper-soft warm rose aura around bloom height
    const gRose = bgCtx.createRadialGradient(CX, CY - scale * 0.25, scale * 0.05, CX, CY - scale * 0.2, scale * 1.35);
    gRose.addColorStop(0, "rgba(120, 38, 72, 0.14)");
    gRose.addColorStop(1, "rgba(0, 0, 0, 0)");
    bgCtx.fillStyle = gRose;
    bgCtx.fillRect(0, 0, W, H);
  }

  function isVisible() {
    return getComputedStyle(hero).display !== "none";
  }

  function resize() {
    if (!isVisible()) return;
    const rect = hero.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = rect.width;
    H = rect.height;
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    CX = W * 0.5;
    CY = H * 0.48;
    scale = Math.min(W * 0.25, H * 0.30);
    buildBackdrop();
  }

  function sampleBloomCycle(tSec) {
    let acc = tSec % TOTAL_DUR;
    if (acc < 0) acc += TOTAL_DUR;
    for (let i = 0; i < PHASES.length; i++) {
      const ph = PHASES[i];
      if (acc <= ph.dur || i === PHASES.length - 1) {
        const u = ph.dur > 0 ? acc / ph.dur : 1;
        return ph.from + (ph.to - ph.from) * smootherstep(u);
      }
      acc -= ph.dur;
    }
    return 0;
  }

  function burst(oxCenter = CX, oyCenter = CY, power = 10) {
    for (let i = 0; i < N; i++) {
      const dx = sx[i] - oxCenter;
      const dy = sy[i] - oyCenter;
      const d = Math.hypot(dx, dy) || 1;
      const f = power * (0.4 + Math.random() * 0.7);
      ovx[i] += (dx / d) * f + (Math.random() - 0.5) * 1.6;
      ovy[i] += (dy / d) * f + (Math.random() - 0.5) * 1.6;
    }
    ripples.push({ x: oxCenter, y: oyCenter, r: 8, max: Math.max(W, H) * 0.24, w: 1.4, spd: 2.8 });
  }

  function draw(dt) {
    const speedMult = SPEEDS[speedIdx] * (calm ? 0.45 : 1);
    const dtSim = dt * speedMult;
    const dt60 = Math.min(dt, 0.05) * 60;

    if (run) {
      clock += dtSim;
      yaw += dtSim * 0.16;
      if (autoLoop) {
        cycleTime = (cycleTime + dtSim) % TOTAL_DUR;
        bloom = sampleBloomCycle(cycleTime);
      }
      if (down) charge = Math.min(1, charge + dt * 1.35);
    }

    // Smooth camera tilt between 3/4 Side Lotus (20°) and Top Mandala (80°)
    const targetTilt = topView ? 1.396 : 0.349;
    tilt += (targetTilt - tilt) * (1 - Math.exp(-Math.min(dt, 0.05) * 6.0));
    const tiltBlend = (tilt - 0.349) / (1.396 - 0.349);
    const yPivot = -0.05 * (1 - tiltBlend) + (-0.12) * tiltBlend;

    // Gentle living breeze & water sway
    const breezeX = Math.sin(clock * 0.95) * 0.032;
    const breezeZ = Math.cos(clock * 0.78) * 0.022;
    const breath  = 1 + 0.018 * Math.sin(clock * 1.65) * bloom;
    const stemLift = 0.06 * smootherstep(bloom / 0.85); // flower rises subtly as bud opens!
    const waterWave = 0.5 + 0.5 * Math.sin(clock * 1.8);

    const cosT = Math.cos(tilt), sinT = Math.sin(tilt);
    const cosY = Math.cos(yaw),  sinY = Math.sin(yaw);
    const unitScale = Math.max(0.75, Math.min(1.32, Math.min(W, H) / 680));

    const pullBack = 0.058;
    const damp = Math.pow(0.85, dt60);

    // 1. Evaluate 3D positions → perspective projection → Push offset layer
    for (let i = 0; i < N; i++) {
      const d = dots[i];
      const tier = d.tier;
      let X, Y, Z, baseSize, alpha = 1.0;

      if (tier === 3) {
        // Seed pod & golden stamens revealed as inner petals part open
        const spread = 0.62 + 0.38 * smootherstep((bloom - 0.20) / 0.80);
        const r = d.r * spread;
        X = r * Math.cos(d.phi) + breezeX;
        Z = r * Math.sin(d.phi) + breezeZ;
        Y = d.y * (0.78 + 0.22 * bloom) + stemLift;
        baseSize = (d.sub === 0 ? 2.15 + 0.5 * bloom : 2.1 + 0.9 * bloom) * unitScale;
        alpha = 0.28 + 0.72 * smootherstep((bloom - 0.14) / 0.55);
      } else if (tier === 4) {
        // Two gentle expanding water surface ripples
        const phase = (clock * 0.42 + d.sub * 0.5) % 1;
        const r = d.r + phase * 0.34;
        X = r * Math.cos(d.phi);
        Z = r * Math.sin(d.phi);
        Y = d.y;
        baseSize = (1.1 + 0.4 * (1 - phase)) * unitScale;
        alpha = (0.14 + 0.28 * Math.sin(Math.PI * phase));
      } else if (tier === 5) {
        // Green calyx sepals peel gently back beneath pink outer petals
        const b = smootherstep(bloom / 0.85);
        const u = d.u, side = d.side, L = d.len;
        const wEnv = Math.sin(Math.PI * Math.pow(u, 0.7));
        const ang = (48 + (108 - 48) * b) * (Math.PI / 180);
        const pr = d.baseR + u * L * Math.sin(ang);
        const py = u * L * Math.cos(ang);
        const lw = side * d.mw * wEnv;
        const cp = Math.cos(d.phi), sp = Math.sin(d.phi);
        X = pr * cp - lw * sp + breezeX;
        Z = pr * sp + lw * cp + breezeZ;
        Y = py + stemLift;
        baseSize = (d.edge ? 1.85 : 1.45) * unitScale;
      } else if (tier === 6) {
        // Main curved lotus stem (moves more near top flower collar, anchored at water surface)
        const swayFactor = 1 - d.s;
        X = d.x + breezeX * swayFactor;
        Z = d.z + breezeZ * swayFactor;
        Y = d.y + stemLift * swayFactor;
        baseSize = 1.85 * unitScale;
      } else if (tier === 7) {
        // Realistic lotus leaves swaying gently with water / breeze
        const isArchLeaf = d.lf === 2;
        const bob = isArchLeaf
          ? Math.sin(clock * 1.15 + d.pjit) * 0.025
          : Math.sin(clock * 1.3 + d.pjit) * 0.012;
        const leafSwayX = isArchLeaf ? Math.sin(clock * 0.88) * 0.024 : 0;
        X = d.x + leafSwayX;
        Z = d.z;
        Y = d.y + bob;
        baseSize = (d.u === 0 ? 2.2 : d.u < 0.8 ? 1.35 : 1.75) * unitScale;
      } else if (tier === 8) {
        // Slender curved secondary leaf stem joining underwater stem to emerging cupped leaf
        const leafBob = Math.sin(clock * 1.15 + 2.7) * 0.025 * d.s;
        const leafSwayX = Math.sin(clock * 0.88) * 0.024 * d.s;
        X = d.x + leafSwayX;
        Z = d.z;
        Y = d.y + leafBob;
        baseSize = 1.5 * unitScale;
      } else if (tier === 9) {
        // Sparkling dew droplets resting on foreground floating pad
        const bob = Math.sin(clock * 1.3 + 0.0) * 0.012;
        X = d.x;
        Z = d.z;
        Y = d.y + bob;
        baseSize = (2.15 + 0.45 * waterWave) * unitScale;
        alpha = 0.72 + 0.28 * waterWave;
      } else {
        // Staggered organic petal opening: outer → mid → inner
        let b;
        if (tier === 0)      b = smootherstep((bloom - d.pjit * 0.6) / 0.72);
        else if (tier === 1) b = smootherstep((bloom - 0.14 - d.pjit * 0.5) / 0.72);
        else                 b = smootherstep((bloom - 0.28 - d.pjit * 0.4) / 0.68);

        const u = d.u, side = d.side, L = d.len;
        const wEnv = Math.sin(Math.PI * Math.pow(u, 0.72)) * (1 - 0.14 * u);
        const localW = side * d.mw * wEnv * (0.48 + 0.52 * b);

        // Closed teardrop bud curving cleanly inward
        const budBulge = 0.26 + (2 - tier) * 0.08;
        const sBudR = d.baseR + Math.sin(Math.PI * Math.pow(u, 0.80)) * budBulge;
        const sBudY = u * L * 1.04;

        // Open lotus petal bowl with delicate outward tip curl
        const angO = d.to;
        const rOpenLen = u * L;
        const sOpenR = d.baseR + rOpenLen * Math.sin(angO);
        const sOpenY = rOpenLen * Math.cos(angO)
                     + d.cup * Math.pow(u, 1.55) * 0.36
                     - d.curl * Math.pow(u, 3.2) * 0.18;

        const dbr = sBudR - d.baseR;
        const dor = sOpenR - d.baseR;
        const rBM = Math.hypot(dbr, sBudY);
        const aBM = Math.atan2(dbr, Math.max(1e-5, sBudY));
        const rOM = Math.hypot(dor, sOpenY);
        const aOM = Math.atan2(dor, Math.max(1e-5, sOpenY));

        const mag = rBM + (rOM - rBM) * b;
        const ang = aBM + (aOM - aBM) * b;
        const spineR = d.baseR + mag * Math.sin(ang);
        const spineY = mag * Math.cos(ang);

        const cupIn = side * side * d.mw * wEnv * (0.36 - 0.16 * b);
        const pxR = spineR - cupIn * Math.cos(ang);
        const pxY = spineY + cupIn * Math.sin(ang);

        const cp = Math.cos(d.phi), sp = Math.sin(d.phi);
        X = (pxR * cp - localW * sp) * breath + breezeX;
        Z = (pxR * sp + localW * cp) * breath + breezeZ;
        Y = pxY * breath + stemLift;

        baseSize = (d.edge ? (1.95 + u * 0.72) : 1.38) * unitScale;
      }

      // Rotate Y (showcase turn) then X (camera tilt)
      const yc = Y - yPivot;
      const x1 = X * cosY - Z * sinY;
      const z1 = X * sinY + Z * cosY;
      const y2 = yc * cosT - z1 * sinT;
      const z2 = yc * sinT + z1 * cosT;

      const persp = CAM_DIST / (CAM_DIST - z2);
      const bx = CX + x1 * persp * scale;
      const by = CY - y2 * persp * scale;

      // Interactive Push-only force on offset spring layer
      if (mx > -5000) {
        const curX = bx + ox[i];
        const curY = by + oy[i];
        const dx = curX - mx;
        const dy = curY - my;
        const dist = Math.hypot(dx, dy) || 1;
        const influence = (down ? 130 + charge * 75 : 92) * unitScale;
        if (dist < influence) {
          const fall = 1 - dist / influence;
          const str = fall * (down ? 2.4 + charge * 2.1 : 1.55) * dt60;
          ovx[i] += (dx / dist) * str * 1.85;
          ovy[i] += (dy / dist) * str * 1.85;
        }
      }

      ovx[i] = (ovx[i] - ox[i] * pullBack * dt60) * damp;
      ovy[i] = (ovy[i] - oy[i] * pullBack * dt60) * damp;
      ox[i] += ovx[i] * dt60;
      oy[i] += ovy[i] * dt60;

      sx[i] = bx + ox[i];
      sy[i] = by + oy[i];
      sz[i] = z2;

      const depthNorm = clamp01((z2 + 1.35) / 2.70);
      sDepth[i] = depthNorm;
      sRad[i] = baseSize * (0.74 + 0.34 * depthNorm) * (persp * 0.94);
      sAlpha[i] = alpha * (tier === 4 ? 1 : (0.58 + 0.42 * depthNorm));
    }

    // Blit pre-baked dark twilight pond backdrop
    ctx.drawImage(bgCanvas, 0, 0, W, H);

    // 2. Subtle concentric water ripple rings under the leaves
    ctx.lineWidth = 0.85;
    for (let ri = 0; ri < rippleRings.length; ri++) {
      const ring = rippleRings[ri];
      const phase = (clock * 0.42 + ri * 0.5) % 1;
      ctx.strokeStyle = `rgba(116, 206, 188, ${(Math.sin(Math.PI * phase) * 0.22).toFixed(3)})`;
      ctx.beginPath();
      ctx.moveTo(sx[ring[0]], sy[ring[0]]);
      for (let k = 1; k < ring.length; k++) ctx.lineTo(sx[ring[k]], sy[ring[k]]);
      ctx.closePath();
      ctx.stroke();
    }

    // 3. Draw curved volumetric stems behind/between foreground leaves & flower
    for (let e = 0; e < stemEdges.length; e += 4) {
      const a = stemEdges[e], b = stemEdges[e + 1];
      const s = stemEdges[e + 2], isMain = stemEdges[e + 3];
      const avgD = (sDepth[a] + sDepth[b]) * 0.5;
      const uIdx = Math.min(U_STEPS - 1, Math.round(s * (U_STEPS - 1)));
      const dIdx = Math.min(DEPTH_STEPS - 1, Math.round(avgD * (DEPTH_STEPS - 1)));
      ctx.strokeStyle = lutStem[uIdx][dIdx];
      ctx.lineWidth = (isMain ? 2.5 : 1.55) * unitScale;
      ctx.beginPath();
      ctx.moveTo(sx[a], sy[a]);
      ctx.lineTo(sx[b], sy[b]);
      ctx.stroke();
    }
    // Soft translucent central tube highlight for main stem body
    if (showFill && mainStemGrid.length) {
      ctx.lineCap = "round";
      for (let k = 1; k < mainStemGrid.length; k++) {
        const pRow = mainStemGrid[k - 1], cRow = mainStemGrid[k];
        const x0 = (sx[pRow[0]] + sx[pRow[1]] + sx[pRow[2]]) / 3;
        const y0 = (sy[pRow[0]] + sy[pRow[1]] + sy[pRow[2]]) / 3;
        const x1 = (sx[cRow[0]] + sx[cRow[1]] + sx[cRow[2]]) / 3;
        const y1 = (sy[cRow[0]] + sy[cRow[1]] + sy[cRow[2]]) / 3;
        const s = k / (mainStemGrid.length - 1);
        const w = (10.5 - s * 2.5) * unitScale;
        ctx.strokeStyle = `rgba(${Math.round(lerp(82, 26, s))},${Math.round(lerp(138, 72, s))},${Math.round(lerp(66, 46, s))},0.56)`;
        ctx.lineWidth = w;
        ctx.beginPath();
        ctx.moveTo(x0, y0);
        ctx.lineTo(x1, y1);
        ctx.stroke();
      }
      // Subtle translucent body for curved emerging side leaf stem
      for (let e = 0; e < stemEdges.length; e += 4) {
        if (stemEdges[e + 3] !== 0) continue;
        const a = stemEdges[e], b = stemEdges[e + 1], s = stemEdges[e + 2];
        ctx.strokeStyle = `rgba(${Math.round(lerp(28, 86, s))},${Math.round(lerp(86, 148, s))},${Math.round(lerp(52, 74, s))},0.42)`;
        ctx.lineWidth = (3.6 - s * 0.8) * unitScale;
        ctx.beginPath();
        ctx.moveTo(sx[a], sy[a]);
        ctx.lineTo(sx[b], sy[b]);
        ctx.stroke();
      }
      ctx.lineCap = "butt";
    }

    // 4. Unified back-to-front depth sort of leaves, sepals, and petals
    for (let i = 0; i < drawables.length; i++) {
      const dr = drawables[i];
      if (dr.kind === "leaf") {
        const rim = dr.obj.rim;
        let sumZ = sz[dr.obj.centerIdx] * 2;
        for (let k = 0; k < rim.length; k++) sumZ += sz[rim[k]];
        // Slight back bias on floating pads so stem/flower sit cleanly on top
        dr.z = sumZ / (rim.length + 2) - (dr.obj.lfId < 2 ? 0.30 : 0.08);
      } else {
        const ring = dr.obj.ring;
        let sumZ = 0;
        for (let k = 0; k < ring.length; k++) sumZ += sz[ring[k]];
        dr.z = sumZ / ring.length;
      }
    }
    drawables.sort((a, b) => a.z - b.z);

    // 5. Render shaded translucent leaves, sepals & lotus petals with palmate veins & edges
    for (let i = 0; i < drawables.length; i++) {
      const dr = drawables[i];

      if (dr.kind === "leaf") {
        const lf = dr.obj;
        const rim = lf.rim;
        const cxL = sx[lf.centerIdx], cyL = sy[lf.centerIdx];
        const dn = sDepth[lf.centerIdx];

        ctx.beginPath();
        ctx.moveTo(sx[rim[0]], sy[rim[0]]);
        for (let k = 1; k < rim.length; k++) ctx.lineTo(sx[rim[k]], sy[rim[k]]);
        ctx.closePath();

        if (showFill) {
          let maxR = 20;
          for (let k = 0; k < rim.length; k += 3) {
            const dist = Math.hypot(sx[rim[k]] - cxL, sy[rim[k]] - cyL);
            if (dist > maxR) maxR = dist;
          }
          const g = ctx.createRadialGradient(cxL, cyL, 2, cxL, cyL, maxR);
          const shade = (0.55 + 0.45 * dn) * lf.bright;
          g.addColorStop(0,   `rgba(${Math.round(98 * shade)},${Math.round(176 * shade)},${Math.round(92 * shade)},0.58)`);
          g.addColorStop(0.55,`rgba(${Math.round(36 * shade)},${Math.round(122 * shade)},${Math.round(72 * shade)},0.50)`);
          g.addColorStop(1,   `rgba(${Math.round(16 * shade)},${Math.round(66 * shade)},${Math.round(46 * shade)},0.46)`);
          ctx.fillStyle = g;
          ctx.fill();
        }

        if (showLinks) {
          ctx.strokeStyle = `rgba(116, 204, 128, ${(0.20 + 0.24 * dn).toFixed(3)})`;
          ctx.lineWidth = 0.85;
          ctx.stroke();

          // Radiating palmate leaf veins
          ctx.strokeStyle = `rgba(154, 218, 134, ${(0.12 + 0.16 * dn).toFixed(3)})`;
          ctx.lineWidth = 0.7;
          ctx.beginPath();
          for (let v = 0; v < lf.veins.length; v++) {
            const vn = lf.veins[v];
            ctx.moveTo(sx[vn[0]], sy[vn[0]]);
            ctx.lineTo(sx[vn[1]], sy[vn[1]]);
            ctx.lineTo(sx[vn[2]], sy[vn[2]]);
          }
          ctx.stroke();
        }
      } else {
        const pt = dr.obj;
        const ring = pt.ring;
        const bxP = sx[pt.baseIdx], byP = sy[pt.baseIdx];
        const txP = sx[pt.tipIdx],  tyP = sy[pt.tipIdx];
        const avgD = (sDepth[pt.baseIdx] + sDepth[pt.tipIdx]) * 0.5;
        const shade = 0.44 + 0.62 * avgD;

        ctx.beginPath();
        ctx.moveTo(sx[ring[0]], sy[ring[0]]);
        for (let k = 1; k < ring.length; k++) ctx.lineTo(sx[ring[k]], sy[ring[k]]);
        ctx.closePath();

        if (showFill) {
          const g = ctx.createLinearGradient(bxP, byP, txP, tyP);
          if (pt.tier === 5) {
            // Calyx green sepal
            g.addColorStop(0, `rgba(${Math.round(52 * shade)},${Math.round(108 * shade)},${Math.round(48 * shade)},0.58)`);
            g.addColorStop(1, `rgba(${Math.round(142 * shade)},${Math.round(166 * shade)},${Math.round(86 * shade)},0.48)`);
          } else if (pt.tier === 0) {
            // Outer rose-magenta lotus petal
            g.addColorStop(0,    `rgba(${Math.min(255, Math.round(255 * shade))},${Math.min(255, Math.round(234 * shade))},${Math.min(255, Math.round(220 * shade))},0.36)`);
            g.addColorStop(0.45, `rgba(${Math.min(255, Math.round(240 * shade))},${Math.min(255, Math.round(138 * shade))},${Math.min(255, Math.round(180 * shade))},0.42)`);
            g.addColorStop(1,    `rgba(${Math.min(255, Math.round(196 * shade))},${Math.min(255, Math.round(46 * shade))},${Math.min(255, Math.round(112 * shade))},0.50)`);
          } else {
            // Mid / Inner luminous blush-pink lotus petal
            g.addColorStop(0,    `rgba(${Math.min(255, Math.round(255 * shade))},${Math.min(255, Math.round(242 * shade))},${Math.min(255, Math.round(212 * shade))},0.42)`);
            g.addColorStop(0.48, `rgba(${Math.min(255, Math.round(248 * shade))},${Math.min(255, Math.round(164 * shade))},${Math.min(255, Math.round(198 * shade))},0.46)`);
            g.addColorStop(1,    `rgba(${Math.min(255, Math.round(224 * shade))},${Math.min(255, Math.round(78 * shade))},${Math.min(255, Math.round(136 * shade))},0.52)`);
          }
          ctx.fillStyle = g;
          ctx.fill();
        }

        if (showLinks) {
          ctx.strokeStyle = pt.tier === 5
            ? `rgba(148, 198, 114, ${(0.22 + 0.24 * avgD).toFixed(3)})`
            : `rgba(255, 194, 218, ${(0.18 + 0.28 * avgD).toFixed(3)})`;
          ctx.lineWidth = pt.tier === 0 ? 0.85 : 0.72;
          ctx.stroke();

          // Delicate central petal vein
          const vn = pt.vein;
          ctx.strokeStyle = pt.tier === 5
            ? `rgba(170, 212, 130, ${(0.14 + 0.14 * avgD).toFixed(3)})`
            : `rgba(255, 224, 232, ${(0.12 + 0.18 * avgD).toFixed(3)})`;
          ctx.lineWidth = 0.65;
          ctx.beginPath();
          ctx.moveTo(sx[vn[0]], sy[vn[0]]);
          for (let k = 1; k < vn.length; k++) ctx.lineTo(sx[vn[k]], sy[vn[k]]);
          ctx.stroke();
        }
      }
    }

    // 6. Soft botanical chartreuse seed pod disc + warm golden halo behind stamens (zero shadowBlur!)
    if (bloom > 0.18 && showFill) {
      const podA = 0.28 * smootherstep((bloom - 0.18) / 0.55);
      let pcx = 0, pcy = 0, pcnt = 0;
      for (let i = 0; i < N; i++) {
        if (dots[i].tier === 3 && dots[i].sub === 0) { pcx += sx[i]; pcy += sy[i]; pcnt++; }
      }
      if (pcnt > 0) {
        pcx /= pcnt; pcy /= pcnt;
        ctx.fillStyle = `rgba(176, 198, 72, ${podA.toFixed(3)})`;
        ctx.beginPath();
        ctx.ellipse(pcx, pcy, 22 * unitScale * (0.7 + 0.3 * bloom), 13 * unitScale * (0.55 + 0.45 * tiltBlend + 0.25 * bloom), 0, 0, TAU);
        ctx.fill();
      }
    }
    if (bloom > 0.14) {
      const glowA = 0.11 * smootherstep((bloom - 0.14) / 0.65);
      ctx.fillStyle = "#ffcb4d";
      ctx.globalAlpha = glowA;
      ctx.beginPath();
      for (let i = 0; i < N; i++) {
        if (dots[i].tier === 3 && dots[i].sub === 1) {
          const r = sRad[i] * 3.1;
          ctx.moveTo(sx[i] + r, sy[i]);
          ctx.arc(sx[i], sy[i], r, 0, TAU);
        }
      }
      ctx.fill();
      ctx.globalAlpha = 1;
    }

    // 7. Sort & draw all colored botanical dots back-to-front
    for (let i = 1; i < N; i++) {
      const key = order[i];
      const kz = sz[key];
      let j = i - 1;
      while (j >= 0 && sz[order[j]] > kz) {
        order[j + 1] = order[j];
        j--;
      }
      order[j + 1] = key;
    }

    for (let k = 0; k < N; k++) {
      const i = order[k];
      const d = dots[i];
      const t = d.tier;
      if (t === 4) continue; // ripple rings rendered cleanly as strokes above

      const dIdx = Math.min(DEPTH_STEPS - 1, Math.round(sDepth[i] * (DEPTH_STEPS - 1)));
      const uIdx = Math.min(U_STEPS - 1, Math.round(clamp01(d.u) * (U_STEPS - 1)));
      let col;
      if (t === 0)      col = lutPetalOuter[uIdx][dIdx];
      else if (t === 1 || t === 2) col = lutPetalInner[uIdx][dIdx];
      else if (t === 5) col = lutSepal[uIdx][dIdx];
      else if (t === 6 || t === 8) col = lutStem[uIdx][dIdx];
      else if (t === 7) col = lutLeaf[uIdx][dIdx];
      else if (t === 3) col = d.sub === 0 ? lutPod[dIdx] : lutGold[dIdx];
      else              col = lutDew[dIdx];

      const spd = Math.min(6, Math.hypot(ovx[i], ovy[i]));
      ctx.globalAlpha = sAlpha[i];
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.arc(sx[i], sy[i], sRad[i] + spd * 0.04, 0, TAU);
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    // Hold-to-charge ring
    if (down && mx > -5000) {
      ctx.strokeStyle = `rgba(245,184,208,${(0.26 + charge * 0.5).toFixed(2)})`;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.arc(mx, my, (12 + charge * 32) * unitScale, 0, TAU);
      ctx.stroke();
    }

    // Expanding ripples
    if (ripples.length) {
      ripples = ripples.filter(r => r.r < r.max);
      for (let k = 0; k < ripples.length; k++) {
        const rp = ripples[k];
        ctx.strokeStyle = `rgba(176,232,216,${(Math.max(0, 1 - rp.r / rp.max) * 0.48).toFixed(2)})`;
        ctx.lineWidth = rp.w;
        ctx.beginPath();
        ctx.arc(rp.x, rp.y, rp.r, 0, TAU);
        ctx.stroke();
        rp.r += rp.spd * dt60;
      }
    }


  }

  function loop(now) {
    raf = requestAnimationFrame(loop);
    const dt = (now - last) * 0.001;
    if (dt < 0.007) return;
    last = now;
    draw(Math.min(dt, 0.05));
  }

  function wake() {
    cancelAnimationFrame(raf);
    raf = 0;
    if (!document.hidden && run) {
      last = performance.now();
      raf = requestAnimationFrame(loop);
    } else {
      draw(0);
    }
  }

  // Pointer/cursor interactions disabled for mobile login smoothness

  window.addEventListener("resize", () => {
    resize();
    if (!run) draw(0);
  });
  document.addEventListener("visibilitychange", wake);

  // Boot
  resize();
  wake();
})();
