/**
 * Admin dashboard, frontend (specs/admin-dashboard.md: AC-6..AC-9, AC-12, AC-13, AC-16 and the
 * Frontend contract, and Clarifications 1 and 2). Dates (AC-17) are in dates.shared.tsx and the dates-*.test.tsx files.
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import {
  ADMIN, callsOf, fakeRes, maybe, OWNER, renderApp, setupFetch, tick, tid,
} from "./helpers";

const GENERIC = "Something went wrong. Please try again.";
const OVERVIEW = /^\/api\/admin\/overview/;
// The spec doesn't say whether "All" sends the default `status=all` or leaves it out.
const ALL_URL = /^\/api\/admin\/overview(\?status=all)?$/;
const FAILED_URL = "/api/admin/overview?status=failed";
const ELLIPSIS = "\u2026";

type Row = {
  id: number; account: "owner" | "admin"; business_name: string | null; email: string;
  status: "done" | "failed" | "running"; error: string | null; review_count: number;
  created_at: string; finished_at: string | null;
};

function row(over: Partial<Row> = {}): Row {
  return {
    id: 1, account: "owner", business_name: "Harbor Lane", email: "harbor@example.com",
    status: "done", error: null, review_count: 3, created_at: "2026-12-23T20:00:00Z",
    finished_at: "2026-12-23T20:01:00Z", ...over,
  };
}

function data(over: {
  month?: string;
  owners?: Partial<Record<"approved" | "pending" | "rejected", number>>;
  reports?: Partial<Record<"done" | "failed" | "running", number>>;
  recent?: Row[];
} = {}) {
  return {
    month: over.month ?? "2026-12",
    owners: { approved: 3, pending: 2, rejected: 1, ...over.owners },
    reports: { done: 4, failed: 5, running: 6, ...over.reports },
    recent: over.recent ?? [row()],
  };
}

// Deliberately not sorted by id, time or name: the page must keep the API's order.
const ROWS: Row[] = [
  row({
    id: 12, business_name: "Basil Corner", email: "basil@example.com", status: "running",
    review_count: 1, created_at: "2026-12-24T00:05:00Z", finished_at: null,
  }),
  row({
    id: 40, account: "admin", business_name: null, email: "admin@example.com", status: "done",
    review_count: 0, created_at: "2026-11-02T17:00:00Z",
  }),
  row({
    id: 7, business_name: "Clove Kitchen", email: "clove@example.com", status: "failed",
    error: "The model reply was cut off.", review_count: 214, created_at: "2026-12-20T03:45:00Z",
  }),
];

const ok = (body: unknown) => () => fakeRes(200, body);

function deferred() {
  let resolve!: (v: unknown) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** Each entry answers one GET of the overview; the last one repeats. */
function adminFetch(answers: Array<(url: string) => any> = [ok(data({ recent: ROWS }))]) {
  let n = 0;
  return setupFetch({
    me: ADMIN,
    route: (url, method) => {
      if (OVERVIEW.test(url) && method === "GET") {
        return answers[Math.min(n++, answers.length - 1)](url);
      }
      if (url.startsWith("/api/admin/requests") && method === "GET") return fakeRes(200, []);
      if (url === "/api/admin/owners" && method === "GET") return fakeRes(200, []);
      return undefined;
    },
  });
}

async function click(id: string) {
  fireEvent.click(tid(id));
  await tick(0);
}

async function open(answers?: Array<(url: string) => any>) {
  const f = adminFetch(answers);
  await renderApp();
  await click("dashboard-link");
  return f;
}

const gets = (f: any) => callsOf(f, "GET", OVERVIEW);
const urls = (f: any): string[] => gets(f).map(([u]: any[]) => u as string);
const squash = (s: string | null) => (s ?? "").replace(/\s+/g, " ").trim();
const items = () => screen.queryAllByTestId("recent-item");
const part = (el: HTMLElement, id: string) => squash(within(el).getByTestId(id).textContent);

const LABELS = {
  "total-pending": () => "Waiting for approval",
  "total-owners": () => "Approved owners",
  "total-done": (m: string) => `Reports made in ${m}`,
  "total-failed": (m: string) => `Failed in ${m}`,
  "total-running": () => "Running now",
};
type Total = keyof typeof LABELS;

function expectTotal(id: Total, value: number, month = "December") {
  const el = tid(id);
  const label = LABELS[id](month);
  expect(el.textContent, id).toContain(label);
  const numbers = el.querySelectorAll("[data-value]");
  expect(numbers, `${id}: one child with data-value`).toHaveLength(1);
  expect(numbers[0].getAttribute("data-value"), id).toBe(String(value));
  expect(numbers[0].textContent!.trim(), id).toBe(String(value));
  // no other number is shown in this total
  expect(el.textContent!.replace(label, "").match(/\d+/g), id).toEqual([String(value)]);
}

function expectTotals(
  t: { pending: number; approved: number; done: number; failed: number; running: number },
  month = "December",
) {
  expectTotal("total-pending", t.pending, month);
  expectTotal("total-owners", t.approved, month);
  expectTotal("total-done", t.done, month);
  expectTotal("total-failed", t.failed, month);
  expectTotal("total-running", t.running, month);
}

const DEFAULTS = { pending: 2, approved: 3, done: 4, failed: 5, running: 6 };

// ================================================================ contract: button and panel
describe("contract: the Dashboard button and panel", () => {
  it("contract: admins see Dashboard before the other two, and nothing is fetched yet", async () => {
    const f = adminFetch();
    await renderApp();
    const link = tid("dashboard-link");
    expect(link.tagName).toBe("BUTTON");
    expect(squash(link.textContent)).toBe("Dashboard");
    for (const other of ["admin-link", "owners-link"]) {
      expect(link.compareDocumentPosition(tid(other)) & Node.DOCUMENT_POSITION_FOLLOWING)
        .toBeTruthy();
    }
    expect(maybe("dashboard-panel")).toBeNull();
    await tick(60_000);
    expect(gets(f)).toHaveLength(0);
  });

  it("contract: an owner never sees Dashboard and never asks for it", async () => {
    const f = setupFetch({ me: OWNER });
    await renderApp();
    expect(tid("generate-button")).toBeInTheDocument();
    expect(maybe("dashboard-link")).toBeNull();
    expect(maybe("dashboard-panel")).toBeNull();
    expect(gets(f)).toHaveLength(0);
  });

  it("contract: heading, buttons and filter state", async () => {
    await open();
    const panel = within(tid("dashboard-panel"));
    expect(panel.getByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    expect(panel.getByRole("heading", { name: "Recent reports" })).toBeInTheDocument();
    expect(panel.getByTestId("back-to-reports")).toBeInTheDocument();
    expect(squash(panel.getByTestId("refresh-dashboard").textContent)).toBe("Refresh");
    const all = panel.getByTestId("show-all");
    const failed = panel.getByTestId("show-failed");
    expect([all.tagName, failed.tagName]).toEqual(["BUTTON", "BUTTON"]);
    expect([squash(all.textContent), squash(failed.textContent)]).toEqual(["All", "Failed only"]);
    expect(all.getAttribute("aria-pressed")).toBe("true");
    expect(failed.getAttribute("aria-pressed")).toBe("false");
    for (const id of ["dashboard-loading", "dashboard-error", "recent-empty"]) {
      expect(maybe(id)).toBeNull();
    }
  });

  it("contract: Loading... before the first answer, with no numbers yet", async () => {
    const d = deferred();
    await open([() => d.promise]);
    expect(squash(tid("dashboard-loading").textContent)).toBe("Loading...");
    expect(tid("dashboard-panel").querySelectorAll("[data-value]")).toHaveLength(0);
    expect(items()).toHaveLength(0);
    expect(maybe("recent-empty")).toBeNull();
    d.resolve(fakeRes(200, data()));
    await tick(0);
    expect(maybe("dashboard-loading")).toBeNull();
    expectTotals(DEFAULTS);
  });

  it("contract: nothing refreshes by itself", async () => {
    const f = await open();
    await tick(60 * 60_000);
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
    await tick(60_000);
    expect(gets(f)).toHaveLength(1);
  });

  it("contract: each opening sends one GET", async () => {
    const f = await open();
    expect(gets(f)).toHaveLength(1);
    await click("back-to-reports");
    expect(gets(f)).toHaveLength(1);
    await click("dashboard-link");
    await tick(5000);
    expect(gets(f)).toHaveLength(2);
  });
});

// ================================================================ AC-6
describe("AC-6 each total shows its own number", () => {
  const distinct = data({
    month: "2026-07",
    owners: { approved: 311, pending: 472, rejected: 599 },
    reports: { done: 733, failed: 839, running: 977 },
    recent: [
      row({
        id: 1009, business_name: "Basil Corner", email: "basil@example.com", status: "failed",
        error: "cut off", review_count: 127, created_at: "2026-07-02T19:00:00Z",
        finished_at: "2026-07-02T19:01:00Z",
      }),
      row({ id: 1013, review_count: 131, created_at: "2026-07-01T19:00:00Z" }),
    ],
  });

  it("AC-6: five different numbers under five labels", async () => {
    await open([ok(distinct)]);
    expectTotals({ pending: 472, approved: 311, done: 733, failed: 839, running: 977 }, "July");
  });

  it("AC-6: the values that aren't displayed appear nowhere", async () => {
    await open([ok(distinct)]);
    const panel = tid("dashboard-panel");
    for (const hidden of ["599", "1009", "1013"]) {
      expect(panel.textContent).not.toContain(hidden);
    }
    expect(items().map((i) => part(i, "recent-reviews"))).toEqual(["127 reviews", "131 reviews"]);
  });

  it.each([
    ["01", "January"], ["02", "February"], ["03", "March"], ["04", "April"], ["05", "May"],
    ["06", "June"], ["07", "July"], ["08", "August"], ["09", "September"], ["10", "October"],
    ["11", "November"], ["12", "December"],
  ])("AC-6: month 2026-%s is %s", async (mm, name) => {
    await open([ok(data({ month: `2026-${mm}` }))]);
    expectTotals(DEFAULTS, name);
  });
});

describe("contract: the failed total stands out when above 0", () => {
  async function failedMarkup(failed: number) {
    await open([ok(data({ reports: { failed } }))]);
    return tid("total-failed").outerHTML.replace(/\d+/g, "N");
  }

  // "never by color alone" can't be judged without a real browser and styles (AC-22).
  it("contract: total-failed is marked differently at 1 than at 0", async () => {
    const zero = await failedMarkup(0);
    document.body.innerHTML = "";
    const one = await failedMarkup(1);
    expect(one).not.toBe(zero);
  });
});

// ================================================================ AC-7
describe("AC-7 recent rows", () => {
  it("AC-7: business, email, status word, Seattle time and review count, in API order", async () => {
    await open();
    expect(items().map((i) => ({
      business: part(i, "recent-business"),
      email: part(i, "recent-email"),
      status: part(i, "recent-status"),
      created: part(i, "recent-created"),
      reviews: part(i, "recent-reviews"),
    }))).toEqual([
      {
        business: "Basil Corner", email: "basil@example.com", status: "Running",
        created: "Dec 23, 4:05 PM", reviews: "1 review",
      },
      {
        business: "Admin", email: "admin@example.com", status: "Finished",
        created: "Nov 2, 9:00 AM", reviews: "0 reviews",
      },
      {
        business: "Clove Kitchen", email: "clove@example.com", status: "Failed",
        created: "Dec 19, 7:45 PM", reviews: "214 reviews",
      },
    ]);
  });

  it("AC-7: only the failed row has a reason", async () => {
    await open();
    const [running, done, failed] = items();
    expect(within(running).queryByTestId("recent-error")).toBeNull();
    expect(within(done).queryByTestId("recent-error")).toBeNull();
    expect(part(failed, "recent-error")).toBe("The model reply was cut off.");
    expect(screen.queryByTestId("show-error")).toBeNull();
  });

  it("AC-7: all 20 rows are shown, in the order given", async () => {
    const twenty = Array.from({ length: 20 }, (_, i) =>
      row({ id: ((i * 7) % 20) + 1, business_name: `Diner ${(i * 7) % 20}` }));
    await open([ok(data({ recent: twenty }))]);
    expect(items().map((i) => part(i, "recent-business")))
      .toEqual(twenty.map((r) => r.business_name));
  });

  it("contract: a report can't be opened from here", async () => {
    const f = await open();
    expect(tid("dashboard-panel").querySelectorAll("a, iframe")).toHaveLength(0);
    for (const item of items()) {
      expect(item.querySelectorAll("button")).toHaveLength(0);
      fireEvent.click(item);
      fireEvent.click(within(item).getByTestId("recent-business"));
    }
    await tick(0);
    expect(callsOf(f, "GET", /^\/api\/reports\/\d+/)).toHaveLength(0);
    expect(maybe("report-frame")).toBeNull();
    expect(tid("dashboard-panel")).toBeInTheDocument();
  });
});

// ================================================================ AC-8
describe("AC-8 refresh and filter", () => {
  const first = data({ recent: [row({ business_name: "First Answer" })] });
  const second = data({
    owners: { approved: 13, pending: 12, rejected: 11 },
    reports: { done: 14, failed: 15, running: 16 },
    recent: [row({ business_name: "Second Answer" })],
  });
  const onlyFailed = data({
    recent: [row({ business_name: "Failed Answer", status: "failed", error: "cut off" })],
  });
  const names = () => items().map((i) => part(i, "recent-business"));

  it("AC-8: opening sends one GET for all reports", async () => {
    const f = await open([ok(first)]);
    expect(urls(f)).toHaveLength(1);
    expect(urls(f)[0]).toMatch(ALL_URL);
  });

  it("AC-8: Refresh sends one GET and replaces totals and rows", async () => {
    const f = await open([ok(first), ok(second)]);
    await click("refresh-dashboard");
    await tick(5000);
    expect(urls(f)).toHaveLength(2);
    expect(urls(f)[1]).toMatch(ALL_URL);
    expect(names()).toEqual(["Second Answer"]);
    expectTotals({ pending: 12, approved: 13, done: 14, failed: 15, running: 16 });
  });

  it("AC-8: each filter button sends one GET, replaces the rows and keeps the totals", async () => {
    const f = await open([ok(first), ok(onlyFailed), ok(first)]);
    await click("show-failed");
    await tick(5000);
    expect(urls(f).slice(1)).toEqual([FAILED_URL]);
    expect(names()).toEqual(["Failed Answer"]);
    expect(tid("show-failed").getAttribute("aria-pressed")).toBe("true");
    expect(tid("show-all").getAttribute("aria-pressed")).toBe("false");
    expectTotals(DEFAULTS);

    await click("show-all");
    await tick(5000);
    expect(urls(f)).toHaveLength(3);
    expect(urls(f)[2]).toMatch(ALL_URL);
    expect(names()).toEqual(["First Answer"]);
    expect(tid("show-all").getAttribute("aria-pressed")).toBe("true");
    expect(tid("show-failed").getAttribute("aria-pressed")).toBe("false");
    expectTotals(DEFAULTS);
  });

  it("AC-8: Refresh keeps the filter", async () => {
    const f = await open([ok(first), ok(onlyFailed), ok(onlyFailed)]);
    await click("show-failed");
    await click("refresh-dashboard");
    expect(urls(f).slice(1)).toEqual([FAILED_URL, FAILED_URL]);
    expect(tid("show-failed").getAttribute("aria-pressed")).toBe("true");
  });

  it("contract: an empty list says No reports yet.", async () => {
    await open([ok(data({ recent: [] }))]);
    expect(squash(tid("recent-empty").textContent)).toBe("No reports yet.");
    expect(items()).toHaveLength(0);
  });

  it("contract: with the filter on, an empty list says No failed reports.", async () => {
    await open([ok(first), ok(data({ recent: [] })), ok(first)]);
    await click("show-failed");
    expect(squash(tid("recent-empty").textContent)).toBe("No failed reports.");
    expect(items()).toHaveLength(0);
    await click("show-all");
    expect(maybe("recent-empty")).toBeNull();
    expect(items()).toHaveLength(1);
  });
});

// ================================================================ Clarification 2
describe("Clarification 2: recent-empty follows the last answer shown", () => {
  const empty = data({ recent: [] });
  const rows = data({ recent: [row({ business_name: "Later Answer", status: "failed", error: "cut off" })] });
  const text = () => squash(tid("recent-empty").textContent);

  const DIRECTIONS = [
    {
      from: "Failed only", to: "All", button: "show-all",
      before: "No failed reports.", after: "No reports yet.",
      // open on a list with a row, then filter down to nothing
      setup: [ok(rows), ok(empty)], clicks: ["show-failed"],
    },
    {
      from: "All", to: "Failed only", button: "show-failed",
      before: "No reports yet.", after: "No failed reports.",
      setup: [ok(empty)], clicks: [],
    },
  ];

  async function openEmpty(dir: (typeof DIRECTIONS)[number], next: Array<(url: string) => any>) {
    const f = await open([...dir.setup, ...next]);
    for (const id of dir.clicks) await click(id);
    expect(text()).toBe(dir.before);
    return f;
  }

  describe.each(DIRECTIONS)("empty $from list, then $to", (dir) => {
    it("Clarification 2: the text stays while pending and changes on an empty answer", async () => {
      const d = deferred();
      const f = await openEmpty(dir, [() => d.promise]);
      const sent = gets(f).length;
      await click(dir.button);
      expect(gets(f)).toHaveLength(sent + 1);
      expect(text()).toBe(dir.before);
      await tick(60_000);
      expect(text()).toBe(dir.before);
      expect(items()).toHaveLength(0);

      d.resolve(fakeRes(200, empty));
      await tick(0);
      expect(text()).toBe(dir.after);
    });

    it("Clarification 2: a pending answer with rows replaces the text with the rows", async () => {
      const d = deferred();
      await openEmpty(dir, [() => d.promise]);
      await click(dir.button);
      expect(text()).toBe(dir.before);
      d.resolve(fakeRes(200, rows));
      await tick(0);
      expect(maybe("recent-empty")).toBeNull();
      expect(items().map((i) => part(i, "recent-business"))).toEqual(["Later Answer"]);
    });

    it.each([
      ["a 500", () => fakeRes(500, { error: "Database is locked." }), "Database is locked."],
      ["a network error", () => Promise.reject(new TypeError("offline")), GENERIC],
    ])("Clarification 2: the text stays after %s, and changes once a request succeeds", async (_n, answer, message) => {
      await openEmpty(dir, [answer as () => any, ok(empty)]);
      await click(dir.button);
      expect(squash(tid("dashboard-error").textContent)).toBe(message);
      expect(text()).toBe(dir.before);
      expect(items()).toHaveLength(0);

      await click(dir.button);
      expect(maybe("dashboard-error")).toBeNull();
      expect(text()).toBe(dir.after);
    });
  });
});

// ================================================================ AC-9
describe("AC-9 Review and switching views", () => {
  it("AC-9: Review is inside total-pending and opens the approval panel", async () => {
    const f = await open([ok(data({ owners: { pending: 1 } }))]);
    const review = within(tid("total-pending")).getByTestId("review-requests");
    expect(review.tagName).toBe("BUTTON");
    expect(squash(review.textContent)).toBe("Review");
    await click("review-requests");
    expect(tid("admin-panel")).toBeInTheDocument();
    expect(maybe("dashboard-panel")).toBeNull();
    expect(callsOf(f, "GET", /^\/api\/admin\/requests/)).toHaveLength(1);
  });

  it("AC-9: no Review when nobody is waiting", async () => {
    await open([ok(data({ owners: { pending: 0 } }))]);
    expectTotal("total-pending", 0);
    expect(maybe("review-requests")).toBeNull();
  });

  type View = "report" | "admin" | "owners" | "dashboard";
  function expectOnly(view: View) {
    expect({
      report: maybe("generate-button") !== null,
      admin: maybe("admin-panel") !== null,
      owners: maybe("owners-panel") !== null,
      dashboard: maybe("dashboard-panel") !== null,
    }).toEqual({
      report: view === "report", admin: view === "admin",
      owners: view === "owners", dashboard: view === "dashboard",
    });
  }

  it("AC-9: every switch between the four views shows exactly one", async () => {
    adminFetch();
    await renderApp();
    expectOnly("report");
    const steps: Array<[string, View]> = [
      ["dashboard-link", "dashboard"], ["admin-link", "admin"], ["dashboard-link", "dashboard"],
      ["owners-link", "owners"], ["dashboard-link", "dashboard"], ["back-to-reports", "report"],
      ["admin-link", "admin"], ["owners-link", "owners"], ["admin-link", "admin"],
      ["back-to-reports", "report"], ["owners-link", "owners"], ["back-to-reports", "report"],
      ["dashboard-link", "dashboard"], ["review-requests", "admin"],
      ["back-to-reports", "report"],
    ];
    for (const [button, view] of steps) {
      await click(button);
      expectOnly(view);
      for (const link of ["dashboard-link", "admin-link", "owners-link"]) {
        expect(tid(link)).toBeInTheDocument();
      }
    }
  });
});

// ================================================================ AC-12
describe("AC-12 failures and late answers", () => {
  const good = data({ recent: [row({ business_name: "Good Answer" })] });
  const newer = data({
    owners: { approved: 23, pending: 22 }, reports: { done: 24, failed: 25, running: 26 },
    recent: [row({ business_name: "Newer Answer" })],
  });
  const older = data({
    owners: { approved: 33, pending: 32 }, reports: { done: 34, failed: 35, running: 36 },
    recent: [row({ business_name: "Older Answer" })],
  });
  const NEWER = { pending: 22, approved: 23, done: 24, failed: 25, running: 26 };
  const names = () => items().map((i) => part(i, "recent-business"));
  const updated = () => squash(tid("dashboard-updated").textContent);

  async function openAt(now: string, answers: Array<(url: string) => any>) {
    const f = adminFetch(answers);
    await renderApp();
    vi.setSystemTime(new Date(now));
    await click("dashboard-link");
    return f;
  }

  it.each([
    ["a 500 with a text", () => fakeRes(500, { error: "Database is locked." }), "Database is locked."],
    ["a 403", () => fakeRes(403, { error: "Admin access required." }), "Admin access required."],
    ["a 500 without a text", () => fakeRes(500, {}), GENERIC],
    ["an HTML 500", () => fakeRes(500, "<html>boom</html>", { raw: true }), GENERIC],
    ["an HTML 200", () => fakeRes(200, "<html>hi</html>", { raw: true }), GENERIC],
    ["a network failure", () => Promise.reject(new TypeError("offline")), GENERIC],
  ])("AC-12: %s on refresh keeps the old numbers and old time", async (_n, answer, message) => {
    await openAt("2026-12-24T00:05:00Z", [ok(good), answer as () => any, ok(newer)]);
    expect(updated()).toBe("Updated 4:05 PM");
    vi.setSystemTime(new Date("2026-12-24T00:20:00Z"));
    await click("refresh-dashboard");
    expect(squash(tid("dashboard-error").textContent)).toBe(message);
    expectTotals(DEFAULTS);
    expect(names()).toEqual(["Good Answer"]);
    expect(updated()).toBe("Updated 4:05 PM");

    vi.setSystemTime(new Date("2026-12-24T00:31:00Z"));
    await click("refresh-dashboard");
    expect(maybe("dashboard-error")).toBeNull();
    expectTotals(NEWER);
    expect(updated()).toBe("Updated 4:31 PM");
  });

  it("AC-12: a failed first load shows the error and no made-up numbers", async () => {
    await open([() => fakeRes(500, { error: "Database is locked." })]);
    expect(squash(tid("dashboard-error").textContent)).toBe("Database is locked.");
    expect(maybe("dashboard-loading")).toBeNull();
    expect(tid("dashboard-panel").querySelectorAll("[data-value]")).toHaveLength(0);
    expect(items()).toHaveLength(0);
    expect(maybe("recent-empty")).toBeNull();
  });

  it("AC-12: an older filter answer arriving last is ignored", async () => {
    const a = deferred();
    const b = deferred();
    await open([ok(good), () => a.promise, () => b.promise]);
    await click("show-failed");
    await click("show-all");
    b.resolve(fakeRes(200, newer));
    await tick(0);
    a.resolve(fakeRes(200, older));
    await tick(0);
    expect(names()).toEqual(["Newer Answer"]);
    expectTotals(NEWER);
    expect(tid("show-all").getAttribute("aria-pressed")).toBe("true");
  });

  it("AC-12: an older refresh answer arriving last doesn't undo the filter", async () => {
    const a = deferred();
    const b = deferred();
    const f = await open([ok(good), () => a.promise, () => b.promise]);
    await click("refresh-dashboard");
    await click("show-failed");
    expect(gets(f)).toHaveLength(3);
    b.resolve(fakeRes(200, newer));
    await tick(0);
    a.resolve(fakeRes(200, older));
    await tick(0);
    expect(names()).toEqual(["Newer Answer"]);
    expectTotals(NEWER);
  });

  it("AC-12: an older answer arriving first doesn't win either", async () => {
    const a = deferred();
    const b = deferred();
    await open([ok(good), () => a.promise, () => b.promise]);
    await click("show-failed");
    await click("show-all");
    a.resolve(fakeRes(200, older));
    await tick(0);
    expect(names()).not.toEqual(["Older Answer"]);
    b.resolve(fakeRes(200, newer));
    await tick(0);
    expect(names()).toEqual(["Newer Answer"]);
  });

  it.each([
    ["a 500", (d: ReturnType<typeof deferred>) => d.resolve(fakeRes(500, { error: "Late boom" }))],
    ["a network failure", (d: ReturnType<typeof deferred>) => d.reject(new TypeError("offline"))],
  ])("AC-12: an older request ending in %s shows no error", async (_n, finish) => {
    const a = deferred();
    await open([ok(good), () => a.promise, ok(newer)]);
    await click("show-failed");
    await click("show-all");
    finish(a);
    await tick(0);
    expect(maybe("dashboard-error")).toBeNull();
    expect(names()).toEqual(["Newer Answer"]);
  });

  it("AC-12: an answer from an earlier opening doesn't replace the newer one", async () => {
    const a = deferred();
    await open([() => a.promise, ok(newer)]);
    await click("back-to-reports");
    await click("dashboard-link");
    a.resolve(fakeRes(200, older));
    await tick(0);
    expect(names()).toEqual(["Newer Answer"]);
    expectTotals(NEWER);
  });

  it("AC-12: a 401 on the first load shows the login screen", async () => {
    await open([() => fakeRes(401, { error: "Not logged in." })]);
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("dashboard-panel")).toBeNull();
    expect(maybe("dashboard-link")).toBeNull();
  });

  it.each(["refresh-dashboard", "show-failed"])("AC-12: a 401 after %s shows the login screen", async (button) => {
    await open([ok(good), () => fakeRes(401, { error: "Not logged in." })]);
    await click(button);
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("dashboard-panel")).toBeNull();
  });
});

// ================================================================ AC-13
describe("AC-13 nothing yet", () => {
  it("AC-13: all zeros, No reports yet., and no error", async () => {
    await open([ok(data({
      owners: { approved: 0, pending: 0, rejected: 0 },
      reports: { done: 0, failed: 0, running: 0 },
      recent: [],
    }))]);
    expectTotals({ pending: 0, approved: 0, done: 0, failed: 0, running: 0 });
    expect(squash(tid("recent-empty").textContent)).toBe("No reports yet.");
    expect(items()).toHaveLength(0);
    expect(maybe("dashboard-error")).toBeNull();
    expect(maybe("dashboard-loading")).toBeNull();
    expect(maybe("review-requests")).toBeNull();
  });
});

// ================================================================ AC-16
describe("AC-16 long reasons and markup", () => {
  const failed = (error: string, over: Partial<Row> = {}) =>
    row({ status: "failed", error, ...over });
  // every position is distinguishable, and there are no spaces to be trimmed
  const reason = (length: number) =>
    Array.from({ length }, (_, i) => "abcdefghijklmnopqrstuvwxyz0123456789"[(i * 7) % 36]).join("");
  const shown = (i = 0) => within(items()[i]).getByTestId("recent-error").textContent!.trim();

  it.each([1, 199, 200])("AC-16: %i characters are shown whole, with no button", async (n) => {
    await open([ok(data({ recent: [failed(reason(n))] }))]);
    expect(shown()).toBe(reason(n));
    expect(maybe("show-error")).toBeNull();
  });

  it.each([201, 1000])("AC-16: %i characters are cut at 200 until Show all", async (n) => {
    const f = await open([ok(data({ recent: [failed(reason(n))] }))]);
    expect(shown()).toBe(reason(200) + ELLIPSIS);
    expect(items()[0].textContent).not.toContain(reason(201));
    const button = within(items()[0]).getByTestId("show-error");
    expect(button.tagName).toBe("BUTTON");
    expect(squash(button.textContent)).toBe("Show all");
    await click("show-error");
    expect(shown()).toBe(reason(n));
    expect(gets(f)).toHaveLength(1);
  });

  it("AC-16: Show all opens only its own row", async () => {
    const a = reason(201);
    const b = "Z" + reason(300);
    await open([ok(data({ recent: [failed(a, { id: 2 }), failed(b, { id: 1 })] }))]);
    fireEvent.click(within(items()[1]).getByTestId("show-error"));
    await tick(0);
    expect(shown(0)).toBe(a.slice(0, 200) + ELLIPSIS);
    expect(shown(1)).toBe(b);
  });

  it("AC-16: markup in a reason, name or email is shown as plain text", async () => {
    const script = "<script>window.hacked = 1</script>";
    const img = '<img src="x" onerror="window.hacked = 1"> &amp; <b>bold</b>';
    await open([ok(data({
      recent: [failed(script, { business_name: img, email: "<i>a</i>@example.com" })],
    }))]);
    expect(shown()).toBe(script);
    expect(part(items()[0], "recent-business")).toBe(img);
    expect(part(items()[0], "recent-email")).toBe("<i>a</i>@example.com");
    expect(tid("dashboard-panel").querySelector("script, img[src='x'], b, i")).toBeNull();
    expect((window as any).hacked).toBeUndefined();
  });

  it("AC-16: a long reason with markup stays plain text when opened", async () => {
    const long = "<script>x</script>".repeat(20);
    await open([ok(data({ recent: [failed(long)] }))]);
    expect(shown()).toBe(long.slice(0, 200) + ELLIPSIS);
    await click("show-error");
    expect(shown()).toBe(long);
    expect(tid("dashboard-panel").querySelector("script")).toBeNull();
  });
});

// ================================================================ Clarification 1
describe("Clarification 1: 200 means code points, so emoji are never cut in half", () => {
  // every emoji is outside the basic plane: one code point, two UTF-16 units
  const emoji = (length: number) =>
    Array.from({ length }, (_, i) => String.fromCodePoint(0x1f300 + ((i * 7) % 200)));
  const failed = (error: string) => row({ status: "failed", error });
  const shown = () => within(items()[0]).getByTestId("recent-error").textContent!.trim();
  // with the u flag a surrogate pair is one character, so this matches only a lone half
  const expectNoHalfCharacter = () =>
    expect(tid("dashboard-panel").textContent).not.toMatch(/\p{Surrogate}/u);

  async function expectWhole(reason: string) {
    await open([ok(data({ recent: [failed(reason)] }))]);
    expect(shown()).toBe(reason);
    expect(maybe("show-error")).toBeNull();
    expectNoHalfCharacter();
  }

  async function expectCut(reason: string, first200: string) {
    await open([ok(data({ recent: [failed(reason)] }))]);
    expect(shown()).toBe(first200 + ELLIPSIS);
    expectNoHalfCharacter();
    expect(squash(within(items()[0]).getByTestId("show-error").textContent)).toBe("Show all");
    await click("show-error");
    expect(shown()).toBe(reason);
    expectNoHalfCharacter();
  }

  it("Clarification 1: exactly 200 emoji are shown whole, with no button", async () => {
    await expectWhole(emoji(200).join(""));
  });

  it("Clarification 1: 201 emoji are cut to the first 200 until Show all", async () => {
    const all = emoji(201);
    await expectCut(all.join(""), all.slice(0, 200).join(""));
  });

  it("Clarification 1: 199 letters and an emoji are 200 characters, shown whole", async () => {
    await expectWhole("a".repeat(199) + "\u{1F600}");
  });

  it("Clarification 1: an emoji as the 200th character is kept whole when cut", async () => {
    const first200 = "a".repeat(199) + "\u{1F600}";
    await expectCut(first200 + "tail", first200);
  });

  it("Clarification 1: an emoji as the 201st character is left out whole", async () => {
    const first200 = "a".repeat(200);
    await expectCut(first200 + "\u{1F600}", first200);
  });
});
