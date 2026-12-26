/**
 * Redesigned admin dashboard, frontend (specs/admin-dashboard-redesign.md: AC-5, AC-7..AC-9, AC-14,
 * AC-15, AC-16, AC-18, AC-21..AC-26 and the Frontend contract).
 *
 * It replaces the tests of the earlier dashboard (loading, refresh, late answers, errors, markup).
 * Elements are found by the testids the spec names; where it names none, by role and by the wording
 * of the approved mockup. Dates and time zones are in dates.shared.tsx.
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { ADMIN, callsOf, emptyRes, fakeRes, maybe, OWNER, setValue, tick, tid } from "./helpers";
import {
  body, button, click, dashboardGets, day, deferred, details, leaves, maybeButton, NOW, open,
  owner, ownerButton, ownerButtons, press, report, request, rowNames, rows, server, squash, start,
  state, toggle, URL, words, type Override, type Report, type State,
} from "./dashboard.server";

const GENERIC = "Something went wrong. Please try again.";

const value = (id: string) =>
  (tid(id).matches("[data-value]") ? tid(id) : tid(id).querySelector("[data-value]"))!
    .getAttribute("data-value");
const totals = () => [value("total-done"), value("total-failed"), value("total-running")];
const title = () => squash(tid("needs-title").textContent);
const updated = () => squash(tid("dashboard-updated").textContent);
const cards = () =>
  Array.from(document.querySelectorAll<HTMLElement>(
    '[data-testid="need-request"], [data-testid="need-failure"]'));
const card = (name: string) => cards().find((c) => c.textContent!.includes(name))!;
const inCard = (name: string, id: string) => within(card(name)).getByTestId(id);
const page = () => squash(tid("dashboard-panel").textContent);
const activeIsBody = () => document.activeElement === document.body || document.activeElement === null;
const caption = () => squash(tid("ticket-caption").textContent);

// ================================================================ AC-9: navigation
const MENU: Array<[string, string]> = [
  ["dashboard-link", "Dashboard"], ["reports-link", "Reports"], ["owners-link", "Owners"],
  ["settings-button", "Reply settings"], ["logout-button", "Log out"],
];

function expectMenu(current: string) {
  for (const [id, text] of MENU) {
    expect(tid(id).tagName, id).toBe("BUTTON");
    expect(squash(tid(id).textContent), id).toBe(text);
    expect(tid(id).getAttribute("aria-current"), `aria-current of ${id}`)
      .toBe(id === current ? "page" : null);
  }
}

const settingsRoute: Override = (url, method) =>
  url === "/api/settings" && method === "GET"
    ? fakeRes(200, { reply_tone: "warm", reply_sign_off: "The team" })
    : undefined;

describe("AC-9 navigation", () => {
  it("AC-9: an admin lands on the dashboard, with one GET and the menu", async () => {
    const { f } = await open();
    expect(tid("dashboard-panel")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
    expect(dashboardGets(f)).toHaveLength(1);
    expect(callsOf(f, "GET", /^\/api\/admin\/overview/)).toHaveLength(0);
    expectMenu("dashboard-link");
    for (const gone of ["admin-link", "admin-panel", "back-to-reports", "review-requests"]) {
      expect(maybe(gone), gone).toBeNull();
    }
  });

  it("AC-9: the menu reaches every page, marks the current one and has no back buttons", async () => {
    const { f } = await open(state(), settingsRoute);

    await click("reports-link");
    expect(tid("generate-button")).toBeInTheDocument();
    expect(tid("history")).toBeInTheDocument();
    expect(maybe("dashboard-panel")).toBeNull();
    expectMenu("reports-link");

    await click("owners-link");
    expect(tid("owners-panel")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
    expect(maybe("back-to-reports")).toBeNull();
    expectMenu("owners-link");

    await click("settings-button");
    expect(tid("settings-panel")).toBeInTheDocument();
    expectMenu("settings-button");

    await click("dashboard-link");
    expect(tid("dashboard-panel")).toBeInTheDocument();
    expect(maybe("owners-panel")).toBeNull();
    expect(dashboardGets(f)).toHaveLength(2);
    expectMenu("dashboard-link");
  });

  it.each(["dashboard-link", "reports-link", "owners-link"])(
    "contract: Reply settings opened from %s closes back to it", async (from) => {
      await open(state(), settingsRoute);
      await click(from);
      await click("settings-button");
      expect(tid("settings-panel")).toBeInTheDocument();
      for (const panel of ["dashboard-panel", "owners-panel", "generate-button"]) {
        expect(maybe(panel), panel).toBeNull();
      }
      await click("close-settings");
      expect(maybe("settings-panel")).toBeNull();
      expectMenu(from);
    });

  it("contract: no class name or id looks like an advert to a content blocker", async () => {
    const advert = /^(ad|ads|advert|banner|sponsor|promo)([-_]|$)/i;
    const check = () => {
      const names = Array.from(document.querySelectorAll("*")).flatMap((el) =>
        [el.id, ...Array.from(el.classList)].filter(Boolean));
      expect(names.filter((n) => advert.test(n))).toEqual([]);
    };
    await open(queueState(), settingsRoute);
    check();
    for (const id of ["reports-link", "owners-link", "settings-button"]) {
      await click(id);
      check();
    }
  });

  it("AC-9: an admin lands on the dashboard after logging in", async () => {
    server(state(), (url, method) =>
      url === "/api/auth/login" && method === "POST" ? fakeRes(200, ADMIN) : undefined, null);
    await start();
    setValue("login-email", "admin@example.com");
    setValue("login-password", "admin pass 1");
    await click("login-button");
    expect(tid("dashboard-panel")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
    expectMenu("dashboard-link");
  });

  it("AC-9: Log out works from the dashboard", async () => {
    await open(state(), (url, method) =>
      url === "/api/auth/logout" && method === "POST" ? emptyRes(204) : undefined);
    await click("logout-button");
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("dashboard-panel")).toBeNull();
  });

  it("AC-9: an owner's pages are unchanged", async () => {
    const f = server(state(), undefined, OWNER);
    await start();
    expect(tid("generate-button")).toBeInTheDocument();
    expect(tid("account-business")).toHaveTextContent("Prefilled Cafe");
    expect(squash(tid("logout-button").textContent)).toBe("Log out");
    expect(squash(tid("settings-button").textContent)).toBe("Reply settings");
    for (const gone of ["dashboard-link", "reports-link", "owners-link", "dashboard-panel",
      "needs-title", "need-request", "need-approve"]) {
      expect(maybe(gone), gone).toBeNull();
    }
    await tick(60_000);
    expect(dashboardGets(f)).toHaveLength(0);
  });
});

// ================================================================ loading, refresh and errors
const basic = (name: string, n: number) =>
  state({
    reports: Array.from({ length: n }, (_, i) => report(i + 1, { business_name: name })),
    owners: [owner(100, name)],
  });

/** Each entry answers one GET of the dashboard; the last one repeats. */
function answers(...list: Array<() => any>): Override {
  let n = 0;
  return (url, method) =>
    url === URL && method === "GET" ? list[Math.min(n++, list.length - 1)]() : undefined;
}
const ok = (s: State) => () => fakeRes(200, body(s));

describe("loading and refreshing", () => {
  const old = basic("Old Answer", 1);
  const newer = basic("Newer Answer", 2);
  const older = basic("Older Answer", 3);

  it("contract: Loading... before the first answer, with no numbers yet", async () => {
    const d = deferred();
    await open(state(), answers(() => d.promise));
    expect(squash(tid("dashboard-loading").textContent)).toBe("Loading...");
    expect(tid("dashboard-panel").querySelectorAll("[data-value]")).toHaveLength(0);
    expect(page()).not.toContain("Nothing needs you");
    d.resolve(fakeRes(200, body(old)));
    await tick(0);
    expect(maybe("dashboard-loading")).toBeNull();
    expect(totals()).toEqual(["1", "0", "0"]);
  });

  it("contract: nothing refreshes by itself; Refresh sends one GET and replaces the data", async () => {
    const { f } = await open(state(), answers(ok(old), ok(newer)));
    await tick(60 * 60_000);
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
    await tick(60_000);
    expect(dashboardGets(f)).toHaveLength(1);
    expect(squash(tid("refresh-dashboard").textContent)).toBe("Refresh");
    await click("refresh-dashboard");
    await tick(5000);
    expect(dashboardGets(f)).toHaveLength(2);
    expect(totals()).toEqual(["2", "0", "0"]);
    expect(rowNames()).toEqual(["Newer Answer", "Newer Answer"]);
  });

  it.each([
    ["a 500 with a text", () => fakeRes(500, { error: "Database is locked." }), "Database is locked."],
    ["a 403", () => fakeRes(403, { error: "Admin access required." }), "Admin access required."],
    ["a 500 without a text", () => fakeRes(500, {}), GENERIC],
    ["an HTML 500", () => fakeRes(500, "<html>boom</html>", { raw: true }), GENERIC],
    ["an HTML 200", () => fakeRes(200, "<html>hi</html>", { raw: true }), GENERIC],
    ["a network failure", () => Promise.reject(new TypeError("offline")), GENERIC],
  ])("AC-15: %s on refresh keeps the old numbers and old time", async (_n, answer, message) => {
    await open(state(), answers(ok(old), answer as () => any, ok(newer)));
    expect(updated()).toBe("Updated 4:05 PM");
    vi.setSystemTime(new Date("2026-12-24T00:20:00Z"));
    await click("refresh-dashboard");
    expect(squash(tid("dashboard-error").textContent)).toBe(message);
    expect(totals()).toEqual(["1", "0", "0"]);
    expect(rowNames()).toEqual(["Old Answer"]);
    expect(updated()).toBe("Updated 4:05 PM");

    vi.setSystemTime(new Date("2026-12-24T00:31:00Z"));
    await click("refresh-dashboard");
    expect(maybe("dashboard-error")).toBeNull();
    expect(totals()).toEqual(["2", "0", "0"]);
    expect(updated()).toBe("Updated 4:31 PM");
  });

  it("AC-15: a failed first load shows the error and no made-up numbers", async () => {
    await open(state(), answers(() => fakeRes(500, { error: "Database is locked." })));
    expect(squash(tid("dashboard-error").textContent)).toBe("Database is locked.");
    expect(maybe("dashboard-loading")).toBeNull();
    expect(tid("dashboard-panel").querySelectorAll("[data-value]")).toHaveLength(0);
    expect(rows()).toHaveLength(0);
    expect(page()).not.toContain("Nothing needs you");
  });

  it("contract: an older refresh answer arriving last is ignored", async () => {
    const a = deferred();
    const b = deferred();
    const { f } = await open(state(), answers(ok(old), () => a.promise, () => b.promise));
    await click("refresh-dashboard");
    await click("refresh-dashboard");
    expect(dashboardGets(f)).toHaveLength(3);
    b.resolve(fakeRes(200, body(newer)));
    await tick(0);
    a.resolve(fakeRes(200, body(older)));
    await tick(0);
    expect(totals()).toEqual(["2", "0", "0"]);
  });

  it.each([
    ["an answer", (d: ReturnType<typeof deferred>) => d.resolve(fakeRes(200, body(older)))],
    ["a 500", (d: ReturnType<typeof deferred>) => d.resolve(fakeRes(500, { error: "Late boom" }))],
    ["a network failure", (d: ReturnType<typeof deferred>) => d.reject(new TypeError("offline"))],
  ])("contract: %s from an earlier opening changes nothing", async (_n, finish) => {
    const a = deferred();
    await open(state(), answers(() => a.promise, ok(newer)));
    await click("reports-link");
    await click("dashboard-link");
    finish(a);
    await tick(0);
    expect(totals()).toEqual(["2", "0", "0"]);
    expect(maybe("dashboard-error")).toBeNull();
  });

  it("AC-15: a 401 on the first load shows the login screen", async () => {
    await open(state(), answers(() => fakeRes(401, { error: "Not logged in." })));
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("dashboard-panel")).toBeNull();
    expect(maybe("dashboard-link")).toBeNull();
  });

  it("AC-15: a 401 on refresh shows the login screen", async () => {
    await open(state(), answers(ok(old), () => fakeRes(401, { error: "Not logged in." })));
    await click("refresh-dashboard");
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("dashboard-panel")).toBeNull();
  });
});

// ================================================================ dashboard-updated
describe("contract: what dashboard-updated says after a refresh", () => {
  const run = (id: number, name = "Harbor Lane Cafe") =>
    report(id, { business_name: name, status: "running", created_at: "2026-12-23T23:00:00Z" });
  const end = (r: Report, status: "done" | "failed") =>
    report(r.id, { business_name: r.business_name!, status, created_at: r.created_at });

  async function refreshed(before: Report[], after: Report[]) {
    await open(state(), answers(ok(state({ reports: before })), ok(state({ reports: after }))));
    vi.setSystemTime(new Date(NOW));
    await click("refresh-dashboard");
    return updated();
  }

  it.each([
    ["done", "Updated 4:05 PM. Harbor Lane Cafe's report finished."],
    ["failed", "Updated 4:05 PM. Harbor Lane Cafe's report failed."],
  ] as const)("contract: one running report that ended as %s", async (status, text) => {
    expect(await refreshed([run(1)], [end(run(1), status)])).toBe(text);
  });

  it("contract: three that ended", async () => {
    const before = [run(1, "Ada"), run(2, "Bo"), run(3, "Cy")];
    const after = [end(before[0], "done"), end(before[1], "failed"), end(before[2], "done")];
    expect(await refreshed(before, after)).toBe("Updated 4:05 PM. 3 reports finished or failed.");
  });

  it("contract: still running, or new, says only the time", async () => {
    const done = report(2, { business_name: "Bo" });
    expect(await refreshed([run(1)], [done, run(1)])).toBe("Updated 4:05 PM");
  });
});

// ================================================================ needs you
const failure = (id: number, name: string, over: Partial<Report> = {}) =>
  report(id, { business_name: name, status: "failed", ...over });

const queueState = () =>
  state({
    requests: [
      request(11, "Lemon Street Bakery", { created_at: "2026-12-23T08:00:00Z" }),
      request(12, "Paper Crane Sushi", { created_at: "2026-12-23T07:59:59Z" }),
    ],
    reports: [failure(5, "Basil Corner"), failure(4, "Orchard Grill"), report(3)],
  });

describe("needs you", () => {
  it.each([
    [0, 0, "Nothing needs you"], [1, 0, "1 thing needs you"], [0, 1, "1 thing needs you"],
    [2, 2, "4 things need you"],
  ])("contract: %i requests and %i failures: %s", async (q, f, text) => {
    await open(state({
      requests: Array.from({ length: q }, (_, i) => request(i + 1, `Asker ${i}`)),
      reports: Array.from({ length: f }, (_, i) => failure(50 + i, `Failer ${i}`)),
    }));
    expect(title()).toBe(text);
    expect(cards()).toHaveLength(q + f);
    expect(maybe("needs-more")).toBeNull();
  });

  it("contract: requests show business, email, address and how long ago, then the failures", async () => {
    await open(queueState());
    expect(cards().map((c) => c.dataset.testid)).toEqual(
      ["need-request", "need-request", "need-failure", "need-failure"]);
    const lemon = card("Lemon Street Bakery").textContent!;
    expect(lemon).toContain("lemonstreetbakery@example.com");
    expect(lemon).toContain("11 Sample Avenue, Seattle");
    expect(lemon).toMatch(/today/);
    expect(card("Paper Crane Sushi").textContent).toMatch(/yesterday/);
    expect(squash(inCard("Lemon Street Bakery", "need-approve").textContent)).toBe("Approve");
    expect(squash(inCard("Lemon Street Bakery", "need-reject").textContent)).toBe("Reject");
    expect(squash(inCard("Basil Corner", "need-see").textContent)).toBe("See report");
    expect(squash(inCard("Basil Corner", "need-handled").textContent)).toBe("Handled");
  });

  it.each([
    ["2026-12-23T08:00:00Z", "today"],
    ["2026-12-23T07:59:59Z", "yesterday"],
    ["2026-12-22T08:00:00Z", "yesterday"],
    ["2026-12-22T07:59:59Z", "2 days ago"],
    ["2026-11-23T20:00:00Z", "30 days ago"],
  ])("contract: a request made at %s was made %s (Seattle days)", async (created_at, ago) => {
    await open(state({ requests: [request(1, "Lemon Street Bakery", { created_at })] }));
    const text = card("Lemon Street Bakery").textContent!;
    expect(text.match(/today|yesterday|\d+ days ago/g)).toEqual([ago]);
  });

  it.each([[5, 5, false], [6, 5, true], [9, 5, true]])(
    "contract: %i things: %i cards, Show all: %s", async (n, shown, more) => {
      await open(state({ requests: Array.from({ length: n }, (_, i) => request(i + 1, `Asker ${i}`)) }));
      expect(title()).toBe(`${n} things need you`);
      expect(cards()).toHaveLength(shown);
      if (!more) return expect(maybe("needs-more")).toBeNull();
      expect(squash(tid("needs-more").textContent)).toBe(`Show all ${n}`);
      await click("needs-more");
      expect(cards()).toHaveLength(n);
    });

  it.each([
    ["cut_off", "Claude's answer was too long and got cut off", "Ask the owner to try again with fewer days."],
    ["garbled", "Claude's answer came back garbled", "Trying again usually works."],
    ["refused", "Claude declined to read these reviews", "Check the file for unusual text, then try again."],
    ["key", "The Claude key was not accepted", "Check the key on the computer that runs the app. No reports will work until it is fixed."],
    ["credit", "Your Claude account is out of credit", "Add credit or raise the spending cap. No reports will work until then."],
    ["busy", "Claude was too busy", "Wait a few minutes, then try again."],
    ["connection", "The app could not reach Claude", "Check the internet connection, then try again."],
    ["restart", "The app restarted while making this report", "Ask the owner to make it again."],
    ["other", "Something unexpected went wrong", "Try again. If it repeats, look at the technical message."],
  ])("contract: a %s failure is explained on the card and in the row", async (reason, what, advice) => {
    const error = `STORED ${reason} text`;
    await open(state({ reports: [failure(1, "Basil Corner", { reason, error })] }));
    expect(card("Basil Corner").textContent).toContain(what);
    expect(card("Basil Corner").textContent).toContain(advice);
    await click(inCard("Basil Corner", "need-see"));
    expect(toggle(rows()[0]).getAttribute("aria-expanded")).toBe("true");
    const opened = rows()[0].nextElementSibling!.textContent!;
    expect(opened).toContain(what);
    expect(opened).toContain(advice);
    expect(opened).toContain("Technical message");
    expect(opened).toContain(error);
  });

  it("contract: See report opens that report's row, also beyond the first 8", async () => {
    const reports = [
      ...Array.from({ length: 10 }, (_, i) => report(100 - i)),
      failure(1, "Basil Corner", { error: "the deep one" }),
    ];
    await open(state({ reports }));
    await press(inCard("Basil Corner", "need-see"));
    const i = rowNames().indexOf("Basil Corner");
    expect(i).toBeGreaterThanOrEqual(0);
    expect(toggle(rows()[i]).getAttribute("aria-expanded")).toBe("true");
    expect(rows()[i].nextElementSibling!.textContent).toContain("the deep one");
    expect(activeIsBody()).toBe(false);
  });
});

describe("clarification 1: a failure that is not in this month's list", () => {
  it("contract: its card has no See report and shows the technical message itself", async () => {
    const old_ = failure(1, "Basil Corner", {
      created_at: "2026-11-28T18:00:00Z", day: null, error: "STORED from last month",
    });
    const current = failure(2, "Orchard Grill", { error: "STORED this month" });
    await open(state({ reports: [current], attention: [current, old_] }));
    expect(within(card("Basil Corner")).queryByTestId("need-see")).toBeNull();
    expect(card("Basil Corner").textContent).toContain("Technical message");
    expect(card("Basil Corner").textContent).toContain("STORED from last month");
    expect(inCard("Basil Corner", "need-handled")).toBeInTheDocument();
    expect(inCard("Orchard Grill", "need-see")).toBeInTheDocument();
  });
});

// ================================================================ AC-5 / AC-14 / AC-15: actions
const posts = (f: any) => callsOf(f, "POST", /^\/api\/admin\//);
const puts = (f: any) => callsOf(f, "PUT", /^\/api\/admin\//);
const sent = (call: any[]) => JSON.parse(call[1].body);
const done = () => squash(tid("needs-done").textContent);

describe("AC-5 approve, reject, handled and Undo", () => {
  it("AC-5: approve acts at once, and Undo puts the request back", async () => {
    const { f } = await open(queueState());
    await press(inCard("Lemon Street Bakery", "need-approve"));
    expect(posts(f).map((c) => c[0])).toEqual(["/api/admin/requests/11/approve"]);
    expect(title()).toBe("3 things need you");
    expect(card("Lemon Street Bakery")).toBeUndefined();
    expect(done()).toContain("Lemon Street Bakery can log in now.");
    expect(squash(tid("needs-undo").textContent)).toBe("Undo");
    expect(activeIsBody()).toBe(false);

    await press("needs-undo");
    expect(posts(f).map((c) => c[0])).toEqual(
      ["/api/admin/requests/11/approve", "/api/admin/requests/11/undo"]);
    expect(title()).toBe("4 things need you");
    expect(card("Lemon Street Bakery")).toBeDefined();
    expect(done()).toContain("Undone.");
    expect(maybe("needs-undo")).toBeNull();
    expect(activeIsBody()).toBe(false);
  });

  it("AC-5: reject asks for a reason, which the owner will see, and Undo works", async () => {
    const { f } = await open(queueState());
    await press(inCard("Paper Crane Sushi", "need-reject"));
    expect(posts(f)).toHaveLength(0);
    const field = tid("need-reason") as HTMLInputElement;
    expect(squash(tid("need-reject-confirm").textContent)).toBe("Reject");
    // the field says the owner will see it (the spec gives no exact words)
    expect(card("Paper Crane Sushi").outerHTML).toMatch(/will see/i);
    fireEvent.change(field, { target: { value: " Not a restaurant " } });
    await press("need-reject-confirm");
    expect(posts(f).map((c) => c[0])).toEqual(["/api/admin/requests/12/reject"]);
    expect(sent(posts(f)[0])).toEqual({ reason: "Not a restaurant" });
    expect(title()).toBe("3 things need you");
    expect(done()).toContain("Paper Crane Sushi was rejected.");
    expect(activeIsBody()).toBe(false);

    await press("needs-undo");
    expect(posts(f)[1][0]).toBe("/api/admin/requests/12/undo");
    expect(title()).toBe("4 things need you");
  });

  it("AC-5: Handled takes the failure out of the queue, and Undo returns it", async () => {
    const { f } = await open(queueState());
    await press(inCard("Basil Corner", "need-handled"));
    expect(puts(f).map((c) => [c[0], sent(c)])).toEqual(
      [["/api/admin/reports/5/handled", { handled: true }]]);
    expect(title()).toBe("3 things need you");
    expect(card("Basil Corner")).toBeUndefined();
    expect(done()).toContain("Basil Corner's failed report is marked as handled.");
    expect(activeIsBody()).toBe(false);

    await press("needs-undo");
    expect(puts(f).map((c) => sent(c))).toEqual([{ handled: true }, { handled: false }]);
    expect(title()).toBe("4 things need you");
    expect(card("Basil Corner")).toBeDefined();
    expect(activeIsBody()).toBe(false);
  });

  it("contract: Undo is for the latest action only", async () => {
    const { f } = await open(queueState());
    await click(inCard("Lemon Street Bakery", "need-approve"));
    await click(inCard("Basil Corner", "need-handled"));
    expect(screen.getAllByTestId("needs-undo")).toHaveLength(1);
    await click("needs-undo");
    expect(puts(f).map((c) => sent(c))).toEqual([{ handled: true }, { handled: false }]);
    expect(posts(f)).toHaveLength(1);
    expect(card("Lemon Street Bakery")).toBeUndefined();
    expect(maybe("needs-undo")).toBeNull();
  });

  it.each([
    "This owner has already made a report.", "Too late to undo.",
  ])("contract: a refused Undo shows '%s'", async (message) => {
    await open(queueState(), (url) =>
      url.endsWith("/undo") ? fakeRes(409, { error: message }) : undefined);
    await click(inCard("Lemon Street Bakery", "need-approve"));
    await click("needs-undo");
    expect(done()).toContain(message);
    expect(title()).toBe("3 things need you");
  });

  const expectNoActions = (name: string) => {
    for (const id of ["need-approve", "need-reject", "need-reject-confirm", "need-handled"]) {
      expect(within(card(name)).queryByTestId(id), id).toBeNull();
    }
  };

  const ACTIONS: Array<[string, RegExp, () => Promise<void>, string]> = [
    ["approve", /\/approve$/, () => click(inCard("Lemon Street Bakery", "need-approve")), "Lemon Street Bakery"],
    ["reject", /\/reject$/, async () => {
      await click(inCard("Lemon Street Bakery", "need-reject"));
      setValue("need-reason", "No");
      await click("need-reject-confirm");
    }, "Lemon Street Bakery"],
    ["Handled", /\/handled$/, () => click(inCard("Basil Corner", "need-handled")), "Basil Corner"],
  ];

  describe.each(ACTIONS)("%s", (_name, url, act, name) => {
    it("contract: the card changes only after the server says yes, buttons disabled meanwhile", async () => {
      const d = deferred();
      const { f } = await open(queueState(), (u) => (url.test(u) ? d.promise : undefined));
      await act();
      expect(title()).toBe("4 things need you");
      expect(card(name)).toBeDefined();
      const actions = within(card(name)).getAllByRole("button")
        .filter((b) => b.dataset.testid !== "need-cancel" && b.dataset.testid !== "need-see");
      expect(actions.length).toBeGreaterThan(0);
      for (const b of actions) {
        expect(b.matches(':disabled, [aria-disabled="true"]'), b.textContent!).toBe(true);
        fireEvent.click(b);
      }
      await tick(0);
      expect(posts(f).length + puts(f).length).toBe(1);
    });

    it.each([
      ["a 500", () => fakeRes(500, { error: "Database is locked." }), "Database is locked."],
      ["an HTML 500", () => fakeRes(500, "<html>boom</html>", { raw: true }), GENERIC],
      ["a network failure", () => Promise.reject(new TypeError("offline")), GENERIC],
    ])("AC-15: %s leaves the card and count and shows why", async (_n, answer, message) => {
      const { f } = await open(queueState(), (u) => (url.test(u) ? (answer as () => any)() : undefined));
      await act();
      expect(title()).toBe("4 things need you");
      expect(card(name).textContent).toContain(message);
      for (const other of cards().filter((c) => c !== card(name))) {
        expect(other.textContent).not.toContain(message);
      }
      expect(maybe("needs-undo")).toBeNull();
      expect(dashboardGets(f)).toHaveLength(1);
    });

    it.each([
      [409, "This request has already been decided."], [404, "Request not found."],
    ])("AC-26: a %i shows the message and reloads the data", async (status, message) => {
      const s = queueState();
      const { f } = await open(s, (u) => {
        if (!url.test(u)) return undefined;
        // another admin got there first
        if (name === "Basil Corner") s.reports = s.reports.map((r) => ({ ...r, handled: r.id === 5 }));
        else s.requests = s.requests.filter((q) => q.id !== 11);
        return fakeRes(status, { error: message });
      });
      await act();
      expect(dashboardGets(f)).toHaveLength(2);
      expect(title()).toBe("3 things need you");
      // clarification 2: the card stays with the message and no action buttons until a refresh
      expect(card(name).textContent).toContain(message);
      expectNoActions(name);
      await tick(60_000);
      expect(card(name)).toBeDefined();
      await click("refresh-dashboard");
      expect(card(name)).toBeUndefined();
      expect(cards()).toHaveLength(3);
    });

    it.each([
      ["still loading", () => deferred().promise],
      ["failing", () => fakeRes(500, { error: "Reload failed." })],
    ])("contract: after a 409 the buttons are gone even with the reload %s", async (_n, reload) => {
      let conflicted = false;
      await open(queueState(), (u, method) => {
        if (url.test(u)) {
          conflicted = true;
          return fakeRes(409, { error: "This request has already been decided." });
        }
        return conflicted && u === URL && method === "GET" ? reload() : undefined;
      });
      await act();
      expect(card(name).textContent).toContain("This request has already been decided.");
      expectNoActions(name);
    });

    it("contract: the kept card is cleared by the next action on another card", async () => {
      const s = queueState();
      await open(s, (u) => {
        if (!u.includes("/requests/12/approve")) return undefined;
        s.requests = s.requests.filter((q) => q.id !== 12);
        return fakeRes(409, { error: "This request has already been decided." });
      });
      await click(inCard("Paper Crane Sushi", "need-approve"));
      expect(card("Paper Crane Sushi")).toBeDefined();
      await act();
      expect(card("Paper Crane Sushi")).toBeUndefined();
    });

    it("AC-15: a 401 shows the login screen", async () => {
      await open(queueState(), (u) =>
        url.test(u) ? fakeRes(401, { error: "Not logged in." }) : undefined);
      await act();
      expect(tid("login-tab")).toBeInTheDocument();
      expect(maybe("dashboard-panel")).toBeNull();
    });
  });

  it("AC-15: a 401 on Undo shows the login screen", async () => {
    await open(queueState(), (url) =>
      url.endsWith("/undo") ? fakeRes(401, { error: "Not logged in." }) : undefined);
    await click(inCard("Lemon Street Bakery", "need-approve"));
    await click("needs-undo");
    expect(tid("login-tab")).toBeInTheDocument();
  });

  it("contract: Cancel closes the reason field and sends nothing", async () => {
    const { f } = await open(queueState());
    await press(inCard("Lemon Street Bakery", "need-reject"));
    await press("need-cancel");
    expect(maybe("need-reason")).toBeNull();
    expect(title()).toBe("4 things need you");
    expect(posts(f)).toHaveLength(0);
    expect(activeIsBody()).toBe(false);
  });

  it.each(["", "   "])("AC-14: the reason %j cannot be sent", async (text) => {
    const { f } = await open(queueState());
    await click(inCard("Lemon Street Bakery", "need-reject"));
    setValue("need-reason", text);
    fireEvent.click(tid("need-reject-confirm"));
    await tick(0);
    expect(posts(f)).toHaveLength(0);
    expect(title()).toBe("4 things need you");
  });

  it("AC-14: 501 characters shows the server's message and keeps the text", async () => {
    const message = "Enter a reason for rejecting (1-500 characters).";
    const long = "r".repeat(501);
    const { f } = await open(queueState(), (url) =>
      url.endsWith("/reject") ? fakeRes(400, { error: message }) : undefined);
    await click(inCard("Lemon Street Bakery", "need-reject"));
    setValue("need-reason", long);
    await click("need-reject-confirm");
    expect(sent(posts(f)[0])).toEqual({ reason: long });
    expect(card("Lemon Street Bakery").textContent).toContain(message);
    expect((tid("need-reason") as HTMLInputElement).value).toBe(long);
    expect(title()).toBe("4 things need you");
  });
});

// ================================================================ ticket rail
const railReports = (n: number) =>
  Array.from({ length: n }, (_, i) =>
    report(50 - i, {
      business_name: `Ticket ${i + 1}`,
      created_at: `2026-12-${String(20 - i).padStart(2, "0")}T18:00:00Z`,
    }));
const usable = (id: string) => {
  const el = maybe(id);
  return !!el && !el.matches(':disabled, [aria-disabled="true"], [hidden]');
};

describe("AC-24 ticket rail", () => {
  it("AC-24: with no reports it says so and there is nothing to step through", async () => {
    await open(state());
    expect(caption()).toBe("Reports will hang here as owners make them");
    expect(usable("ticket-older")).toBe(false);
    expect(usable("ticket-newer")).toBe(false);
  });

  it.each([1, 6, 7, 8])("AC-24: %i reports: the newest 7 at most, stepped by the buttons", async (n) => {
    await open(state({ reports: railReports(n) }));
    const shown = Math.min(n, 7);
    expect(usable("ticket-newer")).toBe(false);
    for (let i = 1; i <= shown; i++) {
      expect(caption()).toContain(`Ticket ${i}`);
      expect(usable("ticket-older")).toBe(i < shown);
      if (i < shown) await click("ticket-older");
    }
    for (let i = shown - 1; i >= 1; i--) {
      await click("ticket-newer");
      expect(caption()).toContain(`Ticket ${i}`);
    }
  });

  it("contract: the caption names the result and the time", async () => {
    await open(state({
      reports: [
        report(2, { business_name: "Harbor Lane Cafe", status: "running", created_at: "2026-12-24T00:00:00Z" }),
        report(1, { business_name: "Basil Corner", status: "failed", created_at: "2026-12-09T17:00:00Z" }),
      ],
    }));
    expect(caption()).toMatch(/Harbor Lane Cafe ?Running, today at 4:00 PM/);
    await click("ticket-older");
    expect(caption()).toMatch(/Basil Corner ?Failed, December 9 at 9:00 AM/);
  });

  it("contract: the caption opens that report's row", async () => {
    await open(state({ reports: railReports(12) }));
    await click("ticket-older");
    await click("ticket-older");
    await click("ticket-caption");
    const i = rowNames().indexOf("Ticket 3");
    expect(toggle(rows()[i]).getAttribute("aria-expanded")).toBe("true");
  });

  it("contract: a report outside this month's list cannot be opened from the rail", async () => {
    const last = report(1, { business_name: "Last Month", created_at: "2026-11-09T18:00:00Z", day: null });
    await open(state({ reports: [], latest: [last] }));
    expect(caption()).toContain("Last Month");
    const el = tid("ticket-caption");
    expect(el.tagName !== "BUTTON" || (el as HTMLButtonElement).disabled ||
      el.getAttribute("aria-disabled") === "true").toBe(true);
    await click("ticket-caption");
    expect(rows()).toHaveLength(0);
  });
});

// ================================================================ month card
const mixed = () =>
  state({
    cost: { reports_nanousd: 40_000_000, drafts_nanousd: 0, unknown: 0 },
    reports: [
      report(9, { business_name: "Harbor Lane Cafe", status: "running", created_at: "2026-12-23T23:00:00Z", owner_id: 1 }),
      report(8, { business_name: "Basil Corner", status: "failed", created_at: "2026-12-23T18:00:00Z", owner_id: 2 }),
      report(7, { business_name: "Basil Corner", created_at: "2026-12-05T20:00:00Z", owner_id: 2, review_count: 7 }),
      report(6, { business_name: "Harbor Lane Cafe", created_at: "2026-12-05T18:00:00Z", owner_id: 1, review_count: 61 }),
      report(5, { account: "admin", created_at: "2026-12-04T18:00:00Z", owner_id: 3, review_count: 2 }),
      report(4, { business_name: "Copper Pot", created_at: "2026-12-03T18:00:00Z", owner_id: 4, review_count: 30 }),
    ],
    owners: [owner(2, "Basil Corner"), owner(1, "Harbor Lane Cafe", { month_count: 2 }),
      owner(4, "Copper Pot")],
  });
const ALL = ["Harbor Lane Cafe", "Basil Corner", "Basil Corner", "Harbor Lane Cafe", "Admin", "Copper Pot"];
const pressed = (id: string) => tid(id).getAttribute("aria-pressed");

describe("month card", () => {
  it("contract: heading and three totals with their values", async () => {
    await open(mixed());
    expect(screen.getByRole("heading", { name: "December" })).toBeInTheDocument();
    expect(totals()).toEqual(["4", "1", "1"]);
    for (const id of ["total-done", "total-failed", "total-running"]) {
      expect(tid(id).tagName).toBe("BUTTON");
      expect(pressed(id)).toBe("false");
    }
  });

  it("AC-7: a total is a filter button for the list", async () => {
    await open(mixed());
    await click("total-failed");
    expect(pressed("total-failed")).toBe("true");
    expect(pressed("total-done")).toBe("false");
    expect(rowNames()).toEqual(["Basil Corner"]);
    expect(button("Failed").getAttribute("aria-pressed")).toBe("true");
    expect(totals()).toEqual(["4", "1", "1"]);       // the totals themselves don't change
    await click("total-running");
    expect(rowNames()).toEqual(["Harbor Lane Cafe"]);
    await click("total-done");
    expect(rowNames()).toEqual(["Basil Corner", "Harbor Lane Cafe", "Admin", "Copper Pot"]);
  });

  it.each([
    [0, "$0.00"], [1, "Less than 1¢"], [9_999_999, "Less than 1¢"], [10_000_000, "$0.01"],
    [14_999_999, "$0.01"], [15_000_000, "$0.02"], [1_005_000_000, "$1.01"],
    [12_345_000_000, "$12.35"],
  ])("AC-23: %i nano-dollars show as %s", async (nano, text) => {
    await open(state({ cost: { reports_nanousd: nano, drafts_nanousd: 0, unknown: 0 } }));
    const got = tid("total-cost").textContent!.match(/Less than 1¢|\$\d[\d,]*(\.\d+)?/g);
    expect(got).toEqual([text]);
    expect(page()).toContain("Estimate");
    expect(page()).not.toMatch(/not counted/);
  });

  it("AC-4: the month's cost is reports plus drafts, added before rounding", async () => {
    await open(state({ cost: { reports_nanousd: 6_000_000, drafts_nanousd: 5_000_000, unknown: 0 } }));
    expect(squash(tid("total-cost").textContent)).toContain("$0.01");
    expect(tid("total-cost").textContent).not.toContain("Less than");
  });

  it.each([1, 3])("AC-22: %i unknown costs are reported as not counted", async (unknown) => {
    await open(state({ cost: { reports_nanousd: 0, drafts_nanousd: 0, unknown } }));
    // the spec writes "<n> reports not counted"; a singular "report" for 1 is accepted too
    expect(page()).toMatch(new RegExp(`${unknown} reports? not counted`));
  });
});

// ================================================================ chart
describe("chart", () => {
  it.each([
    ["2027-02", "February", 28], ["2028-02", "February", 29], ["2026-04", "April", 30],
    ["2026-12", "December", 31],
  ])("AC-21: %s has a button per day", async (month, name, days) => {
    await open(state({ month, days, today: days, reports: [report(1, { day: 1 })] }));
    const names = screen.getAllByRole("button", { name: new RegExp(`^[A-Z][a-z]+day, ${name} \\d`) });
    expect(names).toHaveLength(days);
  });

  it("contract: future days are disabled, today and earlier are not", async () => {
    await open(mixed());
    for (const n of [1, 5, 22, 23]) expect(day(n).disabled, `${n}`).toBe(false);
    for (const n of [24, 31]) expect(day(n).disabled, `${n}`).toBe(true);
  });

  const onDay = (n: number, statuses: Report["status"][]) =>
    statuses.map((status, i) => report(n * 100 + i, {
      status, day: n, created_at: `2026-12-${String(n).padStart(2, "0")}T18:00:00Z`,
    }));
  const dones = (k: number): Report["status"][] => Array(k).fill("done");

  it("AC-24: one block per report up to 12 a day, three segments from 13", async () => {
    await open(state({
      reports: [
        ...onDay(1, dones(1)), ...onDay(2, dones(2)), ...onDay(3, ["done", "failed", "running"]),
        ...onDay(4, dones(12)),
        ...onDay(5, [...dones(9), "failed", "failed", "running", "running"]),
        ...onDay(6, [...dones(10), "failed", "running"]),
      ],
    }));
    const block = leaves(day(2)) - leaves(day(1));
    expect(block).toBeGreaterThan(0);
    expect(leaves(day(3)) - leaves(day(1))).toBe(2 * block);
    expect(leaves(day(4)) - leaves(day(1)), "12 reports: 12 blocks").toBe(11 * block);
    expect(leaves(day(6)) - leaves(day(1)), "12 mixed reports: 12 blocks").toBe(11 * block);
    expect(leaves(day(5)), "13 reports: 3 segments").toBe(leaves(day(3)));
  });

  it("contract: arrow keys, Home and End move between the days", async () => {
    await open(mixed());
    const key = async (name: string) => {
      fireEvent.keyDown(document.activeElement!, { key: name });
      await tick(0);
    };
    day(5).focus();
    await key("ArrowRight");
    expect(document.activeElement).toBe(day(6));
    await key("ArrowLeft");
    await key("ArrowLeft");
    expect(document.activeElement).toBe(day(4));
    await key("Home");
    expect(document.activeElement).toBe(day(1));
    await key("ArrowLeft");
    expect(document.activeElement).toBe(day(1));
    await key("End");
    expect(document.activeElement).toBe(day(23));
    await key("ArrowRight");
    expect(document.activeElement).toBe(day(23));
  });

  it("AC-7: picking a day shows the same reports in the chart's line and the list", async () => {
    await open(mixed());
    await click(day(5));
    expect(day(5).getAttribute("aria-pressed")).toBe("true");
    expect(day(4).getAttribute("aria-pressed")).toBe("false");
    expect(rowNames()).toEqual(["Basil Corner", "Harbor Lane Cafe"]);
    expect(page()).toMatch(
      /Saturday, December 5: (Basil Corner, Harbor Lane Cafe|Harbor Lane Cafe, Basil Corner) \(made\)/);
  });
});

// ================================================================ owners card
const manyOwners = (n: number) =>
  Array.from({ length: n }, (_, i) => owner(i + 1, `Owner ${String(i + 1).padStart(3, "0")}`));
const limitPuts = (f: any) => callsOf(f, "PUT", /\/limit$/);
const rowOf = (name: string) => ownerButton(name).closest("li")! as HTMLElement;
const save = (name: string) => within(rowOf(name)).getByRole("button", { name: /^Saved?$/ });
const minus = (name: string) => within(rowOf(name)).getByRole("button", { name: /^(One fewer|−)$/ });
const plus = (name: string) => within(rowOf(name)).getByRole("button", { name: /^(One more|\+)$/ });

describe("owners card", () => {
  it("contract: used of limit for each owner, in the API's order", async () => {
    await open(state({
      owners: [owner(1, "Zed Diner", { month_count: 5 }),
        owner(2, "Ada Cafe", { month_count: 0, report_limit: 20 })],
    }));
    expect(screen.getByRole("heading", { name: "Owners" })).toBeInTheDocument();
    expect(ownerButtons().map((b) => words(b))).toEqual([
      expect.stringMatching(/^Zed Diner ?5 of 5 used/),
      expect.stringMatching(/^Ada Cafe ?0 of 20 used/),
    ]);
  });

  it.each([[5, false], [6, true], [200, true]])("contract: %i owners, more than 5: %s", async (n, more) => {
    await open(state({ owners: manyOwners(n) }));
    expect(ownerButtons()).toHaveLength(Math.min(n, 5));
    if (!more) return expect(maybeButton(/^Show all/)).toBeNull();
    await click(button(`Show all ${n}`));
    expect(ownerButtons()).toHaveLength(n);
  });

  it("AC-24: segments up to a limit of 20, one bar above it", async () => {
    await open(state({
      owners: [1, 19, 20, 21, 100].map((l) => owner(l, `Limit ${l}.`, { month_count: 1, report_limit: l })),
    }));
    const n = (l: number) => leaves(ownerButton(`Limit ${l}.`));
    expect(n(19) - n(1)).toBe(18);
    expect(n(20) - n(1)).toBe(19);
    expect(n(21)).toBe(n(100));
    expect(n(21)).toBeLessThanOrEqual(n(1) + 1);
  });

  it("AC-24: a count above the limit shows as is, with no extra segments", async () => {
    await open(state({
      owners: [owner(1, "Over", { month_count: 7 }), owner(2, "Full", { month_count: 5 })],
    }));
    expect(words(ownerButton("Over"))).toContain("7 of 5 used");
    expect(leaves(ownerButton("Over"))).toBe(leaves(ownerButton("Full")));
  });

  it("AC-7: selecting an owner filters the list and opens the limit and email controls", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await open(mixed());
    await press(ownerButton("Basil Corner"));
    expect(rowNames()).toEqual(["Basil Corner", "Basil Corner"]);
    expect(rowOf("Basil Corner").textContent).toContain("Reports a month");
    expect(activeIsBody()).toBe(false);
    await click(within(rowOf("Basil Corner")).getByRole("button", { name: "Copy email" }));
    expect(writeText.mock.calls).toEqual([["basilcorner@example.com"]]);
  });

  it("AC-8: a changed limit is saved, says Saved only after the answer, and survives a reload", async () => {
    const s = mixed();
    const d = deferred();
    let hold = true;
    const { f, view } = await open(s, (url, method) =>
      method === "PUT" && url.endsWith("/limit") && hold ? d.promise : undefined);
    await click(ownerButton("Basil Corner"));
    await click(plus("Basil Corner"));
    await click(plus("Basil Corner"));
    await click(minus("Basil Corner"));
    expect(limitPuts(f)).toHaveLength(0);
    await press(save("Basil Corner"));
    expect(limitPuts(f).map((c) => [c[0], sent(c)]))
      .toEqual([["/api/admin/owners/2/limit", { limit: 6 }]]);
    expect(page()).not.toContain("Saved");
    s.owners = s.owners.map((o) => (o.id === 2 ? { ...o, report_limit: 6 } : o));
    hold = false;
    d.resolve(fakeRes(200, { ...s.owners[0], report_limit: 6 }));
    await tick(0);
    expect(page()).toContain("Saved");
    expect(words(ownerButton("Basil Corner"))).toContain("1 of 6 used");
    expect(activeIsBody()).toBe(false);

    view.unmount();
    await start();
    expect(words(ownerButton("Basil Corner"))).toContain("1 of 6 used");
  });

  it.each([
    ["a 400", () => fakeRes(400, { error: "Enter a whole number from 1 to 100." }), "Enter a whole number from 1 to 100."],
    ["a 500", () => fakeRes(500, { error: "Database is locked." }), "Database is locked."],
    ["a network failure", () => Promise.reject(new TypeError("offline")), GENERIC],
  ])("AC-15: %s on Save shows why there and keeps the old limit", async (_n, answer, message) => {
    await open(mixed(), (url, method) =>
      method === "PUT" && url.endsWith("/limit") ? (answer as () => any)() : undefined);
    await click(ownerButton("Basil Corner"));
    await click(plus("Basil Corner"));
    await click(save("Basil Corner"));
    expect(rowOf("Basil Corner").textContent).toContain(message);
    expect(page()).not.toContain("Saved");
  });

  it("AC-15: a 401 on Save shows the login screen", async () => {
    await open(mixed(), (url, method) =>
      method === "PUT" && url.endsWith("/limit") ? fakeRes(401, { error: "Not logged in." }) : undefined);
    await click(ownerButton("Basil Corner"));
    await click(plus("Basil Corner"));
    await click(save("Basil Corner"));
    expect(tid("login-tab")).toBeInTheDocument();
  });

  it.each([[1, 2], [100, 99]])(
    "AC-24: the limit stays within 1-100 (starting at %i)", async (from, inward) => {
      const { f } = await open(state({ owners: [owner(1, "Edge", { report_limit: from })] }));
      await click(ownerButton("Edge"));
      const out = from === 1 ? minus("Edge") : plus("Edge");
      expect(out.matches(':disabled, [aria-disabled="true"]')).toBe(true);
      await click(out);
      await click(from === 1 ? plus("Edge") : minus("Edge"));
      await click(save("Edge"));
      expect(sent(limitPuts(f)[0])).toEqual({ limit: inward });
    });
});

// ================================================================ recent reports
const many = (n: number) =>
  Array.from({ length: n }, (_, i) => report(1000 - i, { business_name: `Diner ${i + 1}` }));
const search = async (text: string) => {
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: text } });
  await tick(0);
};

describe("recent reports", () => {
  it("contract: a row shows business, result, when and reviews", async () => {
    await open(mixed());
    expect(screen.getByRole("heading", { name: "Recent reports" })).toBeInTheDocument();
    expect(rowNames()).toEqual(ALL);
    const text = rows().map((r) => Array.from(r.cells).map((c) => words(c)));
    expect(text[0].slice(1, 4)).toEqual(["Running", expect.stringMatching(/^(Today|Dec 23), 3:00 PM$/), "24"]);
    expect(text[1].slice(1, 3)).toEqual(["Failed", expect.stringMatching(/^(Today|Dec 23), 10:00 AM$/)]);
    expect(text[3].slice(1, 4)).toEqual(["Finished", "Dec 5, 10:00 AM", "61"]);
  });

  it.each([[8, 8], [9, 8]])("contract: %i reports: %i rows at first", async (n, shown) => {
    await open(state({ reports: many(n) }));
    expect(rows()).toHaveLength(shown);
    expect(maybeButton("Show more") !== null).toBe(n > 8);
  });

  it("contract: Show more adds 20 at a time", async () => {
    await open(state({ reports: many(50) }));
    for (const n of [28, 48, 50]) {
      await click(button("Show more"));
      expect(rows()).toHaveLength(n);
    }
    expect(maybeButton("Show more")).toBeNull();
  });

  it("AC-7: search, result buttons and Show everything", async () => {
    await open(mixed());
    await search("basil");
    expect(rowNames()).toEqual(["Basil Corner", "Basil Corner"]);
    await click(button("Finished"));
    expect(rowNames()).toEqual(["Basil Corner"]);
    expect(pressed("total-done")).toBe("true");
    await press(screen.getAllByRole("button", { name: "Show everything" })[0]);
    expect(rowNames()).toEqual(ALL);
    expect((screen.getByRole("searchbox") as HTMLInputElement).value).toBe("");
    expect(pressed("total-done")).toBe("false");
    expect(button("All").getAttribute("aria-pressed")).toBe("true");
    expect(maybeButton("Show everything")).toBeNull();
    expect(activeIsBody()).toBe(false);
  });

  it.each([["All", 6], ["Finished", 4], ["Failed", 1], ["Running", 1]])(
    "contract: %s shows %i", async (name, n) => {
      await open(mixed());
      await click(button(name));
      expect(rows()).toHaveLength(n);
      expect(button(name).getAttribute("aria-pressed")).toBe("true");
    });

  it("AC-7: day, owner, result and search apply together; Show everything clears all", async () => {
    await open(mixed());
    await click(ownerButton("Harbor Lane Cafe"));
    await click(day(5));
    await click(button("Finished"));
    await search("harbor");
    expect(rowNames()).toEqual(["Harbor Lane Cafe"]);
    await search("copper");
    expect(rows()).toHaveLength(0);
    await click(screen.getAllByRole("button", { name: "Show everything" })[0]);
    expect(rowNames()).toEqual(ALL);
    expect(day(5).getAttribute("aria-pressed")).toBe("false");
    expect(page()).not.toContain("Reports a month");
  });

  it("contract: the columns sort", async () => {
    await open(mixed());
    const names = ["Admin", "Basil Corner", "Basil Corner", "Copper Pot", "Harbor Lane Cafe", "Harbor Lane Cafe"];
    await click(button("Business"));
    expect(rowNames()).toEqual(names);
    await click(button("Business"));
    expect(rowNames()).toEqual([...names].reverse());
    const reviews = () => rows().map((r) => Number(words(r.cells[3])));
    await click(button("Reviews"));
    const first = reviews();
    await click(button("Reviews"));
    const second = reviews();
    expect([first, second]).toContainEqual([2, 7, 24, 24, 30, 61]);
    expect([first, second]).toContainEqual([61, 30, 24, 24, 7, 2]);
  });

  it("contract: an opened row shows email, reviews, time taken and cost", async () => {
    await open(state({ reports: [report(1, { review_count: 173, cost_nanousd: 30_000_000 })] }));
    const text = squash((await details(0)).textContent);
    expect(text).toContain("harborlanecafe@example.com");
    expect(text).toContain("Reviews in the file");
    expect(text).toContain("173");
    expect(text).toContain("42 seconds");
    expect(text).toContain("Claude cost");
    expect(text).toContain("$0.03");
    expect(text).not.toContain("Technical message");
    expect(maybeButton("Copy a note to the owner")).toBeNull();
  });

  it.each([[null, "Not recorded"], [0, "$0.00"], [5, "Less than 1¢"]])(
    "AC-22: a row cost of %s shows %s", async (cost_nanousd, text) => {
      await open(state({ reports: [report(1, { cost_nanousd })] }));
      const opened = (await details(0)).textContent!;
      expect(opened).toContain(text);
      if (cost_nanousd === null) expect(opened).not.toContain("$0.00");
    });

  it("contract: a failed row offers a note to the owner and the email", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await open(state({ reports: [failure(1, "Basil Corner", { error: "SECRET STORED TEXT" })] }));
    const opened = await details(0);
    await click(within(opened).getByRole("button", { name: "Copy a note to the owner" }));
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText.mock.calls[0][0]).toContain("Basil Corner");
    expect(writeText.mock.calls[0][0]).not.toContain("SECRET STORED TEXT");
    await click(within(await details(0)).getByRole("button", { name: "Copy email" }));
    expect(writeText.mock.calls[1]).toEqual(["basilcorner@example.com"]);
  });

  it.each(["done", "failed"] as const)("contract: the admin's own %s report has no copy buttons", async (status) => {
    await open(state({ reports: [report(1, { account: "admin", status })] }));
    expect(rowNames()).toEqual(["Admin"]);
    const opened = await details(0);
    expect(within(opened).queryAllByRole("button", { name: /copy/i })).toHaveLength(0);
  });
});

// ================================================================ AC-16 / AC-18 / AC-25
describe("AC-16 text from users is plain text", () => {
  it("AC-16: markup in names, emails, addresses and errors is shown literally", async () => {
    const script = "<script>window.hacked = 1</script>";
    const img = '<img src="x" onerror="window.hacked = 1">';
    await open(state({
      requests: [request(1, script, { email: "<u>a</u>@example.com", business_address: img })],
      reports: [report(2, { business_name: img, status: "failed", error: script })],
      owners: [owner(1, script)],
    }));
    const asked = tid("need-request").textContent!;
    expect(asked).toContain(script);
    expect(asked).toContain("<u>a</u>@example.com");
    expect(asked).toContain(img);
    expect(caption()).toContain(img);
    expect(words(ownerButtons()[0])).toContain(script);
    expect((await details(0)).textContent).toContain(script);
    expect(rowNames()).toEqual([img]);
    expect(tid("dashboard-panel").querySelector("script, img[src='x'], u")).toBeNull();
    expect((window as any).hacked).toBeUndefined();
  });
});

describe("AC-18 and AC-25", () => {
  it("AC-18: nothing yet: Nothing needs you, zeros, $0.00, an empty rail and no error", async () => {
    await open(state());
    expect(title()).toBe("Nothing needs you");
    expect(totals()).toEqual(["0", "0", "0"]);
    expect(squash(tid("total-cost").textContent)).toContain("$0.00");
    expect(caption()).toBe("Reports will hang here as owners make them");
    expect(maybe("dashboard-error")).toBeNull();
    expect(maybe("dashboard-loading")).toBeNull();
    expect(cards()).toHaveLength(0);
    expect(rows()).toHaveLength(0);
    expect(ownerButtons()).toHaveLength(0);
  });

  it("AC-25: 200 owners and 2,000 reports: right numbers, and the page stays usable", async () => {
    const reports = Array.from({ length: 2000 }, (_, i) =>
      report(5000 - i, {
        business_name: `Diner ${(i % 200) + 1}`,
        status: i % 5 === 3 ? "failed" : i % 5 === 4 ? "running" : "done",
      }));
    await open(state({ reports, owners: manyOwners(200) }));
    expect(totals()).toEqual(["1200", "400", "400"]);
    expect(title()).toBe("400 things need you");
    expect(cards()).toHaveLength(5);
    expect(rows()).toHaveLength(8);
    expect(ownerButtons()).toHaveLength(5);
    await click(button("Show more"));
    expect(rows()).toHaveLength(28);
  }, 30_000);
});
