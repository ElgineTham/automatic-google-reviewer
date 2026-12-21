import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent } from "@testing-library/react";
import {
  callsOf, emptyRes, fakeRes, maybe, OWNER, renderApp, setValue, setupFetch, tick, tid,
} from "./helpers";

afterEach(() => {
  vi.restoreAllMocks();
});

type Handler = (body: any, init: RequestInit) => any;

function routes(handlers: { login?: Handler; signup?: Handler }) {
  return (url: string, method: string, init?: RequestInit) => {
    if (method !== "POST") return undefined;
    const body = init?.body ? JSON.parse(init.body as string) : undefined;
    if (url === "/api/auth/login" && handlers.login) return handlers.login(body, init!);
    if (url === "/api/auth/signup" && handlers.signup) return handlers.signup(body, init!);
    return undefined;
  };
}

async function doLogin(email = "owner@example.com", password = "correct horse") {
  setValue("login-email", email);
  setValue("login-password", password);
  fireEvent.click(tid("login-button"));
  await tick(0);
}

async function doSignup() {
  fireEvent.click(tid("signup-tab"));
  await tick(0);
  setValue("signup-email", "New@Example.com");
  setValue("signup-password", " pass word 1 ");
  setValue("signup-business-name", " Harbor Lane ");
  setValue("signup-business-address", "12 Pier Rd");
  fireEvent.click(tid("signup-button"));
  await tick(0);
}

describe("AC-30 auth screen", () => {
  it("AC-30: 401 from /api/auth/me shows the tabs and login form, not the report page", async () => {
    const f = setupFetch({ me: null });
    await renderApp();
    expect(callsOf(f, "GET", "/api/auth/me")).toHaveLength(1);
    expect(tid("login-tab")).toHaveTextContent("Log in");
    expect(tid("signup-tab")).toHaveTextContent("Sign up");
    expect((tid("login-email") as HTMLInputElement).type).toBe("email");
    expect((tid("login-password") as HTMLInputElement).type).toBe("password");
    expect(tid("login-button")).toHaveTextContent("Log in");
    expect(maybe("signup-email")).toBeNull();
    expect(maybe("generate-button")).toBeNull();
    expect(maybe("account-email")).toBeNull();
  });

  it("AC-30: report history is not loaded while logged out", async () => {
    const f = setupFetch({ me: null });
    await renderApp();
    await tick(5000);
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(0);
  });

  it("AC-36: history loads only after /api/auth/me returns 200", async () => {
    const order: string[] = [];
    setupFetch({
      route: (url, method) => {
        order.push(`${method} ${url}`);
        return undefined;
      },
    });
    await renderApp();
    expect(order.indexOf("GET /api/auth/me")).toBe(0);
    expect(order.indexOf("GET /api/reports")).toBeGreaterThan(0);
  });

  it("AC-30: login sends exactly one POST with JSON email/password as typed", async () => {
    const f = setupFetch({
      me: null,
      route: routes({ login: () => fakeRes(200, OWNER) }),
    });
    await renderApp();
    await doLogin("Owner@Example.COM", " correct horse ");
    const posts = callsOf(f, "POST", "/api/auth/login");
    expect(posts).toHaveLength(1);
    expect(JSON.parse(posts[0][1].body)).toEqual({
      email: "Owner@Example.COM",
      password: " correct horse ",
    });
  });

  it("AC-30: 200 shows the main screen and loads history afterwards", async () => {
    const f = setupFetch({
      me: null,
      route: routes({ login: () => fakeRes(200, OWNER) }),
    });
    await renderApp();
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(0);
    await doLogin();
    expect(tid("account-email")).toHaveTextContent("owner@example.com");
    expect(tid("logout-button")).toHaveTextContent("Log out");
    expect(tid("generate-button")).toBeInTheDocument();
    expect(maybe("login-button")).toBeNull();
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(1);
  });

  it("AC-30: 401 shows the server's message", async () => {
    setupFetch({
      me: null,
      route: routes({ login: () => fakeRes(401, { error: "Wrong email or password." }) }),
    });
    await renderApp();
    await doLogin();
    expect(tid("login-error")).toHaveTextContent("Wrong email or password.");
    expect(maybe("generate-button")).toBeNull();
    expect(maybe("rejection-reason")).toBeNull();
  });

  it("AC-30: pending 403 shows its message", async () => {
    setupFetch({
      me: null,
      route: routes({
        login: () =>
          fakeRes(403, { error: "Your request is still waiting for approval.", status: "pending" }),
      }),
    });
    await renderApp();
    await doLogin();
    expect(tid("login-error")).toHaveTextContent("Your request is still waiting for approval.");
    expect(maybe("rejection-reason")).toBeNull();
    expect(document.body).not.toHaveTextContent("You can apply again under Sign up.");
    expect(maybe("generate-button")).toBeNull();
  });

  it("AC-30: rejected 403 shows message, reason and the apply-again hint", async () => {
    setupFetch({
      me: null,
      route: routes({
        login: () =>
          fakeRes(403, {
            error: "Your request was not approved.",
            status: "rejected",
            reason: "Couldn't find this business on Google Maps.",
          }),
      }),
    });
    await renderApp();
    await doLogin();
    expect(tid("login-error")).toHaveTextContent("Your request was not approved.");
    expect(tid("rejection-reason")).toHaveTextContent(
      "Reason: Couldn't find this business on Google Maps.",
    );
    expect(document.body).toHaveTextContent("You can apply again under Sign up.");
    expect(maybe("generate-button")).toBeNull();
  });

  it("AC-30: 500 with an HTML body shows the generic message", async () => {
    setupFetch({
      me: null,
      route: routes({
        login: () => fakeRes(500, "<html><body>Internal Server Error</body></html>", { raw: true }),
      }),
    });
    await renderApp();
    await doLogin();
    expect(tid("login-error")).toHaveTextContent("Something went wrong. Please try again.");
    expect(tid("login-error")).not.toHaveTextContent("Internal Server Error");
  });

  it("AC-30: 429 shows the server's message", async () => {
    const msg = "Too many login attempts. Try again in 15 minutes.";
    setupFetch({ me: null, route: routes({ login: () => fakeRes(429, { error: msg }) }) });
    await renderApp();
    await doLogin();
    expect(tid("login-error")).toHaveTextContent(msg);
  });

  it("AC-30: login button is disabled while the request is in flight", async () => {
    let resolve!: (v: any) => void;
    const pending = new Promise((r) => (resolve = r));
    const f = setupFetch({ me: null, route: routes({ login: () => pending }) });
    await renderApp();
    await doLogin();
    expect(tid("login-button")).toBeDisabled();
    expect(callsOf(f, "POST", "/api/auth/login")).toHaveLength(1);
    resolve(fakeRes(401, { error: "Wrong email or password." }));
    await tick(0);
    expect(tid("login-button")).toBeEnabled();
  });

  it("AC-30: tabs switch between the two forms", async () => {
    setupFetch({ me: null });
    await renderApp();
    fireEvent.click(tid("signup-tab"));
    await tick(0);
    expect(tid("signup-email")).toBeInTheDocument();
    expect(maybe("login-email")).toBeNull();
    fireEvent.click(tid("login-tab"));
    await tick(0);
    expect(tid("login-email")).toBeInTheDocument();
    expect(maybe("signup-email")).toBeNull();
  });
});

describe("AC-31 sign-up", () => {
  it("AC-31: sign-up tab shows the four inputs and the Request approval button", async () => {
    setupFetch({ me: null });
    await renderApp();
    fireEvent.click(tid("signup-tab"));
    await tick(0);
    tid("signup-email");
    expect((tid("signup-password") as HTMLInputElement).type).toBe("password");
    tid("signup-business-name");
    tid("signup-business-address");
    expect(tid("signup-button")).toHaveTextContent("Request approval");
    expect(maybe("signup-success")).toBeNull();
    expect(maybe("signup-error")).toBeNull();
  });

  it("AC-31: submit sends one POST with the four fields as typed", async () => {
    const f = setupFetch({
      me: null,
      route: routes({ signup: () => fakeRes(201, { status: "pending" }) }),
    });
    await renderApp();
    await doSignup();
    const posts = callsOf(f, "POST", "/api/auth/signup");
    expect(posts).toHaveLength(1);
    expect(JSON.parse(posts[0][1].body)).toEqual({
      email: "New@Example.com",
      password: " pass word 1 ",
      business_name: " Harbor Lane ",
      business_address: "12 Pier Rd",
    });
  });

  it("AC-31: 201 replaces the form with the success message", async () => {
    setupFetch({ me: null, route: routes({ signup: () => fakeRes(201, { status: "pending" }) }) });
    await renderApp();
    await doSignup();
    expect(tid("signup-success")).toHaveTextContent(
      "Thanks! Your request was sent. You can log in once it's approved.",
    );
    expect(maybe("signup-button")).toBeNull();
    expect(maybe("signup-email")).toBeNull();
    expect(maybe("generate-button")).toBeNull();
  });

  it("AC-31: 409 shows the server's message", async () => {
    setupFetch({
      me: null,
      route: routes({
        signup: () => fakeRes(409, { error: "An account with this email already exists." }),
      }),
    });
    await renderApp();
    await doSignup();
    expect(tid("signup-error")).toHaveTextContent("An account with this email already exists.");
    expect(maybe("signup-success")).toBeNull();
  });

  it("AC-31: 400 validation message is shown (no client-side validation)", async () => {
    const f = setupFetch({
      me: null,
      route: routes({ signup: () => fakeRes(400, { error: "Enter a valid email address." }) }),
    });
    await renderApp();
    fireEvent.click(tid("signup-tab"));
    await tick(0);
    fireEvent.click(tid("signup-button")); // everything empty: still sent to the server
    await tick(0);
    expect(callsOf(f, "POST", "/api/auth/signup")).toHaveLength(1);
    expect(tid("signup-error")).toHaveTextContent("Enter a valid email address.");
  });

  it("AC-31: non-JSON error shows the generic message", async () => {
    setupFetch({
      me: null,
      route: routes({ signup: () => fakeRes(502, "<html>Bad gateway</html>", { raw: true }) }),
    });
    await renderApp();
    await doSignup();
    expect(tid("signup-error")).toHaveTextContent("Something went wrong. Please try again.");
  });

  it("AC-31: signup button is disabled while the request is in flight", async () => {
    let resolve!: (v: any) => void;
    const pending = new Promise((r) => (resolve = r));
    const f = setupFetch({ me: null, route: routes({ signup: () => pending }) });
    await renderApp();
    await doSignup();
    expect(tid("signup-button")).toBeDisabled();
    expect(callsOf(f, "POST", "/api/auth/signup")).toHaveLength(1);
    resolve(fakeRes(201, { status: "pending" }));
    await tick(0);
    expect(tid("signup-success")).toBeInTheDocument();
  });
});

describe("AC-34 token is never stored", () => {
  it("AC-34: login makes no localStorage/sessionStorage setItem calls", async () => {
    // localStorage and sessionStorage both share Storage.prototype.setItem in jsdom
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    setupFetch({ me: null, route: routes({ login: () => fakeRes(200, OWNER) }) });
    await renderApp();
    await doLogin();
    expect(tid("account-email")).toBeInTheDocument();
    expect(setItem).not.toHaveBeenCalled();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("AC-34: failed login and sign-up also store nothing", async () => {
    const spy = vi.spyOn(Storage.prototype, "setItem");
    setupFetch({
      me: null,
      route: routes({
        login: () => fakeRes(401, { error: "Wrong email or password." }),
        signup: () => fakeRes(201, { status: "pending" }),
      }),
    });
    await renderApp();
    await doLogin();
    await doSignup();
    expect(spy).not.toHaveBeenCalled();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });
});

describe("AC-32 logout and session loss", () => {
  it("AC-32: logout posts once and returns to the login tab", async () => {
    const f = setupFetch({
      route: (url, method) =>
        url === "/api/auth/logout" && method === "POST" ? emptyRes(204) : undefined,
    });
    await renderApp();
    fireEvent.click(tid("logout-button"));
    await tick(0);
    expect(callsOf(f, "POST", "/api/auth/logout")).toHaveLength(1);
    expect(tid("login-tab")).toBeInTheDocument();
    expect(tid("login-email")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
    expect(maybe("account-email")).toBeNull();
  });

  it("AC-32: a later GET /api/reports returning 401 shows the auth screen", async () => {
    let n = 0;
    setupFetch({
      route: (url, method) => {
        if (url === "/api/reports" && method === "GET") {
          n += 1;
          if (n >= 2) return fakeRes(401, { error: "Not logged in." });
        }
        if (url === "/api/reports" && method === "POST") {
          return fakeRes(202, {
            id: 3, restaurant_name: "X", restaurant_type: null, file_name: "r.csv",
            end_date: "2026-12-19", days: 30, status: "done", error: null,
            review_count: 3, skipped_count: 0, created_at: "2026-12-19T10:00:00Z",
            finished_at: "2026-12-19T10:01:00Z",
          });
        }
        return undefined;
      },
    });
    await renderApp();
    expect(tid("generate-button")).toBeInTheDocument();
    const f = new File(["date,rating,text\n"], "r.csv", { type: "text/csv" });
    fireEvent.change(tid("file-input"), { target: { files: [f] } });
    setValue("name-input", "X");
    fireEvent.click(tid("generate-button"));
    await tick(0); // job done -> history re-fetched -> 401
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
  });

  it("AC-32: a 401 while polling a running report shows the auth screen", async () => {
    setupFetch({
      route: (url, method) => {
        if (url === "/api/reports" && method === "POST") {
          return fakeRes(202, {
            id: 8, restaurant_name: "X", restaurant_type: null, file_name: "r.csv",
            end_date: "2026-12-19", days: 30, status: "running", error: null,
            review_count: 3, skipped_count: 0, created_at: "2026-12-19T10:00:00Z",
            finished_at: null,
          });
        }
        if (url === "/api/reports/8" && method === "GET") {
          return fakeRes(401, { error: "Not logged in." });
        }
        return undefined;
      },
    });
    await renderApp();
    const f = new File(["date,rating,text\n"], "r.csv", { type: "text/csv" });
    fireEvent.change(tid("file-input"), { target: { files: [f] } });
    setValue("name-input", "X");
    fireEvent.click(tid("generate-button"));
    await tick(0);
    await tick(2000);
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
  });

  it("AC-32: a POST /api/reports returning 401 shows the auth screen", async () => {
    setupFetch({
      route: (url, method) =>
        url === "/api/reports" && method === "POST"
          ? fakeRes(401, { error: "Not logged in." })
          : undefined,
    });
    await renderApp();
    const f = new File(["date,rating,text\n"], "r.csv", { type: "text/csv" });
    fireEvent.change(tid("file-input"), { target: { files: [f] } });
    setValue("name-input", "X");
    fireEvent.click(tid("generate-button"));
    await tick(0);
    expect(tid("login-tab")).toBeInTheDocument();
    expect(maybe("generate-button")).toBeNull();
  });
});
