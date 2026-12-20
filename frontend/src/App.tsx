import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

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

export default function App() {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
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
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const loadHistory = useCallback(async () => {
    try {
      const res = await fetch("/api/reports");
      const body = await readJson(res);
      if (!mounted.current) return;
      if (res.ok && Array.isArray(body)) {
        setHistory(body as Report[]);
        setHistoryError(false);
      } else {
        setHistoryError(true);
      }
    } catch {
      if (mounted.current) setHistoryError(true);
    }
  }, []);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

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
        if (res.ok && body && typeof body === "object") {
          setJob(body as Report);
        }
      } catch {
        // Network hiccup: try again on the next tick.
      }
      if (mounted.current) setPollTick((n) => n + 1);
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [jobId, jobStatus, pollTick]);

  // When a job finishes, show its report (if it worked) and refresh the history once.
  useEffect(() => {
    if (jobId === undefined || (jobStatus !== "done" && jobStatus !== "failed")) return;
    setViewId(jobStatus === "done" ? jobId : null);
    void loadHistory();
  }, [jobId, jobStatus, loadHistory]);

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
      if (!res.ok) {
        setFormError(errorText(body));
        return;
      }
      if (!body || typeof body !== "object" || typeof (body as Report).id !== "number") {
        setFormError(GENERIC_ERROR);
        return;
      }
      setViewId(null);
      setJob(body as Report);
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
    <main className="page">
      <header className="masthead">
        <h1>Review Insights</h1>
        <p>Upload your customer reviews and get a plain-language report on what to keep doing and what to fix.</p>
      </header>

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
          <button
            className="primary"
            type="submit"
            data-testid="generate-button"
            disabled={submitting || running}
          >
            Generate report
          </button>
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

      {viewId !== null && (
        <section className="panel viewer">
          <div className="viewer-head">
            <h2>Report</h2>
            <a
              data-testid="open-report-link"
              href={htmlUrl(viewId)}
              target="_blank"
              rel="noreferrer"
            >
              Open in a new tab
            </a>
          </div>
          <iframe
            data-testid="report-frame"
            title="Report"
            src={htmlUrl(viewId)}
            sandbox=""
          />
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
                    <span className="h-date">{r.created_at.slice(0, 10)}</span>
                    <span className={`h-status status-${r.status}`}>{r.status}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </main>
  );
}
