import { describe, expect, it } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import {
  ADMIN, callsOf, fakeRes, maybe, OWNER, renderApp, setValue, setupFetch, tick, tid,
} from "./helpers";
import { body, server, state } from "./dashboard.server";

function reqObj(over: Record<string, unknown> = {}) {
  return {
    id: 11,
    email: "first@example.com",
    business_name: "First Bistro",
    business_address: "1 First St, Seattle, WA",
    status: "pending",
    reason: null,
    created_at: "2026-12-10T09:30:00Z",
    decided_at: null,
    ...over,
  };
}

const TWO_REQUESTS = [
  reqObj(),
  reqObj({
    id: 12,
    email: "second@example.com",
    business_name: "Second Noodles",
    business_address: "2 Second Ave, Bellevue, WA",
    created_at: "2026-12-11T18:00:00Z",
  }),
];

describe("AC-32 main screen", () => {
  it("AC-32: owner header, pre-filled name, no admin link", async () => {
    setupFetch({ me: OWNER });
    await renderApp();
    expect(tid("account-email")).toHaveTextContent("owner@example.com");
    expect(tid("account-business")).toHaveTextContent("Prefilled Cafe");
    expect(tid("logout-button")).toHaveTextContent("Log out");
    expect((tid("name-input") as HTMLInputElement).value).toBe("Prefilled Cafe");
    expect(maybe("admin-link")).toBeNull();
    expect(maybe("login-tab")).toBeNull();
    expect(tid("generate-button")).toBeInTheDocument();
  });

  it("AC-32: the pre-filled name can be changed and the new value is submitted", async () => {
    const f = setupFetch({
      route: (url, method) =>
        url === "/api/reports" && method === "POST"
          ? fakeRes(202, {
              id: 2, restaurant_name: "Other Name", restaurant_type: null, file_name: "r.csv",
              end_date: "2026-12-19", days: 30, status: "done", error: null,
              review_count: 3, skipped_count: 0, created_at: "2026-12-19T10:00:00Z",
              finished_at: "2026-12-19T10:01:00Z",
            })
          : undefined,
    });
    await renderApp();
    fireEvent.change(tid("file-input"), {
      target: { files: [new File(["date,rating,text\n"], "r.csv", { type: "text/csv" })] },
    });
    setValue("name-input", "Other Name");
    fireEvent.click(tid("generate-button"));
    await tick(0);
    const body = callsOf(f, "POST", "/api/reports")[0][1].body as FormData;
    expect(body.get("restaurant_name")).toBe("Other Name");
  });

  it("AC-32: the pre-filled name is submitted unchanged when the user leaves it", async () => {
    const f = setupFetch({
      route: (url, method) =>
        url === "/api/reports" && method === "POST"
          ? fakeRes(202, {
              id: 2, restaurant_name: "Prefilled Cafe", restaurant_type: null, file_name: "r.csv",
              end_date: "2026-12-19", days: 30, status: "done", error: null,
              review_count: 3, skipped_count: 0, created_at: "2026-12-19T10:00:00Z",
              finished_at: "2026-12-19T10:01:00Z",
            })
          : undefined,
    });
    await renderApp();
    fireEvent.change(tid("file-input"), {
      target: { files: [new File(["date,rating,text\n"], "r.csv", { type: "text/csv" })] },
    });
    fireEvent.click(tid("generate-button"));
    await tick(0);
    const body = callsOf(f, "POST", "/api/reports")[0][1].body as FormData;
    expect(body.get("restaurant_name")).toBe("Prefilled Cafe");
  });

  it("AC-32: history is loaded once after /api/auth/me succeeds", async () => {
    const f = setupFetch();
    await renderApp();
    expect(callsOf(f, "GET", "/api/auth/me")).toHaveLength(1);
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(1);
  });

  it("AC-32: logout sends one POST and shows the login tab", async () => {
    const f = setupFetch({
      route: (url, method) =>
        url === "/api/auth/logout" && method === "POST"
          ? { ok: true, status: 204, headers: new Headers(), json: async () => { throw new Error("x"); }, text: async () => "" }
          : undefined,
    });
    await renderApp();
    fireEvent.click(tid("logout-button"));
    await tick(0);
    expect(callsOf(f, "POST", "/api/auth/logout")).toHaveLength(1);
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
  });

  it("AC-32: the form does not reappear for a different user after logout/login", async () => {
    // logging in as the admin after the owner logged out: name-input starts empty
    let loggedOut = false;
    setupFetch({
      route: (url, method) => {
        if (url === "/api/auth/logout" && method === "POST") {
          loggedOut = true;
          return { ok: true, status: 204, headers: new Headers(), json: async () => ({}), text: async () => "" };
        }
        if (url === "/api/auth/login" && method === "POST") return fakeRes(200, ADMIN);
        if (url === "/api/admin/dashboard") return fakeRes(200, body(state()));
        return undefined;
      },
    });
    await renderApp();
    fireEvent.click(tid("logout-button"));
    await tick(0);
    expect(loggedOut).toBe(true);
    setValue("login-email", "admin@example.com");
    setValue("login-password", "admin pass 1");
    fireEvent.click(tid("login-button"));
    await tick(0);
    expect(tid("account-email")).toHaveTextContent("admin@example.com");
    fireEvent.click(tid("reports-link"));
    await tick(0);
    expect((tid("name-input") as HTMLInputElement).value).toBe("");
  });
});

/** The approval page is gone: its checks (web-accounts.md AC-33) now run on the dashboard cards. */
describe("AC-33 approval requests, on the dashboard", () => {
  const request = ({ id, business_name, business_address, email, created_at }: any) =>
    ({ id, business_name, business_address, email, created_at });
  const adminState = () => state({ requests: TWO_REQUESTS.map(request) });
  const posts = (f: any) => callsOf(f, "POST", /^\/api\/admin\/requests\//);
  const cards = () => screen.queryAllByTestId("need-request");

  async function open(s = adminState(), decide?: () => any) {
    const f = server(s, (_url, method) => (method === "POST" ? decide?.() : undefined));
    await renderApp();
    return f;
  }

  async function click(el: Element) {
    fireEvent.click(el);
    await tick(0);
  }

  it("AC-33: the admin sees the requests at once, in API order, with their details", async () => {
    await open();
    expect(maybe("admin-link")).toBeNull();
    expect(cards()).toHaveLength(2);
    expect(cards()[0]).toHaveTextContent("first@example.com");
    expect(cards()[0]).toHaveTextContent("First Bistro");
    expect(cards()[0]).toHaveTextContent("1 First St, Seattle, WA");
    expect(cards()[1]).toHaveTextContent("second@example.com");
    expect(cards()[1]).toHaveTextContent("Second Noodles");
    expect(cards()[1]).toHaveTextContent("2 Second Ave, Bellevue, WA");
    expect(within(cards()[0]).getByTestId("need-approve")).toHaveTextContent("Approve");
    expect(within(cards()[0]).getByTestId("need-reject")).toHaveTextContent("Reject");
    await click(within(cards()[0]).getByTestId("need-reject"));
    expect((tid("need-reason") as HTMLInputElement).type).toBe("text");
  });

  it("AC-33: the admin's report page is in the menu and its name field is empty", async () => {
    await open();
    await click(tid("reports-link"));
    expect(tid("generate-button")).toBeInTheDocument();
    expect(tid("history")).toBeInTheDocument();
    expect((tid("name-input") as HTMLInputElement).value).toBe("");
    expect(maybe("need-request")).toBeNull();
  });

  it("AC-33: approve posts once to that request's id and only that card goes", async () => {
    const f = await open();
    await click(within(cards()[0]).getByTestId("need-approve"));
    await tick(5000);
    expect(posts(f).map((c) => c[0])).toEqual(["/api/admin/requests/11/approve"]);
    expect(cards()).toHaveLength(1);
    expect(cards()[0]).toHaveTextContent("second@example.com");
  });

  it.each(["", "   "])("AC-33: the reason %j sends nothing", async (text) => {
    const f = await open();
    await click(within(cards()[0]).getByTestId("need-reject"));
    setValue("need-reason", text);
    await click(tid("need-reject-confirm"));
    expect(posts(f)).toHaveLength(0);
    expect(cards()).toHaveLength(2);
  });

  it("AC-33: reject sends the trimmed reason as JSON", async () => {
    const f = await open();
    await click(within(cards()[1]).getByTestId("need-reject"));
    setValue("need-reason", " Not a restaurant ");
    await click(tid("need-reject-confirm"));
    expect(posts(f).map((c) => c[0])).toEqual(["/api/admin/requests/12/reject"]);
    expect(JSON.parse(posts(f)[0][1].body)).toEqual({ reason: "Not a restaurant" });
    expect(cards()).toHaveLength(1);
    expect(cards()[0]).toHaveTextContent("first@example.com");
  });

  it("AC-33: with no requests, and after the last one is decided, Nothing needs you", async () => {
    await open(state({ requests: [adminState().requests[0]] }));
    await click(within(cards()[0]).getByTestId("need-approve"));
    expect(tid("needs-title")).toHaveTextContent("Nothing needs you");
    expect(cards()).toHaveLength(0);
  });

  it("AC-33: a failed decision shows its text on that card only", async () => {
    const message = "Database is locked.";
    await open(adminState(), () => fakeRes(500, { error: message }));
    await click(within(cards()[1]).getByTestId("need-approve"));
    expect(cards()).toHaveLength(2);
    expect(cards()[1]).toHaveTextContent(message);
    expect(cards()[0]).not.toHaveTextContent(message);
  });

  it("AC-33/32: a 401 from a decision shows the auth screen", async () => {
    await open(adminState(), () => fakeRes(401, { error: "Not logged in." }));
    await click(within(cards()[0]).getByTestId("need-approve"));
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("dashboard-panel")).toBeNull();
  });

  it("AC-33: owners never see the requests", async () => {
    setupFetch({ me: OWNER });
    await renderApp();
    for (const id of ["admin-link", "dashboard-panel", "need-request", "need-approve"]) {
      expect(maybe(id), id).toBeNull();
    }
  });
});
