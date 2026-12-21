import { describe, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import {
  callsOf, chooseFile, clickGenerate, fakeRes, maybe, rep, renderApp, setValue, setupFetch, tick, tid,
} from "./helpers";

describe("form contract", () => {
  it("renders the form controls with the contracted attributes", async () => {
    setupFetch();
    await renderApp();
    const file = tid("file-input") as HTMLInputElement;
    expect(file.tagName).toBe("INPUT");
    expect(file.type).toBe("file");
    expect(file.getAttribute("accept")).toBe(".csv,.json,.jsonl,.ndjson,.xlsx");
    expect((tid("name-input") as HTMLInputElement).type).toBe("text");
    expect((tid("type-input") as HTMLInputElement).type).toBe("text");
    const days = tid("days-input") as HTMLInputElement;
    expect(days.type).toBe("number");
    expect(days.value).toBe("30");
    const end = tid("end-date-input") as HTMLInputElement;
    expect(end.type).toBe("date");
    expect(end.value).toBe("");
    const btn = tid("generate-button");
    expect(btn.tagName).toBe("BUTTON");
    expect(btn).toHaveTextContent("Generate report");
    expect(btn).toBeEnabled();
  });

  it("shows nothing result-related before any submit", async () => {
    setupFetch();
    await renderApp();
    expect(maybe("form-error")).toBeNull();
    expect(maybe("report-frame")).toBeNull();
    expect(maybe("job-error")).toBeNull();
    expect(maybe("conversion-summary")).toBeNull();
  });
});

describe("AC-23 client-side validation", () => {
  it("AC-23: no file -> Choose a review file., no request", async () => {
    const f = setupFetch();
    await renderApp();
    setValue("name-input", "Harbor Lane");
    const before = f.mock.calls.length;
    clickGenerate();
    await tick(0);
    expect(tid("form-error")).toHaveTextContent("Choose a review file.");
    expect(f.mock.calls.length).toBe(before);
    expect(callsOf(f, "POST", "/api/reports")).toHaveLength(0);
  });

  it("AC-23: no file and no name -> file message wins", async () => {
    const f = setupFetch();
    await renderApp();
    clickGenerate();
    await tick(0);
    expect(tid("form-error")).toHaveTextContent("Choose a review file.");
    expect(callsOf(f, "POST", "/api/reports")).toHaveLength(0);
  });

  it("AC-23: file chosen, whitespace name -> Enter the restaurant name., no request", async () => {
    const f = setupFetch();
    await renderApp();
    chooseFile();
    setValue("name-input", "  ");
    const before = f.mock.calls.length;
    clickGenerate();
    await tick(0);
    expect(tid("form-error")).toHaveTextContent("Enter the restaurant name.");
    expect(f.mock.calls.length).toBe(before);
    expect(callsOf(f, "POST", "/api/reports")).toHaveLength(0);
  });

  it("AC-23: file chosen, empty name -> Enter the restaurant name.", async () => {
    const f = setupFetch();
    await renderApp();
    chooseFile();
    setValue("name-input", ""); // AC-36: name-input starts pre-filled with the owner's business name
    clickGenerate();
    await tick(0);
    expect(tid("form-error")).toHaveTextContent("Enter the restaurant name.");
    expect(callsOf(f, "POST", "/api/reports")).toHaveLength(0);
  });
});

describe("AC-24 request contents", () => {
  it("AC-24: minimal valid submit sends file, trimmed name and days only", async () => {
    const f = setupFetch({ post: () => fakeRes(202, rep({ status: "done" })) });
    await renderApp();
    const file = chooseFile("my-reviews.csv", "date,rating,text\n");
    setValue("name-input", "  Harbor Lane  ");
    clickGenerate();
    await tick(0);
    const posts = callsOf(f, "POST", "/api/reports");
    expect(posts).toHaveLength(1);
    const body = posts[0][1].body as FormData;
    expect(body).toBeInstanceOf(FormData);
    const sent = body.get("file") as File;
    expect(sent).toBeInstanceOf(File);
    expect(sent.name).toBe(file.name);
    expect(body.get("restaurant_name")).toBe("Harbor Lane");
    expect(body.get("days")).toBe("30");
    expect(body.has("restaurant_type")).toBe(false);
    expect(body.has("end_date")).toBe(false);
  });

  it("AC-24: whitespace-only type is omitted", async () => {
    const f = setupFetch({ post: () => fakeRes(202, rep({ status: "done" })) });
    await renderApp();
    chooseFile();
    setValue("name-input", "Harbor Lane");
    setValue("type-input", "   ");
    clickGenerate();
    await tick(0);
    const body = callsOf(f, "POST", "/api/reports")[0][1].body as FormData;
    expect(body.has("restaurant_type")).toBe(false);
  });

  it("AC-24: type, days and end date are sent when filled", async () => {
    const f = setupFetch({ post: () => fakeRes(202, rep({ status: "done" })) });
    await renderApp();
    chooseFile();
    setValue("name-input", "Harbor Lane");
    setValue("type-input", "  sushi restaurant ");
    setValue("days-input", "45");
    setValue("end-date-input", "2026-12-19");
    clickGenerate();
    await tick(0);
    const posts = callsOf(f, "POST", "/api/reports");
    expect(posts).toHaveLength(1);
    const body = posts[0][1].body as FormData;
    expect(body.get("restaurant_type")).toBe("sushi restaurant");
    expect(body.get("days")).toBe("45");
    expect(body.get("end_date")).toBe("2026-12-19");
    expect(body.get("restaurant_name")).toBe("Harbor Lane");
  });

  it("AC-24: POST goes to the relative /api/reports URL", async () => {
    const f = setupFetch({ post: () => fakeRes(202, rep({ status: "done" })) });
    await renderApp();
    chooseFile();
    setValue("name-input", "X");
    clickGenerate();
    await tick(0);
    expect(callsOf(f, "POST", "/api/reports")).toHaveLength(1);
  });

  it("contract: button is disabled while the POST is in flight", async () => {
    let resolve!: (v: any) => void;
    const pending = new Promise((r) => (resolve = r));
    const f = setupFetch({ post: () => pending });
    await renderApp();
    chooseFile();
    setValue("name-input", "Harbor Lane");
    clickGenerate();
    await tick(0);
    expect(tid("generate-button")).toBeDisabled();
    expect(callsOf(f, "POST", "/api/reports")).toHaveLength(1);
    resolve(fakeRes(202, rep({ status: "done" })));
    await tick(0);
    expect(tid("generate-button")).toBeEnabled();
  });
});

describe("AC-28 conversion summary", () => {
  it("AC-28: shows Converted 11 reviews (1 skipped).", async () => {
    setupFetch({
      post: () => fakeRes(202, rep({ status: "done", review_count: 11, skipped_count: 1 })),
    });
    await renderApp();
    chooseFile();
    setValue("name-input", "Harbor Lane");
    clickGenerate();
    await tick(0);
    expect(tid("conversion-summary")).toHaveTextContent("Converted 11 reviews (1 skipped).");
  });

  it("AC-28: summary also shown while still running, zero skipped", async () => {
    setupFetch({
      post: () => fakeRes(202, rep({ status: "running", review_count: 3, skipped_count: 0 })),
      polls: [rep({ status: "running" })],
    });
    await renderApp();
    chooseFile();
    setValue("name-input", "Harbor Lane");
    clickGenerate();
    await tick(0);
    expect(tid("conversion-summary")).toHaveTextContent("Converted 3 reviews (0 skipped).");
  });

  it("AC-28: not shown on an error response", async () => {
    setupFetch({ post: () => fakeRes(400, { error: "nope" }) });
    await renderApp();
    chooseFile();
    setValue("name-input", "Harbor Lane");
    clickGenerate();
    await tick(0);
    expect(maybe("conversion-summary")).toBeNull();
    expect(screen.getByTestId("form-error")).toHaveTextContent("nope");
  });
});
