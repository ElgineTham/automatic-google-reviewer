/**
 * Follow-up tests for specs/admin-dashboard-redesign.md: AC-7 on the chart, clarifications 11-14,
 * 16 (only what jsdom can show) and 17, late answers, focus, refused Undo, over-limit bars,
 * See report under filters, a vanished owner, motion, report times and full owners.
 *
 * jsdom lays nothing out: widths, scrolling and what is on screen are checked in Chrome.
 * Where the spec gives no wording, the approved mockup's wording is used.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { callsOf, fakeRes, maybe, setValue, tick, tid } from "./helpers";
import {
  body, button, click, dashboardGets, day, deferred, details, maybeButton, NOW, open, owner,
  ownerButton, ownerButtons, press, report, request, rowNames, rows, squash, state, toggle, URL,
  words, type Override, type Report, type State,
} from "./dashboard.server";

const title = () => squash(tid("needs-title").textContent);
const page = () => squash(tid("dashboard-panel").textContent);
const done = () => squash(tid("needs-done").textContent);
const cards = () =>
  Array.from(document.querySelectorAll<HTMLElement>(
    '[data-testid="need-request"], [data-testid="need-failure"]'));
const card = (name: string) => cards().find((c) => c.textContent!.includes(name))!;
const inCard = (name: string, id: string) => within(card(name)).getByTestId(id);
const disabled = (el: Element) => el.matches(':disabled, [aria-disabled="true"]');
const total = (id: string) =>
  (tid(id).matches("[data-value]") ? tid(id) : tid(id).querySelector("[data-value]"))!
    .getAttribute("data-value");
const activeIsBody = () =>
  document.activeElement === document.body || document.activeElement === null;
const search = async (text: string) => {
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: text } });
  await tick(0);
};
const searchValue = () => (screen.getByRole("searchbox") as HTMLInputElement).value;
const pressed = (name: string) => button(name).getAttribute("aria-pressed");

const failure = (id: number, name: string, over: Partial<Report> = {}) =>
  report(id, { business_name: name, status: "failed", ...over });

const queueState = () =>
  state({
    requests: [request(11, "Lemon Street Bakery"), request(12, "Paper Crane Sushi")],
    reports: [failure(5, "Basil Corner"), failure(4, "Orchard Grill"), report(3)],
  });

/** Each entry answers one GET of the dashboard; after the list the stateful server answers. */
function gets(...list: Array<() => any>): Override {
  let n = 0;
  return (url, method) => (url === URL && method === "GET" ? list[n++]?.() : undefined);
}

// ---------------------------------------------------------------- owner editor
const rowOf = (name: string) => ownerButton(name).closest("li")! as HTMLElement;
const save = (name: string) => within(rowOf(name)).getByRole("button", { name: /^Saved?$/ });
const minus = (name: string) => within(rowOf(name)).getByRole("button", { name: /^(One fewer|−)$/ });
const plus = (name: string) => within(rowOf(name)).getByRole("button", { name: /^(One more|\+)$/ });
const limitPuts = (f: any) => callsOf(f, "PUT", /\/limit$/);
const sent = (call: any[]) => (call[1].body === undefined ? undefined : JSON.parse(call[1].body));

/** The number in the open owner's editor: a field's value, or the one element that is a number. */
function editorLimit(name: string): string {
  const li = rowOf(name);
  const field = li.querySelector<HTMLInputElement>('input, [role="spinbutton"]');
  if (field) return field.value ?? field.getAttribute("aria-valuenow")!;
  const numbers = Array.from(li.querySelectorAll("*")).filter(
    (el) => !ownerButton(name).contains(el) && el.children.length === 0 &&
      /^\d+$/.test(squash(el.textContent)));
  expect(numbers, "one number in the editor").toHaveLength(1);
  return squash(numbers[0].textContent);
}

const oneOwner = (limit = 5, count = 1) =>
  state({
    reports: [report(1, { business_name: "Basil Corner", owner_id: 2 })],
    owners: [owner(2, "Basil Corner", { report_limit: limit, month_count: count })],
  });
const setLimit = (s: State, limit: number) => {
  s.owners = s.owners.map((o) => ({ ...o, report_limit: limit }));
};
const used = () => words(ownerButton("Basil Corner")).match(/\d+ of \d+ used/)![0];

describe("clarification 11: the open owner's limit", () => {
  async function opened(s = oneOwner()) {
    const got = await open(s);
    await click(ownerButton("Basil Corner"));
    return got;
  }

  it("Save is enabled only when the number differs from the server's limit", async () => {
    await opened();
    expect(editorLimit("Basil Corner")).toBe("5");
    expect(disabled(save("Basil Corner"))).toBe(true);
    await click(plus("Basil Corner"));
    expect(editorLimit("Basil Corner")).toBe("6");
    expect(disabled(save("Basil Corner"))).toBe(false);
    await click(minus("Basil Corner"));
    expect(disabled(save("Basil Corner"))).toBe(true);
  });

  it("an untouched number follows the server after a refresh", async () => {
    const { f, s } = await opened();
    setLimit(s, 9);
    await click("refresh-dashboard");
    expect(editorLimit("Basil Corner")).toBe("9");
    expect(used()).toBe("1 of 9 used");
    expect(disabled(save("Basil Corner"))).toBe(true);
    expect(limitPuts(f)).toHaveLength(0);
  });

  it("an unsaved number stays, and the row shows usage against it", async () => {
    const { f, s } = await opened();
    await click(plus("Basil Corner"));
    await click(plus("Basil Corner"));
    setLimit(s, 9);
    await click("refresh-dashboard");
    expect(editorLimit("Basil Corner")).toBe("7");
    expect(used()).toBe("1 of 7 used");
    expect(disabled(save("Basil Corner"))).toBe(false);
    await click(save("Basil Corner"));
    expect(sent(limitPuts(f)[0])).toEqual({ limit: 7 });
    expect(used()).toBe("1 of 7 used");
    expect(disabled(save("Basil Corner"))).toBe(true);
  });

  it("Save is disabled when the server's latest limit has become the unsaved number", async () => {
    const { s } = await opened();
    await click(plus("Basil Corner"));
    setLimit(s, 6);
    await click("refresh-dashboard");
    expect(editorLimit("Basil Corner")).toBe("6");
    expect(disabled(save("Basil Corner"))).toBe(true);
  });

  it("a limit saved while a refresh is pending is not overwritten by that older answer", async () => {
    const s = oneOwner();
    const d = deferred();
    const older = body(s);
    await open(s, gets(() => fakeRes(200, older), () => d.promise));
    await click("refresh-dashboard");
    await click(ownerButton("Basil Corner"));
    await click(plus("Basil Corner"));
    await click(save("Basil Corner"));
    expect(used()).toBe("1 of 6 used");
    d.resolve(fakeRes(200, older));
    await tick(0);
    expect(used()).toBe("1 of 6 used");
    expect(editorLimit("Basil Corner")).toBe("6");
    expect(disabled(save("Basil Corner"))).toBe(true);
  });
});

// ---------------------------------------------------------------- late answers
describe("an older answer that arrives first", () => {
  const sized = (n: number) =>
    state({ reports: Array.from({ length: n }, (_, i) => report(i + 1, { business_name: `N${n}` })) });

  it.each([
    ["data", (d: ReturnType<typeof deferred>) => d.resolve(fakeRes(200, body(sized(3))))],
    ["a 500", (d: ReturnType<typeof deferred>) => d.resolve(fakeRes(500, { error: "Older boom" }))],
    ["a network failure", (d: ReturnType<typeof deferred>) => d.reject(new TypeError("offline"))],
  ])("%s from the older refresh is not shown", async (_n, finish) => {
    const a = deferred();
    const b = deferred();
    await open(sized(1), gets(() => fakeRes(200, body(sized(1))), () => a.promise, () => b.promise));
    await click("refresh-dashboard");
    await click("refresh-dashboard");
    vi.setSystemTime(new Date("2026-12-24T00:20:00Z"));
    finish(a);
    await tick(0);
    expect(total("total-done")).toBe("1");
    expect(maybe("dashboard-error")).toBeNull();
    expect(squash(tid("dashboard-updated").textContent)).toBe("Updated 4:05 PM");
    b.resolve(fakeRes(200, body(sized(2))));
    await tick(0);
    expect(total("total-done")).toBe("2");
    expect(maybe("dashboard-error")).toBeNull();
  });
});

// ---------------------------------------------------------------- focus
/** What a real browser does and jsdom doesn't: a focused button that gets disabled loses focus. */
function blurIfDisabled() {
  const el = document.activeElement as HTMLButtonElement | null;
  if (el && el.matches(":disabled")) {
    el.disabled = false;
    el.blur();
    el.disabled = true;
  }
}

describe("focus after a failed action", () => {
  it("control: the simulated blur leaves focus on the body when nothing puts it back", () => {
    const b = document.body.appendChild(document.createElement("button"));
    b.focus();
    b.disabled = true;
    blurIfDisabled();
    b.disabled = false;
    expect(activeIsBody()).toBe(true);
    b.remove();
  });

  const FAILURES: Array<[string, (d: ReturnType<typeof deferred>) => void]> = [
    ["500", (d) => d.resolve(fakeRes(500, { error: "Database is locked." }))],
    ["network failure", (d) => d.reject(new TypeError("offline"))],
    ["409", (d) => d.resolve(fakeRes(409, { error: "This request has already been decided." }))],
  ];
  const ACTIONS: Array<[string, RegExp, () => Promise<void>]> = [
    ["approve", /\/approve$/, () => press(inCard("Lemon Street Bakery", "need-approve"))],
    ["reject", /\/reject$/, async () => {
      await press(inCard("Lemon Street Bakery", "need-reject"));
      setValue("need-reason", "No");
      await press("need-reject-confirm");
    }],
    ["Handled", /\/handled$/, () => press(inCard("Basil Corner", "need-handled"))],
    ["Undo", /\/undo$/, async () => {
      await press(inCard("Lemon Street Bakery", "need-approve"));
      await press("needs-undo");
    }],
  ];

  describe.each(ACTIONS)("%s", (_name, url, act) => {
    it.each(FAILURES)("is not on the page body after a %s", async (_f, fail) => {
      const d = deferred();
      await open(queueState(), (u) => (url.test(u) ? d.promise : undefined));
      await act();
      blurIfDisabled();
      fail(d);
      await tick(0);
      expect(activeIsBody()).toBe(false);
    });
  });

  it.each(FAILURES)("is not on the page body after Save fails with a %s", async (_f, fail) => {
    const d = deferred();
    await open(oneOwner(), (u) => (u.endsWith("/limit") ? d.promise : undefined));
    await click(ownerButton("Basil Corner"));
    await click(plus("Basil Corner"));
    await press(save("Basil Corner"));
    blurIfDisabled();
    fail(d);
    await tick(0);
    expect(activeIsBody()).toBe(false);
  });
});

// ---------------------------------------------------------------- Undo
describe("Undo", () => {
  it("a refused Undo (409) reloads the data and keeps the message", async () => {
    const message = "Too late to undo.";
    const s = queueState();
    const { f } = await open(s, (u) => {
      if (!u.endsWith("/undo")) return undefined;
      s.requests = s.requests.filter((q) => q.id !== 12); // another admin, meanwhile
      return fakeRes(409, { error: message });
    });
    await click(inCard("Lemon Street Bakery", "need-approve"));
    const before = dashboardGets(f).length;
    expect(card("Paper Crane Sushi")).toBeDefined();
    await click("needs-undo");
    expect(dashboardGets(f)).toHaveLength(before + 1);
    expect(card("Paper Crane Sushi")).toBeUndefined();
    expect(title()).toBe("2 things need you");
    expect(done()).toContain(message);
  });

  it.each(["approve", "reject"])(
    "clarification 12: Undo of a %s sends back the answer's decided_at", async (decision) => {
      const decidedAt = "2026-12-23T22:11:09Z";
      const { f } = await open(queueState(), (u) =>
        u.endsWith(`/11/${decision}`)
          ? fakeRes(200, {
              ...request(11, "Lemon Street Bakery"),
              status: decision === "approve" ? "approved" : "rejected",
              reason: decision === "reject" ? "No" : null,
              decided_at: decidedAt,
            })
          : u.endsWith("/undo")
            ? fakeRes(200, {
                ...request(11, "Lemon Street Bakery"), status: "pending", reason: null,
                decided_at: null,
              })
            : undefined);
      await click(inCard("Lemon Street Bakery", `need-${decision}`));
      if (decision === "reject") {
        setValue("need-reason", "No");
        await click("need-reject-confirm");
      }
      await click("needs-undo");
      const [undo] = callsOf(f, "POST", /\/undo$/);
      expect(sent(undo)).toEqual({ decided_at: decidedAt });
    });

  it.each([
    ["succeeds", () => fakeRes(200, {
      ...request(11, "Lemon Street Bakery"), status: "pending", reason: null, decided_at: null,
    })],
    ["is refused", () => fakeRes(409, { error: "This decision has changed since." })],
    ["fails", () => fakeRes(500, { error: "Database is locked." })],
  ])("clarification 12: a late Undo that %s leaves the newer action's message and Undo",
    async (_n, answer) => {
      const d = deferred();
      const { f } = await open(queueState(), (u) => (u.endsWith("/undo") ? d.promise : undefined));
      await click(inCard("Lemon Street Bakery", "need-approve"));
      await click("needs-undo");
      await click(inCard("Basil Corner", "need-handled"));
      const newer = "Basil Corner's failed report is marked as handled.";
      expect(done()).toContain(newer);
      d.resolve(answer());
      await tick(0);
      expect(done()).toContain(newer);
      expect(done()).not.toMatch(/Undone|changed since|Database is locked/);
      await click("needs-undo");
      expect(callsOf(f, "PUT", /\/handled$/).map(sent)).toEqual(
        [{ handled: true }, { handled: false }]);
    });
});

// ---------------------------------------------------------------- the reject field
describe("clarification 13", () => {
  it("the reject field's error disappears when the reason is edited", async () => {
    const message = "Enter a reason for rejecting (1-500 characters).";
    await open(queueState(), (u) =>
      u.endsWith("/reject") ? fakeRes(400, { error: message }) : undefined);
    await click(inCard("Lemon Street Bakery", "need-reject"));
    setValue("need-reason", "r".repeat(501));
    await click("need-reject-confirm");
    expect(card("Lemon Street Bakery").textContent).toContain(message);
    setValue("need-reason", "r".repeat(500));
    await tick(0);
    expect(card("Lemon Street Bakery").textContent).not.toContain(message);
    expect((tid("need-reason") as HTMLInputElement).value).toBe("r".repeat(500));
  });
});

// ---------------------------------------------------------------- "n reports this month"
describe("clarification 14", () => {
  const month = (now: number, last: number) =>
    state({
      reports: [
        ...Array.from({ length: now }, (_, i) =>
          report(500 - i, { status: i === 0 ? "running" : "done" })),
        ...Array.from({ length: last }, (_, i) =>
          report(100 - i, { status: "running", created_at: "2026-11-30T20:00:00Z", day: null })),
      ],
    });

  it("41 reports this month, with nothing from last month", async () => {
    await open(month(41, 0));
    expect(page()).toContain("41 reports this month");
    expect(page()).not.toContain("from last month");
  });

  it.each([1, 2])("%i still running from last month is said apart", async (last) => {
    await open(month(41, last));
    expect(page()).toContain(`41 reports this month and ${last} still running from last month`);
    expect(page()).not.toContain(`${41 + last} reports`);
  });
});

// ---------------------------------------------------------------- the menu at 320 px
describe("clarification 16 (presence only; layout is checked in Chrome)", () => {
  it("every menu item is there and visible on a 320 px screen, on each admin page", async () => {
    vi.stubGlobal("innerWidth", 320);
    vi.stubGlobal("matchMedia", (query: string) => {
      const max = query.match(/max-width:\s*(\d+)/);
      const min = query.match(/min-width:\s*(\d+)/);
      return {
        matches: max ? 320 <= Number(max[1]) : min ? 320 >= Number(min[1])
          : /reduce/.test(query),
        media: query, addEventListener() {}, removeEventListener() {}, addListener() {},
        removeListener() {},
      };
    });
    await open(state(), (u, method) =>
      u === "/api/settings" && method === "GET"
        ? fakeRes(200, { reply_tone: "warm", reply_sign_off: "" }) : undefined);
    const MENU = ["dashboard-link", "reports-link", "owners-link", "settings-button",
      "logout-button"];
    for (const at of ["dashboard-link", "reports-link", "owners-link", "settings-button"]) {
      await click(at);
      for (const id of MENU) {
        expect(tid(id), `${id} on ${at}`).toBeVisible();
        expect(tid(id).closest('[aria-hidden="true"], [inert], details:not([open])'), id).toBeNull();
      }
    }
  });
});

// ---------------------------------------------------------------- the note to the owner
describe("clarification 17", () => {
  async function note(reason: string) {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await open(state({ reports: [failure(1, "Basil Corner", { reason })] }));
    const opened = await details(0);
    await click(within(opened).getByRole("button", { name: "Copy a note to the owner" }));
    return String(writeText.mock.calls[0][0]);
  }

  it.each(["credit", "key"])("the %s note asks the owner to wait, not to try now", async (reason) => {
    const text = await note(reason);
    expect(text).toContain("Basil Corner");
    expect(text).toMatch(/\bwait\b|\bhold off\b/i);
    for (const sentence of text.split(/(?<=[.!?])\s+/)) {
      if (/\btry(ing)?\b.{0,30}\bagain\b|\bretry\b/i.test(sentence)) {
        expect(sentence, "a try-again sentence must put it off").toMatch(
          /wait|hold off|not |n't|n’t|before|until|once|after|when|later/i);
        expect(sentence).not.toMatch(/\bnow\b(?!.*\b(wait|not)\b)|right away/i);
      }
    }
  });
});

// ---------------------------------------------------------------- the owners card
describe("owners card", () => {
  /** Every attribute inside the owner's button, apart from spoken labels, at this month's count. */
  async function drawing(count: number) {
    const { view } = await open(state({
      owners: [owner(1, "Edge", { month_count: count, report_limit: 100 })],
    }));
    expect(words(ownerButton("Edge"))).toContain(`${count} of 100 used`);
    const out = Array.from(ownerButton("Edge").querySelectorAll("*")).map((el) =>
      Array.from(el.attributes)
        .filter((a) => !/^(aria-|title$|data-testid$|id$)/.test(a.name))
        .map((a) => `${a.name}=${a.value}`).sort().join(" "));
    view.unmount();
    return out;
  }

  it("120 used of a limit of 100 is a full bar and no wider", async () => {
    const [half, fullBar, over] = [await drawing(50), await drawing(100), await drawing(120)];
    expect(half, "the drawing shows how full it is").not.toEqual(fullBar);
    expect(over).toEqual(fullBar);
    for (const attributes of over) {
      for (const [, percent] of attributes.matchAll(/([\d.]+)%/g)) {
        expect(Number(percent)).toBeLessThanOrEqual(100);
      }
    }
  });

  const full = (counts: number[]) =>
    state({ owners: counts.map((n, i) => owner(i + 1, `Owner ${i}`, { month_count: n })) });

  it.each([
    [[5, 4, 0], 1], [[5, 7, 4], 2], [[5, 5, 5], 3],
  ])("counts %j of 5 as %i who used every report", async (counts, n) => {
    await open(full(counts));
    expect(page()).toContain(`${n} used every report this month.`);
  });

  it("says nobody did when everyone is one short", async () => {
    await open(full([4, 4]));
    expect(page()).not.toContain("used every report");
    expect(page()).toContain("Everyone has reports left.");
  });

  const five = () =>
    state({
      reports: [
        report(2, { business_name: "Basil Corner", owner_id: 2 }),
        report(1, { business_name: "Copper Pot", owner_id: 4 }),
      ],
      owners: [owner(2, "Basil Corner"), owner(4, "Copper Pot"), owner(5, "Owner C"),
        owner(6, "Owner D"), owner(7, "Owner E"), owner(8, "Owner F"), owner(9, "Owner G")],
    });

  it("a refresh in which the selected owner is gone clears that filter", async () => {
    const { s } = await open(five());
    await click(ownerButton("Basil Corner"));
    expect(rowNames()).toEqual(["Basil Corner"]);
    s.owners = s.owners.filter((o) => o.id !== 2);
    await click("refresh-dashboard");
    expect(rowNames()).toEqual(["Basil Corner", "Copper Pot"]);
    expect(page()).not.toContain("Reports a month");
    expect(maybeButton("Show everything")).toBeNull();
    expect(squash(tid("chart-say").textContent)).not.toContain("Basil Corner");
  });

  it("an owner who moves below the first five stays visible and selected", async () => {
    const { s } = await open(five());
    await click(ownerButton("Basil Corner"));
    s.owners = [...s.owners.slice(1), s.owners[0]];
    await click("refresh-dashboard");
    expect(ownerButtons().some((b) => b.textContent!.includes("Basil Corner"))).toBe(true);
    expect(rowOf("Basil Corner").textContent).toContain("Reports a month");
    expect(rowNames()).toEqual(["Basil Corner"]);
  });
});

// ---------------------------------------------------------------- the report list
describe("See report under filters", () => {
  const s = () =>
    state({
      reports: [
        failure(2, "Basil Corner", { owner_id: 2, error: "the hidden one",
          created_at: "2026-12-10T18:00:00Z" }),
        report(1, { business_name: "Copper Pot", owner_id: 4, created_at: "2026-12-05T18:00:00Z" }),
      ],
      owners: [owner(2, "Basil Corner"), owner(4, "Copper Pot")],
    });
  const FILTERS: Array<[string, () => Promise<void>]> = [
    ["a search", () => search("copper")],
    ["a result", () => click(button("Finished"))],
    ["a day", () => click(day(5))],
    ["an owner", () => click(ownerButton("Copper Pot"))],
    ["all four", async () => {
      await click(ownerButton("Copper Pot"));
      await click(day(5));
      await click(button("Finished"));
      await search("copper");
    }],
  ];

  it.each(FILTERS)("clears %s so that the row is seen", async (_n, narrow) => {
    await open(s());
    await narrow();
    expect(rowNames()).toEqual(["Copper Pot"]);
    await click(inCard("Basil Corner", "need-see"));
    const i = rowNames().indexOf("Basil Corner");
    expect(i).toBeGreaterThanOrEqual(0);
    expect(toggle(rows()[i]).getAttribute("aria-expanded")).toBe("true");
    expect(rows()[i].nextElementSibling!.textContent).toContain("the hidden one");
    expect(searchValue()).toBe("");
    expect(pressed("All")).toBe("true");
    expect(day(5).getAttribute("aria-pressed")).toBe("false");
    expect(page()).not.toContain("Reports a month");
  });
});

describe("time taken", () => {
  it.each([180, 42])("a report of %i seconds says so", async (seconds) => {
    const finished_at = new Date(Date.parse("2026-12-10T18:00:00Z") + seconds * 1000)
      .toISOString().replace(".000Z", "Z");
    await open(state({ reports: [report(1, { finished_at })] }));
    const text = squash((await details(0)).textContent);
    const spans = Array.from(text.matchAll(
      /(\d+)\s*(?:minutes?|mins?|m(?![a-z]))(?:\D{0,6}?(\d+)\s*(?:seconds?|secs?|s(?![a-z])))?|(\d+)\s*(?:seconds?|secs?)/g))
      .map((m) => (m[3] ? Number(m[3]) : Number(m[1]) * 60 + Number(m[2] ?? 0)));
    expect(spans, text).toEqual([seconds]);
  });
});

// ---------------------------------------------------------------- AC-7 on the chart
const onDay = (d: number, id: number, name: string, ownerId: number, status: Report["status"]) =>
  report(id, {
    business_name: name, owner_id: ownerId, status, day: d,
    created_at: `2026-12-${String(d).padStart(2, "0")}T18:00:00Z`,
  });

// day 3 and day 4 are drawn as blocks; day 6 has 13 reports, so three segments
const CHART: Report[] = [
  ...Array.from({ length: 8 }, (_, i) => onDay(6, 690 - i, "Ada Cafe", 1, "done")),
  ...Array.from({ length: 3 }, (_, i) => onDay(6, 670 - i, "Bo Diner", 2, "failed")),
  ...Array.from({ length: 2 }, (_, i) => onDay(6, 660 - i, "Cy Grill", 3, "running")),
  onDay(4, 402, "Ada Cafe", 1, "failed"), onDay(4, 401, "Bo Diner", 2, "done"),
  onDay(3, 304, "Ada Cafe", 1, "done"), onDay(3, 303, "Ada Cafe", 1, "done"),
  onDay(3, 302, "Bo Diner", 2, "done"), onDay(3, 301, "Bo Diner", 2, "failed"),
];
const chartState = () =>
  state({
    reports: CHART,
    owners: [owner(1, "Ada Cafe"), owner(2, "Bo Diner"), owner(3, "Cy Grill")],
  });

interface Filter {
  day?: number;
  who?: "Ada Cafe" | "Bo Diner" | "Cy Grill";
  result?: "Finished" | "Failed" | "Running";
  q?: string;
}
const STATUS = { Finished: "done", Failed: "failed", Running: "running" } as const;
const fits = (r: Report, f: Filter) =>
  (!f.day || r.day === f.day) && (!f.who || r.business_name === f.who) &&
  (!f.result || r.status === STATUS[f.result]) &&
  (!f.q || r.business_name!.toLowerCase().includes(f.q));

const dayMark = (d: number) =>
  document.querySelector<HTMLElement>(`[data-testid="chart-day"][data-day="${d}"]`)!;
const look = (el: Element) =>
  Array.from(el.attributes)
    .filter((a) => a.name === "class" || a.name === "style" || a.name === "opacity" ||
      (a.name.startsWith("data-") && a.name !== "data-testid"))
    .map((a) => `${a.name}=${a.value.split(/\s+/).sort().join(" ")}`).sort().join(";");

/** How each block or segment of each day is drawn, with its wrappers inside the day. */
function drawn() {
  return [3, 4, 6].map((d) => ({
    d,
    day: look(dayMark(d)),
    marks: Array.from(dayMark(d).querySelectorAll(
      '[data-testid="chart-block"], [data-testid="chart-segment"]')).map((el) => {
        const chain: string[] = [];
        for (let e: Element = el; e !== dayMark(d); e = e.parentElement!) chain.push(look(e));
        return {
          kind: el.getAttribute("data-testid")!,
          status: el.getAttribute("data-status")!,
          count: Number(el.getAttribute("data-count") ?? 1),
          look: chain.join("|"),
        };
      }),
  }));
}

/** "day status": how many reports are drawn lit, that is, as without any filter. A day's own look
 * counts too, except on the picked day, which may be marked as picked. */
function litNow(before: ReturnType<typeof drawn>, f: Filter) {
  const out: Record<string, number> = {};
  drawn().forEach((now, i) => {
    const dayDimmed = now.d !== f.day && now.day !== before[i].day;
    now.marks.forEach((m, j) => {
      const lit = !dayDimmed && m.look === before[i].marks[j].look;
      const key = `${now.d} ${m.status}`;
      out[key] = (out[key] ?? 0) + (lit ? m.count : 0);
    });
  });
  return out;
}

function litWanted(f: Filter) {
  const out: Record<string, number> = {};
  for (const r of CHART) {
    const key = `${r.day} ${r.status}`;
    out[key] = (out[key] ?? 0) + (fits(r, f) ? 1 : 0);
  }
  return out;
}

async function apply(f: Filter) {
  if (f.who) await click(ownerButton(f.who));
  if (f.day) await click(day(f.day));
  if (f.result) await click(button(f.result));
  if (f.q) await search(f.q);
}

const COMBINATIONS: Array<[string, Filter]> = [
  ["a day", { day: 3 }],
  ["a day of segments", { day: 6 }],
  ["an owner", { who: "Bo Diner" }],
  ["a result", { result: "Failed" }],
  ["a search", { q: "ada" }],
  ["day and owner", { day: 3, who: "Ada Cafe" }],
  ["day and result", { day: 6, result: "Running" }],
  ["day and search", { day: 4, q: "bo" }],
  ["owner and result", { who: "Bo Diner", result: "Failed" }],
  ["owner and search", { who: "Ada Cafe", q: "cafe" }],
  ["result and search", { result: "Finished", q: "ada" }],
  ["all four", { day: 3, who: "Bo Diner", result: "Finished", q: "bo" }],
  ["all four, matching nothing", { day: 4, who: "Cy Grill", result: "Failed", q: "cy" }],
];

describe("AC-7 the chart under filters", () => {
  it("draws blocks up to 12 a day and segments from 13, with their testids", async () => {
    await open(chartState());
    const [three, four, six] = drawn();
    const short = (d: typeof three) => d.marks.map((m) => `${m.kind} ${m.status} ${m.count}`).sort();
    expect(short(three)).toEqual(["chart-block done 1", "chart-block done 1", "chart-block done 1",
      "chart-block failed 1"]);
    expect(short(four)).toEqual(["chart-block done 1", "chart-block failed 1"]);
    expect(short(six)).toEqual(["chart-segment done 8", "chart-segment failed 3",
      "chart-segment running 2"]);
    for (const segment of dayMark(6).querySelectorAll('[data-testid="chart-segment"]')) {
      expect(segment.hasAttribute("data-lit")).toBe(true);
    }
  });

  it.each(COMBINATIONS)("lights exactly the matching reports under %s", async (_n, f) => {
    await open(chartState());
    const before = drawn();
    await apply(f);
    expect(litNow(before, f)).toEqual(litWanted(f));
    // and the list shows the same reports
    const names = CHART.filter((r) => fits(r, f)).map((r) => r.business_name!);
    expect(rowNames()).toEqual(names.slice(0, 8));
    await click(screen.getAllByRole("button", { name: "Show everything" })[0]);
    expect(litNow(before, {})).toEqual(litWanted({}));
  });

  const sentence = () => squash(tid("chart-say").textContent);
  const WEEKDAY: Record<number, string> = { 3: "Thursday", 4: "Friday", 6: "Sunday" };

  it("invites a choice when nothing is filtered", async () => {
    await open(chartState());
    expect(sentence()).toContain("Pick a day, a number or an owner to see just those reports");
    expect(sentence()).not.toContain("Show everything");
  });

  it.each(COMBINATIONS)("says what is shown under %s", async (_n, f) => {
    await open(chartState());
    await apply(f);
    const text = sentence();
    const matching = CHART.filter((r) => fits(r, f));
    if (f.day) {
      expect(text).toContain(`${WEEKDAY[f.day]}, December ${f.day}:`);
      // what follows the date, up to the buttons
      const list = text.split(`December ${f.day}:`)[1].split(/See \d/)[0];
      for (const name of ["Ada Cafe", "Bo Diner", "Cy Grill"]) {
        expect(list.includes(name), `${name} in "${list}"`)
          .toBe(matching.some((r) => r.business_name === name));
      }
      for (const [status, word] of [["done", "made"], ["failed", "failed"], ["running", "running"]]) {
        expect(list.includes(`(${word})`), `(${word}) in "${list}"`)
          .toBe(matching.some((r) => r.status === status));
      }
      if (!matching.length) expect(list).toContain("no reports");
    } else {
      const what = [f.who, f.result?.toLowerCase(), f.q && `“${f.q}”`].filter(Boolean).join(", ");
      expect(text).toContain(`Showing ${what}`);
    }
    expect(text).toContain(`See ${matching.length} report${matching.length === 1 ? "" : "s"}`);
    expect(text).toContain("Show everything");
  });
});

// ---------------------------------------------------------------- motion
describe("reduced motion", () => {
  const animated: Element[] = [];

  function motion(reduce: boolean) {
    animated.length = 0;
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: /prefers-reduced-motion:\s*reduce/.test(query) ? reduce
        : /prefers-reduced-motion:\s*no-preference/.test(query) ? !reduce : false,
      media: query, onchange: null, addEventListener() {}, removeEventListener() {},
      addListener() {}, removeListener() {}, dispatchEvent: () => false,
    }));
    // jsdom has no element.animate; this one finishes at once
    (Element.prototype as any).animate = function (this: Element) {
      animated.push(this);
      const animation: any = {
        cancel() {}, finish() {}, pause() {}, play() {}, commitStyles() {}, persist() {},
        addEventListener(_type: string, fn: () => void) { setTimeout(fn, 0); },
        removeEventListener() {},
        set onfinish(fn: () => void) { setTimeout(fn, 0); },
      };
      animation.finished = Promise.resolve(animation);
      return animation;
    };
  }
  afterEach(() => {
    delete (Element.prototype as any).animate;
  });

  const ACTIONS: Array<[string, string, () => Promise<void>]> = [
    ["approve", "Lemon Street Bakery",
      () => click(inCard("Lemon Street Bakery", "need-approve"))],
    ["reject", "Paper Crane Sushi", async () => {
      await click(inCard("Paper Crane Sushi", "need-reject"));
      setValue("need-reason", "No");
      await click("need-reject-confirm");
    }],
    ["Handled", "Basil Corner", () => click(inCard("Basil Corner", "need-handled"))],
  ];

  // the card itself, something inside it, or a copy of it that shows the same business
  it.each(ACTIONS)("without it, the card that leaves on %s is animated", async (_n, name, act) => {
    motion(false);
    await open(queueState());
    await tick(2000);
    const leaving = card(name);
    animated.length = 0;
    await act();
    await tick(2000);
    const others = ["Lemon Street Bakery", "Paper Crane Sushi", "Basil Corner", "Orchard Grill"]
      .filter((other) => other !== name);
    expect(animated.some((el) => leaving.contains(el) ||
      (el.textContent!.includes(name) && !others.some((o) => el.textContent!.includes(o)))))
      .toBe(true);
    expect(card(name)).toBeUndefined();
  });

  it("with it, element.animate is never called", async () => {
    motion(true);
    const s = queueState();
    s.owners = [owner(100, "Harbor Lane Cafe")];
    await open(s);
    await tick(2000);
    for (const [, , act] of ACTIONS) {
      await act();
      await tick(2000);
    }
    await click("needs-undo");
    await click("ticket-older");
    await click(day(10));
    await click(ownerButton("Harbor Lane Cafe"));
    await click(button("All"));
    await details(0);
    s.reports = [report(99), ...s.reports];
    await click("refresh-dashboard");
    await tick(2000);
    expect(animated).toEqual([]);
  });
});
