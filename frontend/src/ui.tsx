import { useEffect, useId, useRef, useState, type ReactNode, type FormEvent } from "react";
import { get, operate, type RecordData } from "./api";
import { pretty, safeLink } from "./presentation";

export { clock, pretty } from "./presentation";

export const routes = {
  overview: ["Mission Control", "◈", "Operations"],
  intake: ["Universal Intake", "⊕", "Operations"],
  opportunities: ["Opportunities", "⌕", "Operations"],
  applications: ["Applications", "▤", "Operations"],
  interventions: ["Interventions", "◇", "Operations"],
  communications: ["Communications", "✉", "Intelligence"],
  discovery: ["Discovery", "◎", "Intelligence"],
  candidate: ["Candidate Intelligence", "◉", "Intelligence"],
  deadlines: ["Deadlines", "▦", "Intelligence"],
  analytics: ["Analytics", "▥", "Intelligence"],
  settings: ["Settings", "⚙", "System"],
  health: ["System Health", "⟳", "System"],
} as const;
export type Page = keyof typeof routes;
export const go = (page: Page, id?: string) => { location.hash = page + (id ? "/" + encodeURIComponent(id) : ""); };

export function Status({ value }: { value?: string | null }) {
  const label = pretty(value);
  const key = (value || "").toUpperCase();
  const tone = /AMBIGUOUS|BLOCKED|SUSPICIOUS|INELIGIBLE|REJECTED|FAILED|CANCELLED|STOPPED|NEEDS.RECONCILIATION/.test(key) ? "red"
    : /UNVERIFIED|REVIEW|APPROVAL|HUMAN|PENDING|MANUAL|DEFER|UNKNOWN|HANDOFF|CLOSED/.test(key) ? "amber"
    : /VERIFIED|ACTIVE|COMPLETE|HEALTHY|CONNECTED/.test(key) && !/DISCONNECTED/.test(key) ? "green" : "blue";
  return <span className={"status " + tone}><i aria-hidden="true" />{label}</span>;
}

export function Header({ title, text, children }: { title: string; text?: string; children?: ReactNode }) {
  return <header className="workspace-header"><div><h1>{title}</h1>{text && <p>{text}</p>}</div>{children && <div className="actions">{children}</div>}</header>;
}

export function Panel({ title, children, action, className = "" }: { title: string; children: ReactNode; action?: ReactNode; className?: string }) {
  return <section className={"panel " + className}><div className="panel-head"><h2>{title}</h2>{action}</div>{children}</section>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty"><span aria-hidden="true">◇</span><p>{children}</p></div>;
}
export function Notice({ error, loading }: { error?: string; loading?: boolean }) {
  return error ? <p className="notice error" role="alert">{error}</p> : loading ? <p className="notice" role="status">Reading local records…</p> : null;
}

export function Definition({ rows }: { rows: [string, ReactNode][] }) {
  return <dl className="definition">{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? "Unknown"}</dd></div>)}</dl>;
}

export function CodeDetails({ title, data }: { title: string; data: unknown }) {
  return data == null ? null : <details className="details"><summary>{title}</summary><pre>{typeof data === "string" ? data : JSON.stringify(data, null, 2)}</pre></details>;
}

export function External({ url, children = "Open manual handoff" }: { url?: string | null; children?: ReactNode }) {
  const clean = safeLink(url);
  return clean ? <a className="button secondary" href={clean} target="_blank" rel="noopener noreferrer">{children} ↗</a> : null;
}

export function PageLinks({ total, offset, size, change }: { total: number; offset: number; size: number; change: (offset: number) => void }) {
  return <div className="pagination"><span>{total ? offset + 1 : 0}–{Math.min(total, offset + size)} of {total}</span>
    <button disabled={offset === 0} onClick={() => change(offset - size)}>Previous</button>
    <button disabled={offset + size >= total} onClick={() => change(offset + size)}>Next</button></div>;
}

export function Dialog({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const modal = dialog.current;
    const invoker = document.activeElement;
    modal?.showModal();
    modal?.querySelector<HTMLElement>("[data-dialog-initial-focus]")?.focus();
    return () => {
      modal?.close();
      if (invoker instanceof HTMLElement && invoker.isConnected) invoker.focus();
    };
  }, []);
  return <dialog ref={dialog} aria-labelledby={titleId} onCancel={(event) => { event.preventDefault(); close(); }}>
    <div className="dialog-head"><h2 id={titleId}>{title}</h2><button onClick={close} aria-label="Close dialog">×</button></div>
    {children}
  </dialog>;
}

export type Run = (action: string, payload?: unknown, success?: (result: any) => void) => Promise<boolean>;
export function useOperation(refresh?: () => void) {
  const [status, setStatus] = useState<RecordData | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const guard = useRef(false);
  const run: Run = async (action, payload = {}, success) => {
    if (guard.current) return false;
    guard.current = true;
    setBusy(true);
    setError("");
    setMessage("");
    setStatus(null);
    try {
      const result = await operate(action, payload, setStatus);
      refresh?.();
      success?.(result);
      setMessage("Completed.");
      return true;
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "HERMES could not perform this action");
      return false;
    } finally { guard.current = false; setBusy(false); }
  };
  const feedback = <>{error && <Notice error={error} />}{busy && <div className="notice task-progress" role="status">
    <span>{status?.operation || "Checking request…"}</span>{status && <progress aria-label="Local task progress" max={100} value={status.progress} />}</div>}
    {!busy && !error && message && <p className="notice success" role="status">{message}</p>}</>;
  return { run, busy, feedback };
}

export function JsonForm({ label, button, placeholder, submit, initial = "" }: { label: string; button: string; placeholder?: string; initial?: string; submit: (body: any) => void }) {
  const [error, setError] = useState("");
  const errorId = useId();
  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const body = JSON.parse(String(new FormData(event.currentTarget).get("json")));
      setError("");
      submit(body);
    } catch { setError("Enter valid JSON with the fields shown."); }
  }
  return <form className="stack" onSubmit={send}><label>{label}<textarea name="json" rows={4} defaultValue={initial}
    placeholder={placeholder} required aria-invalid={error ? true : undefined} aria-describedby={error ? errorId : undefined} /></label>
    {error && <p className="notice error" role="alert" id={errorId}>{error}</p>}<button type="submit">{button}</button></form>;
}

export function CommandPalette({ close }: { close: () => void }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<RecordData[]>([]);
  const [index, setIndex] = useState(0);
  useEffect(() => {
    let live = true;
    setResults([]);
    setIndex(0);
    if (query.trim().length > 1) {
      const timeout = window.setTimeout(() => Promise.all([
        get("opportunities?limit=5&query=" + encodeURIComponent(query)),
        get("applications?query=" + encodeURIComponent(query)),
      ]).then(([opportunities, applications]) => {
        if (!live) return;
        setResults([
          ...opportunities.items.map((row: RecordData) => ({ id: row.proposal.id, page: "opportunities", label: row.proposal.role || "Opportunity", note: row.proposal.employer })),
          ...applications.items.slice(0, 5).map((row: RecordData) => ({ id: row.id, page: "applications", label: row.role, note: row.employer })),
        ]);
      }).catch(() => {}), 180);
      return () => { live = false; clearTimeout(timeout); };
    }
  }, [query]);
  const entries = [...Object.entries(routes).filter(([, [label]]) => label.toLowerCase().includes(query.toLowerCase()))
    .map(([page, [label, , note]]) => ({ page, label, note, id: undefined })), ...results];
  const select = (entry?: RecordData) => { if (entry) { go(entry.page as Page, entry.id); close(); } };
  return <Dialog title="Search HERMES" close={close}><label className="visually-hidden" htmlFor="global-query">Search workspaces and records</label>
    <input id="global-query" data-dialog-initial-focus placeholder="Find a workspace, role, or employer…" value={query}
      onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => {
        if (event.key === "Enter") { event.preventDefault(); select(entries[index]); }
        if (event.key === "ArrowDown") { event.preventDefault(); setIndex((item) => Math.min(item + 1, entries.length - 1)); }
        if (event.key === "ArrowUp") { event.preventDefault(); setIndex((item) => Math.max(item - 1, 0)); }
      }} />
    <div className="search-results">{entries.map((entry, row) => <button className={row === index ? "selected" : ""} key={entry.id || entry.page} onClick={() => select(entry)}>
      <span>{entry.label}</span><small>{entry.note}</small></button>)}
      {!entries.length && <Empty>No matching workspaces or records.</Empty>}</div>
    <p className="kbd-hint"><kbd>↑</kbd> <kbd>↓</kbd> Navigate <kbd>Enter</kbd> Open <kbd>Esc</kbd> Close</p>
  </Dialog>;
}
