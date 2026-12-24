/** AC-17 with the computer's time zone set to America/Los_Angeles; the tests are in dates.shared.tsx. */
import { vi } from "vitest";
import { dateTests } from "./dates.shared";

vi.hoisted(() => {
  process.env.TZ = "America/Los_Angeles";
});

dateTests("America/Los_Angeles", 420);
