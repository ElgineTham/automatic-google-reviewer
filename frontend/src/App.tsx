import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";

type Status = "running" | "done" | "failed";

interface Report {
  id: number;
  restaurant_name: string;
  restaurant_type: string | null;
  file_name: string;
  end_date: string;
  days: number;
  status: Status;
  error: string | null;
  review_count: number;
  skipped_count: number;
  created_at: string;
  finished_at: string | null;
}

const GENERIC_ERROR = "Something went wrong. Please try again.";
const POLL_MS = 2000;

async function readJson(res: Response): Promise<unknown> {
  try {
    return await res.json();
  } catch {
    return undefined;
  }
}

function errorText(body: unknown): string {
  if (body && typeof body === "object" && "error" in body) {
    const e = (body as { error: unknown }).error;
    if (typeof e === "string" && e) return e;
  }
  return GENERIC_ERROR;
}

function htmlUrl(id: number): string {
  return `/api/reports/${id}/html`;
}

interface User {
  id: number;
  email: string;
  role: "owner" | "admin";
  status: string;
  business_name: string | null;
  business_address: string | null;
}

interface AccountRequest {
  id: number;
  email: string;
  business_name: string;
  business_address: string;
  status: string;
  reason: string | null;
  created_at: string;
  decided_at: string | null;
}

interface Owner {
  id: number;
  email: string;
  business_name: string;
  business_address: string;
  status: "pending" | "approved" | "rejected";
  reason: string | null;
  created_at: string;
  report_count: number;
  last_report_at: string | null;
  month_count: number;
  report_limit: number;
}

/** An owner's reports this month, from GET /api/usage. */
interface Usage {
  limit: number;
  remaining: number;
  resets_on: string;
}

const MONTHS = [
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
function seattle(when: string | Date) {
  const parts = SEATTLE_PARTS.formatToParts(new Date(when));
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? "";
  return {
    year: part("year"),
    month: part("month"),
    day: part("day"),
    time: `${Number(part("hour"))}:${part("minute")} ${part("dayPeriod")}`,
  };
}

/** YYYY-MM-DD */
function seattleDate(when: string): string {
  const { year, month, day } = seattle(when);
  return `${year}-${month}-${day}`;
}

/** "Dec 23, 4:05 PM", with the year when it isn't the current one. */
function seattleDateTime(when: string): string {
  const { year, month, day, time } = seattle(when);
  const date = `${MONTHS[Number(month) - 1].slice(0, 3)} ${Number(day)}`;
  return `${date}${year === seattle(new Date()).year ? "" : `, ${year}`}, ${time}`;
}

function isUsage(value: unknown): value is Usage {
  const u = value as Partial<Usage> | null | undefined;
  return typeof u?.limit === "number" && typeof u.remaining === "number" && typeof u.resets_on === "string";
}

function usageText({ limit, remaining, resets_on }: Usage): string {
  if (remaining > 0) return `${remaining} of ${limit} reports left this month.`;
  const [, month, day] = resets_on.split("-").map(Number);
  const reports = limit === 1 ? "your 1 report" : `all ${limit} reports`;
  return `You've used ${reports} for this month. You can make more on ${MONTHS[month - 1]} ${day}.`;
}

interface SavedReview {
  id: number;
  date: string;
  rating: number;
  text: string;
  draft: string | null;
  drafted_at: string | null;
}

type WriteResult = "ok" | "fail" | "lost";

interface ItemHandle {
  needsDraft: () => boolean;
  write: () => Promise<WriteResult>;
}

function ReplyItem({
  review,
  onLost,
  locked,
  register,
  onEmptyChange,
}: {
  review: SavedReview;
  onLost: () => void;
  locked: boolean;
  register: (id: number, handle: ItemHandle | null) => void;
  onEmptyChange: (id: number, empty: boolean) => void;
}) {
  const [draft, setDraft] = useState(review.draft ?? "");
  const [hasDraft, setHasDraft] = useState(review.draft !== null && review.draft !== "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copyStatus, setCopyStatus] = useState("");
  const mounted = useRef(true);
  const draftRef = useRef(draft);
  const busyRef = useRef(false);
  draftRef.current = draft;
  const writeRef = useRef<() => Promise<WriteResult>>(async () => "fail");

  useEffect(() => {
    mounted.current = true;
    register(review.id, {
      needsDraft: () => draftRef.current.trim() === "",
      write: () => writeRef.current(),
    });
    return () => {
      mounted.current = false;
      register(review.id, null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [review.id]);

  const isEmpty = draft.trim() === "";
  useEffect(() => {
    onEmptyChange(review.id, isEmpty);
  }, [review.id, isEmpty, onEmptyChange]);

  async function write(): Promise<WriteResult> {
    if (busyRef.current) return "fail";
    busyRef.current = true;
    setBusy(true);
    setError("");
    setCopyStatus("");
    try {
      const res = await fetch(`/api/reviews/${review.id}/draft`, { method: "POST" });
      const body = await readJson(res);
      if (!mounted.current) return res.status === 401 ? "lost" : "fail";
      if (res.status === 401) {
        onLost();
        return "lost";
      }
      if (res.ok && body && typeof body === "object" && typeof (body as SavedReview).draft === "string") {
        setDraft((body as SavedReview).draft as string);
        setHasDraft(true);
        return "ok";
      }
      setError(res.ok ? GENERIC_ERROR : errorText(body));
      return "fail";
    } catch {
      if (mounted.current) setError(GENERIC_ERROR);
      return "fail";
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  writeRef.current = write;

  async function copy() {
    try {
      await navigator.clipboard.writeText(draft);
      if (mounted.current) setCopyStatus("Copied!");
    } catch {
      if (mounted.current) setCopyStatus("Copy failed. Select the text and copy it manually.");
    }
  }

  return (
    <li className="reply-item" data-testid="reply-item">
      <p className="muted">
        <span>{review.date}</span> <span>{`${review.rating}/5`}</span>
      </p>
      <p>{review.text}</p>
      <textarea
        data-testid="draft-text"
        rows={5}
        value={draft}
        onChange={(e) => {
          setDraft(e.target.value);
          setCopyStatus("");
        }}
      />
      {error && (
        <p className="error" role="alert" data-testid="draft-error">
          {error}
        </p>
      )}
      <div className="row">
        <button type="button" data-testid="draft-button" disabled={busy || locked} onClick={() => void write()}>
          {busy ? "Writing…" : hasDraft ? "New draft" : "Draft reply"}
        </button>
        <button
          type="button"
          data-testid="copy-button"
          disabled={draft === ""}
          onClick={() => void copy()}
        >
          Copy
        </button>
        {copyStatus && (
          <span className="muted" data-testid="copy-status">
            {copyStatus}
          </span>
        )}
      </div>
    </li>
  );
}

function RepliesPanel({
  reportId,
  onClose,
  onLost,
}: {
  reportId: number;
  onClose: () => void;
  onLost: () => void;
}) {
  const [data, setData] = useState<{ available: boolean; reviews: SavedReview[] } | null>(null);
  const [loadError, setLoadError] = useState("");
  const handles = useRef(new Map<number, ItemHandle>());
  const [emptyMap, setEmptyMap] = useState<Record<number, boolean>>({});
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState({ done: 0, total: 0 });
  const [runStatus, setRunStatus] = useState("");
  const panelAlive = useRef(true);

  useEffect(() => {
    panelAlive.current = true;
    return () => {
      panelAlive.current = false;
    };
  }, []);

  const register = useCallback((id: number, handle: ItemHandle | null) => {
    if (handle) handles.current.set(id, handle);
    else handles.current.delete(id);
  }, []);

  const onEmptyChange = useCallback((id: number, empty: boolean) => {
    setEmptyMap((m) => (m[id] === empty ? m : { ...m, [id]: empty }));
  }, []);

  const anyNeeds = data !== null && data.reviews.some((r) => emptyMap[r.id] ?? true);

  async function draftAll() {
    if (running || data === null) return;
    const ids = data.reviews.map((r) => r.id).filter((id) => handles.current.get(id)?.needsDraft());
    if (ids.length === 0) return;
    const total = ids.length;
    let next = 0;
    let done = 0;
    let ok = 0;
    let stopped = false;
    setRunning(true);
    setRunStatus("");
    setProgress({ done: 0, total });
    async function worker() {
      while (!stopped && panelAlive.current && next < total) {
        const id = ids[next++];
        const h = handles.current.get(id);
        if (!h) {
          done++;
          continue;
        }
        const result = await h.write();
        done++;
        if (result === "ok") ok++;
        if (result === "lost") stopped = true;
        if (panelAlive.current) setProgress({ done, total });
      }
    }
    await Promise.all([worker(), worker(), worker()]);
    if (!panelAlive.current) return;
    setRunning(false);
    if (!stopped) setRunStatus(`Drafted ${ok} of ${total}.`);
  }

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await fetch(`/api/reports/${reportId}/negative-reviews`);
        const body = await readJson(res);
        if (!alive) return;
        if (res.status === 401) {
          onLost();
          return;
        }
        if (res.ok && body && typeof body === "object" && Array.isArray((body as { reviews: unknown }).reviews)) {
          setData(body as { available: boolean; reviews: SavedReview[] });
        } else {
          setLoadError(errorText(body));
        }
      } catch {
        if (alive) setLoadError(GENERIC_ERROR);
      }
    })();
    return () => {
      alive = false;
    };
  }, [reportId, onLost]);

  return (
    <section className="panel" data-testid="replies-panel">
      <div className="viewer-head">
        <h2>Reply drafts</h2>
        <button type="button" data-testid="close-replies" onClick={onClose}>
          Back to report
        </button>
      </div>
      {loadError && <p className="error">{loadError}</p>}
      {data !== null && !data.available && (
        <p className="muted" data-testid="replies-unavailable">
          Reply drafts aren't available for reports made before this feature. Generate a new report to use them.
        </p>
      )}
      {data !== null && data.available && data.reviews.length === 0 && (
        <p className="muted">No negative reviews in this report.</p>
      )}
      {data !== null && data.available && data.reviews.length > 0 && (
        <>
          <div className="row">
            <button
              type="button"
              data-testid="draft-all-button"
              disabled={running || !anyNeeds}
              onClick={() => void draftAll()}
            >
              {running ? `Drafting… (${progress.done}/${progress.total})` : "Draft all"}
            </button>
            {runStatus && (
              <span className="muted" data-testid="draft-all-status">
                {runStatus}
              </span>
            )}
          </div>
          <ul className="replies">
            {data.reviews.map((r) => (
              <ReplyItem
                key={r.id}
                review={r}
                onLost={onLost}
                locked={running}
                register={register}
                onEmptyChange={onEmptyChange}
              />
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function SettingsPanel({ onClose, onLost }: { onClose: () => void; onLost: () => void }) {
  const [tone, setTone] = useState("warm");
  const [signOff, setSignOff] = useState("");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await fetch("/api/settings");
        const body = await readJson(res);
        if (!alive) return;
        if (res.status === 401) {
          onLost();
          return;
        }
        if (res.ok && body && typeof body === "object") {
          const b = body as { reply_tone?: unknown; reply_sign_off?: unknown };
          if (typeof b.reply_tone === "string") setTone(b.reply_tone);
          if (typeof b.reply_sign_off === "string") setSignOff(b.reply_sign_off);
        } else {
          setError(errorText(body));
        }
      } catch {
        if (alive) setError(GENERIC_ERROR);
      }
    })();
    return () => {
      alive = false;
    };
  }, [onLost]);

  async function save() {
    if (busy) return;
    setBusy(true);
    setSaved(false);
    setError("");
    try {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reply_tone: tone, reply_sign_off: signOff }),
      });
      if (res.status === 401) {
        onLost();
        return;
      }
      if (res.ok) setSaved(true);
      else setError(errorText(await readJson(res)));
    } catch {
      setError(GENERIC_ERROR);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" data-testid="settings-panel">
      <div className="viewer-head">
        <h2>Reply settings</h2>
        <button type="button" data-testid="close-settings" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="form">
        <label className="field">
          <span>Tone</span>
          <select
            data-testid="tone-select"
            value={tone}
            onChange={(e) => setTone(e.target.value)}
          >
            <option value="warm">Warm</option>
            <option value="professional">Professional</option>
            <option value="casual">Casual</option>
          </select>
        </label>
        <label className="field">
          <span>Sign-off</span>
          <input
            data-testid="sign-off-input"
            type="text"
            value={signOff}
            onChange={(e) => setSignOff(e.target.value)}
          />
        </label>
        {error && (
          <p className="error" role="alert" data-testid="settings-error">
            {error}
          </p>
        )}
        {saved && (
          <p className="summary" data-testid="settings-saved">
            Saved.
          </p>
        )}
        <button
          type="button"
          className="primary"
          data-testid="save-settings-button"
          disabled={busy}
          onClick={() => void save()}
        >
          Save
        </button>
      </div>
    </section>
  );
}

const SAVE_ERROR = "Couldn't save your ticks. Try again.";
const LOAD_ERROR = "Couldn't load your ticks.";

/** The save queue for one report: one PUT at a time, always ending with the latest list. */
interface Saver {
  next: number[] | null;
  running: Promise<void> | null;
  /** A load that has ticks to save once the saved list arrives. */
  merging: Promise<void> | null;
}

function isStepList(value: unknown): value is number[] {
  return Array.isArray(value) && value.every((n) => Number.isInteger(n));
}

/**
 * The report in a sandboxed frame. The frame has no access to the account, so the step
 * ticks travel as messages and are saved from here.
 */
function ReportFrame({
  reportId,
  savers,
  onLost,
}: {
  reportId: number;
  savers: Map<number, Saver>;
  onLost: () => void;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [stepsError, setStepsError] = useState("");

  useLayoutEffect(() => {
    let alive = true;
    let loaded = false; // whether the saved list has arrived; nothing is saved before that
    let early: number[] | null = null; // ticks made before it arrived
    let latest: number[] = []; // the list as it should now be saved
    let loading = false;
    let request = Promise.resolve(); // the latest load
    let retry = false; // ticked while a request for the list was out
    const url = `/api/reports/${reportId}/steps`;
    let saver = savers.get(reportId);
    if (!saver) {
      saver = { next: null, running: null, merging: null };
      savers.set(reportId, saver);
    }
    const queue = saver;
    const earlier = queue.merging; // ticks an earlier visit is still waiting to save

    async function put(done: number[]) {
      try {
        const res = await fetch(url, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ done }),
        });
        if (!alive) return;
        if (res.status === 401) onLost();
        else setStepsError(res.ok ? "" : SAVE_ERROR);
      } catch {
        if (alive) setStepsError(SAVE_ERROR);
      }
    }

    function union(a: number[], b: number[]) {
      return [...new Set([...a, ...b])].sort((x, y) => x - y);
    }

    function save(done: number[]) {
      latest = done;
      queue.next = done;
      if (queue.running) return;
      queue.running = (async () => {
        while (queue.next) {
          const latest = queue.next;
          queue.next = null;
          await put(latest);
        }
        queue.running = null;
      })();
    }

    /** The saved list, or null if it couldn't be had. */
    async function getSaved(): Promise<number[] | null> {
      try {
        // Saves left over from an earlier visit go first, so the answer includes them.
        await earlier;
        if (queue.running) await queue.running;
        const res = await fetch(url);
        const body = await readJson(res);
        if (res.status === 401) {
          if (alive) onLost();
          return null;
        }
        const done = res.ok ? (body as { done?: unknown } | undefined)?.done : undefined;
        if (isStepList(done)) return done;
      } catch {
        // reported below
      }
      if (alive) setStepsError(LOAD_ERROR);
      return null;
    }

    // Carries on after leaving, so that early ticks still get saved.
    async function load(target: Window) {
      loading = true;
      let done: number[] | null;
      do {
        retry = false;
        done = await getSaved();
      } while (!done && retry);
      loading = false;
      if (!done) return;
      loaded = true;
      latest = done;
      if (early) {
        save(union(done, early));
        early = null;
      }
      if (!alive) return;
      setStepsError((shown) => (shown === LOAD_ERROR ? "" : shown));
      sendLoad(target);
    }

    function sendLoad(target: Window) {
      target.postMessage({ type: "review-insights:load", done: latest }, "*");
    }

    function onMessage(event: MessageEvent) {
      const target = frame.current?.contentWindow;
      if (!target || event.source !== target) return;
      const data = event.data as { type?: unknown; done?: unknown; loaded?: unknown } | null;
      if (!data || typeof data !== "object") return;
      if (data.type === "review-insights:ready") {
        loaded = false;
        if (!loading) request = load(target);
      } else if (data.type === "review-insights:steps" && isStepList(data.done)) {
        if (loaded) {
          if (data.loaded === false) {
            // Ticked before our list reached the page, so it lacks the saved ticks.
            save(union(latest, data.done));
            sendLoad(target);
          } else {
            save(data.done);
          }
          return;
        }
        // Saving this list alone would erase the saved ticks, which aren't here yet.
        early = data.done;
        if (loading) retry = true;
        else request = load(target);
        queue.merging = request;
      }
    }

    window.addEventListener("message", onMessage);
    return () => {
      alive = false;
      window.removeEventListener("message", onMessage);
    };
  }, [reportId, savers, onLost]);

  return (
    <>
      {stepsError && (
        <p className="error" role="alert" data-testid="steps-error">
          {stepsError}
        </p>
      )}
      <iframe
        ref={frame}
        data-testid="report-frame"
        title="Report"
        src={htmlUrl(reportId)}
        sandbox="allow-scripts"
      />
    </>
  );
}

function ReportPage({ user, onLost }: { user: User; onLost: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState(user.business_name ?? "");
  const [type, setType] = useState("");
  const [days, setDays] = useState("30");
  const [endDate, setEndDate] = useState("");
  const [formError, setFormError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [job, setJob] = useState<Report | null>(null);
  const [pollTick, setPollTick] = useState(0);
  const [viewId, setViewId] = useState<number | null>(null);
  const [history, setHistory] = useState<Report[] | null>(null);
  const [historyError, setHistoryError] = useState(false);
  const [repliesOpen, setRepliesOpen] = useState(false);
  const [usage, setUsage] = useState<Usage | null>(null);
  const usageRequest = useRef(0);
  const mounted = useRef(true);
  const listSeen = useRef(false); // only the first list may start watching a report
  const savers = useRef(new Map<number, Saver>()).current;

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    setRepliesOpen(false);
  }, [viewId]);

  const loadHistory = useCallback(async () => {
    try {
      const res = await fetch("/api/reports");
      const body = await readJson(res);
      if (!mounted.current) return;
      if (res.status === 401) {
        onLost();
        return;
      }
      if (res.ok && Array.isArray(body)) {
        setHistory(body as Report[]);
        setHistoryError(false);
        if (!listSeen.current) {
          listSeen.current = true;
          // A report still running from before a reload. One submitted meanwhile wins.
          const unfinished = (body as Report[]).find((r) => r.status === "running");
          if (unfinished) setJob((current) => current ?? unfinished);
        }
      } else {
        setHistoryError(true);
      }
    } catch {
      if (mounted.current) setHistoryError(true);
    }
  }, [onLost]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  // Admins have no limit, so only owners ask. Only the newest answer counts.
  const loadUsage = useCallback(async () => {
    if (user.role !== "owner") return;
    const request = ++usageRequest.current;
    let next: Usage | null = null;
    try {
      const res = await fetch("/api/usage");
      const body = await readJson(res);
      if (!mounted.current) return;
      if (res.status === 401) {
        onLost();
        return;
      }
      if (res.ok && isUsage(body)) next = body;
    } catch {
      // No note; the server still enforces the limit.
    }
    if (mounted.current && request === usageRequest.current) setUsage(next);
  }, [user.role, onLost]);

  useEffect(() => {
    void loadUsage();
  }, [loadUsage]);

  const jobId = job?.id;
  const jobStatus = job?.status;

  // Poll the running job every 2 seconds until it is no longer running.
  useEffect(() => {
    if (jobId === undefined || jobStatus !== "running") return;
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`/api/reports/${jobId}`);
        const body = await readJson(res);
        if (!mounted.current) return;
        if (res.status === 401) {
          onLost();
          return;
        }
        if (res.ok && body && typeof body === "object") {
          // A submit may have replaced the watched report while this request was out.
          setJob((current) => (current?.id === jobId ? (body as Report) : current));
        }
      } catch {
        // Network hiccup: try again on the next tick.
      }
      if (mounted.current) setPollTick((n) => n + 1);
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [jobId, jobStatus, pollTick, onLost]);

  // When a job finishes, refresh the history once, and show its report (if it worked)
  // unless the user has another one open.
  useEffect(() => {
    if (jobId === undefined || (jobStatus !== "done" && jobStatus !== "failed")) return;
    if (jobStatus === "done") setViewId((current) => current ?? jobId);
    void loadHistory();
    void loadUsage();
  }, [jobId, jobStatus, loadHistory, loadUsage]);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (submitting || jobStatus === "running") return;
    if (!file) {
      setFormError("Choose a review file.");
      return;
    }
    const trimmedName = name.trim();
    if (!trimmedName) {
      setFormError("Enter the restaurant name.");
      return;
    }
    setFormError("");

    const data = new FormData();
    data.append("file", file);
    data.append("restaurant_name", trimmedName);
    const trimmedType = type.trim();
    if (trimmedType) data.append("restaurant_type", trimmedType);
    data.append("days", days);
    if (endDate) data.append("end_date", endDate);

    setSubmitting(true);
    try {
      const res = await fetch("/api/reports", { method: "POST", body: data });
      const body = await readJson(res);
      if (!mounted.current) return;
      if (res.status === 401) {
        onLost();
        return;
      }
      if (!res.ok) {
        setFormError(errorText(body));
        if (res.status === 429) void loadUsage();
        return;
      }
      if (!body || typeof body !== "object" || typeof (body as Report).id !== "number") {
        setFormError(GENERIC_ERROR);
        return;
      }
      setViewId(null);
      setJob(body as Report);
      void loadUsage();
    } catch {
      if (mounted.current) setFormError(GENERIC_ERROR);
    } finally {
      if (mounted.current) setSubmitting(false);
    }
  }

  const running = jobStatus === "running";
  const statusText =
    jobStatus === "running"
      ? "Generating your report…"
      : jobStatus === "done"
        ? "Report ready."
        : jobStatus === "failed"
          ? "Report failed."
          : "";

  return (
    <>
      <section className="panel" aria-labelledby="new-report">
        <h2 id="new-report">New report</h2>
        <form onSubmit={onSubmit} noValidate className="form">
          <label className="field">
            <span>Review file</span>
            <input
              data-testid="file-input"
              type="file"
              accept=".csv,.json,.jsonl,.ndjson,.xlsx"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
            <small>CSV, JSON, JSON Lines or Excel, up to 5 MB.</small>
          </label>
          <label className="field">
            <span>Restaurant name</span>
            <input
              data-testid="name-input"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label className="field">
            <span>Type of restaurant (optional)</span>
            <input
              data-testid="type-input"
              type="text"
              value={type}
              placeholder="for example, sushi restaurant"
              onChange={(e) => setType(e.target.value)}
            />
          </label>
          <div className="row">
            <label className="field">
              <span>Days to cover</span>
              <input
                data-testid="days-input"
                type="number"
                value={days}
                onChange={(e) => setDays(e.target.value)}
              />
            </label>
            <label className="field">
              <span>Last day (optional)</span>
              <input
                data-testid="end-date-input"
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
              />
              <small>Leave empty to use today.</small>
            </label>
          </div>
          {formError && (
            <p className="error" role="alert" data-testid="form-error">
              {formError}
            </p>
          )}
          <div className="submit-row">
            <button
              className="primary"
              type="submit"
              data-testid="generate-button"
              disabled={submitting || running || usage?.remaining === 0}
            >
              Generate report
            </button>
            {usage && (
              <p className="muted" data-testid="usage-note">
                {usageText(usage)}
              </p>
            )}
          </div>
        </form>
      </section>

      {job && (
        <section className="panel" aria-live="polite">
          <p className="summary" data-testid="conversion-summary">
            {`Converted ${job.review_count} reviews (${job.skipped_count} skipped).`}
          </p>
          <p className={`status status-${job.status}`} data-testid="status">
            {statusText}
          </p>
          {job.status === "failed" && (
            <p className="error" data-testid="job-error">
              {job.error}
            </p>
          )}
        </section>
      )}

      {viewId !== null && repliesOpen && (
        <RepliesPanel reportId={viewId} onClose={() => setRepliesOpen(false)} onLost={onLost} />
      )}

      {viewId !== null && !repliesOpen && (
        <section className="panel viewer">
          <div className="viewer-head">
            <h2>Report</h2>
            <button type="button" data-testid="replies-button" onClick={() => setRepliesOpen(true)}>
              Reply drafts
            </button>
            <a
              data-testid="open-report-link"
              href={htmlUrl(viewId)}
              target="_blank"
              rel="noreferrer"
            >
              Open in a new tab
            </a>
          </div>
          <ReportFrame key={viewId} reportId={viewId} savers={savers} onLost={onLost} />
        </section>
      )}

      <section className="panel" aria-labelledby="past-reports">
        <h2 id="past-reports">Past reports</h2>
        <div data-testid="history">
          {history !== null && history.length === 0 && <p className="muted">No reports yet.</p>}
          {history === null && historyError && (
            <p className="muted">Couldn't load past reports.</p>
          )}
          {history !== null && history.length > 0 && (
            <ul className="history">
              {history.map((r) => (
                <li key={r.id}>
                  <button
                    type="button"
                    data-testid="history-item"
                    className={`history-item${viewId === r.id ? " active" : ""}`}
                    onClick={() => {
                      if (r.status === "done") setViewId(r.id);
                    }}
                  >
                    <span className="h-name">{r.restaurant_name}</span>
                    <span className="h-date">{seattleDate(r.created_at)}</span>
                    <span className={`h-status status-${r.status}`}>{r.status}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </>
  );
}

function AuthScreen({ onLogin }: { onLogin: (user: User) => void }) {
  const [tab, setTab] = useState<"login" | "signup">("login");
  const [busy, setBusy] = useState(false);
  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [loginError, setLoginError] = useState("");
  const [rejection, setRejection] = useState<string | null>(null);
  const [signupEmail, setSignupEmail] = useState("");
  const [signupPassword, setSignupPassword] = useState("");
  const [signupName, setSignupName] = useState("");
  const [signupAddress, setSignupAddress] = useState("");
  const [signupError, setSignupError] = useState("");
  const [signupDone, setSignupDone] = useState(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  async function post(url: string, payload: unknown): Promise<{ res: Response; body: unknown }> {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return { res, body: await readJson(res) };
  }

  async function onLoginSubmit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setLoginError("");
    setRejection(null);
    try {
      const { res, body } = await post("/api/auth/login", {
        email: loginEmail,
        password: loginPassword,
      });
      if (!mounted.current) return;
      if (res.ok && body && typeof body === "object") {
        onLogin(body as User);
        return;
      }
      setLoginError(errorText(body));
      if (res.status === 403 && body && typeof body === "object") {
        const b = body as { status?: unknown; reason?: unknown };
        if (b.status === "rejected" && typeof b.reason === "string") setRejection(b.reason);
      }
    } catch {
      if (mounted.current) setLoginError(GENERIC_ERROR);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  async function onSignupSubmit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setSignupError("");
    try {
      const { res, body } = await post("/api/auth/signup", {
        email: signupEmail,
        password: signupPassword,
        business_name: signupName,
        business_address: signupAddress,
      });
      if (!mounted.current) return;
      if (res.ok) {
        setSignupDone(true);
      } else {
        setSignupError(errorText(body));
      }
    } catch {
      if (mounted.current) setSignupError(GENERIC_ERROR);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  return (
    <section className="panel auth">
      <div className="tabs" role="tablist">
        <button
          type="button"
          role="tab"
          data-testid="login-tab"
          className={tab === "login" ? "tab active" : "tab"}
          aria-selected={tab === "login"}
          onClick={() => setTab("login")}
        >
          Log in
        </button>
        <button
          type="button"
          role="tab"
          data-testid="signup-tab"
          className={tab === "signup" ? "tab active" : "tab"}
          aria-selected={tab === "signup"}
          onClick={() => setTab("signup")}
        >
          Sign up
        </button>
      </div>

      {tab === "login" && (
        <form onSubmit={onLoginSubmit} noValidate className="form">
          <label className="field">
            <span>Email</span>
            <input
              data-testid="login-email"
              type="email"
              autoComplete="username"
              value={loginEmail}
              onChange={(e) => setLoginEmail(e.target.value)}
            />
          </label>
          <label className="field">
            <span>Password</span>
            <input
              data-testid="login-password"
              type="password"
              autoComplete="current-password"
              value={loginPassword}
              onChange={(e) => setLoginPassword(e.target.value)}
            />
          </label>
          {loginError && (
            <p className="error" role="alert" data-testid="login-error">
              {loginError}
            </p>
          )}
          {rejection !== null && (
            <>
              <p className="error" data-testid="rejection-reason">
                {`Reason: ${rejection}`}
              </p>
              <p className="muted">You can apply again under Sign up.</p>
            </>
          )}
          <button className="primary" type="submit" data-testid="login-button" disabled={busy}>
            Log in
          </button>
        </form>
      )}

      {tab === "signup" &&
        (signupDone ? (
          <p className="summary" data-testid="signup-success">
            Thanks! Your request was sent. You can log in once it's approved.
          </p>
        ) : (
          <form onSubmit={onSignupSubmit} noValidate className="form">
            <label className="field">
              <span>Email</span>
              <input
                data-testid="signup-email"
                type="email"
                autoComplete="username"
                value={signupEmail}
                onChange={(e) => setSignupEmail(e.target.value)}
              />
            </label>
            <label className="field">
              <span>Password</span>
              <input
                data-testid="signup-password"
                type="password"
                autoComplete="new-password"
                value={signupPassword}
                onChange={(e) => setSignupPassword(e.target.value)}
              />
              <small>8 to 128 characters.</small>
            </label>
            <label className="field">
              <span>Business name</span>
              <input
                data-testid="signup-business-name"
                type="text"
                value={signupName}
                onChange={(e) => setSignupName(e.target.value)}
              />
            </label>
            <label className="field">
              <span>Business address</span>
              <input
                data-testid="signup-business-address"
                type="text"
                value={signupAddress}
                onChange={(e) => setSignupAddress(e.target.value)}
              />
            </label>
            {signupError && (
              <p className="error" role="alert" data-testid="signup-error">
                {signupError}
              </p>
            )}
            <button className="primary" type="submit" data-testid="signup-button" disabled={busy}>
              Request approval
            </button>
          </form>
        ))}
    </section>
  );
}

function RequestItem({
  item,
  onDecided,
  onLost,
}: {
  item: AccountRequest;
  onDecided: () => void;
  onLost: () => void;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function decide(url: string, payload?: unknown) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: payload === undefined ? undefined : { "Content-Type": "application/json" },
        body: payload === undefined ? undefined : JSON.stringify(payload),
      });
      if (res.status === 401) {
        onLost();
        return;
      }
      if (res.ok) {
        onDecided();
        return;
      }
      setError(errorText(await readJson(res)));
    } catch {
      setError(GENERIC_ERROR);
    } finally {
      setBusy(false);
    }
  }

  function reject() {
    const trimmed = reason.trim();
    if (!trimmed) {
      setError("Enter a reason for rejecting.");
      return;
    }
    void decide(`/api/admin/requests/${item.id}/reject`, { reason: trimmed });
  }

  return (
    <li className="request" data-testid="request-item">
      <p className="r-email">{item.email}</p>
      <p>{item.business_name}</p>
      <p className="muted">{item.business_address}</p>
      <p className="muted">{seattleDate(item.created_at)}</p>
      <div className="row">
        <input
          data-testid="reject-reason"
          type="text"
          placeholder="Reason for rejecting"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      </div>
      {error && (
        <p className="error" role="alert" data-testid="request-error">
          {error}
        </p>
      )}
      <div className="row">
        <button
          type="button"
          className="primary"
          data-testid="approve-button"
          disabled={busy}
          onClick={() => void decide(`/api/admin/requests/${item.id}/approve`)}
        >
          Approve
        </button>
        <button type="button" data-testid="reject-button" disabled={busy} onClick={reject}>
          Reject
        </button>
      </div>
    </li>
  );
}

function AdminPanel({ onBack, onLost }: { onBack: () => void; onLost: () => void }) {
  const [items, setItems] = useState<AccountRequest[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/admin/requests");
      const body = await readJson(res);
      if (!mounted.current) return;
      if (res.status === 401) {
        onLost();
        return;
      }
      if (res.ok && Array.isArray(body)) {
        setItems(body as AccountRequest[]);
        setLoadError("");
      } else {
        setLoadError(errorText(body));
      }
    } catch {
      if (mounted.current) setLoadError(GENERIC_ERROR);
    }
  }, [onLost]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <section className="panel" data-testid="admin-panel">
      <div className="viewer-head">
        <h2>Approval requests</h2>
        <button type="button" data-testid="back-to-reports" onClick={onBack}>
          Back to reports
        </button>
      </div>
      {loadError && <p className="error">{loadError}</p>}
      {items !== null && items.length === 0 && <p className="muted">No pending requests.</p>}
      {items !== null && items.length > 0 && (
        <ul className="requests">
          {items.map((item) => (
            <RequestItem key={item.id} item={item} onDecided={() => void load()} onLost={onLost} />
          ))}
        </ul>
      )}
    </section>
  );
}

const OWNER_STATUS = { approved: "Approved", pending: "Waiting", rejected: "Rejected" };

function reportCount(n: number): string {
  if (n === 0) return "No reports";
  return n === 1 ? "1 report" : `${n} reports`;
}

/** This month's count for one owner, and the editor for their limit. */
function OwnerLimit({
  owner,
  onSaved,
  onLost,
}: {
  owner: Owner;
  onSaved: (owner: Owner) => void;
  onLost: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const opening = useRef(0); // changes on close, so a late answer leaves a reopened editor alone
  const wasOpen = useRef(false);
  const input = useRef<HTMLInputElement>(null);
  const changeButton = useRef<HTMLButtonElement>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (open) input.current?.focus();
    else if (wasOpen.current) changeButton.current?.focus();
    wasOpen.current = open;
  }, [open]);

  function show() {
    setValue(String(owner.report_limit));
    setError("");
    setOpen(true);
  }

  function close() {
    opening.current++;
    setOpen(false);
  }

  async function save() {
    if (busyRef.current) return;
    // A disabled Save drops the focus; keep it in the editor so that Escape still works.
    input.current?.focus();
    const limit = Number(value);
    if (!/^\d+$/.test(value) || limit < 1 || limit > 100) {
      setError("Enter a whole number from 1 to 100.");
      return;
    }
    const current = opening.current;
    busyRef.current = true;
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`/api/admin/owners/${owner.id}/limit`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ limit }),
      });
      const body = await readJson(res);
      if (!mounted.current) return;
      if (res.status === 401) {
        onLost();
        return;
      }
      if (res.ok && typeof (body as Owner | undefined)?.report_limit === "number") {
        onSaved(body as Owner);
        if (current === opening.current) close();
      } else {
        setError(res.ok ? GENERIC_ERROR : errorText(body));
      }
    } catch {
      if (mounted.current) setError(GENERIC_ERROR);
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return (
    <div className="o-limit">
      <div data-testid="owner-month">
        {`${owner.month_count} of ${owner.report_limit} this month`}
        {owner.month_count >= owner.report_limit && (
          <>
            {" "}
            <span className="o-reached">Limit reached</span>
          </>
        )}
      </div>
      <button type="button" data-testid="change-limit" ref={changeButton} hidden={open} onClick={show}>
        Change limit
      </button>
      {open && (
        <div
          className="o-editor"
          onKeyDown={(e) => {
            if (e.key === "Escape") close();
          }}
        >
          <label>
            <span>Reports per month</span>
            <input
              data-testid="limit-input"
              ref={input}
              type="number"
              min={1}
              max={100}
              value={value}
              onChange={(e) => setValue(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                e.preventDefault();
                void save();
              }}
            />
          </label>
          {error && (
            <p className="error" role="alert" data-testid="limit-error">
              {error}
            </p>
          )}
          <div className="o-actions">
            <button type="button" data-testid="save-limit" disabled={busy} onClick={() => void save()}>
              Save
            </button>
            <button type="button" data-testid="cancel-limit" onClick={close}>
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function OwnersPanel({ onBack, onLost }: { onBack: () => void; onLost: () => void }) {
  const [owners, setOwners] = useState<Owner[] | null>(null);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await fetch("/api/admin/owners");
        const body = await readJson(res);
        if (!alive) return;
        if (res.status === 401) {
          onLost();
          return;
        }
        if (res.ok && Array.isArray(body)) setOwners(body as Owner[]);
        else setLoadError(res.ok ? GENERIC_ERROR : errorText(body));
      } catch {
        if (alive) setLoadError(GENERIC_ERROR);
      }
    })();
    return () => {
      alive = false;
    };
  }, [onLost]);

  const replaceOwner = (next: Owner) =>
    setOwners((list) => list?.map((o) => (o.id === next.id ? next : o)) ?? null);

  const count = (status: Owner["status"]) => owners?.filter((o) => o.status === status).length ?? 0;

  return (
    <section className="panel owners-panel" data-testid="owners-panel">
      <div className="viewer-head">
        <h2>Owners</h2>
        <button type="button" data-testid="back-to-reports" onClick={onBack}>
          Back to reports
        </button>
      </div>
      {loadError && (
        <p className="error" role="alert" data-testid="owners-error">
          {loadError}
        </p>
      )}
      {owners === null && !loadError && (
        <p className="muted" data-testid="owners-loading">
          Loading...
        </p>
      )}
      {owners !== null && owners.length === 0 && (
        <p className="muted" data-testid="owners-empty">
          No owners yet.
        </p>
      )}
      {owners !== null && owners.length > 0 && (
        <>
          <p className="summary" data-testid="owners-summary">
            {`${owners.length} ${owners.length === 1 ? "owner" : "owners"}: ${count("approved")} approved, ${count("pending")} waiting, ${count("rejected")} rejected`}
          </p>
          <table className="owners">
            <thead>
              <tr>
                <th scope="col">Business</th>
                <th scope="col">Email</th>
                <th scope="col">Status</th>
                <th scope="col">Signed up</th>
                <th scope="col">Reports</th>
                <th scope="col">Last report</th>
              </tr>
            </thead>
            <tbody>
              {owners.map((o) => (
                <tr key={o.id} data-testid="owner-item">
                  <td data-label="Business">
                    <div className="o-name" data-testid="owner-business">
                      {o.business_name}
                    </div>
                    <div className="o-note" data-testid="owner-address">
                      {o.business_address}
                    </div>
                  </td>
                  <td data-label="Email">
                    <div data-testid="owner-email">{o.email}</div>
                  </td>
                  <td data-label="Status">
                    <div className={`o-status o-${o.status}`} data-testid="owner-status">
                      {OWNER_STATUS[o.status]}
                    </div>
                    {o.status === "rejected" && (
                      <div className="o-note" data-testid="owner-reason">
                        {o.reason}
                      </div>
                    )}
                  </td>
                  <td data-label="Signed up">
                    <div className="o-fixed" data-testid="owner-signed-up">
                      {seattleDate(o.created_at)}
                    </div>
                  </td>
                  <td data-label="Reports">
                    <div data-testid="owner-reports">{reportCount(o.report_count)}</div>
                    <OwnerLimit owner={o} onSaved={replaceOwner} onLost={onLost} />
                  </td>
                  <td data-label="Last report">
                    <div className="o-fixed" data-testid="owner-last-report">
                      {o.last_report_at === null ? "Never" : seattleDate(o.last_report_at)}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}

type OverviewFilter = "all" | "failed";

interface RecentReport {
  id: number;
  account: "owner" | "admin";
  business_name: string | null;
  email: string;
  status: Status;
  error: string | null;
  review_count: number;
  created_at: string;
  finished_at: string | null;
}

/** GET /api/admin/overview */
interface Overview {
  month: string;
  owners: { approved: number; pending: number; rejected: number };
  reports: { done: number; failed: number; running: number };
  recent: RecentReport[];
}

function isOverview(value: unknown): value is Overview {
  const o = value as Partial<Overview> | null | undefined;
  return typeof o?.month === "string" && !!o.owners && !!o.reports && Array.isArray(o.recent);
}

const RECENT_STATUS = { done: "Finished", failed: "Failed", running: "Running" };
const SHORT_REASON = 200;

function RecentItem({ report }: { report: RecentReport }) {
  const [full, setFull] = useState(false);
  const reason = report.status === "failed" ? Array.from(report.error ?? "") : [];
  const cut = !full && reason.length > SHORT_REASON;
  return (
    <tr data-testid="recent-item">
      <td data-label="Business">
        <div className="o-name" data-testid="recent-business">
          {report.account === "admin" ? "Admin" : report.business_name}
        </div>
        <div className="o-note" data-testid="recent-email">
          {report.email}
        </div>
      </td>
      <td data-label="Result">
        <div className={`o-status d-${report.status}`} data-testid="recent-status">
          {RECENT_STATUS[report.status]}
        </div>
        {report.status === "failed" && (
          <div className="d-error" data-testid="recent-error">
            {cut ? `${reason.slice(0, SHORT_REASON).join("")}…` : report.error}
          </div>
        )}
        {cut && (
          <button type="button" data-testid="show-error" onClick={() => setFull(true)}>
            Show all
          </button>
        )}
      </td>
      <td data-label="Created">
        <div data-testid="recent-created">{seattleDateTime(report.created_at)}</div>
      </td>
      <td data-label="Reviews">
        <div data-testid="recent-reviews">
          {report.review_count === 1 ? "1 review" : `${report.review_count} reviews`}
        </div>
      </td>
    </tr>
  );
}

function Total({
  testid,
  label,
  value,
  alert,
  children,
}: {
  testid: string;
  label: string;
  value: number;
  alert?: boolean;
  children?: ReactNode;
}) {
  return (
    <div className={alert ? "d-total d-alert" : "d-total"} data-testid={testid}>
      <span className="d-number" data-value={value}>
        {value}
      </span>
      <span className="d-label">{label}</span>
      {children}
    </div>
  );
}

function DashboardPanel({
  onBack,
  onReview,
  onLost,
}: {
  onBack: () => void;
  onReview: () => void;
  onLost: () => void;
}) {
  const [filter, setFilter] = useState<OverviewFilter>("all");
  // The answer on screen, with the filter and time that belong to it.
  const [shown, setShown] = useState<{ data: Overview; filter: OverviewFilter; at: Date } | null>(null);
  const [error, setError] = useState("");
  const latest = useRef(0); // only the answer to the latest request counts

  const load = useCallback(
    async (status: OverviewFilter) => {
      const request = ++latest.current;
      setError("");
      try {
        const res = await fetch(`/api/admin/overview?status=${status}`);
        const body = await readJson(res);
        if (request !== latest.current) return;
        if (res.status === 401) onLost();
        else if (res.ok && isOverview(body)) setShown({ data: body, filter: status, at: new Date() });
        else setError(res.ok ? GENERIC_ERROR : errorText(body));
      } catch {
        if (request === latest.current) setError(GENERIC_ERROR);
      }
    },
    [onLost],
  );

  useEffect(() => {
    void load("all");
    return () => {
      latest.current++; // answers that arrive after leaving are ignored
    };
  }, [load]);

  function choose(next: OverviewFilter) {
    setFilter(next);
    void load(next);
  }

  const data = shown?.data;
  const month = data ? MONTHS[Number(data.month.slice(5, 7)) - 1] : "";

  return (
    <section className="panel dashboard-panel" data-testid="dashboard-panel">
      <div className="viewer-head">
        <h2>Dashboard</h2>
        <button type="button" data-testid="back-to-reports" onClick={onBack}>
          Back to reports
        </button>
      </div>
      <div className="d-bar">
        <button type="button" data-testid="refresh-dashboard" onClick={() => void load(filter)}>
          Refresh
        </button>
        {shown && (
          <span className="muted" data-testid="dashboard-updated">
            {`Updated ${seattle(shown.at).time}`}
          </span>
        )}
      </div>
      {error && (
        <p className="error" role="alert" data-testid="dashboard-error">
          {error}
        </p>
      )}
      {!shown && !error && (
        <p className="muted" data-testid="dashboard-loading">
          Loading...
        </p>
      )}
      {shown && data && (
        <>
          <div className="d-totals">
            <Total testid="total-pending" label="Waiting for approval" value={data.owners.pending}>
              {data.owners.pending > 0 && (
                <button type="button" data-testid="review-requests" onClick={onReview}>
                  Review
                </button>
              )}
            </Total>
            <Total testid="total-owners" label="Approved owners" value={data.owners.approved} />
            <Total testid="total-done" label={`Reports made in ${month}`} value={data.reports.done} />
            <Total
              testid="total-failed"
              label={`Failed in ${month}`}
              value={data.reports.failed}
              alert={data.reports.failed > 0}
            />
            <Total testid="total-running" label="Running now" value={data.reports.running} />
          </div>
          <div className="d-recent-head">
            <h3>Recent reports</h3>
            <button type="button" data-testid="show-all" aria-pressed={filter === "all"} onClick={() => choose("all")}>
              All
            </button>
            <button
              type="button"
              data-testid="show-failed"
              aria-pressed={filter === "failed"}
              onClick={() => choose("failed")}
            >
              Failed only
            </button>
          </div>
          {data.recent.length === 0 ? (
            <p className="muted" data-testid="recent-empty">
              {shown.filter === "failed" ? "No failed reports." : "No reports yet."}
            </p>
          ) : (
            <table className="recent">
              <thead>
                <tr>
                  <th scope="col">Business</th>
                  <th scope="col">Result</th>
                  <th scope="col">Created</th>
                  <th scope="col">Reviews</th>
                </tr>
              </thead>
              <tbody>
                {data.recent.map((r) => (
                  <RecentItem key={r.id} report={r} />
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}

export default function App() {
  // undefined = still checking, null = logged out
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [adminView, setAdminView] = useState<"reports" | "requests" | "owners" | "dashboard">("reports");
  const [loggingOut, setLoggingOut] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await fetch("/api/auth/me");
        const body = await readJson(res);
        if (!alive) return;
        if (res.ok && body && typeof body === "object") setUser(body as User);
        else setUser(null);
      } catch {
        if (alive) setUser(null);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const onLost = useCallback(() => {
    setAdminView("reports");
    setSettingsOpen(false);
    setUser(null);
  }, []);

  async function logout() {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } catch {
      // The session is dropped on screen either way.
    }
    setLoggingOut(false);
    onLost();
  }

  return (
    <main className="page">
      <header className="masthead">
        <h1>Review Insights</h1>
        <p>Upload your customer reviews and get a plain-language report on what to keep doing and what to fix.</p>
      </header>

      {user === null && <AuthScreen onLogin={setUser} />}

      {user && (
        <>
          <div className="account-bar">
            <span data-testid="account-email">{user.email}</span>
            {user.role === "owner" && user.business_name && (
              <span className="muted" data-testid="account-business">
                {user.business_name}
              </span>
            )}
            {user.role === "admin" && (
              <button type="button" data-testid="dashboard-link" onClick={() => setAdminView("dashboard")}>
                Dashboard
              </button>
            )}
            {user.role === "admin" && (
              <button type="button" data-testid="admin-link" onClick={() => setAdminView("requests")}>
                Approval requests
              </button>
            )}
            {user.role === "admin" && (
              <button type="button" data-testid="owners-link" onClick={() => setAdminView("owners")}>
                Owners
              </button>
            )}
            <button type="button" data-testid="settings-button" onClick={() => setSettingsOpen(true)}>
              Reply settings
            </button>
            <button type="button" data-testid="logout-button" onClick={() => void logout()}>
              Log out
            </button>
          </div>
          {settingsOpen && (
            <SettingsPanel onClose={() => setSettingsOpen(false)} onLost={onLost} />
          )}
          {adminView === "dashboard" && user.role === "admin" ? (
            <DashboardPanel
              onBack={() => setAdminView("reports")}
              onReview={() => setAdminView("requests")}
              onLost={onLost}
            />
          ) : adminView === "requests" && user.role === "admin" ? (
            <AdminPanel onBack={() => setAdminView("reports")} onLost={onLost} />
          ) : adminView === "owners" && user.role === "admin" ? (
            <OwnersPanel onBack={() => setAdminView("reports")} onLost={onLost} />
          ) : (
            <ReportPage key={user.id} user={user} onLost={onLost} />
          )}
        </>
      )}
    </main>
  );
}
