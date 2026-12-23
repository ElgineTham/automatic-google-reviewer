// specs/dining-room-report.md, web app section: AC-12, AC-19, AC-19b, AC-19c and the frame contract.
// AC-19d (the page script itself) is in report-page.test.ts.
import { act, cleanup, fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  callsOf, emptyRes, fakeRes, maybe, rep, renderApp, setupFetch, tick, tid,
} from "./helpers";

const READY = { type: "review-insights:ready" };
// `loaded` is true once the page has received a `load`; tests of earlier messages pass false.
const steps = (done: unknown, loaded = true) => ({ type: "review-insights:steps", done, loaded });
const SAVE_ERR = "Couldn't save your ticks. Try again.";
const LOAD_ERR = "Couldn't load your ticks.";
const URL2 = "/api/reports/2/steps";
const STEPS_URL = /\/api\/reports\/\d+\/steps$/;

const HISTORY = [
  rep({ id: 2, restaurant_name: "Beta Noodles", status: "done" }),
  rep({ id: 3, restaurant_name: "Gamma Grill", status: "done" }),
];

type Route = (url: string, method: string, init?: RequestInit) => any;

function body(call: any[]) {
  return JSON.parse((call[1] as RequestInit).body as string);
}

/** Default step routes: GET returns `saved`, PUT echoes the list. */
function stepRoutes(saved: number[] = [1, 4], over: Route = () => undefined): Route {
  return (url, method, init) => {
    const custom = over(url, method, init);
    if (custom !== undefined) return custom;
    if (url === "/api/auth/logout") return emptyRes(204);
    if (!STEPS_URL.test(url)) return undefined;
    if (method === "GET") return fakeRes(200, { done: saved });
    if (method === "PUT") return fakeRes(200, JSON.parse(init!.body as string));
    return undefined;
  };
}

async function open(route: Route = stepRoutes(), index = 0) {
  const fetchMock = setupFetch({ history: HISTORY, route });
  await renderApp();
  await openItem(index);
  const win = (tid("report-frame") as HTMLIFrameElement).contentWindow as Window;
  expect(win).toBeTruthy();
  const post = vi.spyOn(win, "postMessage").mockImplementation(() => {});
  return { fetchMock, win, post };
}

async function openItem(index: number) {
  const item = screen.getAllByTestId("history-item")[index];
  fireEvent.click(item);
  await tick(0);
  if (!maybe("report-frame")) {
    const inner = item.querySelector("button, a");
    if (inner) {
      fireEvent.click(inner);
      await tick(0);
    }
  }
}

async function send(source: Window | null, data: unknown) {
  await act(async () => {
    window.dispatchEvent(new MessageEvent("message", { data, source, origin: "null" }));
  });
  await tick(0);
}

const stepCalls = (f: any) => f.mock.calls.filter(([u]: any[]) => STEPS_URL.test(String(u)));

function deferred() {
  let resolve!: (v: any) => void;
  const promise = new Promise<any>((r) => (resolve = r));
  return { promise, resolve };
}

describe("report frame", () => {
  it("contract: report-frame is sandboxed with allow-scripts only", async () => {
    await open();
    expect(tid("report-frame").getAttribute("sandbox")).toBe("allow-scripts");
  });

  it("contract: opening a report makes no steps request before the frame says ready", async () => {
    const { fetchMock } = await open();
    await tick(5000);
    expect(stepCalls(fetchMock)).toHaveLength(0);
  });
});

describe("AC-12 load and save", () => {
  it("AC-12: ready does one GET and posts load with the saved list", async () => {
    const { fetchMock, win, post } = await open(stepRoutes([1, 4]));
    await send(win, READY);
    expect(callsOf(fetchMock, "GET", URL2)).toHaveLength(1);
    expect(stepCalls(fetchMock)).toHaveLength(1);
    expect(post).toHaveBeenCalledTimes(1);
    const [message, target] = post.mock.calls[0] as any[];
    expect(message).toEqual({ type: "review-insights:load", done: [1, 4] });
    // a sandboxed frame has an opaque origin, so only "*" reaches it
    expect(typeof target === "string" ? target : target?.targetOrigin).toBe("*");
    expect(maybe("steps-error")).toBeNull();
  });

  it("AC-12: steps does one PUT with that list", async () => {
    const { fetchMock, win } = await open();
    await send(win, READY); // the saved list is loaded, so the frame's list replaces it
    await send(win, steps([0, 2]));
    const puts = callsOf(fetchMock, "PUT", URL2);
    expect(puts).toHaveLength(1);
    expect(body(puts[0])).toEqual({ done: [0, 2] });
    expect(new Headers((puts[0][1] as RequestInit).headers).get("content-type")).toMatch(/application\/json/);
    expect(maybe("steps-error")).toBeNull();
  });

  it("AC-12: an empty list is saved too", async () => {
    const { fetchMock, win } = await open();
    await send(win, READY);
    await send(win, steps([]));
    expect(body(callsOf(fetchMock, "PUT", URL2)[0])).toEqual({ done: [] });
  });

  it("AC-12: three quick steps messages: one PUT at a time, ending with the latest list", async () => {
    const pending: ReturnType<typeof deferred>[] = [];
    let inFlight = 0;
    let most = 0;
    const route = stepRoutes([], (url, method) => {
      if (method !== "PUT" || !STEPS_URL.test(url)) return undefined;
      const d = deferred();
      pending.push(d);
      most = Math.max(most, ++inFlight);
      return d.promise;
    });
    const { fetchMock, win } = await open(route);
    await send(win, READY);
    await send(win, steps([1]));
    await send(win, steps([1, 2]));
    await send(win, steps([1, 2, 3]));
    expect(callsOf(fetchMock, "PUT", URL2)).toHaveLength(1);

    for (let i = 0; i < pending.length; i++) {
      inFlight--;
      pending[i].resolve(fakeRes(200, { done: [] }));
      await tick(0);
    }
    const puts = callsOf(fetchMock, "PUT", URL2);
    expect(most).toBe(1);
    expect(puts.length).toBeGreaterThanOrEqual(2);
    expect(puts.length).toBeLessThanOrEqual(3);
    expect(body(puts[puts.length - 1])).toEqual({ done: [1, 2, 3] });
  });

  it("contract: a later message after a finished save is saved again", async () => {
    const { fetchMock, win } = await open();
    await send(win, READY);
    await send(win, steps([1]));
    await send(win, steps([2]));
    expect(callsOf(fetchMock, "PUT", URL2).map(body)).toEqual([{ done: [1] }, { done: [2] }]);
  });
});

describe("AC-19 ignored messages", () => {
  it("AC-19: messages from any other window cause no request and no reply", async () => {
    const { fetchMock, post } = await open();
    const stranger = document.createElement("iframe");
    document.body.appendChild(stranger);
    try {
      for (const source of [window, stranger.contentWindow, null]) {
        await send(source, READY);
        await send(source, steps([1]));
      }
      expect(stepCalls(fetchMock)).toHaveLength(0);
      expect(post).not.toHaveBeenCalled();
    } finally {
      stranger.remove();
    }
  });

  it.each([
    ["unknown type", { type: "review-insights:other", done: [1] }],
    ["the load type", { type: "review-insights:load", done: [1] }],
    ["no type", { done: [1] }],
    ["a string", "review-insights:ready"],
    ["null", null],
    ["done is a string", steps("x")],
    ["done is a number", steps(1)],
    ["done is missing", { type: "review-insights:steps" }],
    ["done is an object", steps({ 0: 1 })],
    ["done holds a fraction", steps([1.5])],
    ["done holds a string", steps(["1"])],
    ["done holds a boolean", steps([true])],
    ["done holds null", steps([1, null])],
  ])("AC-19: from the frame, %s causes no request", async (_name, data) => {
    const { fetchMock, win } = await open();
    await send(win, data);
    expect(stepCalls(fetchMock)).toHaveLength(0);
    expect(maybe("steps-error")).toBeNull();
  });
});

describe("AC-19 failures", () => {
  const failures: [string, () => any][] = [
    ["a 500", () => fakeRes(500, "<html>boom</html>", { raw: true })],
    ["a 409", () => fakeRes(409, { error: "Report is not ready." })],
    ["a network error", () => Promise.reject(new TypeError("Failed to fetch"))],
  ];

  it.each(failures)("AC-19: a PUT failing with %s shows steps-error", async (_name, fail) => {
    const { win } = await open(stepRoutes([], (url, method) =>
      method === "PUT" && STEPS_URL.test(url) ? fail() : undefined));
    expect(maybe("steps-error")).toBeNull();
    await send(win, steps([1]));
    expect(tid("steps-error").textContent?.trim()).toBe(SAVE_ERR);
  });

  it.each(failures)("AC-19: a GET failing with %s shows steps-error", async (_name, fail) => {
    const { win } = await open(stepRoutes([], (url, method) =>
      method === "GET" && STEPS_URL.test(url) ? fail() : undefined));
    await send(win, READY);
    expect(tid("steps-error").textContent?.trim()).toBe(LOAD_ERR);
  });
});

const puts = (f: any) => callsOf(f, "PUT", URL2).map(body);
const gets = (f: any) => callsOf(f, "GET", URL2);
const loads = (post: any) =>
  post.mock.calls.map((c: any[]) => c[0]).filter((m: any) => m?.type === "review-insights:load");
const load = (done: number[]) => ({ type: "review-insights:load", done });

const GET_FAILURES: [string, () => any][] = [
  ["a 500", () => fakeRes(500, "<html>boom</html>", { raw: true })],
  ["a 409", () => fakeRes(409, { error: "Report is not ready." })],
  ["a network error", () => Promise.reject(new TypeError("Failed to fetch"))],
];

/** GET waits until the test answers it; PUT echoes. */
function heldGet() {
  const held = deferred();
  const route = stepRoutes([], (url, method) =>
    method === "GET" && STEPS_URL.test(url) ? held.promise : undefined);
  const answer = async (done: number[]) => {
    held.resolve(fakeRes(200, { done }));
    await tick(0);
  };
  return { route, answer };
}

/** The first `times` GETs fail, later ones return `saved`. */
function failingGet(times: number, fail: () => any, saved: number[] = [1, 2]) {
  let n = 0;
  return stepRoutes(saved, (url, method) =>
    method === "GET" && STEPS_URL.test(url) && n++ < times ? fail() : undefined);
}

describe("AC-19b never lose saved ticks", () => {
  it.each([
    ["ready, then steps", true],
    ["steps with no ready before it", false],
  ])("AC-19b: %s before the GET answers gives one PUT of the union", async (_name, ready) => {
    const { route, answer } = heldGet();
    const { fetchMock, win, post } = await open(route);
    if (ready) await send(win, READY);
    await send(win, steps([6], false));
    await tick(5000);
    expect(gets(fetchMock)).toHaveLength(1);
    expect(puts(fetchMock)).toEqual([]);
    expect(loads(post)).toEqual([]);

    await answer([1, 2]);
    await tick(5000);
    expect(gets(fetchMock)).toHaveLength(1);
    expect(puts(fetchMock)).toEqual([{ done: [1, 2, 6] }]);
    expect(loads(post)).toEqual([load([1, 2, 6])]);
    expect(maybe("steps-error")).toBeNull();
  });

  it("AC-19b: several steps before the GET answers end as the saved list plus the latest one", async () => {
    const { route, answer } = heldGet();
    const { fetchMock, win, post } = await open(route);
    await send(win, READY);
    await send(win, steps([6], false));
    await send(win, steps([6, 7], false));
    await send(win, steps([7, 8], false)); // 6 was unticked again, so it must not come back
    expect(puts(fetchMock)).toEqual([]);

    await answer([1, 2]);
    await tick(5000);
    expect(gets(fetchMock)).toHaveLength(1);
    expect(puts(fetchMock)).toEqual([{ done: [1, 2, 7, 8] }]);
    expect(loads(post)).toEqual([load([1, 2, 7, 8])]);
  });

  it("AC-19b: a step both saved and newly ticked appears once in the union", async () => {
    const { route, answer } = heldGet();
    const { fetchMock, win, post } = await open(route);
    await send(win, steps([2, 6], false));
    await answer([1, 2]);
    expect(puts(fetchMock)).toEqual([{ done: [1, 2, 6] }]);
    expect(loads(post)).toEqual([load([1, 2, 6])]);
  });

  it("AC-19b: an empty steps list before the GET answers never wipes the saved list", async () => {
    const { route, answer } = heldGet();
    const { fetchMock, win, post } = await open(route);
    await send(win, steps([], false));
    expect(puts(fetchMock)).toEqual([]);
    await answer([1, 2]);
    expect(puts(fetchMock)).toEqual([{ done: [1, 2] }]);
    expect(loads(post)).toEqual([load([1, 2])]);
  });

  it("AC-19b: after the union is saved, the next steps list replaces it (unticking works)", async () => {
    const { route, answer } = heldGet();
    const { fetchMock, win } = await open(route);
    await send(win, steps([6], false));
    await answer([1, 2]);
    await send(win, steps([2, 6]));
    expect(puts(fetchMock)).toEqual([{ done: [1, 2, 6] }, { done: [2, 6] }]);
    expect(gets(fetchMock)).toHaveLength(1);
  });

  it.each(GET_FAILURES)(
    "AC-19b: first GET failed with %s, so steps triggers a new GET and one PUT of the union",
    async (_name, fail) => {
      const { fetchMock, win, post } = await open(failingGet(1, fail));
      await send(win, READY);
      expect(tid("steps-error").textContent?.trim()).toBe(LOAD_ERR);
      expect(gets(fetchMock)).toHaveLength(1);
      expect(puts(fetchMock)).toEqual([]);
      expect(loads(post)).toEqual([]);

      await send(win, steps([6], false));
      await tick(5000);
      expect(stepCalls(fetchMock).map(([, i]: any[]) => i?.method ?? "GET")).toEqual(["GET", "GET", "PUT"]);
      expect(puts(fetchMock)).toEqual([{ done: [1, 2, 6] }]);
      expect(loads(post)).toEqual([load([1, 2, 6])]);
    },
  );

  it.each(GET_FAILURES)(
    "AC-19b: second GET failing with %s too means no PUT, no load and steps-error",
    async (_name, fail) => {
      const { fetchMock, win, post } = await open(failingGet(2, fail));
      await send(win, READY);
      await send(win, steps([6], false));
      await tick(5000);
      expect(gets(fetchMock)).toHaveLength(2);
      expect(puts(fetchMock)).toEqual([]);
      expect(loads(post)).toEqual([]);
      expect(tid("steps-error").textContent?.trim()).toBe(LOAD_ERR);
    },
  );

  it.each(GET_FAILURES)(
    "AC-19b: with no ready, a GET failing with %s on steps saves nothing; the next steps retries",
    async (_name, fail) => {
      const { fetchMock, win, post } = await open(failingGet(1, fail));
      await send(win, steps([6], false));
      await tick(5000);
      expect(gets(fetchMock)).toHaveLength(1);
      expect(puts(fetchMock)).toEqual([]);
      expect(loads(post)).toEqual([]);
      expect(tid("steps-error").textContent?.trim()).toBe(LOAD_ERR);

      await send(win, steps([6, 7], false));
      expect(gets(fetchMock)).toHaveLength(2);
      expect(puts(fetchMock)).toEqual([{ done: [1, 2, 6, 7] }]);
      expect(loads(post)).toEqual([load([1, 2, 6, 7])]);
    },
  );
});

/** GET returns what was last PUT. `hold` may delay a PUT's answer. */
function statefulRoute(initial: number[], hold?: () => Promise<unknown> | undefined) {
  let store = initial;
  return stepRoutes(initial, (url, method, init) => {
    if (!STEPS_URL.test(url)) return undefined;
    if (method === "GET") return fakeRes(200, { done: store });
    if (method !== "PUT") return undefined;
    const sent = JSON.parse(init!.body as string).done as number[];
    const finish = () => {
      store = sent;
      return fakeRes(200, { done: sent });
    };
    const wait = hold?.();
    return wait ? wait.then(finish) : finish();
  });
}

describe("AC-19c a page that has not received the load", () => {
  async function loadedApp(route: Route = statefulRoute([1, 2])) {
    const opened = await open(route);
    await send(opened.win, READY);
    expect(loads(opened.post)).toEqual([load([1, 2])]);
    return opened;
  }

  it("AC-19c: loaded false after load was sent gives one PUT of the union and a new load", async () => {
    const { fetchMock, win, post } = await loadedApp();
    await send(win, steps([6], false));
    await tick(5000);
    expect(puts(fetchMock)).toEqual([{ done: [1, 2, 6] }]);
    expect(loads(post)).toEqual([load([1, 2]), load([1, 2, 6])]);
    expect(maybe("steps-error")).toBeNull();
  });

  it("AC-19c: loaded true replaces the saved list and sends no new load", async () => {
    const { fetchMock, win, post } = await loadedApp();
    await send(win, steps([6], true));
    await tick(5000);
    expect(puts(fetchMock)).toEqual([{ done: [6] }]);
    expect(loads(post)).toEqual([load([1, 2])]);
  });

  it("AC-19c: the merge uses the latest saved list, not the first one loaded", async () => {
    const { fetchMock, win, post } = await loadedApp();
    await send(win, steps([2, 3], true));
    await send(win, steps([6], false));
    await tick(5000);
    expect(puts(fetchMock)).toEqual([{ done: [2, 3] }, { done: [2, 3, 6] }]);
    expect(loads(post)).toEqual([load([1, 2]), load([2, 3, 6])]);
  });

  it("AC-19c: loaded false with an empty list never wipes the saved list", async () => {
    const { fetchMock, win, post } = await loadedApp();
    await send(win, steps([], false));
    await tick(5000);
    expect(puts(fetchMock)).toEqual([{ done: [1, 2] }]);
    expect(loads(post)).toEqual([load([1, 2]), load([1, 2])]);
  });

  it("AC-19c: loaded false while a PUT is in flight merges with that newer list", async () => {
    const held = deferred();
    let first = true;
    const { fetchMock, win, post } = await loadedApp(
      statefulRoute([1, 2], () => {
        if (!first) return undefined;
        first = false;
        return held.promise;
      }),
    );
    await send(win, steps([3], true));
    await send(win, steps([6], false));
    held.resolve(null);
    await tick(5000);
    expect(puts(fetchMock)).toEqual([{ done: [3] }, { done: [3, 6] }]);
    expect(loads(post)).toEqual([load([1, 2]), load([3, 6])]);
  });
});

describe("leaving a report", () => {
  it("contract: after switching reports only the shown report is loaded and saved", async () => {
    const { fetchMock } = await open();
    await openItem(1);
    const frame = tid("report-frame") as HTMLIFrameElement;
    expect(frame.getAttribute("src")).toBe("/api/reports/3/html");
    const win = frame.contentWindow as Window;
    vi.spyOn(win, "postMessage").mockImplementation(() => {});
    await send(win, READY);
    await send(win, steps([2]));
    expect(stepCalls(fetchMock).map(([u]: any[]) => u)).toEqual([
      "/api/reports/3/steps", "/api/reports/3/steps",
    ]);
  });

  it("contract: after logging out, messages from the old frame do nothing", async () => {
    const { fetchMock, win } = await open();
    fireEvent.click(tid("logout-button"));
    await tick(0);
    expect(maybe("report-frame")).toBeNull();
    await send(win, READY);
    await send(win, steps([1]));
    expect(stepCalls(fetchMock)).toHaveLength(0);
  });

  it("contract: unmounting removes the listener", async () => {
    const { fetchMock, win } = await open();
    cleanup();
    await send(win, READY);
    await send(win, steps([1]));
    expect(stepCalls(fetchMock)).toHaveLength(0);
  });
});
