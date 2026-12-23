// @vitest-environment node
// @ts-nocheck -- jsdom and node ship no types in this project
// specs/dining-room-report.md AC-19d: the real page script, run in jsdom.
// The page is built by fixtures/render_pages.py through the public Python API.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { JSDOM, VirtualConsole } from "jsdom";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

const PYTHON = fileURLToPath(new URL("../../.venv/bin/python", import.meta.url));
const SCRIPT = fileURLToPath(new URL("./fixtures/render_pages.py", import.meta.url));
const URL_ = "https://example.test/report.html"; // jsdom gives file: URLs no storage
const READY = { type: "review-insights:ready" };
const load = (done: unknown) => ({ type: "review-insights:load", done });

let PAGES: { a: string; b: string };

beforeAll(() => {
  PAGES = JSON.parse(execFileSync(PYTHON, [SCRIPT], { encoding: "utf8", maxBuffer: 1 << 26 }));
}, 60000);

const opened: any[] = [];
afterEach(() => {
  for (const w of opened.splice(0)) w.close();
});

const wait = (ms = 50) => new Promise((r) => setTimeout(r, ms));

/** A localStorage stand-in whose contents outlive one page. */
function memoryStorage() {
  const map = new Map<string, string>();
  return {
    map,
    getItem: (k) => (map.has(String(k)) ? map.get(String(k)) : null),
    setItem: (k, v) => void map.set(String(k), String(v)),
    removeItem: (k) => void map.delete(String(k)),
    clear: () => map.clear(),
    key: (i) => [...map.keys()][i] ?? null,
    get length() {
      return map.size;
    },
  };
}

/** The browser features jsdom lacks. Reduced motion is on, so nothing waits for an animation. */
function stub(w: any, storage: any) {
  w.matchMedia = (q: string) => ({
    matches: /prefers-reduced-motion/.test(q) && !/no-preference/.test(q),
    media: q,
    addEventListener() {},
    removeEventListener() {},
    addListener() {},
    removeListener() {},
  });
  class Observer {
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords() {
      return [];
    }
  }
  w.IntersectionObserver = Observer;
  w.ResizeObserver = Observer;
  w.Element.prototype.animate = () => ({
    onfinish: null,
    cancel() {},
    finish() {},
    pause() {},
    play() {},
    addEventListener() {},
    finished: Promise.resolve(),
  });
  w.Element.prototype.getAnimations = () => [];
  w.Element.prototype.scrollIntoView = () => {};
  w.Element.prototype.scrollTo = () => {};
  w.scrollTo = () => {};
  w.scrollBy = () => {};
  Object.defineProperty(w, "localStorage", {
    configurable: true,
    get() {
      if (storage === "blocked") throw new w.DOMException("blocked", "SecurityError");
      return storage;
    },
  });
}

function virtualConsole(errors: string[]) {
  const vc = new VirtualConsole();
  vc.on("jsdomError", (e) => errors.push(String(e.detail?.stack ?? e.message)));
  vc.on("error", (...a) => errors.push(a.join(" ")));
  return vc;
}

/** The page on its own, as when the file is opened. */
async function openTop(html: string, storage: any = memoryStorage()) {
  const errors: string[] = [];
  const posted: any[] = [];
  const dom = new JSDOM(html, {
    url: URL_,
    runScripts: "dangerously",
    pretendToBeVisual: true,
    virtualConsole: virtualConsole(errors),
    beforeParse(w) {
      stub(w, storage);
      w.postMessage = (m) => posted.push(m);
    },
  });
  opened.push(dom.window);
  await wait();
  return page(dom.window, dom.window, errors, posted);
}

/** The page inside a real iframe, so that window.parent and window.top are another window. */
async function openFramed(html: string, storage: any = "blocked") {
  const errors: string[] = [];
  const posted: any[] = [];
  const host = new JSDOM("<!DOCTYPE html><body><iframe></iframe></body>", {
    url: URL_,
    runScripts: "dangerously",
    pretendToBeVisual: true,
    virtualConsole: virtualConsole(errors),
  });
  opened.push(host.window);
  const parent = host.window;
  parent.postMessage = (m) => posted.push(JSON.parse(JSON.stringify(m)));
  const w = parent.document.querySelector("iframe").contentWindow;
  stub(w, storage);
  w.document.open();
  w.document.write(html);
  w.document.close();
  await wait();
  return page(w, parent, errors, posted);
}

function page(w: any, parent: any, errors: string[], posted: any[]) {
  const doc = w.document;
  const boxes = () =>
    [...doc.querySelectorAll("input[data-step]")].sort((a, b) => a.dataset.step - b.dataset.step);
  return {
    w,
    parent,
    errors,
    posted,
    doc,
    boxes,
    ticked: () => boxes().filter((b) => b.checked).map((b) => Number(b.dataset.step)),
    async click(n: number) {
      boxes()[n].click();
      await wait(10);
    },
    async message(data: unknown, source: any = parent) {
      w.dispatchEvent(new w.MessageEvent("message", { data, source }));
      await wait(10);
    },
    stranger() {
      const f = parent.document.createElement("iframe");
      parent.document.body.appendChild(f);
      return f.contentWindow;
    },
  };
}

function shown(p: any, id: string) {
  let el = p.doc.getElementById(id);
  if (!el) return false;
  for (; el; el = el.parentElement) {
    const style = p.w.getComputedStyle(el);
    if (el.hidden || style.display === "none" || style.visibility === "hidden") return false;
  }
  return true;
}

describe("AC-19d the fixture page", () => {
  it.each([
    ["top-level", openTop],
    ["framed", openFramed],
  ])("AC-19d: %s page runs without errors and starts with 5 unticked boxes", async (_n, open) => {
    const p = await open(PAGES.a);
    expect(p.errors).toEqual([]);
    expect(p.boxes().map((b) => b.dataset.step)).toEqual(["0", "1", "2", "3", "4"]);
    expect(p.ticked()).toEqual([]);
  });
});

describe("AC-19d inside a frame", () => {
  it("AC-19d: ready is posted to the parent exactly once, and nothing else", async () => {
    const p = await openFramed(PAGES.a);
    await wait(300);
    expect(p.posted).toEqual([READY]);
  });

  it("AC-19d: a valid load ticks exactly those boxes and posts nothing back", async () => {
    const p = await openFramed(PAGES.a);
    p.posted.length = 0;
    await p.message(load([1, 3]));
    expect(p.ticked()).toEqual([1, 3]);
    await p.message(load([2]));
    expect(p.ticked()).toEqual([2]);
    await p.message(load([]));
    expect(p.ticked()).toEqual([]);
    await wait(200);
    expect(p.posted).toEqual([]);
    expect(p.errors).toEqual([]);
  });

  it.each([
    ["no source", () => null],
    ["the page's own window", (p) => p.w],
    ["another frame", (p) => p.stranger()],
  ])("AC-19d: a load from %s is ignored", async (_n, source) => {
    const p = await openFramed(PAGES.a);
    p.posted.length = 0;
    await p.message(load([1, 3]), source(p));
    expect(p.ticked()).toEqual([]);
    expect(p.posted).toEqual([]);
    await p.click(0);
    expect(p.posted).toEqual([{ type: "review-insights:steps", done: [0], loaded: false }]);
  });

  it.each([
    ["done is a string", load("1")],
    ["done is a number", load(1)],
    ["done is an object", load({ 0: 1 })],
    ["done is null", load(null)],
    ["done is missing", { type: "review-insights:load" }],
    ["the type is unknown", { type: "review-insights:other", done: [1] }],
    ["there is no type", { done: [1] }],
    ["the message is a string", "review-insights:load"],
    ["the message is null", null],
  ])("AC-19d: from the parent, a load where %s changes nothing", async (_n, data) => {
    const p = await openFramed(PAGES.a);
    p.posted.length = 0;
    await p.message(data);
    expect(p.ticked()).toEqual([]);
    expect(p.posted).toEqual([]);
    expect(p.errors).toEqual([]);
    await p.click(0);
    expect(p.posted).toEqual([{ type: "review-insights:steps", done: [0], loaded: false }]);
  });

  it.each([
    ["strings", ["1"]],
    ["a fraction", [1.5]],
    ["a boolean", [true]],
    ["null", [null]],
    ["a negative number", [-1]],
    ["a step the page does not have", [99]],
  ])("AC-19d: list entries that are %s tick nothing", async (_n, done) => {
    const p = await openFramed(PAGES.a);
    p.posted.length = 0;
    await p.message(load(done));
    expect(p.ticked()).toEqual([]);
    expect(p.posted).toEqual([]);
    expect(p.errors).toEqual([]);
  });

  it("AC-19d: each tick posts only type, done and loaded", async () => {
    const p = await openFramed(PAGES.a);
    p.posted.length = 0;
    await p.click(3);
    await p.click(1);
    expect(p.posted.map((m) => ({ ...m, done: [...m.done].sort() }))).toEqual([
      { type: "review-insights:steps", done: [3], loaded: false },
      { type: "review-insights:steps", done: [1, 3], loaded: false },
    ]);
    await p.message(load([0, 4]));
    p.posted.length = 0;
    await p.click(4);
    expect(p.posted).toEqual([{ type: "review-insights:steps", done: [0], loaded: true }]);
    expect(p.ticked()).toEqual([0]);
  });

  it("AC-19d: with storage blocked in a frame, the account saves ticks, so no unsaved-note", async () => {
    // "If storage is blocked ... unsaved-note" is under "Opened as a file" in the spec.
    const p = await openFramed(PAGES.a, "blocked");
    await p.click(0);
    expect(p.ticked()).toEqual([0]);
    expect(shown(p, "unsaved-note")).toBe(false);
  });

  it("AC-19d: a frame with working storage still posts ready and steps", async () => {
    const p = await openFramed(PAGES.a, memoryStorage());
    await p.click(2);
    expect(p.posted).toEqual([READY, { type: "review-insights:steps", done: [2], loaded: false }]);
  });
});

describe("AC-19d opened as a file", () => {
  it("AC-19d: ticks and unticks survive a reload, keyed by the report id", async () => {
    const storage = memoryStorage();
    const first = await openTop(PAGES.a, storage);
    await first.click(1);
    await first.click(3);
    expect(first.posted).toEqual([]);
    expect(shown(first, "unsaved-note")).toBe(false);
    const id = JSON.parse(first.doc.getElementById("report-data").textContent).id;
    expect([...storage.map.keys()].filter((k) => k.includes(id))).not.toEqual([]);

    const again = await openTop(PAGES.a, storage);
    expect(again.ticked()).toEqual([1, 3]);
    await again.click(1);
    expect((await openTop(PAGES.a, storage)).ticked()).toEqual([3]);
    // another report has another id, so it starts with nothing ticked
    expect((await openTop(PAGES.b, storage)).ticked()).toEqual([]);
  });

  it("AC-19d: with storage blocked, unsaved-note shows and ticking still works", async () => {
    const p = await openTop(PAGES.a, "blocked");
    await p.click(1);
    await p.click(4);
    expect(p.ticked()).toEqual([1, 4]);
    await p.click(1);
    expect(p.ticked()).toEqual([4]);
    expect(shown(p, "unsaved-note")).toBe(true);
    expect(p.doc.getElementById("unsaved-note").textContent).toMatch(/kept/i);
    expect(p.errors).toEqual([]);
  });

  it.each([
    ["no source", () => null],
    ["another frame", (p) => p.stranger()],
  ])("AC-19d: a load from %s is ignored", async (_n, source) => {
    const p = await openTop(PAGES.a);
    await p.message(load([1, 3]), source(p));
    expect(p.ticked()).toEqual([]);
    expect(p.posted).toEqual([]);
  });
});

describe("AC-19d the chairs", () => {
  // The slider is not named in the contract: the mockup drags a range input over the chairs.
  it.each([
    ["top-level", "a", 21, 22],
    ["framed", "a", 21, 22],
    ["top-level", "b", 41, 42],
    ["framed", "b", 41, 42],
  ])("AC-19d: %s, report %s: dragging to the end reaches exactly %i", async (where, key, n, over) => {
    const p = await (where === "framed" ? openFramed : openTop)(PAGES[key]);
    const box = p.doc.getElementById("next-rating");
    expect(box.getAttribute("data-guests")).toBe(String(n));
    const sliders = box.querySelectorAll('input[type="range"]');
    expect(sliders).toHaveLength(1);
    const slider = sliders[0];
    const texts = () => {
      const out = [];
      const walker = p.doc.createTreeWalker(box, p.w.NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) out.push(walker.currentNode.textContent);
      return out;
    };
    const drag = async (value) => {
      slider.value = String(value);
      slider.dispatchEvent(new p.w.Event("input", { bubbles: true }));
      slider.dispatchEvent(new p.w.Event("change", { bubbles: true }));
      await wait(20);
    };
    await drag(slider.min || 0);
    const before = texts();
    await drag(slider.max || 100);
    const after = texts();
    const changed = after.filter((t) => !before.includes(t)).join(" ");
    expect(changed).toMatch(new RegExp(`(?<![\\d.])${n}(?![\\d.])`));
    expect(after.join(" ")).not.toMatch(new RegExp(`(?<![\\d.])${over}(?![\\d.])`));
    expect(p.errors).toEqual([]);
  });
});
