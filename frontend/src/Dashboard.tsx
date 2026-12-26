import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, FormEvent, ReactNode } from "react";
import { mountTicketRail, NEWEST, reducedMotion } from "./ticketRail";
import type { Rail } from "./ticketRail";
import "./dashboard.css";

/* ---- Shared with App.tsx ---- */

export const GENERIC_ERROR = "Something went wrong. Please try again.";

export async function readJson(res: Response): Promise<unknown> {
  try {
    return await res.json();
  } catch {
    return undefined;
  }
}

export function errorText(body: unknown): string {
  if (body && typeof body === "object" && "error" in body) {
    const e = (body as { error: unknown }).error;
    if (typeof e === "string" && e) return e;
  }
  return GENERIC_ERROR;
}

export const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

const SEATTLE_PARTS = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/Los_Angeles",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});

/** A moment as the clock and calendar in Seattle show it, whatever this computer's time zone is. */
export function seattle(when: string | Date) {
  const parts = SEATTLE_PARTS.formatToParts(new Date(when));
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? "";
  return {
    year: part("year"),
    month: part("month"),
    day: part("day"),
    time: `${Number(part("hour"))}:${part("minute")} ${part("dayPeriod")}`,
  };
}

/* ---- The top menu on every admin page ---- */

export type AdminView = "dashboard" | "reports" | "owners" | "settings";

const PAGES: [AdminView, string, string][] = [
  ["dashboard", "dashboard-link", "Dashboard"],
  ["reports", "reports-link", "Reports"],
  ["owners", "owners-link", "Owners"],
  ["settings", "settings-button", "Reply settings"],
];

export function AdminNav({
  current,
  email,
  onGo,
  onLogout,
}: {
  current: AdminView;
  email: string;
  onGo: (view: AdminView) => void;
  onLogout: () => void;
}) {
  return (
    <header className="rd-top rd-w">
      <span className="rd-brand">Review Insights</span>
      <nav className="rd-menu" aria-label="Admin">
        {PAGES.map(([view, testid, label]) => (
          <button
            key={view}
            type="button"
            data-testid={testid}
            aria-current={current === view ? "page" : undefined}
            onClick={() => onGo(view)}
          >
            {label}
          </button>
        ))}
      </nav>
      <span className="rd-email" data-testid="account-email">
        {email}
      </span>
      <button type="button" className="rd-out" data-testid="logout-button" onClick={onLogout}>
        Log out
      </button>
    </header>
  );
}

/* ---- GET /api/admin/dashboard ---- */

type Status = "done" | "failed" | "running";

interface Report {
  id: number;
  account: "owner" | "admin";
  owner_id: number;
  business_name: string | null;
  email: string;
  status: Status;
  error: string | null;
  reason: string | null;
  handled: boolean;
  review_count: number;
  created_at: string;
  finished_at: string | null;
  day: number | null;
  cost_nanousd: number | null;
}

interface Request {
  id: number;
  business_name: string;
  business_address: string;
  email: string;
  created_at: string;
}

interface OwnerUse {
  id: number;
  business_name: string;
  email: string;
  month_count: number;
  report_limit: number;
}

interface Data {
  month: string;
  today: number;
  days: number;
  totals: { done: number; failed: number; running: number };
  cost: { reports_nanousd: number; drafts_nanousd: number; unknown: number };
  requests: Request[];
  attention: Report[];
  reports: Report[];
  latest: Report[];
  owners: OwnerUse[];
}

function isData(value: unknown): value is Data {
  const d = value as Partial<Data> | null | undefined;
  return (
    typeof d?.month === "string" && !!d.totals && !!d.cost &&
    [d.requests, d.attention, d.reports, d.latest, d.owners].every(Array.isArray)
  );
}

/* ---- Words ---- */

const REASONS: Record<string, [string, string]> = {
  cut_off: ["Claude's answer was too long and got cut off", "Ask the owner to try again with fewer days."],
  garbled: ["Claude's answer came back garbled", "Trying again usually works."],
  refused: ["Claude declined to read these reviews", "Check the file for unusual text, then try again."],
  key: ["The Claude key was not accepted", "Check the key on the computer that runs the app. No reports will work until it is fixed."],
  credit: ["Your Claude account is out of credit", "Add credit or raise the spending cap. No reports will work until then."],
  busy: ["Claude was too busy", "Wait a few minutes, then try again."],
  connection: ["The app could not reach Claude", "Check the internet connection, then try again."],
  restart: ["The app restarted while making this report", "Ask the owner to make it again."],
  other: ["Something unexpected went wrong", "Try again. If it repeats, look at the technical message."],
};
const why = (r: Report) => REASONS[r.reason ?? "other"] ?? REASONS.other;

const WORD: Record<Status, string> = { done: "Finished", failed: "Failed", running: "Running" };
const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const nameOf = (r: Report) => (r.account === "admin" ? "Admin" : r.business_name ?? "");

function money(nanousd: number): string {
  if (nanousd === 0) return "$0.00";
  if (nanousd < 10_000_000) return "Less than 1¢";
  return `$${(Math.floor((nanousd + 5_000_000) / 10_000_000) / 100).toFixed(2)}`;
}

/** Days since 1970 of the Seattle date of a moment. */
function seattleDayNumber(when: string | Date): number {
  const { year, month, day } = seattle(when);
  return Date.UTC(Number(year), Number(month) - 1, Number(day)) / 86_400_000;
}

function ago(createdAt: string, now: Date): string {
  const days = seattleDayNumber(now) - seattleDayNumber(createdAt);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}

function isToday(r: Report, data: Data): boolean {
  return r.day === data.today;
}

/** "Today, 6:38 PM" or "Dec 22, 5:09 PM". */
function when(r: Report, data: Data): string {
  const { year, month, day, time } = seattle(r.created_at);
  if (isToday(r, data)) return `Today, ${time}`;
  const date = `${MONTHS[Number(month) - 1].slice(0, 3)} ${Number(day)}`;
  return `${date}${year === data.month.slice(0, 4) ? "" : `, ${year}`}, ${time}`;
}

function took(r: Report): string {
  if (!r.finished_at) return "Not recorded";
  const seconds = Math.max(0, Math.round((Date.parse(r.finished_at) - Date.parse(r.created_at)) / 1000));
  if (seconds < 120) return plural(seconds, "second");
  return `${plural(Math.floor(seconds / 60), "minute")} ${plural(seconds % 60, "second")}`;
}

function note(r: Report): string {
  const { month, day } = seattle(r.created_at);
  const next =
    r.reason === "key" || r.reason === "credit"
      ? "Something on my side needs fixing, so please wait until I tell you before trying again"
      : `${r.reason === "cut_off" ? "Please try again with fewer days" : "Please try making it again"}, and tell me if it happens twice`;
  return `Hi ${nameOf(r)}, your report on ${MONTHS[Number(month) - 1]} ${Number(day)} did not finish. ${next}. Failed reports do not count toward your monthly limit.`;
}

/** What to say about the reports that stopped running since the answer before. */
function endedText(before: Data, after: Data): string {
  const stillRunning = new Set(after.reports.filter((r) => r.status === "running").map((r) => r.id));
  const ended = before.reports.filter((r) => r.status === "running" && !stillRunning.has(r.id));
  if (ended.length === 0) return "";
  if (ended.length > 1) return `${ended.length} reports finished or failed.`;
  const now = [...after.reports, ...after.attention, ...after.latest].find((r) => r.id === ended[0].id);
  // A report from an earlier month can leave the answer altogether.
  const result = now?.status === "done" ? "finished" : now?.status === "failed" ? "failed" : "finished or failed";
  return `${nameOf(ended[0])}'s report ${result}.`;
}

/* ---- Small pieces ---- */

function Icon({ size = 16, width = 2, children }: { size?: number; width?: number; children: ReactNode }) {
  return (
    <svg
      width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth={width} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
    >
      {children}
    </svg>
  );
}
const STATUS_ICON: Record<Status, ReactNode> = {
  done: <path d="M20 6 9 17l-5-5" />,
  failed: (
    <>
      <circle cx="12" cy="12" r="10" />
      <path d="M12 8v4M12 16h.01" />
    </>
  ),
  running: (
    <>
      <circle cx="12" cy="12" r="10" />
      <path d="M12 6v6l4 2" />
    </>
  ),
};

function Face({ name, hue, small }: { name: string; hue: number; small?: boolean }) {
  return (
    <span className={`rd-av${small ? " rd-s" : ""} rd-k${hue}`} aria-hidden="true">
      {Array.from(name)[0] ?? ""}
    </span>
  );
}
const hueOf = (r: Report) => (r.account === "admin" ? 6 : r.owner_id % 7);

function CopyButton({
  text,
  label,
  testid,
  className,
}: {
  text: string;
  label: string;
  testid: string;
  className: string;
}) {
  const [said, setSaid] = useState("");
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  async function copy() {
    let next = "Copied";
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      next = "Couldn't copy";
    }
    setSaid(next);
    clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setSaid(""), 2500);
  }
  return (
    <button type="button" className={className} data-testid={testid} onClick={() => void copy()}>
      {said || label}
    </button>
  );
}

/* ---- The ticket rail ---- */

function TicketRail({
  data,
  swing,
  onOpen,
}: {
  data: Data;
  swing: { id: number } | null;
  onOpen: (id: number) => void;
}) {
  const stage = useRef<HTMLDivElement>(null);
  const rail = useRef<Rail | null>(null);
  const [at, setAt] = useState(-1); // the ticket picked, or -1 at rest
  const atRef = useRef(-1);
  const latest = data.latest;
  // Ticket 6 is the newest report, ticket 0 the oldest.
  const ticketReport = (i: number): Report | undefined => latest[NEWEST - i];
  const openable = (r: Report | undefined): r is Report => !!r && data.reports.some((x) => x.id === r.id);

  useEffect(() => {
    rail.current = mountTicketRail(stage.current!, (i) => {
      atRef.current = i;
      setAt(i);
    });
    return () => rail.current?.destroy();
  }, []);

  useEffect(() => {
    rail.current?.setTickets(Array.from({ length: NEWEST + 1 }, (_, i) => latest[NEWEST - i]?.status ?? null));
    if (atRef.current >= 0 && !latest[NEWEST - atRef.current]) rail.current?.pick(-1);
  }, [latest]);

  // A report that just finished swings once.
  useEffect(() => {
    if (!swing || reducedMotion()) return;
    const i = latest.findIndex((r) => r.id === swing.id);
    if (i < 0) return;
    rail.current?.pick(NEWEST - i);
    const timer = setTimeout(() => rail.current?.pick(-1), 1400);
    return () => clearTimeout(timer);
    // Only a new finish swings it, not a later answer with the same one.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [swing]);

  const index = at < 0 ? NEWEST : at;
  const shown = ticketReport(index);
  const newerOff = index >= NEWEST;
  const olderOff = index <= 0 || !ticketReport(index - 1);

  function turn(by: 1 | -1) {
    const next = index + by;
    rail.current?.pick(next);
    // The arrow just used may now be at its end; keep the focus on the rail's controls.
    if (by > 0 ? next >= NEWEST : next <= 0 || !ticketReport(next - 1)) {
      const other = by > 0 ? "ticket-older" : "ticket-newer";
      setTimeout(() => document.querySelector<HTMLElement>(`[data-testid="${other}"]`)?.focus());
    }
  }

  let caption: ReactNode = "Reports will hang here as owners make them";
  if (shown) {
    const { month, day, time } = seattle(shown.created_at);
    const date = isToday(shown, data) ? "today" : `${MONTHS[Number(month) - 1]} ${Number(day)}`;
    caption = (
      <>
        <b>{nameOf(shown)}</b>
        {`${WORD[shown.status]}, ${date} at ${time}`}
      </>
    );
  }

  return (
    <div className="rd-rail">
      <figure>
        <div
          className="rd-stage"
          ref={stage}
          data-testid="ticket-rail"
          data-hairline="ticket-rail"
          role="img"
          aria-label="Order tickets on a kitchen rail, one for each of the newest reports. The buttons below step through them."
          onClick={() => {
            const r = atRef.current >= 0 ? ticketReport(atRef.current) : undefined;
            if (openable(r)) onOpen(r.id);
          }}
        />
      </figure>
      <div className="rd-cap">
        {shown && (
          <button
            type="button" className="rd-arr" data-testid="ticket-older" aria-label="Older report"
            disabled={olderOff} onClick={() => turn(-1)}
          >
            <Icon size={20}><path d="m15 18-6-6 6-6" /></Icon>
          </button>
        )}
        {openable(shown) ? (
          <button type="button" className="rd-caption" data-testid="ticket-caption" onClick={() => onOpen(shown.id)}>
            {caption}
          </button>
        ) : (
          <p className="rd-caption" data-testid="ticket-caption">
            {caption}
          </p>
        )}
        {shown && (
          <button
            type="button" className="rd-arr rd-next" data-testid="ticket-newer" aria-label="Newer report"
            disabled={newerOff} onClick={() => turn(1)}
          >
            <Icon size={20}><path d="m9 18 6-6-6-6" /></Icon>
          </button>
        )}
      </div>
    </div>
  );
}

/* ---- Needs you ---- */

type Need =
  | { key: string; kind: "request"; request: Request }
  | { key: string; kind: "failure"; report: Report };

interface Done {
  text: string;
  /** How to take the latest action back; absent once there is nothing to undo. */
  undo?: { url: string; method: string; body?: unknown };
}

const CARDS = 5;

function needsOf(data: Data): Need[] {
  return [
    ...data.requests.map((request): Need => ({ key: `r${request.id}`, kind: "request", request })),
    ...data.attention.map((report): Need => ({ key: `f${report.id}`, kind: "failure", report })),
  ];
}

function send(url: string, method: string, body?: unknown): Promise<Response> {
  return fetch(url, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

function NeedsYou({
  data,
  now,
  updated,
  onRefresh,
  onRemove,
  onReload,
  onSee,
  onLost,
}: {
  data: Data;
  now: Date;
  updated: ReactNode;
  onRefresh: () => void;
  onRemove: (key: string) => void;
  onReload: () => void;
  onSee: (id: number) => void;
  onLost: () => void;
}) {
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  // Cards the server refused to act on stay, with its message, though the data has moved on.
  const [kept, setKept] = useState<{ need: Need; index: number }[]>([]);
  const [rejecting, setRejecting] = useState<number | null>(null);
  const [reasons, setReasons] = useState<Record<number, string>>({});
  const [all, setAll] = useState(false);
  const [done, setDone] = useState<Done | null>(null);
  const [undoing, setUndoing] = useState<Done["undo"]>(); // the step being taken back
  const actions = useRef(0); // counts the actions that went through
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const focusNext = useRef("");
  const flip = useRef<{ tops: Map<string, number>; gone: HTMLElement | null } | null>(null);

  useLayoutEffect(() => {
    if (!focusNext.current) return;
    const target = root.current?.querySelector<HTMLElement>(focusNext.current);
    if (target && !(target as HTMLButtonElement).disabled) {
      target.focus({ preventScroll: true });
      focusNext.current = "";
    }
  });

  // Slide what is left into place and let the finished card leave.
  useLayoutEffect(() => {
    const before = flip.current;
    const box = list.current;
    if (!before || !box) return;
    flip.current = null;
    if (reducedMotion()) return;
    const easing = "cubic-bezier(.22,1,.36,1)";
    box.querySelectorAll<HTMLElement>(":scope > li[data-key]").forEach((li) => {
      if (!li.animate) return;
      const top = before.tops.get(li.dataset.key!);
      li.animate(
        top === undefined
          ? [{ opacity: 0, transform: "translateY(12px)" }, {}]
          : [{ transform: `translateY(${top - li.getBoundingClientRect().top}px)` }, {}],
        { duration: 380, easing },
      );
    });
    const gone = before.gone;
    if (gone?.animate) {
      box.append(gone);
      gone.animate([{}, { opacity: 0, transform: "translateX(72px) rotate(3deg)" }], {
        duration: 300, easing: "ease-in", fill: "forwards",
      }).onfinish = () => gone.remove();
    }
  });

  /** Remember where the cards are before the list changes. */
  function measure(leaving: string) {
    const tops = new Map<string, number>();
    let gone: HTMLElement | null = null;
    list.current?.querySelectorAll<HTMLElement>(":scope > li[data-key]").forEach((li) => {
      tops.set(li.dataset.key!, li.getBoundingClientRect().top);
      if (li.dataset.key === leaving) {
        gone = li.cloneNode(true) as HTMLElement;
        gone.className = "rd-need rd-gone";
        gone.style.top = `${li.offsetTop}px`;
        gone.setAttribute("aria-hidden", "true");
        gone.setAttribute("inert", "");
        for (const el of [gone, ...gone.querySelectorAll("*")]) {
          el.removeAttribute("data-testid");
          el.removeAttribute("data-key");
        }
      }
    });
    flip.current = { tops, gone };
  }

  const needs = needsOf(data);
  const count = needs.length;
  const cards = [...needs];
  for (const { need, index } of kept) {
    if (!needs.some((n) => n.key === need.key)) cards.splice(index, 0, need);
  }
  const visible = all ? cards : cards.slice(0, CARDS);

  /** Take refused cards off the screen, whether or not the data has been reloaded without them. */
  function forget(keys: string[]) {
    if (!keys.length) return;
    setKept((k) => k.filter((x) => !keys.includes(x.need.key)));
    setErrors((e) => ({ ...e, ...Object.fromEntries(keys.map((k) => [k, ""])) }));
    keys.forEach(onRemove);
  }
  const refused = () => kept.map((k) => k.need.key);

  /** Act on a card: nothing changes on screen until the server says yes. */
  async function decide(
    need: Need, button: string, url: string, method: string, payload: unknown,
    after: (answer: unknown) => Done | Promise<Done>,
  ) {
    const { key } = need;
    if (busy[key]) return;
    root.current?.querySelector<HTMLElement>(`[data-key="${key}"]`)?.focus({ preventScroll: true });
    setBusy((b) => ({ ...b, [key]: true }));
    setErrors((e) => ({ ...e, [key]: "" }));
    let message = GENERIC_ERROR;
    let stale = false;
    const earlier = refused(); // this action clears them, however it ends
    try {
      const res = await send(url, method, payload);
      if (res.status === 401) return onLost();
      if (res.ok) {
        const next = await after(await readJson(res));
        actions.current++;
        measure(key);
        focusNext.current = "h1";
        forget(earlier);
        setRejecting(null);
        setDone(next);
        onRemove(key);
        onReload();
        setBusy((b) => ({ ...b, [key]: false }));
        return;
      }
      message = errorText(await readJson(res));
      stale = res.status === 409 || res.status === 404;
    } catch {
      // the generic message
    }
    forget(earlier);
    setBusy((b) => ({ ...b, [key]: false }));
    setErrors((e) => ({ ...e, [key]: message }));
    if (stale) {
      const index = cards.filter((c) => !earlier.includes(c.key)).findIndex((c) => c.key === key);
      setKept((k) => [...k, { need, index }]);
      focusNext.current = `[data-key="${key}"]`;
      onReload();
    } else {
      focusNext.current = `[data-key="${key}"] [data-testid="${button}"]`;
    }
  }

  async function undo() {
    const step = done?.undo;
    if (!step || undoing === step) return;
    root.current?.querySelector<HTMLElement>("h1")?.focus({ preventScroll: true });
    setUndoing(step);
    const earlier = refused();
    const since = actions.current;
    // An answer that comes after a newer action leaves that action's message and Undo alone.
    const say = (next: Done) => {
      if (actions.current === since) setDone(next);
    };
    try {
      const res = await send(step.url, step.method, step.body);
      if (res.status === 401) return onLost();
      if (res.ok) {
        measure("");
        say({ text: "Undone." });
        onReload();
      } else {
        const stale = res.status === 409 || res.status === 404;
        say({ text: errorText(await readJson(res)), undo: stale ? undefined : step });
        if (stale) onReload();
      }
    } catch {
      say({ text: GENERIC_ERROR, undo: step });
    } finally {
      forget(earlier);
      setUndoing((current) => (current === step ? undefined : current));
    }
  }

  function card(need: Need) {
    const { key } = need;
    const off = !!busy[key];
    // Refused cards lose their buttons at once, while the data may still hold them.
    const stale = kept.some((k) => k.need.key === key) || !needs.some((n) => n.key === key);
    const error = errors[key] && (
      <p className="rd-error" role="alert" data-testid="need-error">
        {errors[key]}
      </p>
    );
    if (need.kind === "failure") {
      const r = need.report;
      const name = nameOf(r);
      const [reason, advice] = why(r);
      const url = `/api/admin/reports/${r.id}/handled`;
      const listed = data.reports.some((x) => x.id === r.id); // has a row to open
      return (
        <li key={key} className="rd-need" data-key={key} data-testid="need-failure" tabIndex={-1}>
          <span className="rd-av rd-kbad" aria-hidden="true">
            <Icon size={22}>{STATUS_ICON.failed}</Icon>
          </span>
          <div>
            <h2>
              <span className="rd-bad">Report failed</span> for {name}
            </h2>
            <p>{`${reason}. ${advice}`}</p>
            {!listed && (
              <details>
                <summary>Technical message</summary>
                <code>{r.error}</code>
              </details>
            )}
            {error}
          </div>
          {!stale && (
            <div className="rd-acts">
              {listed && (
                <button
                  type="button" className="rd-btn rd-go" data-testid="need-see" disabled={off}
                  aria-label={`See report for ${name}`} onClick={() => onSee(r.id)}
                >
                  See report
                </button>
              )}
              <button
                type="button" className="rd-btn" data-testid="need-handled" disabled={off}
                aria-label={`Handled: the failed report for ${name}`}
                onClick={() =>
                  void decide(need, "need-handled", url, "PUT", { handled: true }, () => ({
                    text: `${name}'s failed report is marked as handled.`,
                    undo: { url, method: "PUT", body: { handled: false } },
                  }))
                }
              >
                Handled
              </button>
            </div>
          )}
        </li>
      );
    }
    const q = need.request;
    const base = `/api/admin/requests/${q.id}`;
    // Undo names the decision made here, so it cannot take back a later one.
    const decided = (text: string) => (answer: unknown): Done => {
      const at = (answer as { decided_at?: unknown } | undefined)?.decided_at;
      const body = typeof at === "string" ? { decided_at: at } : undefined;
      return { text, undo: { url: `${base}/undo`, method: "POST", body } };
    };
    const reason = reasons[q.id] ?? "";
    const open = rejecting === q.id && !stale;

    function reject(event: FormEvent) {
      event.preventDefault();
      if (!reason.trim()) return;
      void decide(need, "need-reject-confirm", `${base}/reject`, "POST", { reason: reason.trim() },
        decided(`${q.business_name} was rejected.`));
    }
    function cancel() {
      setRejecting(null);
      setErrors((e) => ({ ...e, [key]: "" }));
      focusNext.current = `[data-key="${key}"] [data-testid="need-reject"]`;
    }

    return (
      <li key={key} className="rd-need" data-key={key} data-testid="need-request" tabIndex={-1}>
        <Face name={q.business_name} hue={q.id % 7} />
        <div>
          <h2>{q.business_name} wants to join</h2>
          <p>{`${q.email}, ${q.business_address}. Asked ${ago(q.created_at, now)}.`}</p>
          {!open && error}
        </div>
        {!stale && !open && (
          <div className="rd-acts">
            <button
              type="button" className="rd-btn rd-go" data-testid="need-approve" disabled={off}
              aria-label={`Approve ${q.business_name}`}
              onClick={() =>
                void decide(need, "need-approve", `${base}/approve`, "POST", undefined,
                  decided(`${q.business_name} can log in now.`))
              }
            >
              Approve
            </button>
            <button
              type="button" className="rd-btn" data-testid="need-reject" disabled={off}
              aria-label={`Reject ${q.business_name}`}
              onClick={() => {
                setRejecting(q.id);
                focusNext.current = `[data-key="${key}"] input`;
              }}
            >
              Reject
            </button>
          </div>
        )}
        {open && (
          <form
            className="rd-reject" onSubmit={reject} noValidate
            onKeyDown={(e) => {
              if (e.key === "Escape" && !off) cancel();
            }}
          >
            <label>
              <span>Reason for rejecting. The owner will see it.</span>
              <input
                type="text" data-testid="need-reason" value={reason}
                onChange={(e) => {
                  setReasons((all) => ({ ...all, [q.id]: e.target.value }));
                  setErrors((all) => ({ ...all, [key]: "" }));
                }}
              />
            </label>
            {error}
            <div className="rd-acts">
              <button type="submit" className="rd-btn rd-go" data-testid="need-reject-confirm" disabled={off || !reason.trim()}>
                Reject
              </button>
              <button type="button" className="rd-btn" data-testid="need-cancel" disabled={off} onClick={cancel}>
                Cancel
              </button>
            </div>
          </form>
        )}
      </li>
    );
  }

  return (
    <div ref={root}>
      <header className="rd-head">
        <h1 tabIndex={-1} data-testid="needs-title">
          {count === 0 ? "Nothing needs you" : count === 1 ? "1 thing needs you" : `${count} things need you`}
        </h1>
        <p>
          {updated}{" "}
          <button type="button" className="rd-link" data-testid="refresh-dashboard" onClick={() => {
            forget(refused());
            setErrors({});
            onRefresh();
          }}>
            Refresh
          </button>
        </p>
      </header>
      <ul className="rd-queue" ref={list}>
        {visible.map(card)}
        {cards.length === 0 && (
          <li className="rd-clear" data-testid="needs-clear">
            {data.owners.length === 0 && data.latest.length === 0
              ? "New owners who sign up will show here for you to approve."
              : "No one is waiting and no report is stuck."}
          </li>
        )}
      </ul>
      {cards.length > CARDS && (
        <button type="button" className="rd-link rd-more" data-testid="needs-more" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${cards.length}`}
        </button>
      )}
      <p className="rd-undo-line">
        <span role="status">{done && <span data-testid="needs-done">{done.text}</span>}</span>{" "}
        {done?.undo && (
          <button type="button" className="rd-link" data-testid="needs-undo" disabled={undoing === done.undo} onClick={() => void undo()}>
            Undo
          </button>
        )}
      </p>
    </div>
  );
}

/* ---- Filters ---- */

interface Filters {
  day: number | null;
  owner: number | null;
  result: Status | "all";
  query: string;
}

const NO_FILTERS: Filters = { day: null, owner: null, result: "all", query: "" };

/** Every filter but the day. */
function fits(r: Report, f: Filters): boolean {
  return (
    (f.result === "all" || r.status === f.result) &&
    (f.owner === null || r.owner_id === f.owner) &&
    nameOf(r).toLowerCase().includes(f.query.trim().toLowerCase())
  );
}
const chosen = (reports: Report[], f: Filters) =>
  reports.filter((r) => fits(r, f) && (f.day === null || r.day === f.day));
const narrowed = (f: Filters) =>
  f.day !== null || f.owner !== null || f.result !== "all" || f.query.trim() !== "";

/* ---- The month ---- */

const STACK: Status[] = ["done", "running", "failed"]; // from the bottom of a day's column up
const UP_TO = 12; // a day with more reports than this is drawn as three segments
const PARTS: [Status, string][] = [["done", "made"], ["failed", "failed"], ["running", "running"]];

function MonthCard({
  data,
  filters,
  hovered,
  onFilter,
  onClear,
  onSeeList,
}: {
  data: Data;
  filters: Filters;
  hovered: number | null;
  onFilter: (next: Partial<Filters>) => void;
  onClear: () => void;
  onSeeList: () => void;
}) {
  const [pointed, setPointed] = useState<number | null>(null);
  const [focused, setFocused] = useState<number | null>(null);
  const card = useRef<HTMLElement>(null);
  const year = Number(data.month.slice(0, 4));
  const month = Number(data.month.slice(5, 7));
  const monthName = MONTHS[month - 1];
  const dayName = (d: number) => `${WEEKDAYS[new Date(Date.UTC(year, month - 1, d)).getUTCDay()]}, ${monthName} ${d}`;

  const byDay = new Map<number, Report[]>();
  for (const r of data.reports) {
    if (r.day === null) continue;
    const list = byDay.get(r.day);
    if (list) list.push(r);
    else byDay.set(r.day, [r]);
  }
  const on = (d: number) => byDay.get(d) ?? [];
  const max = Math.ceil(Math.max(4, ...[...byDay.values()].map((list) => list.length)) / 2) * 2;
  // What is bright: while an owner is pointed at, theirs; otherwise what passes the filters.
  const lit = (r: Report) =>
    hovered !== null && filters.owner === null
      ? r.owner_id === hovered
      : fits(r, filters) && (filters.day === null || r.day === filters.day);

  const total = data.cost.reports_nanousd + data.cost.drafts_nanousd;
  const at = pointed ?? focused;
  const day = at ?? filters.day;
  const roving = filters.day ?? data.today;

  let sentence: ReactNode = null;
  if (data.reports.length) {
    if (day !== null) {
      const list = on(day).filter((r) => fits(r, filters));
      const names = PARTS.map(([s, word]) => {
        const who = list.filter((r) => r.status === s).map(nameOf);
        return who.length ? `${who.join(", ")} (${word})` : "";
      }).filter(Boolean).join(", ");
      sentence = (
        <>
          <b>{`${dayName(day)}${day === data.today ? ", today" : ""}`}</b>
          {`: ${names || "no reports"}`}
        </>
      );
    } else {
      const what = [
        filters.owner !== null && (data.owners.find((o) => o.id === filters.owner)?.business_name ?? ""),
        filters.result !== "all" && WORD[filters.result].toLowerCase(),
        filters.query.trim() && `“${filters.query.trim()}”`,
      ].filter(Boolean).join(", ");
      sentence = what ? (
        <>
          Showing <b>{what}</b>
        </>
      ) : (
        "Pick a day, a number or an owner to see just those reports"
      );
    }
  }
  // Hidden only while the pointer is on another day than the chosen one.
  const actions = data.reports.length > 0 && narrowed(filters) && (pointed === null || pointed === filters.day);

  function onKey(e: React.KeyboardEvent, d: number) {
    const to = { ArrowLeft: d - 1, ArrowRight: d + 1, Home: 1, End: data.today }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    if (to < 1 || to > data.today) return;
    card.current?.querySelector<HTMLElement>(`[data-day="${to}"]`)?.focus();
  }

  return (
    <section className="rd-card" aria-labelledby="rd-month" ref={card}>
      <div className="rd-bar-row">
        <div className="rd-month">
          <h2 id="rd-month">{monthName}</h2>
          <p className="rd-cost" data-testid="total-cost">
            <span>
              Claude cost <b>{money(total)}</b>
            </span>{" "}
            <span className="rd-estimate">Estimate</span>
            {data.cost.unknown > 0 && (
              <>
                {" "}
                <span>{`${plural(data.cost.unknown, "report")} not counted`}</span>
              </>
            )}
          </p>
        </div>
        <div className="rd-sum" role="group" aria-label="Show only">
          {([["done", "Made"], ["failed", "Failed"], ["running", "Running now"]] as [Status, string][]).map(
            ([s, label]) => (
              <button
                key={s}
                type="button"
                data-testid={`total-${s}`}
                data-value={data.totals[s]}
                aria-pressed={filters.result === s}
                disabled={data.reports.length === 0}
                onClick={() => onFilter({ result: filters.result === s ? "all" : s })}
              >
                <b>{data.totals[s]}</b>
                <span>
                  <i className={`rd-key rd-${s}`} />
                  {label}
                </span>
              </button>
            ),
          )}
        </div>
      </div>
      <div className="rd-say" data-testid="chart-say">
        {sentence && <span aria-live="polite">{sentence}</span>}
        {actions && (
          <span className="rd-say-actions">
            <button type="button" className="rd-link" data-testid="see-reports" onClick={onSeeList}>
              See {plural(chosen(data.reports, filters).length, "report")}
            </button>
            <button
              type="button" className="rd-link" data-testid="chart-show-everything"
              onClick={() => {
                onClear();
                card.current?.querySelector<HTMLElement>(`[data-day="${data.today}"]`)?.focus({ preventScroll: true });
              }}
            >
              Show everything
            </button>
          </span>
        )}
      </div>
      {data.reports.length === 0 ? (
        <div className="rd-flat" data-testid="chart-empty">
          <p>
            <b>No reports yet</b>
          </p>
          <p>Each report will show here on the day it was made.</p>
        </div>
      ) : (
        <div
          className="rd-chart"
          style={{ "--n": data.days, "--max": max } as CSSProperties}
          onPointerLeave={() => setPointed(null)}
        >
          <div className="rd-lines" aria-hidden="true">
            {[0, max / 2, max].map((v) => (
              <span key={v} style={{ bottom: `${(v / max) * 100}%` }}>
                <b>{v}</b>
              </span>
            ))}
          </div>
          <div
            className="rd-days" role="group" data-testid="day-chart"
            aria-label={`Reports on each day of ${monthName}. Use the arrow keys to move.`}
          >
            {Array.from({ length: data.days }, (_, i) => {
              const d = i + 1;
              const list = on(d);
              const future = d > data.today;
              const tick = d === data.today || d === 1 || (d % 5 === 0 && Math.abs(d - data.today) > 2);
              const words = PARTS.map(([s, word]) => [list.filter((r) => r.status === s).length, word] as const)
                .filter(([n]) => n)
                .map(([n, word]) => `${n} ${word}`)
                .join(", ");
              return (
                <button
                  key={d}
                  type="button"
                  className={`rd-day${d === data.today ? " rd-now" : ""}${tick ? " rd-tick" : ""}`}
                  data-testid="chart-day"
                  data-day={d}
                  style={{ "--i": i } as CSSProperties}
                  disabled={future}
                  tabIndex={d === roving ? 0 : -1}
                  aria-pressed={filters.day === d}
                  aria-label={`${dayName(d)}${d === data.today ? ", today" : ""}: ${future ? "not here yet" : words || "no reports"}`}
                  onClick={() => onFilter({ day: filters.day === d ? null : d })}
                  onPointerOver={() => !future && setPointed(d)}
                  onFocus={() => setFocused(d)}
                  onBlur={() => setFocused(null)}
                  onKeyDown={(e) => onKey(e, d)}
                >
                  <span className="rd-col">
                    {list.length <= UP_TO
                      ? STACK.flatMap((s) =>
                          list.filter((r) => r.status === s).map((r) => (
                            <span
                              key={r.id}
                              className={`rd-u rd-${s}${lit(r) ? "" : " rd-dim"}`}
                              data-testid="chart-block"
                              data-status={s}
                            />
                          )),
                        )
                      : STACK.map((s) => {
                          const part = list.filter((r) => r.status === s);
                          if (!part.length) return null;
                          const share = Math.round((part.filter(lit).length / part.length) * 100);
                          return (
                            <span
                              key={s}
                              className={`rd-u rd-seg-part rd-${s}${share === 0 ? " rd-dim" : ""}`}
                              data-testid="chart-segment"
                              data-status={s}
                              data-count={part.length}
                              data-lit={part.filter(lit).length}
                              style={{ "--c": part.length, "--lit": `${share}%` } as CSSProperties}
                            />
                          );
                        })}
                  </span>
                  <span className="rd-n">{d}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

/* ---- Owners and their limits ---- */

const OWNERS_SHOWN = 5;
const PIPS = 20;

function Pips({ used, limit }: { used: number; limit: number }) {
  return limit > PIPS ? (
    <span className="rd-pips rd-many" data-testid="limit-bar" aria-hidden="true">
      <i className="rd-on" style={{ width: `${Math.min(100, (used / limit) * 100)}%` }} />
    </span>
  ) : (
    <span className="rd-pips" data-testid="limit-pips" aria-hidden="true">
      {Array.from({ length: limit }, (_, i) => (
        <i key={i} className={i < used ? "rd-on" : ""} />
      ))}
    </span>
  );
}

/** The limit editor of the chosen owner. It is mounted anew for each owner. */
function LimitEditor({
  owner,
  value,
  onChange,
  onSaved,
  onLost,
}: {
  owner: OwnerUse;
  value: number;
  onChange: (value: number | null) => void; // null: follow the server's limit
  onSaved: (limit: number) => void;
  onLost: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<number | null>(null); // the limit saved from here
  const [error, setError] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const focus = (testid: string) =>
    setTimeout(() => box.current?.querySelector<HTMLElement>(`[data-testid="${testid}"]`)?.focus());

  function step(by: 1 | -1) {
    const next = value + by;
    onChange(next);
    setSaved(null);
    setError("");
    if (next <= 1) focus("card-limit-plus");
    if (next >= 100) focus("card-limit-minus");
  }

  async function save() {
    if (busy) return;
    box.current?.focus({ preventScroll: true });
    setBusy(true);
    setError("");
    let message = GENERIC_ERROR;
    try {
      const res = await send(`/api/admin/owners/${owner.id}/limit`, "PUT", { limit: value });
      if (res.status === 401) return onLost();
      const body = await readJson(res);
      const limit = (body as { report_limit?: unknown } | undefined)?.report_limit;
      if (res.ok && typeof limit === "number") {
        onSaved(limit);
        if (!alive.current) return;
        onChange(null);
        setSaved(limit);
        setBusy(false);
        // Save is off again, so the focus goes to the owner's row.
        box.current?.closest("li")?.querySelector("button")?.focus({ preventScroll: true });
        return;
      }
      if (!res.ok) message = errorText(body);
    } catch {
      // the generic message
    }
    if (!alive.current) return;
    setBusy(false);
    setError(message);
    focus("card-save-limit");
  }

  return (
    <div className="rd-edit" ref={box} tabIndex={-1} data-testid="limit-editor">
      <div className="rd-step" role="group" aria-label={`Reports a month for ${owner.business_name}`}>
        <span className="rd-small">Reports a month</span>
        <button type="button" className="rd-btn" data-testid="card-limit-minus" aria-label="One fewer" disabled={busy || value <= 1} onClick={() => step(-1)}>
          −
        </button>
        <output aria-live="polite" data-testid="card-limit-value">
          {value}
        </output>
        <button type="button" className="rd-btn" data-testid="card-limit-plus" aria-label="One more" disabled={busy || value >= 100} onClick={() => step(1)}>
          +
        </button>
        <button
          type="button" data-testid="card-save-limit"
          className={`rd-btn rd-go${saved === value && value === owner.report_limit ? " rd-saved" : ""}`}
          disabled={busy || value === owner.report_limit} onClick={() => void save()}
        >
          {saved === value && value === owner.report_limit ? "Saved" : "Save"}
        </button>
      </div>
      {error && (
        <p className="rd-error" role="alert" data-testid="card-limit-error">
          {error}
        </p>
      )}
      <p className="rd-mail">
        <span>{owner.email}</span>
        <CopyButton text={owner.email} label="Copy email" testid="card-copy-email" className="rd-link" />
      </p>
    </div>
  );
}

function OwnersCard({
  data,
  selected,
  onSelect,
  onHover,
  onSaved,
  onLost,
}: {
  data: Data;
  selected: number | null;
  onSelect: (id: number | null) => void;
  onHover: (id: number | null) => void;
  onSaved: (id: number, limit: number) => void;
  onLost: () => void;
}) {
  const [all, setAll] = useState(false);
  // The open owner's number while changed and not saved; otherwise the server's limit shows.
  const [draft, setDraft] = useState<number | null>(null);
  const owners = data.owners;
  const full = owners.filter((o) => o.month_count >= o.report_limit).length;
  // A chosen owner stays in view even if a new count moved them down the list.
  const shown = all ? owners : owners.filter((o, i) => i < OWNERS_SHOWN || o.id === selected);

  return (
    <section className="rd-card rd-butter" aria-labelledby="rd-owners">
      <h2 id="rd-owners">Owners</h2>
      <p className="rd-small rd-osum">
        {owners.length === 0
          ? "No approved owners yet."
          : `${owners.length} approved. ${full ? `${full} used every report this month.` : "Everyone has reports left."}`}
      </p>
      <ul className="rd-own">
        {shown.map((o) => {
          const open = selected === o.id;
          const limit = open ? draft ?? o.report_limit : o.report_limit;
          return (
            <li key={o.id} className={open ? "rd-on" : ""} data-testid="usage-owner">
              <button
                type="button"
                className="rd-orow"
                data-testid="usage-owner-button"
                aria-expanded={open}
                onClick={() => {
                  setDraft(null);
                  onSelect(open ? null : o.id);
                }}
                onPointerOver={() => onHover(o.id)}
                onPointerLeave={() => onHover(null)}
              >
                <Face name={o.business_name} hue={o.id % 7} small />
                <span className="rd-nm">{o.business_name}</span>
                <span className="rd-small">{`${o.month_count} of ${limit} used`}</span>
                <Pips used={o.month_count} limit={limit} />
              </button>
              {open && (
                <LimitEditor
                  owner={o}
                  value={limit}
                  onChange={(next) => setDraft(next === o.report_limit ? null : next)}
                  onSaved={(saved) => onSaved(o.id, saved)}
                  onLost={onLost}
                />
              )}
            </li>
          );
        })}
      </ul>
      {owners.length > OWNERS_SHOWN && (
        <button
          type="button" className="rd-link rd-more" data-testid="owners-more" aria-expanded={all}
          onClick={() => {
            if (all && owners.findIndex((o) => o.id === selected) >= OWNERS_SHOWN) onSelect(null);
            setAll(!all);
          }}
        >
          {all ? "Show fewer" : `Show all ${owners.length}`}
        </button>
      )}
    </section>
  );
}

/* ---- Recent reports ---- */

type SortKey = "business" | "result" | "when" | "reviews";

interface ListView {
  sort: [SortKey, 1 | -1];
  open: number | null;
  count: number;
}

const FIRST_ROWS = 8;
const MORE_ROWS = 20;
const NEW_LIST: ListView = { sort: ["when", -1], open: null, count: FIRST_ROWS };
const RESULT_ORDER: Status[] = ["failed", "running", "done"];
const SORT_VALUE: Record<SortKey, (r: Report) => string | number> = {
  business: (r) => nameOf(r).toLowerCase(),
  result: (r) => RESULT_ORDER.indexOf(r.status),
  when: (r) => r.created_at,
  reviews: (r) => r.review_count,
};
const COLUMNS: [SortKey, string][] = [["business", "Business"], ["result", "Result"], ["when", "When"], ["reviews", "Reviews"]];

function Detail({ report: r, data }: { report: Report; data: Data }) {
  const [reason, advice] = why(r);
  return (
    <dl className="rd-det" data-testid="report-detail">
      {r.status === "failed" && (
        <div className="rd-why">
          <b data-testid="report-reason">{reason}</b>
          <p data-testid="report-advice">{advice}</p>
          <details>
            <summary>Technical message</summary>
            <code data-testid="report-technical">{r.error}</code>
          </details>
        </div>
      )}
      <div>
        <dt>Email</dt>
        <dd data-testid="report-email">{r.email}</dd>
      </div>
      <div>
        <dt>Reviews in the file</dt>
        <dd data-testid="report-file-reviews">{r.review_count}</dd>
      </div>
      <div>
        <dt>{r.status === "running" ? "Started" : "Took"}</dt>
        <dd data-testid="report-took">{r.status === "running" ? when(r, data) : took(r)}</dd>
      </div>
      <div>
        <dt>Claude cost</dt>
        <dd data-testid="report-cost">{r.cost_nanousd === null ? "Not recorded" : money(r.cost_nanousd)}</dd>
      </div>
      {r.account !== "admin" && (
        <div className="rd-acts rd-in">
          {r.status === "failed" && (
            <CopyButton text={note(r)} label="Copy a note to the owner" testid="copy-note" className="rd-btn rd-go" />
          )}
          <CopyButton text={r.email} label="Copy email" testid="copy-email" className="rd-btn" />
        </div>
      )}
    </dl>
  );
}

function ReportList({
  data,
  filters,
  view,
  onView,
  onFilter,
  onClear,
}: {
  data: Data;
  filters: Filters;
  view: ListView;
  onView: (next: ListView) => void;
  onFilter: (next: Partial<Filters>) => void;
  onClear: () => void;
}) {
  const section = useRef<HTMLElement>(null);
  const firstNew = useRef<number | null>(null);
  const [by, dir] = view.sort;
  const value = SORT_VALUE[by];
  const rows = chosen(data.reports, filters).sort((a, b) =>
    value(a) < value(b) ? -dir : value(a) > value(b) ? dir : b.id - a.id,
  );
  const cut = rows.slice(0, view.count);
  const monthName = MONTHS[Number(data.month.slice(5, 7)) - 1];
  const owner = data.owners.find((o) => o.id === filters.owner);
  // A report still running since last month is listed, but is not one of this month's.
  const older = rows.filter((r) => r.day === null).length;
  const current = rows.length - older;
  const showing = [
    filters.result === "all" ? plural(current, "report") : `${current} ${WORD[filters.result].toLowerCase()}`,
    owner ? ` for ${owner.business_name}` : "",
    filters.day !== null ? ` on ${monthName} ${filters.day}` : " this month",
    filters.query.trim() ? ` matching “${filters.query.trim()}”` : "",
    older ? ` and ${older} still running from last month` : "",
  ].join("");

  // "Show more" goes away with the last row, so the focus moves to the first new one.
  useEffect(() => {
    if (firstNew.current === null) return;
    section.current?.querySelectorAll<HTMLElement>('[data-testid="report-toggle"]')[firstNew.current]?.focus();
    firstNew.current = null;
  }, [view.count]);

  const toggle = (id: number) => onView({ ...view, open: view.open === id ? null : id });

  return (
    <section className="rd-card rd-reports" aria-labelledby="rd-recent" ref={section}>
      <div className="rd-bar-row">
        <h2 id="rd-recent" tabIndex={-1}>Recent reports</h2>
        <input
          className="rd-find" type="search" name="find" autoComplete="off" data-testid="report-search"
          placeholder="Search by business" aria-label="Search reports by business"
          value={filters.query}
          onChange={(e) => onFilter({ query: e.target.value })}
        />
        <div className="rd-seg" role="group" aria-label="Which reports">
          {([["all", "All"], ["done", "Finished"], ["failed", "Failed"], ["running", "Running"]] as [Status | "all", string][]).map(
            ([key, label]) => (
              <button
                key={key} type="button" data-testid={`filter-${key}`}
                aria-pressed={filters.result === key} onClick={() => onFilter({ result: key })}
              >
                {label}
              </button>
            ),
          )}
        </div>
      </div>
      <p className="rd-showing">
        {data.reports.length > 0 && (
          <span role="status" data-testid="report-showing">{showing}</span>
        )}
        {data.reports.length > 0 && narrowed(filters) && (
          <button
            type="button" className="rd-link" data-testid="show-everything"
            onClick={() => {
              onClear();
              section.current?.querySelector("input")?.focus({ preventScroll: true });
            }}
          >
            Show everything
          </button>
        )}
      </p>
      {rows.length === 0 ? (
        <p className="rd-none" data-testid="reports-empty">
          {data.reports.length ? "No reports match." : "No reports yet. The first one an owner makes will show here."}
        </p>
      ) : (
        <table>
          <thead>
            <tr>
              {COLUMNS.map(([key, label]) => (
                <th key={key} scope="col" aria-sort={by === key ? (dir > 0 ? "ascending" : "descending") : undefined}>
                  <button
                    type="button" data-testid={`sort-${key}`}
                    onClick={() =>
                      onView({
                        ...view,
                        sort: [key, by === key ? (dir > 0 ? -1 : 1) : key === "business" || key === "result" ? 1 : -1],
                      })
                    }
                  >
                    {label}
                  </button>
                </th>
              ))}
              <th scope="col">
                <span className="rd-sr">Details</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {cut.flatMap((r) => {
              const open = view.open === r.id;
              const row = (
                <tr
                  key={r.id}
                  className={`rd-r${open ? " rd-open" : ""}`}
                  data-testid="report-row"
                  onClick={(e) => {
                    toggle(r.id);
                    e.currentTarget.querySelector("button")?.focus({ preventScroll: true });
                  }}
                >
                  <td>
                    <span className="rd-who">
                      <Face name={nameOf(r)} hue={hueOf(r)} small />
                      <span className="rd-nm" data-testid="report-business">{nameOf(r)}</span>
                    </span>
                  </td>
                  <td>
                    <span className={`rd-st rd-${r.status}`} data-testid="report-result">
                      <Icon>{STATUS_ICON[r.status]}</Icon>
                      {WORD[r.status]}
                    </span>
                  </td>
                  <td data-testid="report-when">{when(r, data)}</td>
                  <td className="rd-num" data-testid="report-reviews">{r.review_count}</td>
                  <td>
                    <button
                      type="button" className="rd-tog" data-testid="report-toggle" aria-expanded={open}
                      aria-label={`Details for ${nameOf(r)}, ${when(r, data)}`}
                    >
                      <Icon size={18} width={1.5}><path d="m6 9 6 6 6-6" /></Icon>
                    </button>
                  </td>
                </tr>
              );
              return open
                ? [
                    row,
                    <tr key={`${r.id}d`} className="rd-d">
                      <td colSpan={5}>
                        <Detail report={r} data={data} />
                      </td>
                    </tr>,
                  ]
                : [row];
            })}
          </tbody>
        </table>
      )}
      {cut.length < rows.length && (
        <button
          type="button" className="rd-link rd-more" data-testid="show-more"
          onClick={() => {
            firstNew.current = view.count;
            onView({ ...view, count: view.count + MORE_ROWS });
          }}
        >
          Show more
        </button>
      )}
    </section>
  );
}

/* ---- The page ---- */

export default function Dashboard({ nav, onLost }: { nav: ReactNode; onLost: () => void }) {
  // The answer on screen, with the time and news that belong to it.
  const [shown, setShown] = useState<{ data: Data; at: Date; ended: string } | null>(null);
  const [error, setError] = useState("");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [view, setView] = useState<ListView>(NEW_LIST);
  const [hovered, setHovered] = useState<number | null>(null);
  const [swing, setSwing] = useState<{ id: number } | null>(null);
  const latest = useRef(0); // only the answer to the latest request counts
  const loading = useRef(false);
  const dataRef = useRef<Data | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const reveal = useRef<number | null>(null);

  const load = useCallback(async () => {
    const request = ++latest.current;
    loading.current = true;
    setError("");
    try {
      const res = await fetch("/api/admin/dashboard");
      const body = await readJson(res);
      if (request !== latest.current) return;
      if (res.status === 401) onLost();
      else if (res.ok && isData(body)) {
        const before = dataRef.current;
        const ended = before ? endedText(before, body) : "";
        const finished = before?.reports.find(
          (r) => r.status === "running" && body.latest.some((x) => x.id === r.id && x.status !== "running"),
        );
        dataRef.current = body;
        setShown({ data: body, at: new Date(), ended });
        if (finished) setSwing({ id: finished.id });
      } else setError(res.ok ? GENERIC_ERROR : errorText(body));
    } catch {
      if (request === latest.current) setError(GENERIC_ERROR);
    }
    if (request === latest.current) loading.current = false;
  }, [onLost]);

  useEffect(() => {
    void load();
    return () => {
      latest.current++; // answers that arrive after leaving are ignored
    };
  }, [load]);

  /** Change what is on screen without asking the server, after it has said yes. */
  function patch(change: (data: Data) => Data) {
    if (!dataRef.current) return;
    const data = change(dataRef.current);
    dataRef.current = data;
    setShown((s) => s && { ...s, data });
  }

  // A day, owner or card that the newest answer no longer has can't stay chosen.
  const data = shown?.data;
  const active: Filters = {
    ...filters,
    owner: data?.owners.some((o) => o.id === filters.owner) ? filters.owner : null,
    day: data && filters.day !== null && filters.day <= data.today ? filters.day : null,
  };

  function filter(next: Partial<Filters>) {
    setFilters({ ...active, ...next });
    setView((v) => ({ ...v, open: null, count: FIRST_ROWS }));
  }
  function clear() {
    setFilters(NO_FILTERS);
    setView((v) => ({ ...v, open: null, count: FIRST_ROWS }));
  }

  const scrollTo = (selector: string) =>
    root.current?.querySelector(selector)?.scrollIntoView?.({
      behavior: reducedMotion() ? "auto" : "smooth",
      block: "start",
    });

  /** Open one report's row, with nothing filtering it away. */
  function see(id: number) {
    if (!data) return;
    const sorted = [...data.reports].sort((a, b) =>
      a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : b.id - a.id,
    );
    const index = sorted.findIndex((r) => r.id === id);
    if (index < 0) return;
    const extra = Math.max(0, Math.ceil((index + 1 - FIRST_ROWS) / MORE_ROWS));
    setFilters(NO_FILTERS);
    setView({ sort: ["when", -1], open: id, count: FIRST_ROWS + extra * MORE_ROWS });
    reveal.current = id;
  }

  useEffect(() => {
    if (reveal.current === null) return;
    reveal.current = null;
    root.current?.querySelector<HTMLElement>(".rd-open .rd-tog")?.focus({ preventScroll: true });
    scrollTo(".rd-reports");
  });

  const updated = shown && (
    <span role="status" data-testid="dashboard-updated">
      {`Updated ${seattle(shown.at).time}${shown.ended ? `. ${shown.ended}` : ""}`}
    </span>
  );
  const problem = error && (
    <p className="rd-error rd-page-error" role="alert" data-testid="dashboard-error">
      {error}
    </p>
  );

  return (
    <div className="rd rd-page" data-testid="dashboard-panel" ref={root}>
      <div className="rd-room">
        {nav}
        <section className="rd-lead rd-w" aria-label="What needs you">
          <div>
            {problem}
            {shown ? (
              <NeedsYou
                data={shown.data}
                now={shown.at}
                updated={updated}
                onRefresh={() => void load()}
                onRemove={(key) =>
                  patch((d) => ({
                    ...d,
                    requests: d.requests.filter((r) => `r${r.id}` !== key),
                    attention: d.attention.filter((r) => `f${r.id}` !== key),
                  }))
                }
                onReload={() => void load()}
                onSee={see}
                onLost={onLost}
              />
            ) : (
              <header className="rd-head">
                <h1>Dashboard</h1>
                <p>
                  {!error && <span data-testid="dashboard-loading">Loading...</span>}{" "}
                  <button type="button" className="rd-link" data-testid="refresh-dashboard" onClick={() => void load()}>
                    Refresh
                  </button>
                </p>
              </header>
            )}
          </div>
          {shown && <TicketRail data={shown.data} swing={swing} onOpen={see} />}
        </section>
      </div>
      {data && (
        <main className="rd-main rd-w">
          <div className="rd-grid">
            <MonthCard
              data={data}
              filters={active}
              hovered={hovered}
              onFilter={filter}
              onClear={clear}
              onSeeList={() => {
                scrollTo(".rd-reports");
                root.current?.querySelector<HTMLElement>("#rd-recent")?.focus({ preventScroll: true });
              }}
            />
            <OwnersCard
              data={data}
              selected={active.owner}
              onSelect={(owner) => filter({ owner, day: null })}
              onHover={setHovered}
              onSaved={(id, limit) => {
                patch((d) => ({
                  ...d,
                  owners: d.owners.map((o) => (o.id === id ? { ...o, report_limit: limit } : o)),
                }));
                // An answer still on its way may hold the old limit.
                if (loading.current) void load();
              }}
              onLost={onLost}
            />
          </div>
          <ReportList data={data} filters={active} view={view} onView={setView} onFilter={filter} onClear={clear} />
        </main>
      )}
    </div>
  );
}
