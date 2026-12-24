/**
 * AC-17 (specs/admin-dashboard.md): every page shows Seattle dates, whatever the computer's own time
 * zone is. Each dates-*.test.tsx file sets TZ before anything is imported (so a date formatter made
 * when a module loads sees it too) and then runs these tests. Vitest runs each file on its own.
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { ADMIN, fakeRes, rep, renderApp, setupFetch, tick, tid } from "./helpers";

const squash = (s: string | null) => (s ?? "").replace(/\s+/g, " ").trim();

function recent(id: number, created_at: string) {
  return {
    id, account: "owner", business_name: "Harbor Lane", email: "owner@example.com",
    status: "done", error: null, review_count: 3, created_at, finished_at: created_at,
  };
}

function overview(created: string[]) {
  return {
    month: "2026-12",
    owners: { approved: 1, pending: 0, rejected: 0 },
    reports: { done: created.length, failed: 0, running: 0 },
    recent: created.map((c, i) => recent(i + 1, c)),
  };
}

async function click(id: string) {
  fireEvent.click(tid(id));
  await tick(0);
}

/** Open the dashboard at the moment `now` and return each row's date and the "Updated" line. */
async function dashboard(now: string, created: string[]) {
  setupFetch({
    me: ADMIN,
    route: (url) =>
      url.startsWith("/api/admin/overview") ? fakeRes(200, overview(created)) : undefined,
  });
  await renderApp();
  vi.setSystemTime(new Date(now));
  await click("dashboard-link");
  return {
    created: screen.getAllByTestId("recent-created").map((e) => squash(e.textContent)),
    updated: squash(tid("dashboard-updated").textContent),
  };
}

export function dateTests(zone: string, julyOffsetMinutes: number) {
  describe(`AC-17 dates on a computer set to ${zone}`, () => {
    it("AC-17: the computer's time zone really is the one under test", () => {
      expect(process.env.TZ).toBe(zone);
      expect(new Date("2026-07-01T12:00:00Z").getTimezoneOffset()).toBe(julyOffsetMinutes);
    });

    it("AC-17: dashboard rows and Updated are in Seattle time in winter", async () => {
      const got = await dashboard("2026-12-24T00:05:00Z", [
        "2026-12-24T01:30:00Z",
        "2026-12-23T20:00:00Z",
        "2026-12-01T08:00:00Z",
        "2026-12-01T07:59:00Z",
      ]);
      expect(got.created).toEqual([
        "Dec 23, 5:30 PM", "Dec 23, 12:00 PM", "Dec 1, 12:00 AM", "Nov 30, 11:59 PM",
      ]);
      expect(got.updated).toBe("Updated 4:05 PM");
    });

    it("AC-17: July uses the summer offset, and the clock changes are followed", async () => {
      const got = await dashboard("2026-12-01T20:00:00Z", [
        "2026-07-04T07:30:00Z",
        "2026-07-04T06:30:00Z",
        "2026-03-08T09:59:00Z",
        "2026-03-08T10:00:00Z",
        "2026-11-01T08:30:00Z",
      ]);
      expect(got.created).toEqual([
        "Jul 4, 12:30 AM", "Jul 3, 11:30 PM", "Mar 8, 1:59 AM", "Mar 8, 3:00 AM",
        "Nov 1, 1:30 AM",
      ]);
      expect(got.updated).toBe("Updated 12:00 PM");
    });

    it("AC-17: Updated uses the summer offset in July", async () => {
      const got = await dashboard("2026-07-04T02:00:00Z", ["2026-07-04T01:30:00Z"]);
      expect(got.updated).toBe("Updated 7:00 PM");
      expect(got.created).toEqual(["Jul 3, 6:30 PM"]);
    });

    // The spec says only that "the year is added"; the comma placement is left open here.
    it("AC-17: the year is added when it isn't the current Seattle year", async () => {
      // Seattle: December 31, 2026, 11:30 PM (already 2027 in UTC)
      const got = await dashboard("2027-01-01T07:30:00Z", [
        "2027-01-01T07:00:00Z",
        "2026-01-01T08:00:00Z",
        "2026-01-01T07:59:00Z",
      ]);
      expect(got.created[0]).toBe("Dec 31, 11:00 PM");
      expect(got.created[1]).toBe("Jan 1, 12:00 AM");
      expect(got.created[2]).toMatch(/^Dec 31,? 2025,? 11:59 PM$/);
    });

    it("AC-17: after the Seattle new year, last year's reports carry their year", async () => {
      const got = await dashboard("2027-01-01T08:30:00Z", [
        "2027-01-01T08:00:00Z",
        "2027-01-01T07:30:00Z",
      ]);
      expect(got.created[0]).toBe("Jan 1, 12:00 AM");
      expect(got.created[1]).toMatch(/^Dec 31,? 2026,? 11:30 PM$/);
    });

    it.each([
      ["winter", "2026-12-24T01:30:00Z", "2026-12-23"],
      ["winter midnight", "2026-12-24T08:00:00Z", "2026-12-24"],
      ["just before winter midnight", "2026-12-24T07:59:59Z", "2026-12-23"],
      ["summer, after midnight", "2026-07-04T07:30:00Z", "2026-07-04"],
      ["summer, before midnight", "2026-07-04T06:30:00Z", "2026-07-03"],
      ["new year", "2027-01-01T01:00:00Z", "2026-12-31"],
    ])("AC-17: past reports show the Seattle date (%s)", async (_n, created_at, expected) => {
      setupFetch({ history: [rep({ status: "done", created_at, end_date: "2026-05-05" })] });
      await renderApp();
      const item = within(tid("history")).getByTestId("history-item");
      // the only dates allowed are the Seattle one and, if shown, the plain end date as given
      const dates = item.textContent!.match(/\d{4}-\d\d-\d\d/g) ?? [];
      expect(dates).toContain(expected);
      expect(dates.filter((d) => d !== expected && d !== "2026-05-05")).toEqual([]);
    });

    it.each([
      ["2026-12-24T01:30:00Z", "2026-12-23"],
      ["2026-07-04T06:30:00Z", "2026-07-03"],
      ["2026-07-04T07:30:00Z", "2026-07-04"],
    ])("AC-17: approval requests show the Seattle date of %s", async (created_at, expected) => {
      setupFetch({
        me: ADMIN,
        route: (url) =>
          url.startsWith("/api/admin/requests")
            ? fakeRes(200, [{
              id: 9, email: "wait@example.com", business_name: "Waiting Wok",
              business_address: "2 Second Ave", status: "pending", reason: null,
              created_at, decided_at: null,
            }])
            : undefined,
      });
      await renderApp();
      await click("admin-link");
      const dates = tid("request-item").textContent!.match(/\d{4}-\d\d-\d\d/g);
      expect(dates).toEqual([expected]);
    });

    it.each([
      ["2026-12-24T01:30:00Z", "2026-12-23", "2026-12-25T07:59:59Z", "2026-12-24"],
      ["2026-07-04T06:30:00Z", "2026-07-03", "2026-07-05T07:00:00Z", "2026-07-05"],
    ])(
      "AC-17: the owners list shows Seattle dates for sign-up %s and last report",
      async (created_at, signedUp, last_report_at, last) => {
        setupFetch({
          me: ADMIN,
          route: (url) =>
            url === "/api/admin/owners"
              ? fakeRes(200, [{
                id: 21, email: "first@example.com", business_name: "First Bistro",
                business_address: "1 First St", status: "approved", reason: null,
                created_at, report_count: 2, last_report_at, month_count: 0, report_limit: 5,
              }])
              : undefined,
        });
        await renderApp();
        await click("owners-link");
        expect(squash(tid("owner-signed-up").textContent)).toBe(signedUp);
        expect(squash(tid("owner-last-report").textContent)).toBe(last);
      },
    );
  });
}
