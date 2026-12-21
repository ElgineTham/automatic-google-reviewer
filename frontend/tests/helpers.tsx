import { act, fireEvent, render, screen } from "@testing-library/react";
import { vi } from "vitest";
import App from "../src/App";

export interface Rep {
  id: number;
  restaurant_name: string;
  restaurant_type: string | null;
  file_name: string;
  end_date: string;
  days: number;
  status: "running" | "done" | "failed";
  error: string | null;
  review_count: number;
  skipped_count: number;
  created_at: string;
  finished_at: string | null;
}

export function rep(over: Partial<Rep> = {}): Rep {
  return {
    id: 1,
    restaurant_name: "Harbor Lane",
    restaurant_type: null,
    file_name: "reviews.csv",
    end_date: "2026-12-19",
    days: 30,
    status: "running",
    error: null,
    review_count: 3,
    skipped_count: 0,
    created_at: "2026-12-19T10:00:00Z",
    finished_at: null,
    ...over,
  };
}

/** A minimal fetch Response stand-in (avoids real streams, so fake timers can't stall it). */
export function fakeRes(status: number, body: unknown, opts: { raw?: boolean } = {}) {
  const text = opts.raw ? String(body) : JSON.stringify(body);
  const res: any = {
    ok: status >= 200 && status < 300,
    status,
    statusText: "",
    headers: new Headers({ "content-type": opts.raw ? "text/html" : "application/json" }),
    json: async () => JSON.parse(text),
    text: async () => text,
  };
  res.clone = () => res;
  return res;
}

export interface User {
  id: number;
  email: string;
  role: "owner" | "admin";
  status: "pending" | "approved" | "rejected";
  business_name: string | null;
  business_address: string | null;
}

/** Default logged-in owner. The business name differs from names typed in tests so setValue always changes. */
export const OWNER: User = {
  id: 5,
  email: "owner@example.com",
  role: "owner",
  status: "approved",
  business_name: "Prefilled Cafe",
  business_address: "12 Pier Rd, Seattle, WA",
};

export const ADMIN: User = {
  id: 1,
  email: "admin@example.com",
  role: "admin",
  status: "approved",
  business_name: null,
  business_address: null,
};

/** A 204-style response with no body. */
export function emptyRes(status = 204) {
  const res: any = {
    ok: true,
    status,
    statusText: "",
    headers: new Headers(),
    json: async () => {
      throw new Error("no body");
    },
    text: async () => "",
  };
  res.clone = () => res;
  return res;
}

export interface Opts {
  /** GET /api/auth/me: a user (default OWNER) or null for 401 Not logged in. */
  me?: User | null;
  /** Custom routes, tried first. Return undefined to fall through to the defaults. */
  route?: (url: string, method: string, init?: RequestInit) => any | Promise<any> | undefined;
  /** list returned for GET /api/reports; a function is called with the 0-based call index */
  history?: Rep[] | ((n: number) => Rep[]);
  /** response for POST /api/reports */
  post?: (init: RequestInit) => any | Promise<any>;
  /** responses for GET /api/reports/{id}; the last one repeats */
  polls?: Rep[];
}

export function setupFetch(opts: Opts = {}) {
  let listCalls = 0;
  let pollCalls = 0;
  const fetchMock = vi.fn(async (input: any, init?: RequestInit) => {
    const url: string = typeof input === "string" ? input : input.url;
    const method = (init?.method ?? "GET").toUpperCase();
    if (opts.route) {
      const custom = await opts.route(url, method, init);
      if (custom !== undefined) return custom;
    }
    if (url === "/api/auth/me" && method === "GET") {
      const me = opts.me === undefined ? OWNER : opts.me;
      return me ? fakeRes(200, me) : fakeRes(401, { error: "Not logged in." });
    }
    if (url === "/api/reports" && method === "GET") {
      const n = listCalls++;
      const h = typeof opts.history === "function" ? opts.history(n) : opts.history ?? [];
      return fakeRes(200, h);
    }
    if (url === "/api/reports" && method === "POST") {
      return opts.post ? opts.post(init as RequestInit) : fakeRes(202, rep());
    }
    const m = url.match(/^\/api\/reports\/(\d+)$/);
    if (m && method === "GET") {
      const polls = opts.polls ?? [];
      const r = polls[Math.min(pollCalls++, polls.length - 1)];
      return fakeRes(200, r);
    }
    return fakeRes(404, { error: "not found" });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function callsOf(fetchMock: { mock: { calls: any[][] } }, method: string, urlMatch: RegExp | string) {
  return fetchMock.mock.calls.filter(([u, init]: any[]) => {
    const url: string = typeof u === "string" ? u : u.url;
    const mth = ((init && init.method) || "GET").toUpperCase();
    const ok = typeof urlMatch === "string" ? url === urlMatch : urlMatch.test(url);
    return mth === method && ok;
  });
}

export const tid = (id: string) => screen.getByTestId(id);
export const maybe = (id: string) => screen.queryByTestId(id);

export function chooseFile(name = "reviews.csv", content = "date,rating,text\n") {
  const f = new File([content], name, { type: "text/csv" });
  fireEvent.change(tid("file-input"), { target: { files: [f] } });
  return f;
}

export function setValue(id: string, value: string) {
  fireEvent.change(tid(id), { target: { value } });
}

export function clickGenerate() {
  fireEvent.click(tid("generate-button"));
}

/** Flush promises and advance fake timers by ms. */
export async function tick(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  // extra flushes for chained promises (fetch -> json -> setState)
  for (let i = 0; i < 3; i++) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
  }
}

export async function renderApp() {
  vi.useFakeTimers();
  render(<App />);
  await tick(0);
}
