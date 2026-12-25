// Docker deployment spec, sign-up limit: the form shows the 429 message in its existing error area
// and keeps what was typed.
import { describe, expect, it } from "vitest";
import { fireEvent } from "@testing-library/react";
import { callsOf, fakeRes, maybe, renderApp, setValue, setupFetch, tick, tid } from "./helpers";

const LIMIT = "Too many sign-up requests right now. Try again later.";
const TYPED: Record<string, string> = {
  "signup-email": "New@Example.com",
  "signup-password": " pass word 1 ",
  "signup-business-name": " Harbor Lane ",
  "signup-business-address": "12 Pier Rd",
};

async function submit(responses: Array<() => unknown>) {
  let n = 0;
  const fetchMock = setupFetch({
    me: null,
    route: (url, method) =>
      url === "/api/auth/signup" && method === "POST"
        ? responses[Math.min(n++, responses.length - 1)]()
        : undefined,
  });
  await renderApp();
  fireEvent.click(tid("signup-tab"));
  await tick(0);
  for (const [id, value] of Object.entries(TYPED)) setValue(id, value);
  fireEvent.click(tid("signup-button"));
  await tick(0);
  return fetchMock;
}

function typedValues() {
  return Object.fromEntries(
    Object.keys(TYPED).map((id) => [id, (tid(id) as HTMLInputElement).value]),
  );
}

// jsdom's email inputs strip surrounding spaces only; the address above has none.
describe("sign-up limit (429)", () => {
  const limited = () => fakeRes(429, { error: LIMIT });

  it("AC-13: shows the server's message in signup-error", async () => {
    const f = await submit([limited]);
    expect(tid("signup-error").textContent).toBe(LIMIT);
    expect(maybe("signup-success")).toBeNull();
    expect(maybe("generate-button")).toBeNull();
    expect(callsOf(f, "POST", "/api/auth/signup")).toHaveLength(1);
  });

  it("AC-13: keeps what was typed and can be sent again", async () => {
    const f = await submit([limited, () => fakeRes(201, { status: "pending" })]);
    expect(typedValues()).toEqual(TYPED);
    expect(tid("signup-button")).toBeEnabled();

    fireEvent.click(tid("signup-button"));
    await tick(0);
    const posts = callsOf(f, "POST", "/api/auth/signup");
    expect(posts).toHaveLength(2);
    expect(JSON.parse(posts[1][1].body)).toEqual(JSON.parse(posts[0][1].body));
    expect(tid("signup-success")).toBeInTheDocument();
    expect(maybe("signup-error")).toBeNull();
  });

  it("AC-13: does not retry on its own", async () => {
    const f = await submit([limited]);
    await tick(60_000);
    expect(callsOf(f, "POST", "/api/auth/signup")).toHaveLength(1);
  });
});
