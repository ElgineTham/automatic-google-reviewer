import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import {
  callsOf, chooseFile, clickGenerate, fakeRes, maybe, rep, renderApp, setValue, setupFetch, tick, tid,
  type Opts,
} from "./helpers";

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

const DONE = rep({ id: 4, status: "done", restaurant_name: "Done Diner", finished_at: "2026-12-19T10:01:00Z" });

const TWO = [
  sr({ id: 21, date: "2026-12-11", rating: 2, text: "Slow service" }),
  sr({ id: 22, date: "2026-12-10", rating: 1, text: "Cold soup" }),
];

let writeText: ReturnType<typeof vi.fn>;

beforeEach(() => {
  writeText = vi.fn(async () => undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
});

type Route = NonNullable<Opts["route"]>;

function withReplies(extra: Route | null, payload: unknown = { available: true, reviews: TWO }) {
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

async function openDoneReport() {
  fireEvent.click(screen.getAllByTestId("history-item")[0]);
  await tick(0);
  if (!maybe("report-frame")) {
    const inner = screen.getAllByTestId("history-item")[0].querySelector("button, a");
    if (inner) {
      fireEvent.click(inner);
      await tick(0);
    }
  }
}

async function openPanel(route: Route | null = null, payload?: unknown) {
  const f = setupFetch({ history: [DONE], route: withReplies(route, payload) });
  await renderApp();
  await openDoneReport();
  fireEvent.click(tid("replies-button"));
  await tick(0);
  return f;
}

function item(i: number) {
  return screen.getAllByTestId("reply-item")[i];
}

describe("AC-22 opening the page", () => {
  it("AC-22: replies-button is visible beside a report opened from history", async () => {
    setupFetch({ history: [DONE], route: withReplies(null) });
    await renderApp();
    expect(maybe("replies-button")).toBeNull();
    await openDoneReport();
    expect(tid("report-frame")).toBeInTheDocument();
    expect(tid("replies-button")).toHaveTextContent("Reply drafts");
  });

  it("AC-22: replies-button is visible after a report finishes", async () => {
    setupFetch({
      history: [],
      route: withReplies(null),
      post: () => fakeRes(202, rep({ id: 7, status: "running" })),
      polls: [rep({ id: 7, status: "done", finished_at: "2026-12-19T10:01:00Z" })],
    });
    await renderApp();
    chooseFile();
    setValue("name-input", "Harbor Lane");
    clickGenerate();
    await tick(0);
    await tick(2000);
    expect(tid("report-frame").getAttribute("src")).toBe("/api/reports/7/html");
    expect(tid("replies-button")).toHaveTextContent("Reply drafts");
  });

  it("AC-22: click fetches once and lists one reply-item per review with date, rating and text", async () => {
    const f = await openPanel();
    expect(callsOf(f, "GET", "/api/reports/4/negative-reviews")).toHaveLength(1);
    expect(tid("replies-panel")).toBeInTheDocument();
    expect(maybe("report-frame")).toBeNull();
    const items = screen.getAllByTestId("reply-item");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("2026-12-11");
    expect(items[0]).toHaveTextContent("2/5");
    expect(items[0]).toHaveTextContent("Slow service");
    expect(items[1]).toHaveTextContent("2026-12-10");
    expect(items[1]).toHaveTextContent("1/5");
    expect(items[1]).toHaveTextContent("Cold soup");
    expect(maybe("replies-unavailable")).toBeNull();
  });

  it("AC-22: available=false shows the exact unavailable text", async () => {
    await openPanel(null, { available: false, reviews: [] });
    expect(tid("replies-unavailable")).toHaveTextContent(
      "Reply drafts aren't available for reports made before this feature. Generate a new report to use them.",
    );
    expect(screen.queryAllByTestId("reply-item")).toHaveLength(0);
  });

  it("AC-22: an empty list shows No negative reviews in this report.", async () => {
    await openPanel(null, { available: true, reviews: [] });
    expect(tid("replies-panel")).toHaveTextContent("No negative reviews in this report.");
    expect(screen.queryAllByTestId("reply-item")).toHaveLength(0);
    expect(maybe("replies-unavailable")).toBeNull();
  });

  it("AC-22: close-replies shows the report again", async () => {
    await openPanel();
    expect(tid("close-replies")).toHaveTextContent("Back to report");
    fireEvent.click(tid("close-replies"));
    await tick(0);
    expect(maybe("replies-panel")).toBeNull();
    expect(tid("report-frame").getAttribute("src")).toBe("/api/reports/4/html");
    expect(tid("replies-button")).toBeInTheDocument();
  });

  it("AC-22: a 401 from the replies call returns to the auth screen", async () => {
    setupFetch({
      history: [DONE],
      route: async (url, method) => {
        if (method === "GET" && url === "/api/reports/4/negative-reviews") {
          return fakeRes(401, { error: "Not logged in." });
        }
        return undefined;
      },
    });
    await renderApp();
    await openDoneReport();
    fireEvent.click(tid("replies-button"));
    await tick(0);
    expect(tid("login-tab")).toBeInTheDocument();
  });
});

describe("AC-23 drafting", () => {
  it("AC-23: initial state, pending state, then the draft appears", async () => {
    let resolve!: (v: any) => void;
    const pending = new Promise((r) => (resolve = r));
    const f = await openPanel(async (url, method) => {
      if (method === "POST" && url === "/api/reviews/21/draft") return pending;
      return undefined;
    });
    const it0 = within(item(0));
    expect(it0.getByTestId("draft-button")).toHaveTextContent("Draft reply");
    expect(it0.getByTestId("copy-button")).toBeDisabled();
    expect((it0.getByTestId("draft-text") as HTMLTextAreaElement).tagName).toBe("TEXTAREA");
    expect((it0.getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("");

    fireEvent.click(it0.getByTestId("draft-button"));
    await tick(0);
    expect(callsOf(f, "POST", "/api/reviews/21/draft")).toHaveLength(1);
    expect(it0.getByTestId("draft-button")).toHaveTextContent("Writing…");
    expect(it0.getByTestId("draft-button")).toBeDisabled();
    // the other item is not affected
    expect(within(item(1)).getByTestId("draft-button")).toHaveTextContent("Draft reply");
    expect(within(item(1)).getByTestId("draft-button")).toBeEnabled();

    resolve(fakeRes(200, sr({ id: 21, rating: 2, text: "Slow service", draft: "We're sorry.\n\n– Sam",
      drafted_at: "2026-12-19T10:05:00Z" })));
    await tick(0);
    expect((it0.getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("We're sorry.\n\n– Sam");
    expect(it0.getByTestId("draft-button")).toHaveTextContent("New draft");
    expect(it0.getByTestId("draft-button")).toBeEnabled();
    expect(it0.getByTestId("copy-button")).toBeEnabled();
    expect(it0.queryByTestId("draft-error")).toBeNull();
    expect(callsOf(f, "POST", "/api/reviews/21/draft")).toHaveLength(1);
  });

  it("AC-23: the POST has no body and targets only the clicked review", async () => {
    const f = await openPanel(async (url, method) => {
      if (method === "POST" && url === "/api/reviews/22/draft") return fakeRes(200, sr({ id: 22, draft: "D" }));
      return undefined;
    });
    fireEvent.click(within(item(1)).getByTestId("draft-button"));
    await tick(0);
    expect(callsOf(f, "POST", /^\/api\/reviews\/\d+\/draft$/)).toHaveLength(1);
    expect(callsOf(f, "POST", "/api/reviews/22/draft")).toHaveLength(1);
    expect((within(item(1)).getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("D");
    expect((within(item(0)).getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("");
  });

  it("AC-23: a 502 shows draft-error and keeps the textarea content", async () => {
    await openPanel(
      async (url, method) => {
        if (method === "POST" && url === "/api/reviews/21/draft") {
          return fakeRes(502, { error: "Couldn't write a reply draft. Please try again." });
        }
        return undefined;
      },
      { available: true, reviews: [sr({ id: 21, date: "2026-12-11", rating: 2, text: "Slow service",
        draft: "Earlier draft", drafted_at: "2026-12-19T10:00:00Z" })] },
    );
    const it0 = within(item(0));
    expect((it0.getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("Earlier draft");
    fireEvent.change(it0.getByTestId("draft-text"), { target: { value: "My edit" } });
    fireEvent.click(it0.getByTestId("draft-button"));
    await tick(0);
    expect(it0.getByTestId("draft-error")).toHaveTextContent("Couldn't write a reply draft. Please try again.");
    expect((it0.getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("My edit");
    expect(it0.getByTestId("draft-button")).toBeEnabled();
    expect(it0.getByTestId("draft-button")).toHaveTextContent("New draft");
  });

  it("AC-23: an error with no earlier draft keeps the textarea empty and the label Draft reply", async () => {
    await openPanel(async (url, method) => {
      if (method === "POST" && url === "/api/reviews/21/draft") {
        return fakeRes(503, { error: "No API key found. Set the ANTHROPIC_API_KEY environment variable." });
      }
      return undefined;
    });
    const it0 = within(item(0));
    fireEvent.click(it0.getByTestId("draft-button"));
    await tick(0);
    expect(it0.getByTestId("draft-error")).toHaveTextContent(
      "No API key found. Set the ANTHROPIC_API_KEY environment variable.");
    expect((it0.getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("");
    expect(it0.getByTestId("draft-button")).toHaveTextContent("Draft reply");
    expect(it0.getByTestId("copy-button")).toBeDisabled();
  });

  it("AC-23: a non-JSON failure shows the generic message", async () => {
    await openPanel(async (url, method) => {
      if (method === "POST" && url === "/api/reviews/21/draft") {
        return fakeRes(500, "<html>Internal Server Error</html>", { raw: true });
      }
      return undefined;
    });
    const it0 = within(item(0));
    fireEvent.click(it0.getByTestId("draft-button"));
    await tick(0);
    expect(it0.getByTestId("draft-error")).toHaveTextContent("Something went wrong. Please try again.");
  });

  it("AC-23: the error is shown only in the failing item", async () => {
    await openPanel(async (url, method) => {
      if (method === "POST" && url === "/api/reviews/21/draft") return fakeRes(502, { error: "Nope." });
      return undefined;
    });
    fireEvent.click(within(item(0)).getByTestId("draft-button"));
    await tick(0);
    expect(within(item(0)).getByTestId("draft-error")).toHaveTextContent("Nope.");
    expect(within(item(1)).queryByTestId("draft-error")).toBeNull();
  });

  it("AC-23: reviews with an existing draft start with it and offer New draft", async () => {
    await openPanel(null, {
      available: true,
      reviews: [
        sr({ id: 21, date: "2026-12-11", rating: 2, text: "Slow service", draft: "Saved draft\n\n– Sam",
          drafted_at: "2026-12-19T10:00:00Z" }),
        sr({ id: 22 }),
      ],
    });
    const a = within(item(0));
    expect((a.getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("Saved draft\n\n– Sam");
    expect(a.getByTestId("draft-button")).toHaveTextContent("New draft");
    expect(a.getByTestId("copy-button")).toBeEnabled();
    const b = within(item(1));
    expect((b.getByTestId("draft-text") as HTMLTextAreaElement).value).toBe("");
    expect(b.getByTestId("draft-button")).toHaveTextContent("Draft reply");
    expect(b.getByTestId("copy-button")).toBeDisabled();
  });

  it("AC-23: copy-button enables when the owner types into an empty box", async () => {
    await openPanel();
    const it0 = within(item(0));
    expect(it0.getByTestId("copy-button")).toBeDisabled();
    fireEvent.change(it0.getByTestId("draft-text"), { target: { value: "typed" } });
    expect(it0.getByTestId("copy-button")).toBeEnabled();
    fireEvent.change(it0.getByTestId("draft-text"), { target: { value: "" } });
    expect(it0.getByTestId("copy-button")).toBeDisabled();
  });
});

describe("AC-24 copying", () => {
  const WITH_DRAFT = {
    available: true,
    reviews: [sr({ id: 21, date: "2026-12-11", rating: 2, text: "Slow", draft: "Original draft",
      drafted_at: "2026-12-19T10:00:00Z" })],
  };

  it("AC-24: copies the edited value once and shows Copied!", async () => {
    await openPanel(null, WITH_DRAFT);
    const it0 = within(item(0));
    expect(it0.queryByTestId("copy-status")).toBeNull();
    fireEvent.change(it0.getByTestId("draft-text"), { target: { value: "Edited reply" } });
    fireEvent.click(it0.getByTestId("copy-button"));
    await tick(0);
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith("Edited reply");
    expect(it0.getByTestId("copy-status")).toHaveTextContent("Copied!");
  });

  it("AC-24: copies the unedited draft as is", async () => {
    await openPanel(null, WITH_DRAFT);
    fireEvent.click(within(item(0)).getByTestId("copy-button"));
    await tick(0);
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith("Original draft");
  });

  it("AC-24: a rejected writeText shows the failure text", async () => {
    writeText.mockRejectedValueOnce(new Error("denied"));
    await openPanel(null, WITH_DRAFT);
    const it0 = within(item(0));
    fireEvent.click(it0.getByTestId("copy-button"));
    await tick(0);
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(it0.getByTestId("copy-status")).toHaveTextContent(
      "Copy failed. Select the text and copy it manually.");
    expect(it0.getByTestId("copy-status")).not.toHaveTextContent("Copied!");
  });

  it("AC-24: copy-status is per item", async () => {
    await openPanel(null, {
      available: true,
      reviews: [sr({ id: 21, draft: "One" }), sr({ id: 22, draft: "Two" })],
    });
    fireEvent.click(within(item(1)).getByTestId("copy-button"));
    await tick(0);
    expect(writeText).toHaveBeenCalledWith("Two");
    expect(within(item(1)).getByTestId("copy-status")).toHaveTextContent("Copied!");
    expect(within(item(0)).queryByTestId("copy-status")).toBeNull();
  });
});

describe("AC-25 settings", () => {
  const SETTINGS = { reply_tone: "professional", reply_sign_off: "– The Owner" };

  async function openSettings(put?: (init: RequestInit) => any, get: any = SETTINGS) {
    const f = setupFetch({
      history: [],
      route: async (url, method, init) => {
        if (url === "/api/settings" && method === "GET") return fakeRes(200, get);
        if (url === "/api/settings" && method === "PUT") return put ? put(init as RequestInit) : fakeRes(200, SETTINGS);
        return undefined;
      },
    });
    await renderApp();
    fireEvent.click(tid("settings-button"));
    await tick(0);
    return f;
  }

  it("AC-25: settings-button opens the panel and loads the current settings", async () => {
    const f = await openSettings();
    expect(tid("settings-button")).toHaveTextContent("Reply settings");
    expect(callsOf(f, "GET", "/api/settings")).toHaveLength(1);
    expect(tid("settings-panel")).toBeInTheDocument();
    const sel = tid("tone-select") as HTMLSelectElement;
    expect(sel.tagName).toBe("SELECT");
    expect(sel.value).toBe("professional");
    const opts = Array.from(sel.options).map((o) => [o.value, o.textContent]);
    expect(opts).toEqual([["warm", "Warm"], ["professional", "Professional"], ["casual", "Casual"]]);
    expect((tid("sign-off-input") as HTMLInputElement).value).toBe("– The Owner");
    expect((tid("sign-off-input") as HTMLInputElement).type).toBe("text");
    expect(tid("save-settings-button")).toHaveTextContent("Save");
    expect(tid("close-settings")).toHaveTextContent("Close");
    expect(maybe("settings-saved")).toBeNull();
    expect(maybe("settings-error")).toBeNull();
  });

  it("AC-25: the settings button is also available for the admin header", async () => {
    setupFetch({
      history: [],
      me: { id: 1, email: "admin@example.com", role: "admin", status: "approved", business_name: null,
        business_address: null },
      route: async (url, method) => {
        if (url === "/api/settings" && method === "GET") {
          return fakeRes(200, { reply_tone: "warm", reply_sign_off: "The team" });
        }
        return undefined;
      },
    });
    await renderApp();
    fireEvent.click(tid("settings-button"));
    await tick(0);
    expect((tid("sign-off-input") as HTMLInputElement).value).toBe("The team");
  });

  it("AC-25: Save sends one PUT with both fields, sign-off as typed, then shows Saved.", async () => {
    const f = await openSettings();
    fireEvent.change(tid("tone-select"), { target: { value: "casual" } });
    setValue("sign-off-input", "  – Sarah, owner  ");
    fireEvent.click(tid("save-settings-button"));
    await tick(0);
    const puts = callsOf(f, "PUT", "/api/settings");
    expect(puts).toHaveLength(1);
    const init = puts[0][1] as RequestInit;
    expect(JSON.parse(String(init.body))).toEqual({ reply_tone: "casual", reply_sign_off: "  – Sarah, owner  " });
    const headers = new Headers(init.headers as any);
    expect(headers.get("content-type")).toMatch(/application\/json/);
    expect(tid("settings-saved")).toHaveTextContent("Saved.");
    expect(maybe("settings-error")).toBeNull();
  });

  it("AC-25: a 400 shows settings-error", async () => {
    await openSettings(() => fakeRes(400, { error: "Enter a sign-off (1-60 characters)." }));
    setValue("sign-off-input", "   ");
    fireEvent.click(tid("save-settings-button"));
    await tick(0);
    expect(tid("settings-error")).toHaveTextContent("Enter a sign-off (1-60 characters).");
    expect(maybe("settings-saved")).toBeNull();
  });

  it("AC-25: close-settings closes the panel", async () => {
    await openSettings();
    fireEvent.click(tid("close-settings"));
    await tick(0);
    expect(maybe("settings-panel")).toBeNull();
    expect(tid("settings-button")).toBeInTheDocument();
  });

  it("AC-25: a 401 on load returns to the auth screen", async () => {
    setupFetch({
      history: [],
      route: async (url, method) => {
        if (url === "/api/settings" && method === "GET") return fakeRes(401, { error: "Not logged in." });
        return undefined;
      },
    });
    await renderApp();
    fireEvent.click(tid("settings-button"));
    await tick(0);
    expect(tid("login-tab")).toBeInTheDocument();
  });
});
