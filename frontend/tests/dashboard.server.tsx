/**
 * Test support for the redesigned dashboard (specs/admin-dashboard-redesign.md). Not a test file.
 * A small stateful stand-in for the admin API, so the tests don't depend on whether the page
 * reloads after an action or updates what it already has.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { vi } from "vitest";
import App from "../src/App";
import { ADMIN, callsOf, fakeRes, setupFetch, tick, tid } from "./helpers";

export const NOW = "2026-12-24T00:05:00Z"; // Wednesday, December 23, 4:05 PM in Seattle
export const URL = "/api/admin/dashboard";

export interface Report {
  id: number;
  account: "owner" | "admin";
  owner_id: number;
  business_name: string | null;
  email: string;
  status: "done" | "failed" | "running";
  error: string | null;
  reason: string | null;
  handled: boolean;
  review_count: number;
  created_at: string;
  finished_at: string | null;
  day: number | null;
  cost_nanousd: number | null;
}

export interface Owner {
  id: number;
  business_name: string;
  email: string;
  month_count: number;
  report_limit: number;
}

export interface Request {
  id: number;
  business_name: string;
  business_address: string;
  email: string;
  created_at: string;
}

export const slug = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, "");

const seattle = (iso: string) => {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles", year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(new Date(iso));
  const get = (t: string) => parts.find((p) => p.type === t)!.value;
  return { month: `${get("year")}-${get("month")}`, day: Number(get("day")) };
};

export function report(id: number, over: Partial<Report> = {}): Report {
  const status = over.status ?? "done";
  const name = over.account === "admin" ? null : over.business_name ?? "Harbor Lane Cafe";
  const created = over.created_at ?? "2026-12-10T18:00:00Z";
  const finished = new Date(Date.parse(created) + 42_000).toISOString().replace(".000Z", "Z");
  return {
    id,
    account: "owner",
    owner_id: 100,
    email: name ? `${slug(name)}@example.com` : "admin@example.com",
    status,
    error: status === "failed" ? "Claude's reply was cut off" : null,
    reason: status === "failed" ? "cut_off" : null,
    handled: false,
    review_count: 24,
    created_at: created,
    finished_at: status === "running" ? null : finished,
    day: seattle(created).month === "2026-12" ? seattle(created).day : null,
    cost_nanousd: status === "running" ? null : 20_000_000,
    ...over,
    business_name: name,
  };
}

export function owner(id: number, name: string, over: Partial<Owner> = {}): Owner {
  return {
    id, business_name: name, email: `${slug(name)}@example.com`, month_count: 1, report_limit: 5,
    ...over,
  };
}

export function request(id: number, name: string, over: Partial<Request> = {}): Request {
  return {
    id, business_name: name, business_address: `${id} Sample Avenue, Seattle`,
    email: `${slug(name)}@example.com`, created_at: "2026-12-23T18:00:00Z", ...over,
  };
}

export interface State {
  month: string;
  today: number;
  days: number;
  cost: { reports_nanousd: number; drafts_nanousd: number; unknown: number };
  requests: Request[];
  reports: Report[];
  latest?: Report[];
  attention?: Report[];
  owners: Owner[];
}

export function state(over: Partial<State> = {}): State {
  return {
    month: "2026-12", today: 23, days: 31,
    cost: { reports_nanousd: 0, drafts_nanousd: 0, unknown: 0 },
    requests: [], reports: [], owners: [],
    ...over,
  };
}

/** The answer of GET /api/admin/dashboard for this state. */
export function body(s: State) {
  const count = (status: string) => s.reports.filter((r) => r.status === status).length;
  return JSON.parse(JSON.stringify({
    month: s.month, today: s.today, days: s.days,
    totals: { done: count("done"), failed: count("failed"), running: count("running") },
    cost: s.cost,
    requests: s.requests,
    attention: s.attention ?? s.reports.filter((r) => r.status === "failed" && !r.handled),
    reports: s.reports,
    latest: s.latest ?? s.reports.slice(0, 7),
    owners: s.owners,
  }));
}

export type Override = (url: string, method: string, sent: any) => any;

/** A fetch mock that serves `s`, changing it the way the server would. `override` is tried first. */
export function server(s: State, override?: Override, me: any = ADMIN) {
  const decided: Record<number, Request> = {};
  return setupFetch({
    me,
    route: (url, method, init) => {
      const sent = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      const own = override?.(url, method, sent);
      if (own !== undefined) return own;
      if (url === URL && method === "GET") return fakeRes(200, body(s));
      if (url === "/api/admin/owners" && method === "GET") return fakeRes(200, []);
      let m = url.match(/^\/api\/admin\/requests\/(\d+)\/(approve|reject|undo)$/);
      if (m && method === "POST") {
        const id = Number(m[1]);
        if (m[2] === "undo") {
          const q = decided[id];
          delete decided[id];
          s.owners = s.owners.filter((o) => o.id !== id);
          s.requests = [...s.requests, q].sort((a, b) => a.id - b.id);
          return fakeRes(200, { ...q, status: "pending", reason: null, decided_at: null });
        }
        const q = s.requests.find((x) => x.id === id)!;
        decided[id] = q;
        s.requests = s.requests.filter((x) => x.id !== id);
        if (m[2] === "approve") {
          s.owners = [...s.owners, owner(id, q.business_name, { month_count: 0 })];
        }
        return fakeRes(200, {
          ...q, status: m[2] === "approve" ? "approved" : "rejected",
          reason: m[2] === "reject" ? sent.reason : null, decided_at: NOW,
        });
      }
      m = url.match(/^\/api\/admin\/reports\/(\d+)\/handled$/);
      if (m && method === "PUT") {
        const id = Number(m[1]);
        s.reports = s.reports.map((r) => (r.id === id ? { ...r, handled: sent.handled } : r));
        return fakeRes(200, { id, handled: sent.handled });
      }
      m = url.match(/^\/api\/admin\/owners\/(\d+)\/limit$/);
      if (m && method === "PUT") {
        const id = Number(m[1]);
        s.owners = s.owners.map((o) => (o.id === id ? { ...o, report_limit: sent.limit } : o));
        const o = s.owners.find((x) => x.id === id)!;
        return fakeRes(200, {
          ...o, business_address: "1 Fictional Road", status: "approved", reason: null,
          created_at: "2026-10-01T12:00:00Z", report_count: o.month_count, last_report_at: null,
        });
      }
      return undefined;
    },
  });
}

/** Render the app with the clock at `now`. An admin lands on the dashboard. */
export async function start(now = NOW) {
  vi.useFakeTimers();
  vi.setSystemTime(new Date(now));
  const view = render(<App />);
  await tick(0);
  return view;
}

export async function open(s: State = state(), override?: Override, now = NOW) {
  const f = server(s, override);
  const view = await start(now);
  return { f, s, view };
}

export async function click(target: string | Element) {
  fireEvent.click(typeof target === "string" ? tid(target) : target);
  await tick(0);
}

/** Focus and then click, as a keyboard user would. */
export async function press(target: string | HTMLElement) {
  const el = typeof target === "string" ? tid(target) : target;
  el.focus();
  await click(el);
}

export function deferred() {
  let resolve!: (v: unknown) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

export const dashboardGets = (f: any) => callsOf(f, "GET", URL);
export const squash = (s: string | null | undefined) => (s ?? "").replace(/\s+/g, " ").trim();

/** Text of an element without decorations hidden from screen readers (avatar letters, icons). */
export function words(el: Element) {
  const copy = el.cloneNode(true) as Element;
  copy.querySelectorAll('[aria-hidden="true"]').forEach((n) => n.remove());
  return squash(copy.textContent);
}

/** The report list: table rows that can be opened. */
export const rows = () =>
  Array.from(document.querySelectorAll<HTMLTableRowElement>("tr"))
    .filter((tr) => tr.querySelector("button[aria-expanded]"));
export const rowNames = () => rows().map((tr) => words(tr.cells[0]));
export const toggle = (tr: Element) => tr.querySelector<HTMLButtonElement>("button[aria-expanded]")!;

/** The details under a row, opening it first if needed. */
export async function details(index: number) {
  if (toggle(rows()[index]).getAttribute("aria-expanded") !== "true") {
    await click(toggle(rows()[index]));
  }
  return rows()[index].nextElementSibling as HTMLElement;
}

export const button = (name: string | RegExp) => screen.getByRole("button", { name });
export const maybeButton = (name: string | RegExp) => screen.queryByRole("button", { name });
export const day = (n: number, month = "December") =>
  // the label starts with the weekday ("Saturday, December 5: ..."), which tells a day of the chart
  // apart from the other buttons that mention a date
  button(new RegExp(`^[A-Z][a-z]+day, ${month} ${n}(?!\\d)`)) as HTMLButtonElement;

export const ownerButtons = () =>
  screen.queryAllByRole("button").filter((b) => /\d+ of \d+ used/.test(b.textContent ?? ""));
export const ownerButton = (name: string) =>
  ownerButtons().find((b) => b.textContent!.includes(name))!;

/** Elements without element children: counts drawn blocks without assuming class names. */
export const leaves = (el: Element) =>
  Array.from(el.querySelectorAll("*")).filter((c) => c.children.length === 0).length;
