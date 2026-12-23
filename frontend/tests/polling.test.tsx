import { describe, expect, it } from "vitest";
import {
  callsOf, chooseFile, clickGenerate, fakeRes, maybe, rep, renderApp, setValue, setupFetch, tick, tid,
} from "./helpers";

async function submitValid() {
  chooseFile();
  setValue("name-input", "Harbor Lane");
  clickGenerate();
  await tick(0);
}

describe("AC-25 polling", () => {
  it("AC-25: polls every 2000 ms until done, then stops and refetches history once", async () => {
    const f = setupFetch({
      history: [],
      post: () => fakeRes(202, rep({ id: 7, status: "running" })),
      polls: [
        rep({ id: 7, status: "running" }),
        rep({ id: 7, status: "running" }),
        rep({ id: 7, status: "done", finished_at: "2026-12-19T10:01:00Z" }),
      ],
    });
    await renderApp();
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(1); // initial history load

    await submitValid();
    expect(tid("status")).toHaveTextContent("Generating your report…");
    expect(tid("generate-button")).toBeDisabled();
    expect(callsOf(f, "GET", "/api/reports/7")).toHaveLength(0);

    await tick(1000);
    expect(callsOf(f, "GET", "/api/reports/7")).toHaveLength(0);
    await tick(1000);
    expect(callsOf(f, "GET", "/api/reports/7")).toHaveLength(1);
    expect(tid("status")).toHaveTextContent("Generating your report…");
    expect(tid("generate-button")).toBeDisabled();
    expect(maybe("report-frame")).toBeNull();

    await tick(2000);
    expect(callsOf(f, "GET", "/api/reports/7")).toHaveLength(2);
    expect(tid("status")).toHaveTextContent("Generating your report…");

    await tick(2000);
    expect(callsOf(f, "GET", "/api/reports/7")).toHaveLength(3);
    expect(tid("status")).toHaveTextContent("Report ready.");
    const frame = tid("report-frame");
    expect(frame.tagName).toBe("IFRAME");
    expect(frame.getAttribute("src")).toBe("/api/reports/7/html");
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    const link = tid("open-report-link");
    expect(link.tagName).toBe("A");
    expect(link.getAttribute("href")).toBe("/api/reports/7/html");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(tid("generate-button")).toBeEnabled();
    expect(maybe("job-error")).toBeNull();

    // history re-fetched exactly once after finishing
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(2);

    // polling stopped
    await tick(4000);
    expect(callsOf(f, "GET", "/api/reports/7")).toHaveLength(3);
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(2);
    expect(callsOf(f, "POST", "/api/reports")).toHaveLength(1);
  });

  it("AC-25: a job that is already done in the 202 needs no polling", async () => {
    const f = setupFetch({
      post: () => fakeRes(202, rep({ id: 3, status: "done" })),
    });
    await renderApp();
    await submitValid();
    expect(tid("status")).toHaveTextContent("Report ready.");
    expect(tid("report-frame").getAttribute("src")).toBe("/api/reports/3/html");
    await tick(6000);
    expect(callsOf(f, "GET", "/api/reports/3")).toHaveLength(0);
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(2);
  });

  it("AC-25: no polling happens before a submit", async () => {
    const f = setupFetch();
    await renderApp();
    await tick(10000);
    expect(f.mock.calls.filter(([u]: any[]) => /^\/api\/reports\/\d+$/.test(u))).toHaveLength(0);
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(1);
  });
});

describe("AC-26 failure paths", () => {
  it("AC-26: 409 JSON error is shown in form-error", async () => {
    const msg = "A report is already being generated. Try again when it finishes.";
    const f = setupFetch({ post: () => fakeRes(409, { error: msg }) });
    await renderApp();
    await submitValid();
    expect(tid("form-error")).toHaveTextContent(msg);
    expect(maybe("report-frame")).toBeNull();
    expect(tid("generate-button")).toBeEnabled();
    await tick(6000);
    expect(f.mock.calls.filter(([u]: any[]) => /^\/api\/reports\/\d+$/.test(u))).toHaveLength(0);
  });

  it("AC-26: 400 and 503 JSON errors are shown", async () => {
    setupFetch({ post: () => fakeRes(400, { error: "File too large (max 5 MB)." }) });
    await renderApp();
    await submitValid();
    expect(tid("form-error")).toHaveTextContent("File too large (max 5 MB).");
  });

  it("AC-26: 503 JSON error is shown", async () => {
    const msg = "No API key found. Set the ANTHROPIC_API_KEY environment variable.";
    setupFetch({ post: () => fakeRes(503, { error: msg }) });
    await renderApp();
    await submitValid();
    expect(tid("form-error")).toHaveTextContent(msg);
  });

  it("AC-26: 500 with an HTML body -> generic message", async () => {
    setupFetch({ post: () => fakeRes(500, "<html><body>Internal Server Error</body></html>", { raw: true }) });
    await renderApp();
    await submitValid();
    expect(tid("form-error")).toHaveTextContent("Something went wrong. Please try again.");
    expect(tid("form-error")).not.toHaveTextContent("Internal Server Error");
  });

  it("AC-26: failed job shows job-error and no report-frame", async () => {
    const f = setupFetch({
      post: () => fakeRes(202, rep({ id: 4, status: "running" })),
      polls: [rep({ id: 4, status: "failed", error: "model reply cut off", finished_at: "2026-12-19T10:01:00Z" })],
    });
    await renderApp();
    await submitValid();
    expect(tid("status")).toHaveTextContent("Generating your report…");
    await tick(2000);
    expect(tid("job-error")).toHaveTextContent("model reply cut off");
    expect(maybe("report-frame")).toBeNull();
    expect(maybe("open-report-link")).toBeNull();
    expect(tid("generate-button")).toBeEnabled();
    // history re-fetched once after the job finished, polling stopped
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(2);
    await tick(6000);
    expect(callsOf(f, "GET", "/api/reports/4")).toHaveLength(1);
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(2);
  });

  it("AC-26: job already failed in the 202 response", async () => {
    setupFetch({
      post: () => fakeRes(202, rep({ id: 5, status: "failed", error: "model reply cut off" })),
    });
    await renderApp();
    await submitValid();
    expect(tid("job-error")).toHaveTextContent("model reply cut off");
    expect(maybe("report-frame")).toBeNull();
  });
});
