import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { callsOf, fakeRes, maybe, rep, renderApp, setupFetch, tick, tid, type Opts } from "./helpers";

interface SavedReview {
  id: number;
  date: string;
  rating: number;
  text: string;
  draft: string | null;
  drafted_at: string | null;
}

function sr(over: Partial<SavedReview> = {}): SavedReview {
  return { id: 11, date: "2026-12-10", rating: 1, text: "Soup was cold", draft: null, drafted_at: null, ...over };
}

function many(n: number, over: Record<number, Partial<SavedReview>> = {}): SavedReview[] {
  return Array.from({ length: n }, (_, i) => sr({ id: 101 + i, text: `Review ${i + 1}`, ...(over[i + 1] ?? {}) }));
}

const DONE = rep({ id: 4, status: "done", restaurant_name: "Done Diner", finished_at: "2026-12-19T10:01:00Z" });

beforeEach(() => {
  Object.defineProperty(navigator, "clipboard", { value: { writeText: vi.fn(async () => undefined) }, configurable: true });
});

type Route = NonNullable<Opts["route"]>;

function withReplies(extra: Route | null, payload: unknown) {
  const route: Route = async (url, method, init) => {
    if (extra) {
      const r = await extra(url, method, init);
      if (r !== undefined) return r;
    }
    if (method === "GET" && /^\/api\/reports\/\d+\/negative-reviews$/.test(url)) return fakeRes(200, payload);
    return undefined;
  };
  return route;
}

async function openPanel(payload: unknown, route: Route | null = null) {
  const f = setupFetch({ history: [DONE], route: withReplies(route, payload) });
  await renderApp();
  fireEvent.click(screen.getAllByTestId("history-item")[0]);
  await tick(0);
  if (!maybe("report-frame")) {
    const inner = screen.getAllByTestId("history-item")[0].querySelector("button, a");
    if (inner) {
      fireEvent.click(inner);
      await tick(0);
    }
  }
  fireEvent.click(tid("replies-button"));
  await tick(0);
  return f;
}

const item = (i: number) => screen.getAllByTestId("reply-item")[i];
const box = (i: number) => within(item(i)).getByTestId("draft-text") as HTMLTextAreaElement;
const draftPosts = (f: any) => callsOf(f, "POST", /^\/api\/reviews\/\d+\/draft$/);
const postIds = (f: any) => draftPosts(f).map((c: any[]) => String(c[0]).match(/reviews\/(\d+)\/draft/)![1]);
const ok = (id: number, draft: string) => fakeRes(200, sr({ id, draft, drafted_at: "2026-12-19T10:05:00Z" }));

function deferred() {
  let resolve!: (v: any) => void;
  const promise = new Promise((r) => (resolve = r));
  return { promise, resolve };
}

describe("AC-28 visibility and enablement", () => {
  it("AC-28: visible, enabled and labelled Draft all with 3 undrafted reviews", async () => {
    await openPanel({ available: true, reviews: many(3) });
    const b = tid("draft-all-button");
    expect(tid("replies-panel")).toContainElement(b);
    expect(b).toHaveTextContent("Draft all");
    expect(b).toBeEnabled();
  });

  it("AC-28: disabled when every review has a draft", async () => {
    const d = { draft: "Existing", drafted_at: "2026-12-19T10:00:00Z" };
    await openPanel({ available: true, reviews: many(3, { 1: d, 2: d, 3: d }) });
    expect(tid("draft-all-button")).toBeDisabled();
  });

  it("AC-28: absent when available is false", async () => {
    await openPanel({ available: false, reviews: [] });
    expect(maybe("draft-all-button")).toBeNull();
  });

  it("AC-28: absent when the list is empty", async () => {
    await openPanel({ available: true, reviews: [] });
    expect(maybe("draft-all-button")).toBeNull();
  });
});

describe("AC-29 the run", () => {
  it("AC-29: drafts only empty items (1, 3, 5), keeps 2 and 4, reports Drafted 3 of 3.", async () => {
    const reviews = many(5, { 2: { draft: "Server draft", drafted_at: "2026-12-19T10:00:00Z" } });
    const f = await openPanel({ available: true, reviews }, async (url, method) => {
      const m = url.match(/^\/api\/reviews\/(\d+)\/draft$/);
      if (method === "POST" && m) return ok(Number(m[1]), `Draft for ${m[1]}`);
      return undefined;
    });
    fireEvent.change(box(3), { target: { value: "Owner typed" } });
    expect(maybe("draft-all-status")).toBeNull();
    fireEvent.click(tid("draft-all-button"));
    await tick(0);
    await tick(0);
    expect(postIds(f).sort()).toEqual(["101", "103", "105"]);
    expect(draftPosts(f)).toHaveLength(3);
    expect(box(0).value).toBe("Draft for 101");
    expect(box(1).value).toBe("Server draft");
    expect(box(2).value).toBe("Draft for 103");
    expect(box(3).value).toBe("Owner typed");
    expect(box(4).value).toBe("Draft for 105");
    expect(within(item(0)).getByTestId("draft-button")).toHaveTextContent("New draft");
    expect(tid("draft-all-status")).toHaveTextContent("Drafted 3 of 3.");
    expect(tid("draft-all-button")).toHaveTextContent("Draft all");
    expect(tid("draft-all-button")).toBeDisabled();
  });
});

describe("AC-30 concurrency", () => {
  it("AC-30: at most 3 in flight in list order, progress label, draft buttons disabled", async () => {
    const d: Record<string, ReturnType<typeof deferred>> = {};
    for (let i = 101; i <= 105; i++) d[i] = deferred();
    const f = await openPanel({ available: true, reviews: many(5) }, async (url, method) => {
      const m = url.match(/^\/api\/reviews\/(\d+)\/draft$/);
      if (method === "POST" && m) return d[m[1]].promise as any;
      return undefined;
    });
    fireEvent.click(tid("draft-all-button"));
    await tick(0);
    expect(postIds(f)).toEqual(["101", "102", "103"]);
    expect(tid("draft-all-button")).toHaveTextContent("Drafting… (0/5)");
    expect(tid("draft-all-button")).toBeDisabled();
    for (const b of screen.getAllByTestId("draft-button")) expect(b).toBeDisabled();
    expect(within(item(0)).getByTestId("draft-button")).toHaveTextContent("Writing…");
    expect(within(item(3)).getByTestId("draft-button")).not.toHaveTextContent("Writing…");

    d[101].resolve(ok(101, "D1"));
    await tick(0);
    await tick(0);
    expect(postIds(f)).toEqual(["101", "102", "103", "104"]);
    expect(tid("draft-all-button")).toHaveTextContent("Drafting… (1/5)");
    expect(box(0).value).toBe("D1");
    for (const b of screen.getAllByTestId("draft-button")) expect(b).toBeDisabled();
    expect(maybe("draft-all-status")).toBeNull();
  });
});

describe("AC-31 failure continues the run", () => {
  it("AC-31: 2nd POST fails with 502; others drafted; retry sends one POST for item 2", async () => {
    let fail = true;
    const f = await openPanel({ available: true, reviews: many(3) }, async (url, method) => {
      const m = url.match(/^\/api\/reviews\/(\d+)\/draft$/);
      if (method !== "POST" || !m) return undefined;
      if (m[1] === "102" && fail) return fakeRes(502, { error: "Couldn't write a reply draft. Please try again." });
      return ok(Number(m[1]), `Draft for ${m[1]}`);
    });
    fireEvent.click(tid("draft-all-button"));
    await tick(0);
    await tick(0);
    expect(draftPosts(f)).toHaveLength(3);
    expect(within(item(1)).getByTestId("draft-error")).toHaveTextContent("Couldn't write a reply draft. Please try again.");
    expect(within(item(0)).queryByTestId("draft-error")).toBeNull();
    expect(within(item(2)).queryByTestId("draft-error")).toBeNull();
    expect(box(0).value).toBe("Draft for 101");
    expect(box(1).value).toBe("");
    expect(box(2).value).toBe("Draft for 103");
    expect(tid("draft-all-status")).toHaveTextContent("Drafted 2 of 3.");
    expect(tid("draft-all-button")).toHaveTextContent("Draft all");
    expect(tid("draft-all-button")).toBeEnabled();

    fail = false;
    fireEvent.click(tid("draft-all-button"));
    await tick(0);
    await tick(0);
    expect(draftPosts(f)).toHaveLength(4);
    expect(postIds(f)[3]).toBe("102");
    expect(box(1).value).toBe("Draft for 102");
    expect(tid("draft-all-status")).toHaveTextContent("Drafted 1 of 1.");
    expect(tid("draft-all-button")).toBeDisabled();
  });
});

describe("AC-32 a 401 stops the run", () => {
  it("AC-32: first POST 401 shows the auth screen and no more than 3 POSTs are sent", async () => {
    const f = await openPanel({ available: true, reviews: many(5) }, async (url, method) => {
      const m = url.match(/^\/api\/reviews\/(\d+)\/draft$/);
      if (method !== "POST" || !m) return undefined;
      if (m[1] === "101") return fakeRes(401, { error: "Not logged in." });
      return ok(Number(m[1]), `Draft for ${m[1]}`);
    });
    fireEvent.click(tid("draft-all-button"));
    await tick(0);
    await tick(0);
    await tick(0);
    expect(tid("login-tab")).toBeInTheDocument();
    expect(draftPosts(f).length).toBeLessThanOrEqual(3);
    expect(postIds(f)).not.toContain("104");
    expect(postIds(f)).not.toContain("105");
  });
});

describe("AC-28/29 whitespace-only text needs a draft (trimmed)", () => {
  it("AC-28/29: a box holding only spaces counts as empty; button enabled, 1 POST, Drafted 1 of 1.", async () => {
    const d = { draft: "Server draft", drafted_at: "2026-12-19T10:00:00Z" };
    const f = await openPanel({ available: true, reviews: many(3, { 1: d, 2: d, 3: d }) }, async (url, method) => {
      const m = url.match(/^\/api\/reviews\/(\d+)\/draft$/);
      if (method === "POST" && m) return ok(Number(m[1]), `Draft for ${m[1]}`);
      return undefined;
    });
    expect(tid("draft-all-button")).toBeDisabled();
    fireEvent.change(box(1), { target: { value: "   " } });
    expect(tid("draft-all-button")).toBeEnabled();
    fireEvent.click(tid("draft-all-button"));
    await tick(0);
    await tick(0);
    expect(draftPosts(f)).toHaveLength(1);
    expect(postIds(f)).toEqual(["102"]);
    expect(box(0).value).toBe("Server draft");
    expect(box(1).value).toBe("Draft for 102");
    expect(box(2).value).toBe("Server draft");
    expect(tid("draft-all-status")).toHaveTextContent("Drafted 1 of 1.");
  });
});

describe("AC-30 progress counts failed requests", () => {
  it("AC-30: after the first POST fails with 502 the label reads Drafting… (1/5)", async () => {
    const d: Record<string, ReturnType<typeof deferred>> = {};
    for (let i = 102; i <= 105; i++) d[i] = deferred();
    const f = await openPanel({ available: true, reviews: many(5) }, async (url, method) => {
      const m = url.match(/^\/api\/reviews\/(\d+)\/draft$/);
      if (method !== "POST" || !m) return undefined;
      if (m[1] === "101") return fakeRes(502, { error: "Couldn't write a reply draft. Please try again." });
      return d[m[1]].promise as any;
    });
    fireEvent.click(tid("draft-all-button"));
    await tick(0);
    await tick(0);
    expect(postIds(f)).toEqual(["101", "102", "103", "104"]);
    expect(tid("draft-all-button")).toHaveTextContent("Drafting… (1/5)");
    expect(tid("draft-all-button")).toBeDisabled();
    expect(maybe("draft-all-status")).toBeNull();
  });
});
