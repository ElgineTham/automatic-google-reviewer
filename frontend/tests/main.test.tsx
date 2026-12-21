import { describe, expect, it } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import {
  ADMIN, callsOf, fakeRes, maybe, OWNER, renderApp, setValue, setupFetch, tick, tid,
} from "./helpers";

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
    expect((tid("name-input") as HTMLInputElement).value).toBe("");
  });
});

describe("AC-33 admin panel", () => {
  function adminFetch(opts: {
    lists?: unknown[][];
    approve?: (id: string) => any;
    reject?: (id: string, body: any) => any;
  } = {}) {
    let listN = 0;
    const lists = opts.lists ?? [TWO_REQUESTS];
    return setupFetch({
      me: ADMIN,
      route: (url, method, init) => {
        if (url === "/api/admin/requests" && method === "GET") {
          return fakeRes(200, lists[Math.min(listN++, lists.length - 1)]);
        }
        let m = url.match(/^\/api\/admin\/requests\/(\d+)\/approve$/);
        if (m && method === "POST") {
          return opts.approve ? opts.approve(m[1]) : fakeRes(200, reqObj({ id: Number(m[1]), status: "approved" }));
        }
        m = url.match(/^\/api\/admin\/requests\/(\d+)\/reject$/);
        if (m && method === "POST") {
          const body = JSON.parse(init!.body as string);
          return opts.reject
            ? opts.reject(m[1], body)
            : fakeRes(200, reqObj({ id: Number(m[1]), status: "rejected", reason: body.reason }));
        }
        return undefined;
      },
    });
  }

  async function openPanel() {
    fireEvent.click(tid("admin-link"));
    await tick(0);
  }

  it("AC-33: admin sees admin-link; the report page is shown first; name is empty", async () => {
    adminFetch();
    await renderApp();
    expect(tid("admin-link")).toHaveTextContent("Approval requests");
    expect(maybe("admin-panel")).toBeNull();
    expect(tid("generate-button")).toBeInTheDocument();
    expect((tid("name-input") as HTMLInputElement).value).toBe("");
    expect(tid("account-email")).toHaveTextContent("admin@example.com");
  });

  it("AC-33: clicking admin-link fetches pending requests and lists them in API order", async () => {
    const f = adminFetch();
    await renderApp();
    expect(callsOf(f, "GET", /^\/api\/admin\/requests/)).toHaveLength(0);
    await openPanel();
    expect(callsOf(f, "GET", /^\/api\/admin\/requests/)).toHaveLength(1);
    const panel = tid("admin-panel");
    expect(maybe("generate-button")).toBeNull();
    const items = within(panel).getAllByTestId("request-item");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("first@example.com");
    expect(items[0]).toHaveTextContent("First Bistro");
    expect(items[0]).toHaveTextContent("1 First St, Seattle, WA");
    expect(items[0]).toHaveTextContent("2026-12-10");
    expect(items[1]).toHaveTextContent("second@example.com");
    expect(items[1]).toHaveTextContent("Second Noodles");
    expect(items[1]).toHaveTextContent("2 Second Ave, Bellevue, WA");
    expect(items[1]).toHaveTextContent("2026-12-11");
    expect(within(items[0]).getByTestId("approve-button")).toHaveTextContent("Approve");
    expect(within(items[0]).getByTestId("reject-button")).toHaveTextContent("Reject");
    expect((within(items[0]).getByTestId("reject-reason") as HTMLInputElement).type).toBe("text");
    expect(panel).not.toHaveTextContent("No pending requests.");
  });

  it("AC-33: the fetch is for pending requests only (default endpoint)", async () => {
    const f = adminFetch();
    await renderApp();
    await openPanel();
    const calls = callsOf(f, "GET", /^\/api\/admin\/requests/);
    const url: string = calls[0][0];
    expect(["/api/admin/requests", "/api/admin/requests?status=pending"]).toContain(url);
  });

  it("AC-33: approve posts to the item's id then re-fetches once", async () => {
    const f = adminFetch({ lists: [TWO_REQUESTS, [TWO_REQUESTS[1]]] });
    await renderApp();
    await openPanel();
    const items = screen.getAllByTestId("request-item");
    fireEvent.click(within(items[0]).getByTestId("approve-button"));
    await tick(0);
    expect(callsOf(f, "POST", "/api/admin/requests/11/approve")).toHaveLength(1);
    expect(callsOf(f, "POST", /\/reject$/)).toHaveLength(0);
    expect(callsOf(f, "GET", /^\/api\/admin\/requests/)).toHaveLength(2);
    const after = screen.getAllByTestId("request-item");
    expect(after).toHaveLength(1);
    expect(after[0]).toHaveTextContent("second@example.com");
    await tick(5000);
    expect(callsOf(f, "GET", /^\/api\/admin\/requests/)).toHaveLength(2);
  });

  it("AC-33: reject with an empty reason shows an inline error and sends nothing", async () => {
    const f = adminFetch();
    await renderApp();
    await openPanel();
    const items = screen.getAllByTestId("request-item");
    fireEvent.click(within(items[0]).getByTestId("reject-button"));
    await tick(0);
    expect(within(screen.getAllByTestId("request-item")[0]).getByTestId("request-error"))
      .toHaveTextContent("Enter a reason for rejecting.");
    expect(callsOf(f, "POST", /\/reject$/)).toHaveLength(0);
    expect(callsOf(f, "GET", /^\/api\/admin\/requests/)).toHaveLength(1);
    // the other item has no error
    expect(within(screen.getAllByTestId("request-item")[1]).queryByTestId("request-error")).toBeNull();
  });

  it("AC-33: a whitespace-only reason counts as empty", async () => {
    const f = adminFetch();
    await renderApp();
    await openPanel();
    const item = screen.getAllByTestId("request-item")[0];
    fireEvent.change(within(item).getByTestId("reject-reason"), { target: { value: "   " } });
    fireEvent.click(within(item).getByTestId("reject-button"));
    await tick(0);
    expect(within(screen.getAllByTestId("request-item")[0]).getByTestId("request-error"))
      .toHaveTextContent("Enter a reason for rejecting.");
    expect(callsOf(f, "POST", /\/reject$/)).toHaveLength(0);
  });

  it("AC-33: reject sends the trimmed reason as JSON, then re-fetches once", async () => {
    const f = adminFetch({ lists: [TWO_REQUESTS, [TWO_REQUESTS[0]]] });
    await renderApp();
    await openPanel();
    const item = screen.getAllByTestId("request-item")[1];
    fireEvent.change(within(item).getByTestId("reject-reason"), { target: { value: " Not a restaurant " } });
    fireEvent.click(within(item).getByTestId("reject-button"));
    await tick(0);
    const posts = callsOf(f, "POST", "/api/admin/requests/12/reject");
    expect(posts).toHaveLength(1);
    expect(JSON.parse(posts[0][1].body)).toEqual({ reason: "Not a restaurant" });
    expect(callsOf(f, "POST", /\/approve$/)).toHaveLength(0);
    expect(callsOf(f, "GET", /^\/api\/admin\/requests/)).toHaveLength(2);
    const after = screen.getAllByTestId("request-item");
    expect(after).toHaveLength(1);
    expect(after[0]).toHaveTextContent("first@example.com");
  });

  it("AC-33: an empty list shows No pending requests.", async () => {
    adminFetch({ lists: [[]] });
    await renderApp();
    await openPanel();
    expect(tid("admin-panel")).toHaveTextContent("No pending requests.");
    expect(screen.queryAllByTestId("request-item")).toHaveLength(0);
  });

  it("AC-33: after the last request is decided the list shows No pending requests.", async () => {
    adminFetch({ lists: [[TWO_REQUESTS[0]], []] });
    await renderApp();
    await openPanel();
    fireEvent.click(within(screen.getAllByTestId("request-item")[0]).getByTestId("approve-button"));
    await tick(0);
    expect(tid("admin-panel")).toHaveTextContent("No pending requests.");
  });

  it("AC-33: a non-2xx decision shows the error text in that item and does not re-fetch", async () => {
    const f = adminFetch({
      approve: () => fakeRes(409, { error: "This request has already been decided." }),
    });
    await renderApp();
    await openPanel();
    const items = screen.getAllByTestId("request-item");
    fireEvent.click(within(items[1]).getByTestId("approve-button"));
    await tick(0);
    const after = screen.getAllByTestId("request-item");
    expect(within(after[1]).getByTestId("request-error"))
      .toHaveTextContent("This request has already been decided.");
    expect(within(after[0]).queryByTestId("request-error")).toBeNull();
    expect(after).toHaveLength(2);
    expect(callsOf(f, "GET", /^\/api\/admin\/requests/)).toHaveLength(1);
  });

  it("AC-33: a non-JSON decision failure shows the generic message", async () => {
    adminFetch({ reject: () => fakeRes(500, "<html>boom</html>", { raw: true }) });
    await renderApp();
    await openPanel();
    const item = screen.getAllByTestId("request-item")[0];
    fireEvent.change(within(item).getByTestId("reject-reason"), { target: { value: "because" } });
    fireEvent.click(within(item).getByTestId("reject-button"));
    await tick(0);
    expect(within(screen.getAllByTestId("request-item")[0]).getByTestId("request-error"))
      .toHaveTextContent("Something went wrong. Please try again.");
  });

  it("AC-33: back-to-reports returns to the report page", async () => {
    adminFetch();
    await renderApp();
    await openPanel();
    expect(maybe("generate-button")).toBeNull();
    fireEvent.click(tid("back-to-reports"));
    await tick(0);
    expect(maybe("admin-panel")).toBeNull();
    expect(tid("generate-button")).toBeInTheDocument();
    expect(tid("history")).toBeInTheDocument();
  });

  it("AC-33/32: a 401 from the admin list shows the auth screen", async () => {
    setupFetch({
      me: ADMIN,
      route: (url, method) =>
        url === "/api/admin/requests" && method === "GET"
          ? fakeRes(401, { error: "Not logged in." })
          : undefined,
    });
    await renderApp();
    await openPanel();
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("admin-panel")).toBeNull();
  });

  it("AC-33: owners never see admin-link", async () => {
    setupFetch({ me: OWNER });
    await renderApp();
    expect(maybe("admin-link")).toBeNull();
    expect(maybe("admin-panel")).toBeNull();
  });
});
