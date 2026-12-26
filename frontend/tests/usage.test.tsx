/** Monthly report count and limit, frontend (specs/monthly-report-limit.md: AC-7, AC-8, AC-12, AC-13). */
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import {
  ADMIN, callsOf, chooseFile, clickGenerate, fakeRes, maybe, rep, renderApp, setValue, setupFetch,
  tick, tid,
} from "./helpers";

const GENERIC = "Something went wrong. Please try again.";
const RANGE = "Enter a whole number from 1 to 100.";
const REFUSED = "You've used all 5 reports for December. You can make more on January 1.";

// "resets_on" is a plain date; run west of UTC so parsing it as a UTC instant would show.
let oldTz: string | undefined;
beforeAll(() => {
  oldTz = process.env.TZ;
  process.env.TZ = "America/Los_Angeles";
});
afterAll(() => {
  if (oldTz === undefined) delete process.env.TZ;
  else process.env.TZ = oldTz;
});

function deferred() {
  let resolve!: (v: unknown) => void;
  const promise = new Promise((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function usage(remaining: number, limit = 5, resets_on = "2027-01-01") {
  return { used: limit - remaining, limit, remaining, resets_on };
}

const ok = (body: unknown) => () => fakeRes(200, body);
const note = () => tid("usage-note").textContent!.trim();
const button = () => tid("generate-button") as HTMLButtonElement;
const usageGets = (f: any) => callsOf(f, "GET", "/api/usage");
const posts = (f: any) => callsOf(f, "POST", "/api/reports");

/** Each entry answers one GET /api/usage; the last one repeats. */
function ownerFetch(answers: Array<() => any>, opts: Parameters<typeof setupFetch>[0] = {}) {
  let n = 0;
  return setupFetch({
    ...opts,
    route: (url, method) => {
      if (url === "/api/usage" && method === "GET") {
        return answers[Math.min(n++, answers.length - 1)]();
      }
      return undefined;
    },
  });
}

async function submit() {
  chooseFile();
  setValue("name-input", "Harbor Lane");
  clickGenerate();
  await tick(0);
}

const done = () => rep({ status: "done", finished_at: "2026-12-19T10:01:00Z" });
const failed = () => rep({ status: "failed", error: "model reply cut off" });

// ================================================================ AC-7
describe("AC-7 usage note", () => {
  it.each([
    [usage(5), "5 of 5 reports left this month.", false],
    [usage(1), "1 of 5 reports left this month.", false],
    [usage(3, 12), "3 of 12 reports left this month.", false],
    // literal reading of "<n> of <limit> reports left this month." with a limit of 1
    [usage(1, 1), "1 of 1 reports left this month.", false],
    [usage(0), "You've used all 5 reports for this month. You can make more on January 1.", true],
    [usage(0, 1), "You've used your 1 report for this month. You can make more on January 1.", true],
    [
      usage(0, 2, "2026-08-01"),
      "You've used all 2 reports for this month. You can make more on August 1.", true,
    ],
    [
      usage(0, 100, "2027-03-01"),
      "You've used all 100 reports for this month. You can make more on March 1.", true,
    ],
    // the limit was lowered below what was used
    [
      { used: 4, limit: 2, remaining: 0, resets_on: "2027-01-01" },
      "You've used all 2 reports for this month. You can make more on January 1.", true,
    ],
  ])("AC-7: %j", async (body, text, disabled) => {
    const f = ownerFetch([ok(body)]);
    await renderApp();
    expect(note()).toBe(text);
    expect(button().disabled).toBe(disabled);
    await tick(10_000);
    expect(usageGets(f)).toHaveLength(1);
  });

  it("AC-7: nothing can be submitted at 0", async () => {
    const f = ownerFetch([ok(usage(0))]);
    await renderApp();
    await submit();
    expect(button().disabled).toBe(true);
    expect(posts(f)).toHaveLength(0);
  });

  it("AC-7: no usage request before login", async () => {
    const f = ownerFetch([ok(usage(5))], { me: null });
    await renderApp();
    expect(tid("login-tab")).toBeInTheDocument();
    expect(usageGets(f)).toHaveLength(0);
    expect(maybe("usage-note")).toBeNull();
  });

  it("AC-7: reloads after a report is accepted and again when it finishes, not while polling", async () => {
    const f = ownerFetch([ok(usage(2)), ok(usage(1)), ok(usage(1))], {
      polls: [rep(), rep(), done()],
    });
    await renderApp();
    expect(usageGets(f)).toHaveLength(1);
    await submit();
    expect(usageGets(f)).toHaveLength(2);
    expect(note()).toBe("1 of 5 reports left this month.");
    await tick(2000);
    await tick(2000);
    expect(usageGets(f)).toHaveLength(2);
    await tick(2000);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(usageGets(f)).toHaveLength(3);
    await tick(10_000);
    expect(usageGets(f)).toHaveLength(3);
    expect(button().disabled).toBe(false);
  });

  it("AC-7: taking the last report shows the used-up note and keeps the button disabled after it finishes", async () => {
    ownerFetch([ok(usage(1)), ok(usage(0))], { polls: [done()] });
    await renderApp();
    await submit();
    await tick(2000);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(note()).toBe(
      "You've used all 5 reports for this month. You can make more on January 1.");
    expect(button().disabled).toBe(true);
  });

  it("AC-7: reloads when a report fails, which gives the report back", async () => {
    const f = ownerFetch([ok(usage(1)), ok(usage(0)), ok(usage(1))], { polls: [failed()] });
    await renderApp();
    await submit();
    expect(note()).toContain("You've used all 5 reports");
    expect(button().disabled).toBe(true);
    await tick(2000);
    expect(tid("job-error")).toHaveTextContent("model reply cut off");
    expect(usageGets(f)).toHaveLength(3);
    expect(note()).toBe("1 of 5 reports left this month.");
    expect(button().disabled).toBe(false);
  });

  it("AC-7: a report that is already finished in the 202 also refreshes the note", async () => {
    const f = ownerFetch([ok(usage(3)), ok(usage(2))], { post: () => fakeRes(202, done()) });
    await renderApp();
    await submit();
    expect(usageGets(f).length).toBeGreaterThanOrEqual(2);
    expect(note()).toBe("2 of 5 reports left this month.");
  });

  it("AC-7: a 429 shows its text with the submit errors and reloads usage", async () => {
    const f = ownerFetch([ok(usage(1)), ok(usage(0))], {
      post: () => fakeRes(429, { error: REFUSED }),
    });
    await renderApp();
    await submit();
    expect(tid("form-error").textContent!.trim()).toBe(REFUSED);
    expect(usageGets(f)).toHaveLength(2);
    expect(note()).toBe(
      "You've used all 5 reports for this month. You can make more on January 1.");
    expect(button().disabled).toBe(true);
    expect(maybe("login-tab")).toBeNull();
  });

  it.each([
    [400, "No reviews could be converted from this file."],
    [409, "A report is already being generated. Try again when it finishes."],
  ])("AC-7: a %i does not reload usage (not in the spec's list)", async (status, error) => {
    const f = ownerFetch([ok(usage(2))], { post: () => fakeRes(status, { error }) });
    await renderApp();
    await submit();
    expect(tid("form-error")).toHaveTextContent(error);
    expect(usageGets(f)).toHaveLength(1);
    expect(note()).toBe("2 of 5 reports left this month.");
  });

  it("AC-7: a 401 on the first usage request returns to the login screen", async () => {
    ownerFetch([() => fakeRes(401, { error: "Not logged in." })]);
    await renderApp();
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
    expect(maybe("usage-note")).toBeNull();
  });

  it("AC-7: a 401 on a later usage request returns to the login screen", async () => {
    ownerFetch([ok(usage(2)), () => fakeRes(401, { error: "Not logged in." })], {
      post: () => fakeRes(429, { error: REFUSED }),
    });
    await renderApp();
    await submit();
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
  });

  it("AC-7: an admin has no note and never asks for usage", async () => {
    const f = ownerFetch([ok({ used: 9, limit: null, remaining: null, resets_on: "2027-01-01" })], {
      me: ADMIN,
      polls: [done()],
    });
    await renderApp();
    fireEvent.click(tid("reports-link")); // an admin lands on the dashboard
    await tick(0);
    expect(maybe("usage-note")).toBeNull();
    expect(button().disabled).toBe(false);
    await submit();
    await tick(2000);
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(maybe("usage-note")).toBeNull();
    expect(usageGets(f)).toHaveLength(0);
  });
});

// ================================================================ AC-13
describe("AC-13 usage fails to load", () => {
  it.each([
    ["a 500", () => fakeRes(500, { error: "Database is locked." })],
    ["a 404", () => fakeRes(404, { error: "not found" })],
    ["an HTML 500", () => fakeRes(500, "<html>boom</html>", { raw: true })],
    ["an HTML 200", () => fakeRes(200, "<html>hi</html>", { raw: true })],
    ["a network failure", () => Promise.reject(new TypeError("offline"))],
  ])("AC-13: %s leaves no note and a working button", async (_name, answer) => {
    const f = ownerFetch([answer as () => any]);
    await renderApp();
    expect(maybe("usage-note")).toBeNull();
    expect(button().disabled).toBe(false);
    await submit();
    expect(posts(f)).toHaveLength(1);
    expect(tid("status")).toHaveTextContent("Generating your report…");
  });

  it("AC-13: the server's 429 still shows when usage can't be loaded", async () => {
    ownerFetch([() => fakeRes(500, {})], { post: () => fakeRes(429, { error: REFUSED }) });
    await renderApp();
    await submit();
    expect(tid("form-error").textContent!.trim()).toBe(REFUSED);
    expect(maybe("usage-note")).toBeNull();
    expect(button().disabled).toBe(false);
  });
});

// ================================================================ Owners panel
function ownerObj(over: Record<string, unknown> = {}) {
  return {
    id: 21,
    email: "first@example.com",
    business_name: "First Bistro",
    business_address: "1 First St, Seattle, WA",
    status: "approved",
    reason: null,
    created_at: "2026-12-10T12:30:00Z",
    report_count: 9,
    last_report_at: "2026-12-15T12:00:00Z",
    month_count: 5,
    report_limit: 5,
    ...over,
  };
}

const OWNERS = [
  ownerObj(),
  ownerObj({
    id: 35, email: "second@example.com", business_name: "Second Noodles",
    month_count: 2, report_limit: 7,
  }),
];

/** `put` answers PUT .../limit; by default it echoes the new limit on the matching owner. */
function adminFetch(opts: {
  owners?: ReturnType<typeof ownerObj>[];
  put?: (id: number, limit: number) => any;
} = {}) {
  const rows = opts.owners ?? OWNERS;
  return setupFetch({
    me: ADMIN,
    route: (url, method, init) => {
      if (url === "/api/admin/owners" && method === "GET") return fakeRes(200, rows);
      const m = url.match(/^\/api\/admin\/owners\/(\d+)\/limit$/);
      if (m && method === "PUT") {
        const id = Number(m[1]);
        const { limit } = JSON.parse(init!.body as string);
        return opts.put
          ? opts.put(id, limit)
          : fakeRes(200, { ...rows.find((o) => o.id === id)!, report_limit: limit });
      }
      return undefined;
    },
  });
}

const items = () => screen.getAllByTestId("owner-item");
const inRow = (i: number, id: string) => within(items()[i]).getByTestId(id);
const queryRow = (i: number, id: string) => within(items()[i]).queryByTestId(id);
const monthText = (i: number) => inRow(i, "owner-month").textContent!.trim();
const field = () => tid("limit-input") as HTMLInputElement;
const puts = (f: any) => callsOf(f, "PUT", /./);
const listGets = (f: any) => callsOf(f, "GET", "/api/admin/owners");

async function click(el: HTMLElement) {
  fireEvent.click(el);
  await tick(0);
}

async function openPanel() {
  await renderApp();
  await click(tid("owners-link"));
}

/** Enter in the field, including the browser's implicit form submission, which jsdom lacks. */
async function pressEnter() {
  const input = field();
  const notPrevented = fireEvent.keyDown(input, { key: "Enter", code: "Enter" });
  if (notPrevented && input.form) fireEvent.submit(input.form);
  await tick(0);
}

async function pressEscape() {
  fireEvent.keyDown(field(), { key: "Escape", code: "Escape" });
  await tick(0);
}

async function change(value: string, row = 0) {
  await click(inRow(row, "change-limit"));
  setValue("limit-input", value);
}

function expectClosed() {
  for (const id of ["limit-input", "save-limit", "cancel-limit", "limit-error"]) {
    expect(maybe(id)).toBeNull();
  }
}

describe("owners panel: month count", () => {
  it.each([
    [0, 5, false],
    [4, 5, false],
    [5, 5, true],
    [6, 5, true],
    [4, 2, true],
    [1, 1, true],
    [99, 100, false],
  ])("AC-5/AC-8: %i of %i, limit reached: %s", async (month_count, report_limit, reached) => {
    adminFetch({ owners: [ownerObj({ month_count, report_limit })] });
    await openPanel();
    const text = `${month_count} of ${report_limit} this month`;
    if (reached) {
      expect(monthText(0).startsWith(text)).toBe(true);
      expect(items()[0]).toHaveTextContent("Limit reached");
    } else {
      expect(monthText(0)).toBe(text);
      expect(items()[0]).not.toHaveTextContent("Limit reached");
    }
  });

  it("AC-8: each row has owner-month under the report count and a closed Change limit button", async () => {
    const f = adminFetch();
    await openPanel();
    expect(items()).toHaveLength(2);
    for (const i of [0, 1]) {
      const reports = inRow(i, "owner-reports");
      expect(reports.textContent!.trim()).toBe("9 reports");
      expect(reports.compareDocumentPosition(inRow(i, "owner-month"))
        & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      const b = inRow(i, "change-limit");
      expect(b.tagName).toBe("BUTTON");
      expect(b.textContent!.trim()).toBe("Change limit");
    }
    expect(monthText(1)).toBe("2 of 7 this month");
    expectClosed();
    expect(puts(f)).toHaveLength(0);
  });
});

// ================================================================ AC-8
describe("AC-8 changing a limit", () => {
  it("AC-8: opens in that row only, as a labelled, filled and focused number field", async () => {
    const f = adminFetch();
    await openPanel();
    await click(inRow(1, "change-limit"));
    expect(screen.getAllByTestId("limit-input")).toHaveLength(1);
    expect(queryRow(0, "limit-input")).toBeNull();
    expect(queryRow(0, "save-limit")).toBeNull();
    const input = inRow(1, "limit-input") as HTMLInputElement;
    expect(input.type).toBe("number");
    expect(input.value).toBe("7");
    expect(within(items()[1]).getByLabelText("Reports per month")).toBe(input);
    expect(inRow(1, "save-limit").textContent!.trim()).toBe("Save");
    expect(inRow(1, "cancel-limit").textContent!.trim()).toBe("Cancel");
    expect(maybe("limit-error")).toBeNull();
    expect(document.activeElement).toBe(input);
    expect(puts(f)).toHaveLength(0);
  });

  it.each(["Save", "Enter"])("AC-8: 5 to 8 with %s sends one PUT and updates only that row", async (how) => {
    const f = adminFetch();
    await openPanel();
    const otherRow = items()[1].innerHTML;
    const summary = tid("owners-summary").textContent;
    await change("8");
    if (how === "Save") await click(tid("save-limit"));
    else await pressEnter();
    await tick(5000);
    expect(puts(f)).toHaveLength(1);
    expect(puts(f)[0][0]).toBe("/api/admin/owners/21/limit");
    expect(JSON.parse(puts(f)[0][1].body)).toEqual({ limit: 8 });
    expect(listGets(f)).toHaveLength(1);
    expect(monthText(0)).toBe("5 of 8 this month");
    expect(items()[0]).not.toHaveTextContent("Limit reached");
    expect(items()[1].innerHTML).toBe(otherRow);
    expect(tid("owners-summary").textContent).toBe(summary);
    expectClosed();
    expect(document.activeElement).toBe(inRow(0, "change-limit"));
  });

  it("AC-8: the row shows the values the server returned", async () => {
    adminFetch({
      put: () => fakeRes(200, OWNERS[1] && { ...OWNERS[1], month_count: 6, report_limit: 9, report_count: 11 }),
    });
    await openPanel();
    await change("8", 1);
    await click(tid("save-limit"));
    expect(monthText(1)).toBe("6 of 9 this month");
    expect(inRow(1, "owner-reports").textContent!.trim()).toBe("11 reports");
    expect(monthText(0).startsWith("5 of 5 this month")).toBe(true);
    expect(document.activeElement).toBe(inRow(1, "change-limit"));
  });

  it("AC-8: lowering below what was used shows Limit reached", async () => {
    adminFetch();
    await openPanel();
    await change("1", 1);
    await click(tid("save-limit"));
    expect(monthText(1).startsWith("2 of 1 this month")).toBe(true);
    expect(items()[1]).toHaveTextContent("Limit reached");
  });

  it.each(["Cancel", "Escape"])("AC-8: %s sends nothing, restores focus and keeps the old limit", async (how) => {
    const f = adminFetch();
    await openPanel();
    await change("8");
    if (how === "Cancel") await click(tid("cancel-limit"));
    else await pressEscape();
    expectClosed();
    expect(puts(f)).toHaveLength(0);
    expect(monthText(0).startsWith("5 of 5 this month")).toBe(true);
    expect(document.activeElement).toBe(inRow(0, "change-limit"));
    await click(inRow(0, "change-limit"));
    expect(field().value).toBe("5");
  });

  it("AC-8: Save is disabled while the PUT runs and only one is sent", async () => {
    const d = deferred();
    const f = adminFetch({ put: () => d.promise });
    await openPanel();
    await change("8");
    await click(tid("save-limit"));
    expect((tid("save-limit") as HTMLButtonElement).disabled).toBe(true);
    await click(tid("save-limit"));
    await pressEnter();
    expect(puts(f)).toHaveLength(1);
    d.resolve(fakeRes(200, { ...OWNERS[0], report_limit: 8 }));
    await tick(0);
    expectClosed();
    expect(monthText(0)).toBe("5 of 8 this month");
  });
});

// ================================================================ AC-12
describe("AC-12 bad limits and failures", () => {
  // jsdom turns "abc" in a number field into "", as a browser does
  it.each(["", "0", "101", "2.5", "abc", "-1"])("AC-12: %j shows the error and sends nothing", async (value) => {
    const f = adminFetch();
    await openPanel();
    await change(value);
    await click(tid("save-limit"));
    expect(inRow(0, "limit-error").textContent!.trim()).toBe(RANGE);
    expect(maybe("limit-input")).not.toBeNull();
    await pressEnter();
    expect(tid("limit-error").textContent!.trim()).toBe(RANGE);
    expect(puts(f)).toHaveLength(0);
    expect(monthText(0).startsWith("5 of 5 this month")).toBe(true);
  });

  it.each(["1", "100"])("AC-12: the boundary %s is sent", async (value) => {
    const f = adminFetch();
    await openPanel();
    await change(value);
    await click(tid("save-limit"));
    expect(puts(f)).toHaveLength(1);
    expect(JSON.parse(puts(f)[0][1].body)).toEqual({ limit: Number(value) });
    expect(maybe("limit-error")).toBeNull();
  });

  it("AC-12: an error is gone after Cancel and reopening", async () => {
    adminFetch();
    await openPanel();
    await change("0");
    await click(tid("save-limit"));
    await click(tid("cancel-limit"));
    await click(inRow(0, "change-limit"));
    expect(maybe("limit-error")).toBeNull();
    expect(field().value).toBe("5");
  });

  it.each([
    ["a 400", () => fakeRes(400, { error: RANGE }), RANGE],
    ["a 404", () => fakeRes(404, { error: "Owner not found." }), "Owner not found."],
    ["a 403", () => fakeRes(403, { error: "Admin access required." }), "Admin access required."],
    ["a 500 without a text", () => fakeRes(500, {}), GENERIC],
    ["an HTML 500", () => fakeRes(500, "<html>boom</html>", { raw: true }), GENERIC],
    ["a network failure", () => Promise.reject(new TypeError("offline")), GENERIC],
  ])("AC-12: %s keeps the field open with the error, and Save works again", async (_n, answer, message) => {
    let calls = 0;
    const f = adminFetch({
      put: (_id, limit) =>
        calls++ === 0 ? (answer as () => any)() : fakeRes(200, { ...OWNERS[0], report_limit: limit }),
    });
    await openPanel();
    await change("8");
    await click(tid("save-limit"));
    expect(inRow(0, "limit-error").textContent!.trim()).toBe(message);
    expect(inRow(0, "limit-input")).toBeInTheDocument();
    expect((tid("save-limit") as HTMLButtonElement).disabled).toBe(false);
    expect(monthText(0).startsWith("5 of 5 this month")).toBe(true);
    expect(maybe("login-tab")).toBeNull();
    setValue("limit-input", "8");
    await click(tid("save-limit"));
    expect(puts(f)).toHaveLength(2);
    expectClosed();
    expect(monthText(0)).toBe("5 of 8 this month");
  });

  it("AC-12: a 401 on save returns to the login screen", async () => {
    adminFetch({ put: () => fakeRes(401, { error: "Not logged in." }) });
    await openPanel();
    await change("8");
    await click(tid("save-limit"));
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("owners-panel")).toBeNull();
  });
});
