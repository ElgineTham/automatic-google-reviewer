/**
 * Ticket rail: a kitchen order rail on two posts with seven torn paper tickets hanging from it.
 * The ticket under the pointer swings out and lifts; the others sway after it, less with distance.
 *
 * The figure is drawn with the parts of Hairline's drawing kernel that it needs, from
 * @lucasmarkes/hairline, used under its license:
 *
 * MIT License
 *
 * Copyright (c) 2026 Lucas Marques
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */

/* ---- Hairline kernel (the parts used) ---- */

type Point = [number, number];
type Point3 = [number, number, number];
interface Sample {
  u: number;
  v: number;
  nu: number;
  nv: number;
}
interface Camera {
  az: number;
  k: number;
  S: number;
  ox: number;
  oy: number;
}
type Project = (x: number, y: number, z: number) => Point;
type Front = (q: Sample) => boolean;

const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));
const rad = (d: number) => (d * Math.PI) / 180;
const r2 = (n: number) => Math.round(n * 100) / 100;
const open = (pts: Point[]) => (pts.length < 2 ? "" : `M${pts.map((p) => `${r2(p[0])} ${r2(p[1])}`).join("L")}`);
const poly = (pts: Point[]) => `M${pts.map((p) => `${r2(p[0])} ${r2(p[1])}`).join("L")}Z`;
const seg = (a: Point, b: Point) => `M${r2(a[0])} ${r2(a[1])}L${r2(b[0])} ${r2(b[1])}`;

function proj(C: Camera): Project {
  const c = Math.cos(C.az), s = Math.sin(C.az), zf = Math.sqrt(1 - C.k * C.k);
  return (x, y, z) => {
    const X = x * c - y * s, Y = x * s + y * c;
    return [C.ox + C.S * X, C.oy + C.S * (Y * C.k - z * zf)];
  };
}

/** Centres the box of the points on (cx, cy). */
function fit(C: Camera, pts: Point3[], cx: number, cy: number) {
  C.ox = 0;
  C.oy = 0;
  const P = proj(C);
  const q = pts.map((p) => P(p[0], p[1], p[2]));
  const xs = q.map((p) => p[0]), ys = q.map((p) => p[1]);
  C.ox = cx - (Math.min(...xs) + Math.max(...xs)) / 2;
  C.oy = cy - (Math.min(...ys) + Math.max(...ys)) / 2;
}

function rrect(u0: number, v0: number, u1: number, v1: number, r: number, n = 4): Sample[] {
  r = Math.max(0, Math.min(r, (u1 - u0) / 2, (v1 - v0) / 2));
  const out: Sample[] = [];
  for (const [cu, cv, a0] of [[u1 - r, v1 - r, 0], [u0 + r, v1 - r, 90], [u0 + r, v0 + r, 180], [u1 - r, v0 + r, 270]])
    for (let k = 0; k <= n; k++) {
      const a = rad(a0 + (90 * k) / n), ca = Math.cos(a), sa = Math.sin(a);
      out.push({ u: cu + r * ca, v: cv + r * sa, nu: ca, nv: sa });
    }
  return out;
}

function hull(input: Point[]): Point[] {
  const pts = input.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const x = (o: Point, a: Point, b: Point) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo: Point[] = [], up: Point[] = [];
  for (const p of pts) {
    while (lo.length > 1 && x(lo[lo.length - 2], lo[lo.length - 1], p) <= 0) lo.pop();
    lo.push(p);
  }
  for (let i = pts.length - 1; i >= 0; i--) {
    const p = pts[i];
    while (up.length > 1 && x(up[up.length - 2], up[up.length - 1], p) <= 0) up.pop();
    up.push(p);
  }
  lo.pop();
  up.pop();
  return lo.concat(up);
}

const ringAt = (P: Project, ring: Sample[], z: number) => ring.map((q) => P(q.u, q.v, z));

/** The one cyclic run of samples that pass keep. */
function run(ring: Sample[], keep: Front): Sample[] {
  const n = ring.length;
  const s = ring.findIndex((q, i) => keep(q) && !keep(ring[(i + n - 1) % n]));
  if (s < 0) return keep(ring[0]) ? ring.slice() : [];
  const out: Sample[] = [];
  for (let k = 0; k < n && keep(ring[(s + k) % n]); k++) out.push(ring[(s + k) % n]);
  return out;
}

const prism = (P: Project, front: Front, ring: Sample[], inner: Sample[], z0: number, z1: number) => ({
  sil: poly(hull(ringAt(P, ring, z1).concat(ringAt(P, ring, z0)))),
  crease: open(ringAt(P, run(inner, front), z1)),
});

const rings = (x0: number, y0: number, x1: number, y1: number, r: number, b: number): [Sample[], Sample[]] => [
  rrect(x0, y0, x1, y1, r),
  rrect(x0 + b, y0 + b, x1 - b, y1 - b, Math.max(0.3, r - b)),
];

/** Rounds every vertex of a closed polygon. */
function fillet(pts: Point[], rs: number[], n = 4): Point[] {
  const m = pts.length, out: Point[] = [];
  for (let i = 0; i < m; i++) {
    const a = pts[(i + m - 1) % m], p = pts[i], b = pts[(i + 1) % m];
    const la = Math.hypot(a[0] - p[0], a[1] - p[1]), lb = Math.hypot(b[0] - p[0], b[1] - p[1]);
    const t = Math.min(rs[i], la / 2, lb / 2);
    const p1 = [p[0] + ((a[0] - p[0]) / la) * t, p[1] + ((a[1] - p[1]) / la) * t];
    const p2 = [p[0] + ((b[0] - p[0]) / lb) * t, p[1] + ((b[1] - p[1]) / lb) * t];
    for (let k = 0; k <= n; k++) {
      const s = k / n, w = 1 - s;
      out.push([w * w * p1[0] + 2 * w * s * p[0] + s * s * p2[0], w * w * p1[1] + 2 * w * s * p[1] + s * s * p2[1]]);
    }
  }
  return out;
}

function bezier(x1: number, y1: number, x2: number, y2: number) {
  const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
  const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
  const X = (u: number) => ((ax * u + bx) * u + cx) * u;
  return (t: number) => {
    if (t <= 0) return 0;
    if (t >= 1) return 1;
    let lo = 0, hi = 1, u = t;
    for (let i = 0; i < 24; i++) {
      if (X(u) < t) lo = u;
      else hi = u;
      u = (lo + hi) / 2;
    }
    return ((ay * u + by) * u + cy) * u;
  };
}

export const reducedMotion = () => !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** A 700ms tween: the discrete clock. */
const EASE_LIFT = bezier(0.32, 0.72, 0, 1);
interface Tween {
  from: number;
  to: number;
  t0: number;
}
const DURATION = 700;
const tween = (v: number): Tween => ({ from: v, to: v, t0: -1e9 });
const tval = (tw: Tween, now: number) =>
  tw.from + (tw.to - tw.from) * (reducedMotion() ? 1 : EASE_LIFT(clamp((now - tw.t0) / DURATION, 0, 1)));
function tset(tw: Tween, to: number, now: number, delay: number) {
  if (tw.to === to) return;
  tw.from = tval(tw, now);
  tw.to = to;
  tw.t0 = now + delay;
}
const tdone = (tw: Tween, now: number) => reducedMotion() || now >= tw.t0 + DURATION;

function mk<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | number>,
  parent: Element,
): SVGElementTagNameMap[K] {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const k in attrs) e.setAttribute(k, String(attrs[k]));
  parent.appendChild(e);
  return e;
}

/** A fading mirror under a solid. */
function reflect(svg: SVGSVGElement, parent: Element, P: Project, front: Front, ring: Sample[], z0: number, depth: number) {
  const f = run(ring, front), low = ringAt(P, f, z0 - depth);
  const y0 = Math.min(...ringAt(P, f, z0).map((p) => p[1]));
  const y1 = Math.max(...low.map((p) => p[1])) + 2;
  const id = "ticket-rail-fade";
  const defs = mk("defs", {}, svg);
  const lg = mk("linearGradient", { id: `${id}-g`, gradientUnits: "userSpaceOnUse", x1: 0, y1: r2(y0), x2: 0, y2: r2(y1) }, defs);
  mk("stop", { offset: 0, "stop-color": "#fff", "stop-opacity": 0.7 }, lg);
  mk("stop", { offset: 1, "stop-color": "#fff", "stop-opacity": 0 }, lg);
  const m = mk("mask", { id, maskUnits: "userSpaceOnUse", x: 0, y: 0, width: 400, height: 320 }, defs);
  mk("rect", { x: 0, y: 0, width: 400, height: 320, fill: `url(#${id}-g)` }, m);
  const ghost = mk("g", { class: "ghost", mask: `url(#${id})` }, parent);
  const drops = [f[0], f[f.length - 1]].map((q) => seg(P(q.u, q.v, z0), P(q.u, q.v, z0 - depth))).join("");
  mk("path", { d: open(low) + drops }, ghost);
}

/* ---- The figure ---- */

const N = 7, W = 19, G = 23, R = 74, OUT = 40, LIFT = 5, SWAY = 10;
const LEN = [44, 56, 38, 50, 60, 42, 52];
const REST = [3, 9, 5, 2, 8, 4, 15];
const X1 = (N - 1) * G + W;
/** The ticket of the newest report, nearest the viewer. */
export const NEWEST = N - 1;

/** Ticket i's outline in its own plane: u across, v down, with a torn zigzag foot. */
function outline(i: number): Point[] {
  const h = LEN[i], teeth = 5;
  const pts: Point[] = [[0, 0], [W, 0], [W, h]], r = [0.6, 0.6, 0.5];
  for (let k = 1; k < teeth * 2; k++) {
    pts.push([W - (k * W) / (teeth * 2), k % 2 ? h - 2.6 : h]);
    r.push(0.5);
  }
  pts.push([0, h]);
  r.push(0.5);
  return fillet(pts, r);
}

export interface Rail {
  /** Swing ticket `i` (0 oldest to 6 newest) out, or -1 to let them all rest. */
  pick: (i: number) => void;
  /** The result each ticket is colored by; a ticket without one is not there. */
  setTickets: (states: (string | null)[]) => void;
  destroy: () => void;
}

export function mountTicketRail(stage: HTMLElement, onPick: (ticket: number) => void): Rail {
  const svg = mk("svg", { viewBox: "0 0 400 320", "aria-hidden": "true" }, stage);
  const C: Camera = { az: rad(45), k: 0.5, S: 1.72, ox: 0, oy: 0 };
  fit(C, [[-16, -14, -5], [X1 + 16, 30, -5], [X1 + 16, -14, 0], [-16, 30, 0], [-9, -4, R + 13], [X1 + 9, -4, R + 13]], 200, 162);
  const P = proj(C);
  const front: Front = (q) => q.nu * Math.sin(C.az) + q.nv * Math.cos(C.az) >= -1e-6;
  const g = mk("g", {}, svg);
  const block = (x0: number, y0: number, x1: number, y1: number, r: number, b: number, z0: number, z1: number) => {
    const [ring, inner] = rings(x0, y0, x1, y1, r, b);
    const shape = prism(P, front, ring, inner, z0, z1);
    const group = mk("g", {}, g);
    mk("path", { class: "sil", d: shape.sil }, group);
    mk("path", { class: "nf lo", d: shape.crease }, group);
  };

  reflect(svg, g, P, front, rings(-16, -14, X1 + 16, 30, 7, 1.6)[0], -5, 12);
  block(-16, -14, X1 + 16, 30, 7, 1.6, -5, 0);
  block(-9, -4, -3, 4, 2, 0.8, 0, R + 11);
  block(-3, -3, X1 + 3, 2, 1.4, 0.7, R, R + 9);

  const tickets = LEN.map((h, i) => {
    const group = mk("g", { "data-ticket": i }, g);
    const face = mk("path", { class: "sil" }, group);
    const head = mk("path", { class: "nf" }, group);
    const rows = mk("path", { class: "nf lo" }, group);
    return { h, x: i * G, shape: outline(i), group, face, head, rows, a: tween(REST[i]), z: tween(0), there: false };
  });
  // the lip the tickets are tucked behind, then the near post
  block(-3, 2, X1 + 3, 5, 1.2, 0.6, R + 1, R + 9);
  block(X1 + 3, -4, X1 + 9, 4, 2, 0.8, 0, R + 11);

  function draw(t: (typeof tickets)[number], angle: number, lift: number) {
    const s = Math.sin(rad(angle)), c = Math.cos(rad(angle));
    const w = (u: number, v: number) => P(t.x + u, 2 + v * s, R + 4 + lift - v * c);
    t.face.setAttribute("d", poly(t.shape.map((p) => w(p[0], p[1]))));
    t.head.setAttribute("d", seg(w(3, 14), w(W - 3, 14)));
    let d = "";
    for (let v = 20, k = 0; v < t.h - 7; v += 5.5, k++) d += seg(w(3, v), w(W - 3 - ((k * 5 + t.x) % 8), v));
    t.rows.setAttribute("d", d);
  }

  let frame = 0;
  function tick() {
    const now = performance.now();
    let moving = false;
    for (const t of tickets) {
      draw(t, tval(t.a, now), tval(t.z, now));
      if (!tdone(t.a, now) || !tdone(t.z, now)) moving = true;
    }
    frame = moving ? requestAnimationFrame(tick) : 0;
  }
  const wake = () => {
    cancelAnimationFrame(frame);
    tick();
  };

  // The choice is made on where each ticket rests, so one swinging away cannot drop itself.
  const mid = tickets.map((t) => P(t.x + W / 2, 2, R - t.h / 2));
  function hit([x, y]: Point) {
    let best = -1;
    mid.forEach((m, i) => {
      if (tickets[i].there && (best < 0 || Math.abs(m[0] - x) < Math.abs(mid[best][0] - x))) best = i;
    });
    return best < 0 || Math.abs(mid[best][0] - x) > 20 || Math.abs(mid[best][1] - y) > 72 ? -1 : best;
  }

  let act = -1;
  const mark = (a: number) =>
    tickets.forEach((t, i) => {
      const on = i === (a < 0 ? NEWEST : a);
      t.face.classList.toggle("hi", on);
      t.head.classList.toggle("hi", on);
    });
  function pick(a: number) {
    if (a === act) return;
    const now = performance.now(), from = a < 0 ? act : a;
    act = a;
    tickets.forEach((t, i) => {
      const far = Math.abs(i - from);
      tset(t.a, a < 0 ? REST[i] : i === a ? OUT : clamp(REST[i] + SWAY / far, 0, 30), now, far * 45);
      tset(t.z, i === a ? LIFT : 0, now, far * 45);
    });
    mark(a);
    onPick(a);
    wake();
  }

  let timer = 0;
  const move = (e: PointerEvent) => {
    clearTimeout(timer);
    const box = stage.getBoundingClientRect();
    pick(hit([((e.clientX - box.left) / box.width) * 400, ((e.clientY - box.top) / box.height) * 320]));
  };
  const leave = (e: PointerEvent) => {
    clearTimeout(timer);
    // A finger lifts at once, so what it chose stays a moment.
    timer = window.setTimeout(() => pick(-1), e.pointerType === "mouse" ? 0 : 1400);
  };
  stage.addEventListener("pointermove", move);
  stage.addEventListener("pointerdown", move);
  stage.addEventListener("pointerleave", leave);
  mark(-1);
  tick();

  return {
    pick,
    setTickets(states) {
      tickets.forEach((t, i) => {
        const state = states[i] ?? null;
        t.there = state !== null;
        t.group.style.display = t.there ? "" : "none";
        t.group.setAttribute("class", state === null ? "" : `t-${state}`);
      });
    },
    destroy() {
      clearTimeout(timer);
      cancelAnimationFrame(frame);
      stage.removeEventListener("pointermove", move);
      stage.removeEventListener("pointerdown", move);
      stage.removeEventListener("pointerleave", leave);
      svg.remove();
    },
  };
}
