/** AC-17 with the computer's time zone set to Asia/Tokyo; the tests are in dates.shared.tsx. */
import { vi } from "vitest";
import { dateTests } from "./dates.shared";

vi.hoisted(() => {
  process.env.TZ = "Asia/Tokyo";
});

dateTests("Asia/Tokyo", -540);
