import { describe, expect, it } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { callsOf, maybe, rep, renderApp, setupFetch, tick, tid } from "./helpers";

const TWO = [
  rep({ id: 2, restaurant_name: "Beta Noodles", status: "done", created_at: "2026-12-18T09:30:00Z" }),
  rep({ id: 1, restaurant_name: "Alpha Grill", status: "failed", error: "x", created_at: "2026-12-01T08:00:00Z" }),
];

async function clickItem(item: HTMLElement) {
  fireEvent.click(item);
  await tick(0);
  if (!maybe("report-frame")) {
    // tolerate a handler on an inner button/link
    const inner = item.querySelector("button, a");
    if (inner) {
      fireEvent.click(inner);
      await tick(0);
    }
  }
}

describe("AC-27 history", () => {
  it("AC-27: loads history on page load and renders items in API order", async () => {
    const f = setupFetch({ history: TWO });
    await renderApp();
    expect(callsOf(f, "GET", "/api/reports")).toHaveLength(1);
    const history = tid("history");
    const items = within(history).getAllByTestId("history-item");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Beta Noodles");
    expect(items[0]).toHaveTextContent("2026-12-18");
    expect(items[0]).toHaveTextContent("done");
    expect(items[1]).toHaveTextContent("Alpha Grill");
    expect(items[1]).toHaveTextContent("2026-12-01");
    expect(items[1]).toHaveTextContent("failed");
    expect(history).not.toHaveTextContent("No reports yet.");
  });

  it("AC-27: running status is displayed", async () => {
    setupFetch({ history: [rep({ id: 9, status: "running", restaurant_name: "Gamma" })] });
    await renderApp();
    expect(tid("history")).toHaveTextContent("running");
  });

  it("AC-27: clicking a done item shows its report in report-frame", async () => {
    setupFetch({ history: TWO });
    await renderApp();
    expect(maybe("report-frame")).toBeNull();
    const items = screen.getAllByTestId("history-item");
    await clickItem(items[0]);
    const frame = tid("report-frame");
    expect(frame.tagName).toBe("IFRAME");
    expect(frame.getAttribute("src")).toBe("/api/reports/2/html");
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
  });

  it("AC-27: clicking a different done item switches the frame", async () => {
    setupFetch({
      history: [
        rep({ id: 3, restaurant_name: "C", status: "done" }),
        rep({ id: 2, restaurant_name: "B", status: "done" }),
      ],
    });
    await renderApp();
    const items = screen.getAllByTestId("history-item");
    await clickItem(items[0]);
    expect(tid("report-frame").getAttribute("src")).toBe("/api/reports/3/html");
    await clickItem(screen.getAllByTestId("history-item")[1]);
    expect(tid("report-frame").getAttribute("src")).toBe("/api/reports/2/html");
  });

  it("AC-27: empty list shows No reports yet.", async () => {
    setupFetch({ history: [] });
    await renderApp();
    expect(tid("history")).toHaveTextContent("No reports yet.");
    expect(screen.queryAllByTestId("history-item")).toHaveLength(0);
  });
});
