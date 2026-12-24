/** AC-17 with the computer's time zone set to Pacific/Kiritimati; the tests are in dates.shared.tsx. */
import { vi } from "vitest";
import { dateTests } from "./dates.shared";

vi.hoisted(() => {
  process.env.TZ = "Pacific/Kiritimati";
});

dateTests("Pacific/Kiritimati", -840);
