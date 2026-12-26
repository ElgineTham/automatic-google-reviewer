/** Admin owners list, frontend (specs/admin-owners-list.md: AC-4, AC-5, AC-8, AC-10, AC-11, AC-14). */
import { describe, expect, it } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import {
  ADMIN, callsOf, fakeRes, maybe, OWNER, renderApp, setupFetch, tick, tid,
} from "./helpers";
import { body, state } from "./dashboard.server";

const GENERIC = "Something went wrong. Please try again.";
const OWNERS_URL = /^\/api\/admin\/owners/;

function ownerObj(over: Record<string, unknown> = {}) {
  return {
    id: 21,
    email: "first@example.com",
    business_name: "First Bistro",
    business_address: "1 First St, Seattle, WA",
    status: "approved",
    reason: null,
    created_at: "2026-12-10T12:30:00Z",
    report_count: 2,
    last_report_at: "2026-12-15T12:00:00Z",
    month_count: 0,
    report_limit: 5,
    ...over,
  };
}

// Deliberately not sorted by id, name or date: the page must keep the API's order.
const THREE = [
  ownerObj(),
  ownerObj({
    id: 35, email: "wait@example.com", business_name: "Waiting Wok",
    business_address: "2 Second Ave, Bellevue, WA", status: "pending",
    created_at: "2026-12-12T12:00:00Z", report_count: 0, last_report_at: null,
  }),
  ownerObj({
    id: 28, email: "no@example.com", business_name: "Rejected Ramen",
    business_address: "3 Third Rd, Tacoma, WA", status: "rejected", reason: "Not a restaurant",
    created_at: "2026-11-02T12:00:00Z", report_count: 1,
    last_report_at: "2026-11-20T12:00:00Z",
  }),
];

/** Each entry answers one GET /api/admin/owners; the last one repeats. */
function adminFetch(answers: Array<() => any> = [() => fakeRes(200, THREE)]) {
  let n = 0;
  return setupFetch({
    me: ADMIN,
    route: (url, method) => {
      if (url === "/api/admin/owners" && method === "GET") {
        return answers[Math.min(n++, answers.length - 1)]();
      }
      if (url === "/api/admin/dashboard" && method === "GET") return fakeRes(200, body(state()));
      return undefined;
    },
  });
}

const list = (rows: unknown) => () => fakeRes(200, rows);

function deferred() {
  let resolve!: (v: unknown) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function click(id: string) {
  fireEvent.click(tid(id));
  await tick(0);
}

const open = () => click("owners-link");
const gets = (f: any) => callsOf(f, "GET", OWNERS_URL);
const items = () => screen.queryAllByTestId("owner-item");

function text(el: HTMLElement, id: string) {
  return within(el).getByTestId(id).textContent!.trim();
}

function row(el: HTMLElement) {
  return {
    business: text(el, "owner-business"),
    address: text(el, "owner-address"),
    email: text(el, "owner-email"),
    status: text(el, "owner-status"),
    signedUp: text(el, "owner-signed-up"),
    reports: text(el, "owner-reports"),
    last: text(el, "owner-last-report"),
  };
}

function expectOnly(view: "report" | "dashboard" | "owners") {
  expect({
    report: maybe("generate-button") !== null,
    dashboard: maybe("dashboard-panel") !== null,
    owners: maybe("owners-panel") !== null,
  }).toEqual({ report: view === "report", dashboard: view === "dashboard", owners: view === "owners" });
}

function expectNoList() {
  expect(items()).toHaveLength(0);
  expect(maybe("owners-summary")).toBeNull();
  expect(maybe("owners-empty")).toBeNull();
}

describe("AC-4 owners list", () => {
  it("AC-4: an admin sees the menu and no owners are fetched until Owners is clicked", async () => {
    const f = adminFetch();
    await renderApp();
    expect(tid("dashboard-link")).toHaveTextContent("Dashboard");
    expect(maybe("admin-link")).toBeNull();
    expect(tid("owners-link").textContent!.trim()).toBe("Owners");
    expect(tid("owners-link").tagName).toBe("BUTTON");
    expect(gets(f)).toHaveLength(0);
    expectOnly("dashboard");
  });

  it("AC-4: Owners makes exactly one GET with no parameters and shows heading and summary", async () => {
    const f = adminFetch();
    await renderApp();
    await open();
    await tick(5000);
    expect(gets(f)).toHaveLength(1);
    expect(gets(f)[0][0]).toBe("/api/admin/owners");
    const panel = tid("owners-panel");
    expect(within(panel).getByRole("heading", { name: "Owners" })).toBeInTheDocument();
    expect(maybe("back-to-reports")).toBeNull();
    expect(text(panel, "owners-summary")).toBe("3 owners: 1 approved, 1 waiting, 1 rejected");
    expect(maybe("owners-loading")).toBeNull();
    expect(maybe("owners-empty")).toBeNull();
    expect(maybe("owners-error")).toBeNull();
  });

  it("AC-4: rows are in API order with the right words, dates and counts", async () => {
    adminFetch();
    await renderApp();
    await open();
    expect(items().map(row)).toEqual([
      {
        business: "First Bistro", address: "1 First St, Seattle, WA", email: "first@example.com",
        status: "Approved", signedUp: "2026-12-10", reports: "2 reports", last: "2026-12-15",
      },
      {
        business: "Waiting Wok", address: "2 Second Ave, Bellevue, WA", email: "wait@example.com",
        status: "Waiting", signedUp: "2026-12-12", reports: "No reports", last: "Never",
      },
      {
        business: "Rejected Ramen", address: "3 Third Rd, Tacoma, WA", email: "no@example.com",
        status: "Rejected", signedUp: "2026-11-02", reports: "1 report", last: "2026-11-20",
      },
    ]);
  });

  it("AC-4: only a rejected owner has owner-reason, with the reason", async () => {
    adminFetch();
    await renderApp();
    await open();
    const [approved, waiting, rejected] = items();
    expect(within(approved).queryByTestId("owner-reason")).toBeNull();
    expect(within(waiting).queryByTestId("owner-reason")).toBeNull();
    expect(within(rejected).getByTestId("owner-reason")).toHaveTextContent("Not a restaurant");
  });

  it.each([
    [["approved"], "1 owner: 1 approved, 0 waiting, 0 rejected"],
    [["pending", "pending"], "2 owners: 0 approved, 2 waiting, 0 rejected"],
    [
      ["approved", "approved", "approved", "rejected", "rejected", "pending"],
      "6 owners: 3 approved, 1 waiting, 2 rejected",
    ],
  ])("AC-4: summary for %j", async (statuses, expected) => {
    const rows = (statuses as string[]).map((status, i) =>
      ownerObj({ id: i + 1, email: `o${i}@example.com`, status, reason: status === "rejected" ? "r" : null }));
    adminFetch([list(rows)]);
    await renderApp();
    await open();
    expect(tid("owners-summary").textContent!.trim()).toBe(expected);
  });

  it("AC-4: the table has the column headings", async () => {
    adminFetch();
    await renderApp();
    await open();
    const copy = tid("owners-panel").cloneNode(true) as HTMLElement;
    copy.querySelectorAll('[data-testid="owner-item"], [data-testid="owners-summary"], h1, h2, h3')
      .forEach((n) => n.remove());
    for (const heading of ["Business", "Email", "Status", "Signed up", "Reports", "Last report"]) {
      expect(copy.textContent).toContain(heading);
    }
  });

  it("AC-4: closing and reopening makes a second GET and shows the fresh data", async () => {
    const f = adminFetch([list(THREE), list([ownerObj({ business_name: "Renamed Bistro" })])]);
    await renderApp();
    await open();
    await click("reports-link");
    expect(gets(f)).toHaveLength(1);
    await open();
    expect(gets(f)).toHaveLength(2);
    expect(items()).toHaveLength(1);
    expect(text(items()[0], "owner-business")).toBe("Renamed Bistro");
    expect(tid("owners-summary").textContent!.trim()).toBe("1 owner: 1 approved, 0 waiting, 0 rejected");
  });

  it("AC-4: before data arrives only Loading... is shown", async () => {
    const d = deferred();
    adminFetch([() => d.promise]);
    await renderApp();
    await open();
    expect(tid("owners-loading").textContent!.trim()).toBe("Loading...");
    expectNoList();
    expect(maybe("owners-error")).toBeNull();
    d.resolve(fakeRes(200, THREE));
    await tick(0);
    expect(maybe("owners-loading")).toBeNull();
    expect(items()).toHaveLength(3);
  });

  it("AC-4: reopening shows loading again, not the old rows", async () => {
    const d = deferred();
    adminFetch([list(THREE), () => d.promise]);
    await renderApp();
    await open();
    await click("reports-link");
    await open();
    expect(tid("owners-loading")).toBeInTheDocument();
    expectNoList();
  });
});

describe("AC-5 switching views", () => {
  it("AC-5: exactly one view after every switch, one GET per opening", async () => {
    const f = adminFetch();
    await renderApp();
    expectOnly("dashboard");
    const steps: Array<[string, "report" | "dashboard" | "owners", number]> = [
      ["owners-link", "owners", 1],
      ["dashboard-link", "dashboard", 1],
      ["owners-link", "owners", 2],
      ["reports-link", "report", 2],
      ["dashboard-link", "dashboard", 2],
      ["reports-link", "report", 2],
      ["owners-link", "owners", 3],
      ["dashboard-link", "dashboard", 3],
      ["reports-link", "report", 3],
    ];
    for (const [button, view, count] of steps) {
      await click(button);
      expectOnly(view);
      expect(gets(f)).toHaveLength(count);
      expect(tid("owners-link")).toBeInTheDocument();
      expect(tid("dashboard-link")).toBeInTheDocument();
    }
    // one on landing and one per click on Dashboard
    expect(callsOf(f, "GET", "/api/admin/dashboard")).toHaveLength(4);
  });

  it("AC-5: switching away while still loading shows only the other view", async () => {
    adminFetch([() => deferred().promise]);
    await renderApp();
    await open();
    await click("dashboard-link");
    expectOnly("dashboard");
    expect(maybe("owners-loading")).toBeNull();
  });

  const late: Array<[string, (d: ReturnType<typeof deferred>) => void]> = [
    ["a list", (d) => d.resolve(fakeRes(200, THREE))],
    ["a 500", (d) => d.resolve(fakeRes(500, { error: "Late boom" }))],
    ["a 401", (d) => d.resolve(fakeRes(401, { error: "Not logged in." }))],
    ["a network failure", (d) => d.reject(new TypeError("offline"))],
  ];

  describe.each(["reports-link", "dashboard-link"])("closed with %s", (button) => {
    it.each(late)("AC-5: %s arriving after the panel is closed changes nothing", async (_n, answer) => {
      const d = deferred();
      adminFetch([() => d.promise]);
      await renderApp();
      await open();
      await click(button);
      const before = document.body.innerHTML;
      answer(d);
      await tick(0);
      expect(document.body.innerHTML).toBe(before);
      expectOnly(button === "dashboard-link" ? "dashboard" : "report");
      expect(maybe("login-tab")).toBeNull();
    });
  });

  it("AC-5: a stale answer from an earlier opening does not replace the newer data", async () => {
    const first = deferred();
    adminFetch([() => first.promise, list([THREE[1]])]);
    await renderApp();
    await open();
    await click("reports-link");
    await open();
    expect(items()).toHaveLength(1);
    first.resolve(fakeRes(200, THREE));
    await tick(0);
    expect(items()).toHaveLength(1);
    expect(text(items()[0], "owner-business")).toBe("Waiting Wok");
  });
});

describe("AC-8 errors", () => {
  it.each([
    ["a 500 with an error text", () => fakeRes(500, { error: "Database is locked." }), "Database is locked."],
    ["a 403", () => fakeRes(403, { error: "Admin access required." }), "Admin access required."],
    ["a 500 without an error text", () => fakeRes(500, {}), GENERIC],
    ["a 500 with an HTML body", () => fakeRes(500, "<html>boom</html>", { raw: true }), GENERIC],
    ["a network failure", () => Promise.reject(new TypeError("offline")), GENERIC],
    ["a 200 object instead of a list", () => fakeRes(200, { owners: [] }), GENERIC],
    ["a 200 null", () => fakeRes(200, null), GENERIC],
    ["a 200 HTML page", () => fakeRes(200, "<html>hi</html>", { raw: true }), GENERIC],
  ])("AC-8: %s shows the right message", async (_name, answer, message) => {
    adminFetch([answer as () => any]);
    await renderApp();
    await open();
    expect(tid("owners-error").textContent!.trim()).toBe(message);
    expectOnly("owners");
    expect(maybe("owners-loading")).toBeNull();
    expectNoList();
    expect(maybe("login-tab")).toBeNull();
  });

  it("AC-8: reopening after an error fetches again and clears the error", async () => {
    const f = adminFetch([() => fakeRes(500, { error: "Once" }), list(THREE)]);
    await renderApp();
    await open();
    await click("reports-link");
    await open();
    expect(gets(f)).toHaveLength(2);
    expect(maybe("owners-error")).toBeNull();
    expect(items()).toHaveLength(3);
  });

  it("AC-8: a 401 shows the login screen", async () => {
    adminFetch([() => fakeRes(401, { error: "Not logged in." })]);
    await renderApp();
    await open();
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("owners-panel")).toBeNull();
    expect(maybe("owners-link")).toBeNull();
    expect(maybe("generate-button")).toBeNull();
  });

  it("AC-8: an owner's page has no owners-link and never asks for the list", async () => {
    const f = setupFetch({ me: OWNER });
    await renderApp();
    expect(tid("generate-button")).toBeInTheDocument();
    expect(maybe("owners-link")).toBeNull();
    expect(maybe("owners-panel")).toBeNull();
    expect(gets(f)).toHaveLength(0);
  });
});

describe("AC-10 no owners", () => {
  it("AC-10: an empty list shows owners-empty and no summary", async () => {
    adminFetch([list([])]);
    await renderApp();
    await open();
    expect(tid("owners-empty").textContent!.trim()).toBe("No owners yet.");
    expect(maybe("owners-summary")).toBeNull();
    expect(items()).toHaveLength(0);
    expect(maybe("owners-loading")).toBeNull();
    expect(maybe("owners-error")).toBeNull();
  });
});

describe("AC-11 report counts", () => {
  it.each([
    [0, null, "No reports", "Never"],
    [1, "2026-12-01T12:00:00Z", "1 report", "2026-12-01"],
    [2, "2026-12-02T12:00:00Z", "2 reports", "2026-12-02"],
    [11, "2026-12-03T12:00:00Z", "11 reports", "2026-12-03"],
    [21, "2026-12-04T12:00:00Z", "21 reports", "2026-12-04"],
  ])("AC-11: a count of %i", async (report_count, last_report_at, reports, last) => {
    adminFetch([list([ownerObj({ report_count, last_report_at })])]);
    await renderApp();
    await open();
    expect(text(items()[0], "owner-reports")).toBe(reports);
    expect(text(items()[0], "owner-last-report")).toBe(last);
  });
});

describe("AC-14 plain text", () => {
  it("AC-14: markup in every field is shown literally", async () => {
    const name = '<b>x</b> & "Phở"';
    const address = "<i>5</i> Lê Lợi &amp; Co";
    const reason = '<img src="x" onerror="alert(1)">';
    adminFetch([list([ownerObj({
      business_name: name, business_address: address, status: "rejected", reason,
      email: "<u>a</u>@example.com",
    })])]);
    await renderApp();
    await open();
    const item = items()[0];
    expect(text(item, "owner-business")).toBe(name);
    expect(text(item, "owner-address")).toBe(address);
    expect(text(item, "owner-email")).toBe("<u>a</u>@example.com");
    expect(within(item).getByTestId("owner-reason")).toHaveTextContent(reason);
    expect(tid("owners-panel").querySelector("b, i, u, img")).toBeNull();
  });

  it("AC-14: emails and addresses are not links, and a 100-character name is kept whole", async () => {
    const long = "W".repeat(100);
    adminFetch([list([ownerObj({ business_name: long, business_address: "https://example.com/x" })])]);
    await renderApp();
    await open();
    expect(tid("owners-panel").querySelectorAll("a")).toHaveLength(0);
    expect(text(items()[0], "owner-business")).toBe(long);
  });
});
