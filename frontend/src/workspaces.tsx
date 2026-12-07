import { useState, type FormEvent } from "react";
import { post, useResource, type RecordData } from "./api";
import { ApplicationTable } from "./applications";
import { careerRoles } from "./people";
import { clock, CodeDetails, Definition, Dialog, Empty, External, go, Header, JsonForm, Notice, Panel, pretty, Status, useOperation } from "./ui";

const metrics = { imported: "Imported opportunities", unique: "Unique opportunities", active: "Active opportunities", closed: "Closed opportunities",
  prepared: "Prepared applications", approval: "Awaiting approval", handoff: "Manual handoffs", verified: "Verified submissions",
  ambiguous: "Ambiguous submissions", communications: "Recruitment messages", assessments: "Assessments", interviews: "Interviews",
  rejections: "Rejections", offers: "Offers", upcoming: "Upcoming deadlines", interventions: "Unresolved interventions" };
const cards = [
  ["unique", "Unique opportunities", "opportunities", "◈"],
  ["prepared", "Prepared applications", "applications", "▤"],
  ["verified", "Verified submissions", "applications", "✓"],
  ["interventions", "Needs your review", "interventions", "◇"],
] as const;

export function Overview() {
  const resource = useResource("overview");
  const data = resource.data;
  return <><Header title="Mission Control" text="Manage opportunities, application reviews, and recruitment updates.">
    <button onClick={resource.refresh} aria-label="Refresh Mission Control">↻ Refresh</button>
    <button className="primary" onClick={() => go("intake")}>＋ New intake</button></Header>
    <Notice error={resource.error} loading={resource.loading} />
    {data && <>
      <div className="metrics">{cards.map(([key, title, page, icon]) => <button className={"metric " + key} key={key} onClick={() => go(page)}>
        <div><span>{title}</span><i aria-hidden="true">{icon}</i></div><strong>{data.metrics[key]}</strong>
        <small>{key === "unique" ? data.metrics.active + " confirmed active" : key === "prepared" ? data.metrics.approval + " awaiting approval"
          : key === "verified" ? data.metrics.ambiguous + " ambiguous" : data.metrics.upcoming + " upcoming deadlines"}</small>
      </button>)}</div>
      <div className="overview-grid">
        <div className="stack">
          <Panel title="Application queue" action={<button className="text-button" onClick={() => go("applications")}>View queue ↗</button>}>
            <ApplicationTable rows={data.applications} />
          </Panel>
          <Panel title="Recruitment activity" action={<button className="text-button" onClick={() => go("analytics")}>View analytics ↗</button>}>
            <div className="outcomes">{["communications", "assessments", "interviews", "offers", "rejections"].map((key) =>
              <div key={key}><strong>{data.metrics[key]}</strong><span>{metrics[key as keyof typeof metrics]}</span></div>)}</div>
          </Panel>
          <Panel title="Recent operations">{data.activity.length ? <ul className="plain-list">
            {data.activity.map((row: RecordData) => <li key={row.id}><div><strong>{pretty(row.action)}</strong><small>{clock(row.updated)}</small></div><Status value={row.status} /></li>)}</ul>
            : <Empty>Recent local tasks appear after your first intake, sync, or review.</Empty>}</Panel>
        </div>
        <div className="stack">
          <Panel title="Interventions" action={<button className="text-button" onClick={() => go("interventions")}>Open inbox ↗</button>}>
            {data.interventions.length ? <ul className="plain-list compact">{data.interventions.map((row: RecordData, index: number) =>
              <li key={row.id || index}><div><strong>{row.title}</strong><small>{row.reason}</small></div><Status value={row.type} /></li>)}</ul>
              : <Empty>No open interventions.</Empty>}
          </Panel>
          <Panel title="Upcoming deadlines" action={<button className="text-button" onClick={() => go("deadlines")}>Calendar ↗</button>}>
            {data.deadlines.length ? <ul className="plain-list compact">{data.deadlines.map((row: RecordData, index: number) =>
              <li key={index}><div><strong>{row.title || pretty(row.kind)}</strong><small>{clock(row.due || row.date_only)}</small></div><Status value={row.kind} /></li>)}</ul>
              : <Empty>No confirmed upcoming deadlines.</Empty>}
          </Panel>
          <Panel title="System readiness" action={<button className="text-button" onClick={() => go("health")}>Details ↗</button>}>
            <Definition rows={[["Inference", pretty(data.system.provider.provider)], ["Gmail", data.system.gmail.connected ? "Connected" : "Disconnected"],
              ["Browser", data.system.browser.permissions + " current permission records"], ["Execution", <Status value={data.system.stopped ? "Stopped" : "Ready"} />]]} />
          </Panel>
        </div>
      </div>
      <Panel title="Recorded totals"><div className="outcomes totals">{Object.entries(metrics).map(([key, value]) =>
        <div key={key}><strong>{data.metrics[key]}</strong><span>{value}</span></div>)}</div></Panel>
    </>}
  </>;
}

export function Deadlines({ id }: { id?: string }) {
  const resource = useResource<RecordData[]>("deadlines");
  const [status, setStatus] = useState("");
  const [month, setMonth] = useState(new Date().toISOString().slice(0, 7));
  const [review, setReview] = useState<RecordData | null>(null);
  const reviewedItem = review || resource.data?.find((row) => row.id === id && row.status === "review");
  const operation = useOperation(resource.refresh);
  const result = resource.data?.filter((row) => !status || row.status === status) || [];
  const [year, monthIndex] = month.split("-").map(Number);
  const blanks = new Date(year, monthIndex - 1, 1).getDay();
  const days = new Date(year, monthIndex, 0).getDate();
  function shift(step: number) {
    const next = new Date(year, monthIndex - 1 + step, 2).toISOString().slice(0, 7);
    setMonth(next);
  }
  function confirmDate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void operation.run("deadline-review", { id: reviewedItem?.id, date_only: data.get("date") || null,
      due: data.get("instant") || null, evidence: data.get("evidence") }, closeReview);
  }
  function closeReview() {
    setReview(null);
    if (id) go("deadlines");
  }
  return <><Header title="Deadlines" text="Review due dates, assessments, interviews, offers, and follow-up actions.">
    <a className="button primary" href="/api/calendar.ics" download>Export ICS</a></Header>
    {operation.feedback}<Notice error={resource.error} loading={resource.loading} />
    <div className="split"><Panel title="Calendar" action={<div className="actions"><button aria-label="Previous month" onClick={() => shift(-1)}>←</button><span className="mono">{month}</span>
      <button aria-label="Next month" onClick={() => shift(1)}>→</button></div>}>
      <div className="calendar" aria-label={"Deadline calendar " + month}>{["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((item) => <strong key={item}>{item}</strong>)}
        {Array.from({ length: blanks }, (_, index) => <div key={"blank-" + index} />)}
        {Array.from({ length: days }, (_, index) => {
          const day = month + "-" + String(index + 1).padStart(2, "0");
          const entries = (resource.data || []).filter((row) => {
            if (row.status === "review") return false;
            const localDay = row.due ? new Date(row.due) : null;
            return row.date_only === day || localDay && localDay.getFullYear() === year && localDay.getMonth() + 1 === monthIndex && localDay.getDate() === index + 1;
          });
          return <div className="day" key={day}><span>{index + 1}</span>{entries.length > 0 && <small>{entries.length} due</small>}</div>;
        })}
      </div></Panel>
      <Panel title="Recruitment deadlines"><label className="body-label">Show<select value={status} onChange={(e) => setStatus(e.target.value)}>
        <option value="">All deadlines</option>{["upcoming", "overdue", "review"].map((item) => <option key={item} value={item}>{pretty(item)}</option>)}</select></label>
        {result.length ? <ul className="plain-list">{result.map((row, index) => <li key={index}><div><strong>{row.title || pretty(row.kind)}</strong>
          <small>{row.status === "review" ? row.uncertainty || "Association or date requires review" : clock(row.due || row.date_only)}</small>
          <small>{row.evidence}</small>{row.owner_date_evidence && <small>Owner evidence · {row.owner_date_evidence}</small>}</div><Status value={row.status} />
          <button onClick={() => setReview(row)}>Review date</button>
          {row.application && <button onClick={() => go("applications", row.application)}>Timeline</button>}</li>)}</ul>
          : <Empty>No deadlines match this view.</Empty>}
      </Panel></div>
    {reviewedItem && <Dialog title="Review deadline and time zone" close={closeReview}>
      <p>{reviewedItem.evidence}</p>
      <form className="stack" onSubmit={confirmDate}>
        <label>Calendar date<input type="date" name="date" defaultValue={reviewedItem.date_only || ""} /></label>
        <label>Exact time with offset <small>Use this field instead of calendar date when the source supplies a time zone.</small>
          <input name="instant" placeholder="2028-05-02T16:30:00+05:30" defaultValue={reviewedItem.due || ""} /></label>
        <label>Evidence for this date<input name="evidence" required maxLength={300} /></label>
        <button className="primary" disabled={operation.busy}>Save reviewed date</button>
      </form>
    </Dialog>}
  </>;
}

export function Analytics() {
  const resource = useResource("overview");
  const data = resource.data?.analytics;
  return <><Header title="Analytics" text="Descriptive counts and conversion rates calculated from saved owner records." />
    <Notice error={resource.error} loading={resource.loading} />
    {data && <>
      <div className="metrics rates">{["manual_handoff", "verified_submission", "communication_response", "assessment_conversion", "interview_conversion"].map((key) =>
        <div className="metric" key={key}><span>{pretty(key)}</span><strong>{data[key].percent === null ? "—" : data[key].percent + "%"}</strong>
          <small>{data[key].count} of {data[key].total} {key === "communication_response" ? "verified outreach application records" : key.endsWith("conversion") ? "verified applications" : "applications"}</small></div>)}
        <div className="metric"><span>Median time to acknowledgement</span><strong>{data.acknowledgement_hours.median === null ? "—" : data.acknowledgement_hours.median + "h"}</strong>
          <small>{data.acknowledgement_hours.samples} observed elapsed times</small></div></div>
      <div className="analytics-grid">{["sources", "roles", "employers", "execution", "outcomes", "eligibility", "compatibility", "activity"].map((key) => {
        const entries = (Object.entries(data[key]) as [string, number][]).sort((a, b) => b[1] - a[1]);
        const maximum = Math.max(1, ...entries.map(([, amount]) => amount));
        return <Panel key={key} title={pretty(key)}>{entries.length ? <ul className="plain-list bars">{entries.map(([name, amount]) =>
          <li key={name}><span>{name.includes("_") ? pretty(name) : name}</span><progress max={maximum} value={amount} aria-label={name + " count"} /><strong>{amount}</strong></li>)}</ul>
          : <Empty>No records in this series.</Empty>}</Panel>;
      })}</div>
    </>}
  </>;
}

const sources = ["greenhouse", "lever", "ashby", "smartrecruiters", "workday", "workable", "careers"];

export function Discovery() {
  const resource = useResource("discovery");
  const operation = useOperation(resource.refresh);
  const [ranking, setRanking] = useState<RecordData | null>(null);
  const [query, search] = useState("");
  const [error, setError] = useState("");
  function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const website = form.get("website");
    const name = String(form.get("name"));
    const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 70);
    const url = form.get("board");
    if (!slug) { setError("Use an employer name with a searchable identifier."); return; }
    setError("");
    void operation.run("discovery-register", { id: slug, name, website, careers: form.get("careers"), provenance: website,
      recruiting_domains: String(form.get("domains")).split(",").map((entry) => entry.trim()).filter(Boolean),
      sources: url ? [{ kind: form.get("kind"), url }] : [] });
  }
  function find(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const identity = new FormData(event.currentTarget).get("employer");
    void operation.run("discovery-company", { id: identity }, setRanking);
  }
  function watch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void operation.run("discovery-watch", { id: form.get("employer"), minutes: Number(form.get("minutes")) });
  }
  const data = resource.data;
  return <><Header title="Discovery" text="Use reviewed employer sources to find current openings and alternatives.">
    <button disabled={operation.busy} onClick={() => void operation.run("discovery-refresh", {}, (result) => setRanking({ watches: result }))}>Refresh due watches</button></Header>
    {operation.feedback}<Notice error={error || resource.error} loading={resource.loading} />
    <div className="split"><div className="stack">
      <Panel title="Find openings">
        <form className="toolbar" onSubmit={find}><label>Employer<select name="employer" required><option value="">Choose a reviewed employer</option>
          {data?.employers.map((row: RecordData) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
          <button className="primary" disabled={operation.busy}>Discover openings</button></form>
        {ranking && <>
          <Definition rows={[["Outcome", pretty(ranking.outcome)], ["Careers page", <External url={ranking.careers}>Open employer careers</External>]]} />
          <label className="body-label">Filter recommendations<input type="search" value={query} onChange={(e) => search(e.target.value)} /></label>
          <ul className="plain-list">{ranking.recommendations?.filter((row: RecordData) => row.opportunity.job.role.toLowerCase().includes(query.toLowerCase())).map((row: RecordData) =>
            <li key={row.opportunity.id}><div><strong>{row.opportunity.job.role}</strong><small>{row.opportunity.job.employer} · {pretty(row.eligibility)}</small>
              <small>{row.opportunity.availability_evidence}</small><External url={row.opportunity.source_url}>Source evidence</External></div>
              <button disabled={operation.busy} onClick={() => void operation.run("discovery-prepare", { id: row.opportunity.id }, (result) => {
                if (result.id) go("applications", result.id);
              })}>Prepare</button></li>)}</ul>
          <CodeDetails title="Source retrieval, freshness and exclusions" data={{ retrieval: ranking.retrieval, excluded: ranking.excluded, watches: ranking.watches }} />
        </>}
        {!ranking && <Empty>Select an employer to retrieve and rank public openings.</Empty>}
        <CodeDetails title="Source cache and refresh times" data={data?.cache} />
      </Panel>
      <Panel title="Employer watchlist">
        <form className="toolbar" onSubmit={watch}><label>Employer<select name="employer" required><option value="">Choose employer</option>
          {data?.employers.map((row: RecordData) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
          <label>Interval (minutes)<input type="number" min={30} max={10080} defaultValue={1440} name="minutes" required /></label>
          <button disabled={operation.busy}>Save watch</button></form>
        <ul className="plain-list">{data?.watches.map((row: RecordData) => <li key={row.employer}><div><strong>{row.employer}</strong><small>Every {row.minutes} minutes · Next {clock(row.next)}</small></div>
          <button onClick={() => void operation.run("discovery-unwatch", { id: row.employer })}>Remove</button></li>)}</ul>
      </Panel>
    </div><Panel title="Register a reviewed employer">
      <form className="stack" onSubmit={register}><label>Employer name<input name="name" maxLength={160} required /></label>
        <label>Official website<input type="url" name="website" required /></label><label>Official careers page<input type="url" name="careers" required /></label>
        <label>Board type<select name="kind">{sources.map((type) => <option key={type} value={type}>{pretty(type)}</option>)}</select></label>
        <label>Exact public board URL <small>Optional</small><input type="url" name="board" /></label>
        <label>Verified recruitment domains <small>Comma-separated</small><input name="domains" /></label>
        <button disabled={operation.busy}>Register employer</button></form>
    </Panel></div>
  </>;
}

const endpoints: Record<string, [string, string]> = { "openai-compatible": ["https://api.openai.com/v1", "OPENAI_API_KEY"], groq: ["https://api.groq.com/openai/v1", "GROQ_API_KEY"],
  gemini: ["https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"], ollama: ["http://127.0.0.1:11434/v1", ""] };

export function Settings() {
  const resource = useResource("settings");
  const operation = useOperation(resource.refresh);
  const [provider, setProvider] = useState("offline");
  const [token, setToken] = useState<RecordData | null>(null);
  const [dialog, setDialog] = useState<"stop" | "probe" | "disconnect" | null>(null);
  const [error, setError] = useState("");
  const data = resource.data;
  function providerConfig(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void operation.run("provider-config", provider === "offline" ? { provider } : { provider, model: form.get("model"),
      base_url: form.get("base_url") || endpoints[provider][0], api_key_env: form.get("api_key_env") || null, allow_remote_labels: form.has("allow_remote_labels") });
  }
  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    const form = new FormData(event.currentTarget);
    const file = form.get("client");
    if (!(file instanceof File) || !file.size || file.size > 65536) { setError("Choose your Google Desktop OAuth client JSON file."); return; }
    try {
      const source = JSON.parse(await file.text()).installed;
      if (!source?.client_id || !source?.client_secret) throw new Error();
      await operation.run("gmail-connect", { client: { client_id: source.client_id, client_secret: source.client_secret }, email: form.get("email"), capabilities: form.getAll("capability") });
    } catch { setError("Use the installed-client JSON downloaded for a Google Desktop application."); }
  }
  function browser(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void operation.run("browser-config", { channel: form.get("channel"), visible: form.has("visible"), review_seconds: Number(form.get("review_seconds")) });
  }
  function preferences(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void operation.run("preferences", { roles: form.getAll("role"), locations: String(form.get("location")).split(",").map((item) => item.trim()).filter(Boolean),
      minimum_compatibility: Number(form.get("minimum")) });
  }
  return <><Header title="Settings" text="Manage local services, reviewed permissions, and your candidate configuration." />
    {operation.feedback}<Notice error={error || resource.error} loading={resource.loading} />
    {data && <div className="analytics-grid">
      <Panel title="Emergency stop" action={<Status value={data.stopped ? "Stopped" : "Ready"} />}>
        <p className="body-label">Pause admission of new privileged browser and email actions. Review any operation already admitted in System Health.</p>
        <button className={data.stopped ? "primary" : "danger"} onClick={() => setDialog("stop")}>{data.stopped ? "Clear emergency stop" : "Activate emergency stop"}</button>
      </Panel>
      <Panel title="Browser capture pairing">
        <Definition rows={[["Pairing", data.pairing.paired ? "Active" : "Inactive"], ["Expires", data.pairing.expires ? clock(data.pairing.expires) : "—"]]} />
        <div className="actions"><button disabled={operation.busy} onClick={() => void operation.run("pair", { minutes: 60 }, setToken)}>Generate pairing token</button>
          <button disabled={operation.busy || !data.pairing.paired} onClick={() => void operation.run("revoke-pairing", {}, () => setToken(null))}>Revoke pairing</button></div>
        {token && <label className="body-label">Copy into the unpacked Chrome or Edge extension<input aria-label="Extension pairing token" readOnly value={token.token} onFocus={(e) => e.target.select()} /></label>}
      </Panel>
      <Panel title="Inference provider" action={<Status value={data.provider.provider} />}>
        <form className="stack" onSubmit={providerConfig}><label>Provider<select value={provider} onChange={(e) => setProvider(e.target.value)}>
          {["offline", ...Object.keys(endpoints)].map((item) => <option key={item} value={item}>{pretty(item)}</option>)}</select></label>
          {provider !== "offline" && <><label>Model<input name="model" required /></label><label>Endpoint<input type="url" name="base_url" key={provider + "-url"} defaultValue={endpoints[provider][0]} /></label>
            <label>Credential environment variable<input name="api_key_env" key={provider + "-env"} defaultValue={endpoints[provider][1]} /></label>
            <label className="check"><input type="checkbox" name="allow_remote_labels" />Allow short field labels to this provider</label></>}
          <div className="actions"><button disabled={operation.busy}>Save provider</button><button type="button" disabled={operation.busy} onClick={() => setDialog("probe")}>Test saved provider</button></div>
        </form><CodeDetails title="Latest provider diagnostic" data={data.provider_probe} />
      </Panel>
      <Panel title="Gmail OAuth" action={<Status value={data.gmail.connected ? "Connected" : "Disconnected"} />}>
        {data.gmail.connected && <><Definition rows={[["Account", data.gmail.email], ["Capabilities", data.gmail.capabilities.join(", ")]]} />
          <button onClick={() => setDialog("disconnect")}>Disconnect Gmail</button></>}
        {!data.gmail.connected && <form className="stack" onSubmit={connect}><label>Desktop OAuth client JSON<input type="file" accept=".json" name="client" required /></label>
          <label>Expected Gmail address<input type="email" name="email" required /></label><fieldset><legend>Authorize capabilities</legend>
            {["read", "draft", "send"].map((item) => <label className="check" key={item}><input type="checkbox" name="capability" value={item} defaultChecked={item === "read"} />{pretty(item)}</label>)}</fieldset>
          <button disabled={operation.busy}>Open Google authorization</button></form>}
      </Panel>
      <Panel title="Browser configuration">
        <form className="stack" onSubmit={browser} key={JSON.stringify(data.browser)}>
          <label>Chromium channel<select name="channel" defaultValue={data.browser.channel}><option value="chrome">Chrome</option><option value="msedge">Edge</option><option value="chromium">Playwright Chromium</option></select></label>
          <label className="check"><input name="visible" defaultChecked={data.browser.visible} type="checkbox" />Show browser during operations</label>
          <label>Review window (seconds)<input type="number" min={0} max={120} name="review_seconds" defaultValue={data.browser.review_seconds} required /></label><button disabled={operation.busy}>Save browser settings</button>
        </form>
        <details className="details"><summary>Register exact browser permission</summary><JsonForm label="Reviewed permission JSON" button="Register permission"
          placeholder='{"id":"…","posting_url":"https://…","operations":["inspect"],"permission_reference":"…"}' submit={(body) => void operation.run("browser-permission", body)} /></details>
        <ul className="plain-list">{data.browser_permissions.map((permission: RecordData) => <li key={permission.id}><div><strong>{permission.employer}</strong>
          <small>{permission.operations.join(", ")} · {clock(permission.expires_at)}</small></div><button disabled={operation.busy} onClick={() => void operation.run("browser-revoke", { id: permission.id })}>Revoke</button></li>)}</ul>
      </Panel>
      <Panel title="Candidate and discovery preferences">
        <button onClick={() => go("candidate")}>Review candidate profile and résumés</button>
        <form className="stack" onSubmit={preferences}><fieldset><legend>Target roles</legend>
          {careerRoles.map((role) => <label key={role} className="check"><input type="checkbox" name="role" value={role} defaultChecked={(data.preferences?.roles || []).includes(role)} />{pretty(role)}</label>)}</fieldset>
          <label>Locations<input name="location" placeholder="Comma-separated locations" defaultValue={data.preferences?.locations?.join(", ")} /></label>
          <label>Minimum compatibility<input type="number" name="minimum" min={0} max={100} defaultValue={data.preferences?.minimum_compatibility ?? 0} /></label>
          <button disabled={operation.busy}>Save preferences</button></form>
      </Panel>
      <Panel title="Retention and exports">
        <form className="stack" onSubmit={(e) => { e.preventDefault(); void operation.run("retention", { days: Number(new FormData(e.currentTarget).get("days")) }); }}>
          <label>Keep application receipts (days)<input name="days" type="number" min={1} max={365} required defaultValue={data.retention.live_receipt_days} /></label>
          <div className="actions"><button disabled={operation.busy}>Save retention</button><button type="button" disabled={operation.busy} onClick={() => void operation.run("privacy-prune")}>Prune expired evidence</button>
            <a className="button" href="/api/calendar.ics" download>Download calendar</a></div>
        </form>
      </Panel>
    </div>}
    {dialog && <Dialog title={dialog === "stop" ? data?.stopped ? "Clear emergency stop?" : "Activate emergency stop?" : dialog === "probe" ? "Test the configured provider?" : "Disconnect Gmail?"}
      close={() => setDialog(null)}>
      <p>{dialog === "probe" ? "The diagnostic uses a synthetic field label and may make one configured provider request."
        : dialog === "disconnect" ? "HERMES will request revocation of the Gmail connection and remove the stored credential."
        : data?.stopped ? "New external operations will still require their exact reviewed authorizations." : "HERMES will block new privileged action admission."}</p>
      <button className="primary" disabled={operation.busy} onClick={() => void operation.run(dialog === "stop" ? "stop" : dialog === "probe" ? "provider-probe" : "gmail-disconnect",
        dialog === "stop" ? { enabled: !data?.stopped } : {}, () => setDialog(null))}>Confirm</button>
    </Dialog>}
  </>;
}

export function Health() {
  const summary = useResource("settings");
  const history = useResource<RecordData[]>("tasks");
  const operation = useOperation(history.refresh);
  const [shutdown, setShutdown] = useState(false);
  const [error, setError] = useState("");
  const [finished, setFinished] = useState(false);
  const data = summary.data;
  return <><Header title="System Health" text="Read local service configuration and inspect interrupted operations.">
    <button onClick={() => { summary.refresh(); history.refresh(); }}>Refresh</button>
    <button className="danger" onClick={() => setShutdown(true)} disabled={finished}>Shut down HERMES</button></Header>
    {operation.feedback}<Notice error={error || summary.error || history.error} loading={summary.loading || history.loading} />
    {finished && <p className="notice">HERMES is shutting down. Relaunch it from PowerShell when you need a new session.</p>}
    {data && <Panel title="Service status"><Definition rows={[["Local API", "Loopback only"], ["Inference provider", pretty(data.provider.provider)],
      ["Gmail capabilities", data.gmail.connected ? data.gmail.capabilities.join(", ") : "Disconnected"], ["Browser channel", pretty(data.browser.channel)],
      ["Browser permissions", data.browser.permissions], ["Candidate revision", data.profile_revision],
      ["Task worker", <Status value={data.worker_running ? "Running" : "Stopped"} />],
      ["Execution", <Status value={data.stopped ? "Stopped" : "Ready"} />]]} /></Panel>}
    <Panel title="Durable task history">
      {history.data?.length ? <ul className="plain-list">{history.data.map((row) =>
        <li key={row.id}><div><strong>{pretty(row.action)}</strong><small>{row.operation} · {clock(row.updated)}</small><small className="mono">{row.id}</small>
          {row.error && <small>{row.error}</small>}</div><Status value={row.status} />
          {row.retryable && <button disabled={operation.busy} onClick={() => void operation.run("task-retry", { id: row.id })}>Retry safe task</button>}
          {["queued", "running"].includes(row.status) && <button disabled={operation.busy} onClick={() => void operation.run("task-cancel", { id: row.id })}>Cancel</button>}</li>)}</ul>
        : <Empty>No local tasks have run yet.</Empty>}
    </Panel>
    {shutdown && <Dialog title="Shut down the local dashboard?" close={() => setShutdown(false)}>
      <p>Queued work remains recorded. In-progress external actions may need review after restarting.</p>
      <button className="danger" onClick={() => void post("shutdown").then(() => { setFinished(true); setShutdown(false); }).catch((failure) => setError(failure.message))}>Confirm shutdown</button>
    </Dialog>}
  </>;
}
