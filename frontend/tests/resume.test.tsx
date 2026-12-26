/**
 * Keep watching a running report after a reload
 * (specs/web-report-app.md, "Amendment: keep watching a running report after a reload": AC-30 to AC-36).
 *
 * The AC numbers here are the amendment's. Older files reuse AC-30 to AC-32 for other rules.
 */
import { describe, expect, it } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import {
  ADMIN, callsOf, chooseFile, clickGenerate, emptyRes, fakeRes, maybe, rep, renderApp, setValue,
  setupFetch, tick, tid, type Opts, type Rep,
} from "./helpers";

const GENERATING = "Generating your report…";
const USED_UP = "You've used all 5 reports for this month. You can make more on January 1.";
const REPORT_URL = /^\/api\/reports\/\d+$/;

type Answer = () => any;

const ok = (body: unknown): Answer => () => fakeRes(200, body);
const offline: Answer = () => Promise.reject(new TypeError("offline"));
const server500: Answer = () => fakeRes(500, { error: "Database is locked." });
const html500: Answer = () => fakeRes(500, "<html>boom</html>", { raw: true });

const running = (id: number, over: Partial<Rep> = {}) => rep({ id, status: "running", ...over });
const done = (id: number, over: Partial<Rep> = {}) =>
  rep({ id, status: "done", finished_at: "2026-12-19T10:01:00Z", ...over });
const failed = (id: number, over: Partial<Rep> = {}) =>
  rep({ id, status: "failed", error: "model reply cut off", finished_at: "2026-12-19T10:01:00Z", ...over });

const usage = (remaining: number) => ({ used: 5 - remaining, limit: 5, remaining, resets_on: "2027-01-01" });

function deferred() {
  let resolve!: (v: unknown) => void;
  const promise = new Promise<unknown>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

/** The nth request gets the nth answer; the last one repeats. */
function sequence(answers: Answer[]): Answer {
  let n = 0;
  return () => answers[Math.min(n++, answers.length - 1)]();
}

/**
 * lists answers GET /api/reports, polls[id] answers GET /api/reports/{id} (an unlisted id is a 404),
 * usage answers GET /api/usage.
 */
function serve(opts: {
  lists: Answer[];
  polls?: Record<number, Answer[]>;
  usage?: Answer[];
  post?: Opts["post"];
  me?: Opts["me"];
}) {
  const list = sequence(opts.lists);
  const use = sequence(opts.usage ?? [ok(usage(3))]);
  const polls = new Map(Object.entries(opts.polls ?? {}).map(([id, a]) => [Number(id), sequence(a)]));
  return setupFetch({
    me: opts.me,
    post: opts.post,
    route: (url, method) => {
      if (url === "/api/auth/logout" && method === "POST") return emptyRes(204);
      if (method !== "GET") return undefined;
      if (url === "/api/reports") return list();
      if (url === "/api/usage") return use();
      const m = url.match(/^\/api\/reports\/(\d+)$/);
      if (m) return polls.get(Number(m[1]))?.() ?? fakeRes(404, { error: "Report not found." });
      return undefined;
    },
  });
}

/** Every GET /api/reports/{id} so far, in order: checks the number and the URL at once. */
const polled = (f: any): string[] => callsOf(f, "GET", REPORT_URL).map(([u]: any[]) => String(u));
const listGets = (f: any) => callsOf(f, "GET", "/api/reports");
const usageGets = (f: any) => callsOf(f, "GET", "/api/usage");
const posts = (f: any) => callsOf(f, "POST", "/api/reports");
const button = () => tid("generate-button") as HTMLButtonElement;
const frameSrc = () => tid("report-frame").getAttribute("src");
const items = () => screen.getAllByTestId("history-item");

async function submit() {
  chooseFile();
  setValue("name-input", "Harbor Lane");
  clickGenerate();
  await tick(0);
}

async function click(el: HTMLElement) {
  fireEvent.click(el);
  await tick(0);
}

async function openItem(index: number) {
  const item = items()[index];
  await click(item);
  if (!maybe("report-frame")) {
    // tolerate a handler on an inner button/link
    const inner = item.querySelector("button, a") as HTMLElement | null;
    if (inner) await click(inner);
  }
}

function expectWatching() {
  expect(tid("status")).toHaveTextContent(GENERATING);
  expect(button()).toBeDisabled();
  expect(maybe("job-error")).toBeNull();
}

function expectIdle() {
  expect(maybe("status")).toBeNull();
  expect(maybe("conversion-summary")).toBeNull();
  expect(maybe("job-error")).toBeNull();
  expect(maybe("report-frame")).toBeNull();
  expect(button()).toBeEnabled();
}

// ================================================================ AC-30
describe("AC-30 a running report in the first list is watched to done", () => {
  const first = running(7, { review_count: 12, skipped_count: 2 });

  it("AC-30: shows progress without a submit, polls every 2000 ms, then finishes like a submit", async () => {
    const f = serve({
      lists: [ok([first]), ok([done(7)])],
      polls: { 7: [ok(running(7)), ok(done(7))] },
      usage: [ok(usage(3))],
    });
    await renderApp();
    expectWatching();
    expect(tid("conversion-summary").textContent!.trim()).toBe("Converted 12 reviews (2 skipped).");
    expect(maybe("report-frame")).toBeNull();
    expect(posts(f)).toHaveLength(0);
    expect(polled(f)).toEqual([]);

    await tick(1999);
    expect(polled(f)).toEqual([]);
    await tick(1);
    expect(polled(f)).toEqual(["/api/reports/7"]);
    expectWatching();
    expect(listGets(f)).toHaveLength(1);
    const usageBefore = usageGets(f).length;

    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7", "/api/reports/7"]);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(frameSrc()).toBe("/api/reports/7/html");
    expect(tid("report-frame").getAttribute("sandbox")).toBe("allow-scripts");
    expect(tid("open-report-link").getAttribute("href")).toBe("/api/reports/7/html");
    expect(button()).toBeEnabled();
    expect(maybe("job-error")).toBeNull();
    expect(listGets(f)).toHaveLength(2);
    expect(usageGets(f)).toHaveLength(usageBefore + 1);
    expect(items()[0]).toHaveTextContent("done");

    await tick(4000);
    await tick(10_000);
    expect(polled(f)).toHaveLength(2);
    expect(listGets(f)).toHaveLength(2);
    expect(usageGets(f)).toHaveLength(usageBefore + 1);
    expect(posts(f)).toHaveLength(0);
  });

  it("AC-30: done on the first poll means exactly one GET for that id", async () => {
    const f = serve({ lists: [ok([first]), ok([done(7)])], polls: { 7: [ok(done(7))] } });
    await renderApp();
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
    expect(tid("status")).toHaveTextContent("Report ready.");
    await tick(4000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
  });

  it("AC-30: the button stays disabled and nothing can be posted while the resumed report runs", async () => {
    const f = serve({ lists: [ok([first])], polls: { 7: [ok(running(7))] } });
    await renderApp();
    await submit();
    expect(button()).toBeDisabled();
    expect(posts(f)).toHaveLength(0);
  });

  it("AC-30: an owner at the limit stays disabled after the resumed report is done", async () => {
    serve({
      lists: [ok([first]), ok([done(7)])],
      polls: { 7: [ok(done(7))] },
      usage: [ok(usage(0))],
    });
    await renderApp();
    await tick(2000);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(tid("usage-note").textContent!.trim()).toBe(USED_UP);
    expect(button()).toBeDisabled();
  });

  it("AC-30: an admin's running report is resumed, with no usage request", async () => {
    const f = serve({ me: ADMIN, lists: [ok([first]), ok([done(7)])], polls: { 7: [ok(done(7))] } });
    await renderApp();
    await click(tid("reports-link")); // an admin lands on the dashboard
    expectWatching();
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
    expect(frameSrc()).toBe("/api/reports/7/html");
    expect(listGets(f)).toHaveLength(2);
    expect(usageGets(f)).toHaveLength(0);
  });

  it("AC-30: a first list that arrives late starts watching then, not before", async () => {
    const list = deferred();
    const f = serve({ lists: [() => list.promise, ok([done(7)])], polls: { 7: [ok(done(7))] } });
    await renderApp();
    await tick(5000);
    expect(polled(f)).toEqual([]);
    expect(maybe("status")).toBeNull();
    list.resolve(fakeRes(200, [first]));
    await tick(0);
    expectWatching();
    await tick(1999);
    expect(polled(f)).toEqual([]);
    await tick(1);
    expect(polled(f)).toEqual(["/api/reports/7"]);
  });

  it("AC-30 contract: a submit click stopped by validation is not a submitted report", async () => {
    const list = deferred();
    const f = serve({ lists: [() => list.promise], polls: { 7: [ok(running(7))] } });
    await renderApp();
    await click(button()); // no file chosen: nothing is sent
    expect(tid("form-error")).toHaveTextContent("Choose a review file.");
    list.resolve(fakeRes(200, [first]));
    await tick(0);
    expect(tid("status")).toHaveTextContent(GENERATING);
    await tick(2000);
    expect(posts(f)).toHaveLength(0);
    expect(polled(f)).toEqual(["/api/reports/7"]);
  });

  /**
   * AMBIGUOUS: is a POST the server refused "a report submitted from this page"? Read literally,
   * no report was submitted, so the running one in the first list is watched.
   */
  it("AC-30 contract (ambiguous): a POST refused with 409 before the first list does not block watching", async () => {
    const list = deferred();
    const f = serve({
      lists: [() => list.promise],
      polls: { 7: [ok(running(7))] },
      post: () => fakeRes(409, { error: "A report is already being generated. Try again when it finishes." }),
    });
    await renderApp();
    await submit();
    expect(posts(f)).toHaveLength(1);
    list.resolve(fakeRes(200, [first]));
    await tick(0);
    expectWatching();
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
  });

  it("AC-30 contract: the report page opened by logging in also resumes", async () => {
    const f = serve({ me: null, lists: [ok([first])], polls: { 7: [ok(running(7))] } });
    const base = f.getMockImplementation()!;
    f.mockImplementation(async (input: any, init?: RequestInit) =>
      input === "/api/auth/login" ? fakeRes(200, ADMIN) : base(input, init));
    await renderApp();
    await tick(4000);
    expect(polled(f)).toEqual([]);
    setValue("login-email", "admin@example.com");
    setValue("login-password", "correct horse");
    await click(tid("login-button"));
    await click(tid("reports-link")); // an admin lands on the dashboard
    expectWatching();
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
  });
});

// ================================================================ AC-31
describe("AC-31 a resumed report that fails", () => {
  it("AC-31: shows the reason, no report, re-fetches history and usage once and stops", async () => {
    const f = serve({
      lists: [ok([running(7)]), ok([failed(7)])],
      polls: { 7: [ok(running(7)), ok(failed(7))] },
    });
    await renderApp();
    await tick(2000);
    const usageBefore = usageGets(f).length;
    await tick(2000);
    expect(tid("job-error").textContent).toContain("model reply cut off");
    expect(tid("status")).toHaveTextContent("Report failed.");
    expect(maybe("report-frame")).toBeNull();
    expect(maybe("open-report-link")).toBeNull();
    expect(button()).toBeEnabled();
    expect(listGets(f)).toHaveLength(2);
    expect(usageGets(f)).toHaveLength(usageBefore + 1);
    expect(items()[0]).toHaveTextContent("failed");
    await tick(10_000);
    expect(polled(f)).toEqual(["/api/reports/7", "/api/reports/7"]);
    expect(listGets(f)).toHaveLength(2);
    expect(usageGets(f)).toHaveLength(usageBefore + 1);
  });

  it("AC-31: an owner at the limit gets an enabled button when usage now says 1 remaining", async () => {
    let finished = false;
    serve({
      lists: [ok([running(7)]), ok([failed(7)])],
      polls: { 7: [() => ((finished = true), fakeRes(200, failed(7)))] },
      // answers by the report's state, so an extra usage request at resume changes nothing
      usage: [() => fakeRes(200, usage(finished ? 1 : 0))],
    });
    await renderApp();
    expect(tid("usage-note").textContent!.trim()).toBe(USED_UP);
    expect(button()).toBeDisabled();
    await tick(2000);
    expect(tid("usage-note").textContent!.trim()).toBe("1 of 5 reports left this month.");
    expect(button()).toBeEnabled();
  });
});

// ================================================================ AC-32
describe("AC-32 nothing running", () => {
  it.each([
    ["only done and failed reports", [done(3), failed(2), done(1)]],
    ["an empty list", [] as Rep[]],
  ])("AC-32: %s means no polling and no status", async (_name, list) => {
    const f = serve({ lists: [ok(list)] });
    await renderApp();
    expectIdle();
    await tick(10_000);
    expect(polled(f)).toEqual([]);
    expect(listGets(f)).toHaveLength(1);
    expect(usageGets(f)).toHaveLength(1);
    expectIdle();
  });
});

// ================================================================ AC-33
describe("AC-33 a past report the user opened stays open", () => {
  const PAST = done(3, { restaurant_name: "Past Grill" });
  const NEWEST_DONE = done(7);

  it.each(["resumed", "submitted"])("AC-33: %s report finishing does not replace the open report", async (kind) => {
    const resumed = kind === "resumed";
    const f = serve({
      lists: resumed
        ? [ok([running(7), PAST]), ok([NEWEST_DONE, PAST])]
        : [ok([PAST]), ok([NEWEST_DONE, PAST])],
      polls: { 7: [ok(running(7)), ok(done(7))] },
      post: () => fakeRes(202, running(7)),
    });
    await renderApp();
    if (!resumed) await submit();
    await openItem(resumed ? 1 : 0);
    const frame = tid("report-frame");
    expect(frameSrc()).toBe("/api/reports/3/html");
    const href = maybe("open-report-link")?.getAttribute("href");

    await tick(2000);
    expect(frameSrc()).toBe("/api/reports/3/html");
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7", "/api/reports/7"]);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(tid("report-frame")).toBe(frame);
    expect(frameSrc()).toBe("/api/reports/3/html");
    expect(maybe("open-report-link")?.getAttribute("href")).toBe(href);
    expect(button()).toBeEnabled();
    expect(items()).toHaveLength(2);
    expect(items()[0]).toHaveTextContent("done");
    await tick(4000);
    expect(polled(f)).toHaveLength(2);
    expect(frameSrc()).toBe("/api/reports/3/html");
  });

  it.each(["resumed", "submitted"])("AC-33: %s report failing leaves the open report", async (kind) => {
    const resumed = kind === "resumed";
    const f = serve({
      lists: resumed
        ? [ok([running(7), PAST]), ok([failed(7), PAST])]
        : [ok([PAST]), ok([failed(7), PAST])],
      polls: { 7: [ok(failed(7))] },
      post: () => fakeRes(202, running(7)),
    });
    await renderApp();
    if (!resumed) await submit();
    await openItem(resumed ? 1 : 0);
    const frame = tid("report-frame");
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
    expect(tid("status")).toHaveTextContent("Report failed.");
    expect(tid("report-frame")).toBe(frame);
    expect(frameSrc()).toBe("/api/reports/3/html");
    expect(items()[0]).toHaveTextContent("failed");
  });

  it("AC-33 contract: with nothing open, a finished submitted report opens by itself", async () => {
    serve({
      lists: [ok([PAST]), ok([NEWEST_DONE, PAST])],
      polls: { 7: [ok(done(7))] },
      post: () => fakeRes(202, running(7)),
    });
    await renderApp();
    await submit();
    await tick(2000);
    expect(frameSrc()).toBe("/api/reports/7/html");
  });
});

// ================================================================ AC-34
describe("AC-34 a report submitted before the first list arrives", () => {
  const other = running(99, { review_count: 40, skipped_count: 4 });

  it("AC-34: stays watched although the list shows another running one", async () => {
    const list = deferred();
    const f = serve({
      lists: [() => list.promise, ok([done(7), other])],
      polls: { 7: [ok(running(7)), ok(running(7)), ok(done(7))], 99: [ok(running(99))] },
      post: () => fakeRes(202, running(7)),
    });
    await renderApp();
    await submit();
    list.resolve(fakeRes(200, [other, running(7)]));
    await tick(0);
    expectWatching();
    expect(tid("conversion-summary").textContent!.trim()).toBe("Converted 3 reviews (0 skipped).");
    await tick(2000);
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7", "/api/reports/7"]);
    await tick(2000);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(frameSrc()).toBe("/api/reports/7/html");
    await tick(10_000);
    expect(polled(f)).toEqual(["/api/reports/7", "/api/reports/7", "/api/reports/7"]);
  });

  it("AC-34: a first list arriving after the submitted report finished starts no watching", async () => {
    const list = deferred();
    const f = serve({
      lists: [() => list.promise, ok([done(7)])],
      polls: { 7: [ok(done(7))], 99: [ok(running(99))] },
      post: () => fakeRes(202, running(7)),
    });
    await renderApp();
    await submit();
    await tick(2000);
    expect(tid("status")).toHaveTextContent("Report ready.");
    list.resolve(fakeRes(200, [other]));
    await tick(0);
    await tick(10_000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(button()).toBeEnabled();
  });

  it("AC-34: the list arriving while the POST is still in flight ends with the submitted one watched", async () => {
    const list = deferred();
    const post = deferred();
    const f = serve({
      lists: [() => list.promise],
      polls: { 7: [ok(running(7))], 99: [ok(running(99))] },
      post: () => post.promise,
    });
    await renderApp();
    await submit();
    list.resolve(fakeRes(200, [other]));
    await tick(0);
    post.resolve(fakeRes(202, running(7)));
    await tick(0);
    expectWatching();
    await tick(2000);
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7", "/api/reports/7"]);
  });
});

// ================================================================ AC-35
describe("AC-35 only one report is watched, chosen from the first list", () => {
  it("AC-35: of two running reports only the first is polled, also after it finishes", async () => {
    const f = serve({
      lists: [
        ok([running(9, { review_count: 9 }), running(8, { review_count: 8 })]),
        ok([done(9), running(8)]),
      ],
      polls: { 9: [ok(running(9)), ok(done(9))], 8: [ok(running(8))] },
    });
    await renderApp();
    expect(tid("conversion-summary")).toHaveTextContent("Converted 9 reviews (0 skipped).");
    await tick(2000);
    await tick(2000);
    expect(tid("status")).toHaveTextContent("Report ready.");
    await tick(10_000);
    expect(polled(f)).toEqual(["/api/reports/9", "/api/reports/9"]);
    expect(button()).toBeEnabled();
    expect(frameSrc()).toBe("/api/reports/9/html");
  });

  it("AC-35: a running report below finished ones is still watched", async () => {
    const f = serve({
      lists: [ok([done(10), running(9), failed(8)])],
      polls: { 9: [ok(running(9))] },
    });
    await renderApp();
    expectWatching();
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/9"]);
  });

  it("AC-35: a running report that appears after a resumed one finishes is not polled", async () => {
    const f = serve({
      lists: [ok([running(7)]), ok([running(8), done(7)])],
      polls: { 7: [ok(done(7))], 8: [ok(running(8))] },
    });
    await renderApp();
    await tick(2000);
    await tick(10_000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(button()).toBeEnabled();
  });

  it.each([
    ["done in the 202", done(7), [] as string[]],
    ["done after polling", running(7), ["/api/reports/7"]],
  ])("AC-35: a running report in a later list is not polled (nothing running at first; %s)",
    async (_name, accepted, expected) => {
      const f = serve({
        lists: [ok([]), ok([running(8), done(7)])],
        polls: { 7: [ok(done(7))], 8: [ok(running(8))] },
        post: () => fakeRes(202, accepted),
      });
      await renderApp();
      await submit();
      await tick(2000);
      await tick(10_000);
      expect(listGets(f)).toHaveLength(2);
      expect(polled(f)).toEqual(expected);
      expect(tid("status")).toHaveTextContent("Report ready.");
      expect(button()).toBeEnabled();
    });

  describe("the first list request fails", () => {
    it.each([
      ["a 500", server500],
      ["an HTML 500", html500],
      ["a network error", offline],
    ])("AC-35 contract: %s alone starts no polling", async (_name, answer) => {
      const f = serve({ lists: [answer, ok([running(8)])], polls: { 8: [ok(running(8))] } });
      await renderApp();
      await tick(10_000);
      expect(listGets(f)).toHaveLength(1); // the list isn't retried, as before
      expect(polled(f)).toEqual([]);
      expect(maybe("status")).toBeNull();
    });

    /**
     * The later list is the page's first successful one, but a report has been submitted by then,
     * so it must not start watching. Both cases rely on that "no report has been submitted" clause.
     */
    it.each([
      ["a 500", server500, "done in the 202", done(7), [] as string[]],
      ["a 500", server500, "done after polling", running(7), ["/api/reports/7"]],
      ["a network error", offline, "done in the 202", done(7), [] as string[]],
      ["a network error", offline, "done after polling", running(7), ["/api/reports/7"]],
    ])("AC-35/AC-34: %s, then a submit %s: the later list's running report is not watched",
      async (_name, failure, _how, accepted, expected) => {
        const f = serve({
          lists: [failure, ok([running(8), done(7)])],
          polls: { 7: [ok(done(7))], 8: [ok(running(8))] },
          post: () => fakeRes(202, accepted),
        });
        await renderApp();
        await submit();
        await tick(2000);
        await tick(10_000);
        expect(listGets(f)).toHaveLength(2);
        expect(items()).toHaveLength(2); // the later list did load
        expect(polled(f)).toEqual(expected);
        expect(tid("status")).toHaveTextContent("Report ready.");
        expect(button()).toBeEnabled();
      });
  });
});

// ================================================================ AC-36
describe("AC-36 stopping and retrying", () => {
  it("AC-36: logging out while watching a resumed report stops the polling", async () => {
    const f = serve({ lists: [ok([running(7)])], polls: { 7: [ok(running(7))] } });
    await renderApp();
    await tick(2000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
    await click(tid("logout-button"));
    expect(tid("login-tab")).toBeInTheDocument();
    await tick(20_000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
  });

  it("AC-36: logging out before the first poll means no poll at all", async () => {
    const f = serve({ lists: [ok([running(7)])], polls: { 7: [ok(running(7))] } });
    await renderApp();
    expectWatching();
    await click(tid("logout-button"));
    await tick(20_000);
    expect(polled(f)).toEqual([]);
  });

  it("AC-36: an answer arriving after logout does not restart the polling", async () => {
    const answer = deferred();
    const f = serve({ lists: [ok([running(7)])], polls: { 7: [() => answer.promise] } });
    await renderApp();
    await tick(2000);
    await click(tid("logout-button"));
    answer.resolve(fakeRes(200, running(7)));
    await tick(20_000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
    expect(tid("login-tab")).toBeInTheDocument();
  });

  it("AC-36 contract: a first list arriving after logout starts no polling", async () => {
    const list = deferred();
    const f = serve({ lists: [() => list.promise], polls: { 7: [ok(running(7))] } });
    await renderApp();
    await click(tid("logout-button"));
    list.resolve(fakeRes(200, [running(7)]));
    await tick(20_000);
    expect(polled(f)).toEqual([]);
    expect(tid("login-tab")).toBeInTheDocument();
  });

  it("AC-36 contract: leaving the page (unmount) stops the polling", async () => {
    const f = serve({ lists: [ok([running(7)])], polls: { 7: [ok(running(7))] } });
    await renderApp();
    await tick(2000);
    cleanup();
    await tick(20_000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
  });

  it("AC-36 contract: a 401 while watching a resumed report returns to login and stops", async () => {
    const f = serve({
      lists: [ok([running(7)])],
      polls: { 7: [() => fakeRes(401, { error: "Not logged in." })] },
    });
    await renderApp();
    await tick(2000);
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
    await tick(20_000);
    expect(polled(f)).toEqual(["/api/reports/7"]);
  });

  it.each(["resumed", "submitted"])("AC-36: a %s report keeps being polled through failures", async (kind) => {
    const resumed = kind === "resumed";
    const failures: Answer[] = [
      server500, offline, html500, () => fakeRes(404, { error: "Report not found." }),
    ];
    const f = serve({
      lists: resumed ? [ok([running(7)]), ok([done(7)])] : [ok([]), ok([done(7)])],
      polls: { 7: [...failures, ok(done(7))] },
      post: () => fakeRes(202, running(7)),
    });
    await renderApp();
    if (!resumed) await submit();
    for (let i = 1; i <= failures.length; i++) {
      await tick(1999);
      expect(polled(f)).toHaveLength(i - 1);
      await tick(1);
      expect(polled(f)).toEqual(Array(i).fill("/api/reports/7"));
      expectWatching();
      expect(maybe("login-tab")).toBeNull();
      expect(listGets(f)).toHaveLength(1);
    }
    await tick(2000);
    expect(polled(f)).toEqual(Array(failures.length + 1).fill("/api/reports/7"));
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(frameSrc()).toBe("/api/reports/7/html");
    expect(listGets(f)).toHaveLength(2);
  });
});
