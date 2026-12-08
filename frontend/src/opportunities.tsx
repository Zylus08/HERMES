import { useState, type FormEvent } from "react";
import { upload, useResource, type RecordData } from "./api";
import { clock, CodeDetails, Definition, Empty, External, go, Header, Notice, PageLinks, Panel, pretty, Status, useOperation } from "./ui";

const routeNames = ["DIRECT_APPLICATION", "EMAIL_APPLICATION", "RECRUITER_OUTREACH", "REFERRAL_REQUEST", "ALTERNATIVE_DISCOVERY",
  "MANUAL_PLATFORM_HANDOFF", "OWNER_REVIEW", "CLOSED", "INELIGIBLE", "UNSUPPORTED", "SUSPICIOUS"];

type Selection = { id: string; employer?: string; role?: string; link?: string; route?: string; excluded?: boolean };
const label = (row: RecordData) => row.reviewed?.role || row.proposal.role || "Role awaiting review";

export function OpportunityTable({ rows, onSelect }: { rows: RecordData[]; onSelect: (id: string) => void }) {
  if (!rows.length) return <Empty>No opportunities match this view.</Empty>;
  return <div className="table-wrap"><table><thead><tr><th>Role / Employer</th><th>Route</th><th>Eligibility</th><th>Imported</th><th>Review</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.proposal.id}>
      <td><button className="text-button align-left" onClick={() => onSelect(row.proposal.id)}>{label(row)}<small>{row.reviewed?.employer || row.proposal.employer || "Employer awaiting review"}</small></button></td>
      <td><Status value={row.reviewed?.route || row.proposal.route} /></td><td>{pretty(row.metadata?.eligibility)}</td>
      <td>{row.metadata?.imported ? clock(row.metadata.imported) : "Just staged"}</td><td>{row.reviewed ? "Reviewed" : "Pending"}</td>
    </tr>)}</tbody></table></div>;
}

export function Intake() {
  const [kind, setKind] = useState("text");
  const [text, setText] = useState("");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [rows, setRows] = useState<RecordData[]>([]);
  const [selection, setSelection] = useState<Record<string, Selection>>({});
  const [error, setError] = useState("");
  const [outcomes, setOutcomes] = useState<RecordData[]>([]);
  const pending = useResource("opportunities?awaiting=true&limit=25");
  const operation = useOperation(pending.refresh);
  const related = rows.filter((item) => !item.reviewed);
  const update = (id: string, fields: Partial<Selection>) => setSelection((items) => ({ ...items, [id]: { ...items[id], id, ...fields } }));
  const append = (result: RecordData) => setRows((before) => [...new Map([...before, ...result.opportunities].map((item) => [item.proposal.id, item])).values()]);
  async function preview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    try {
      const data = file ? await upload(file) : {};
      const inputKind = file ? /\.(png|jpe?g)$/i.test(file.name) ? "screenshot" : "document" : kind;
      await operation.run("intake-stage", { kind: inputKind, text, ...(url ? { source_url: url } : {}), ...data }, append);
    } catch (failure) { setError(String(failure)); }
  }
  async function clip() {
    try {
      setText(await navigator.clipboard.readText());
      setKind("clipboard");
    } catch { setError("Paste from the clipboard using Ctrl+V in the evidence field."); }
  }
  function commit() {
    const payload = related.filter((row) => !selection[row.proposal.id]?.excluded).map((row) => {
      const { excluded, ...review } = selection[row.proposal.id] || { id: row.proposal.id };
      return Object.fromEntries(Object.entries(review).filter(([, value]) => value));
    });
    void operation.run("intake-commit", payload, (report) => {
      setOutcomes(report.items);
      setRows((before) => before.filter((row) => !report.items.some((item: RecordData) => item.proposal.id === row.proposal.id)));
    });
  }
  return <><Header title="Universal Intake" text="Preview job links, recruitment posts, and documents before importing them." />
    {operation.feedback}<Notice error={error} />
    <div className="split">
      <Panel title="Add opportunity evidence">
        <form className="stack" onSubmit={preview}>
          <div className="form-row"><label>Source type<select value={kind} onChange={(e) => setKind(e.target.value)}>
            {["text", "linkedin", "x", "email", "clipboard", "markdown"].map((item) => <option key={item} value={item}>{pretty(item)}</option>)}
          </select></label><label>Original page URL <small>Optional</small><input type="url" value={url} placeholder="https://…" onChange={(e) => setUrl(e.target.value)} /></label></div>
          <label>Opportunity text or links<textarea rows={8} value={text} onChange={(e) => setText(e.target.value)}
            placeholder="Paste application URLs, a recruitment post, or a forwarded email." maxLength={160000} /></label>
          <div className="drop" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); setFile(e.dataTransfer.files[0] || null); }}>
            <span aria-hidden="true">↑</span><label>Drop or choose a document<input type="file" accept=".pdf,.csv,.json,.txt,.md,.png,.jpg,.jpeg" onChange={(e) => setFile(e.target.files?.[0] || null)} /></label>
            <small>{file?.name || "PDF, CSV, JSON, TXT, Markdown, PNG, JPEG · 8 MiB"}</small>{file && <button type="button" onClick={() => setFile(null)}>Remove file</button>}
          </div>
          <div className="actions"><button className="primary" disabled={operation.busy || (!text.trim() && !url && !file)}>Preview extraction</button>
            <button type="button" onClick={clip}>Read clipboard</button>
            {kind === "x" && url && <button type="button" disabled={operation.busy} onClick={() => void operation.run("x-post", { url }, append)}>Read via official X API</button>}</div>
        </form>
      </Panel>
      <Panel title="Awaiting review" action={<button onClick={pending.refresh}>Refresh</button>}>
        <Notice error={pending.error} loading={pending.loading} />
        {pending.data?.items.length ? <ul className="plain-list">{pending.data.items.slice(0, 12).map((row: RecordData) =>
          <li key={row.proposal.id}><div><strong>{label(row)}</strong><small>{row.proposal.employer || pretty(row.metadata.source)}</small></div>
            <button onClick={() => setRows((old) => old.some((item) => item.proposal.id === row.proposal.id) ? old : [...old, row])}>Add to review</button></li>)}</ul>
          : !pending.loading && <Empty>Browser captures and staged records appear here.</Empty>}
      </Panel>
    </div>
    {related.length > 0 && <Panel title={"Review batch · " + related.length} action={<button className="primary" disabled={operation.busy || related.every((row) => selection[row.proposal.id]?.excluded)} onClick={commit}>Import reviewed selection</button>}>
      <div className="review-list">{related.map((row) => {
        const plan = row.proposal;
        const edit = selection[plan.id] || { id: plan.id };
        const restricted = ["CLOSED", "INELIGIBLE", "UNSUPPORTED", "SUSPICIOUS"].includes(plan.route);
        const links = [...new Set<string>([...plan.links, ...(plan.evidence || []).filter((e: RecordData) => e.field === "unclassified_url").map((e: RecordData) => e.value)])];
        return <article className="review-row" key={plan.id}><div className="row-heading"><label className="check"><input type="checkbox" checked={!edit.excluded}
          onChange={(e) => update(plan.id, { excluded: !e.target.checked })} /> Keep {label(row)}</label><Status value={plan.route} />
          <button className="text-button" onClick={() => go("opportunities", plan.id)}>Open evidence ↗</button></div>
          <div className="form-row">
            <label>Employer<input placeholder={plan.employer || "Review employer"} value={edit.employer ?? plan.employer} onChange={(e) => update(plan.id, { employer: e.target.value })} maxLength={150} /></label>
            <label>Role<input placeholder={plan.role || "Review role"} value={edit.role ?? plan.role} onChange={(e) => update(plan.id, { role: e.target.value })} maxLength={160} /></label>
            <label>Route<select value={edit.route || ""} disabled={restricted} onChange={(e) => update(plan.id, { route: e.target.value })}>
              <option value="">Suggested route</option>{["DIRECT_APPLICATION", "MANUAL_PLATFORM_HANDOFF", "OWNER_REVIEW"].map((item) => <option key={item}>{item}</option>)}
            </select></label>
            {links.length > 0 && <label>Application link<select disabled={restricted} value={edit.link || ""} onChange={(e) => update(plan.id, { link: e.target.value })}>
              <option value="">Suggested link</option>{links.map((link) => <option value={link} key={link}>{link}</option>)}</select></label>}
          </div>
          {plan.contacts?.length > 0 && <p className="muted">Published contacts · {plan.contacts.join(", ")}</p>}
          {plan.review?.map((reason: string) => <p className="muted" key={reason}>{reason}</p>)}
          <CodeDetails title="Supporting excerpts" data={plan.evidence?.map((entry: RecordData) => [pretty(entry.field), entry.quote].join(" · ")).join("\n")} />
        </article>;
      })}</div>
    </Panel>}
    {outcomes.length > 0 && <Panel title="Import outcomes"><ul className="plain-list">{outcomes.map((row) =>
      <li key={row.proposal.id}><button className="text-button" onClick={() => go("opportunities", row.proposal.id)}>{label(row)}</button>
        <span>{pretty(row.reviewed.result)}</span><Status value={row.reviewed.route} /></li>)}</ul></Panel>}
  </>;
}

export function Opportunities({ id }: { id?: string }) {
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [offset, setOffset] = useState(0);
  const query = new URLSearchParams(Object.entries({ ...filters, offset: String(offset) }).filter(([, value]) => value));
  const listing = useResource(id ? null : "opportunities?" + query);
  const change = (key: string, value: string) => { setFilters((old) => ({ ...old, [key]: value })); setOffset(0); };
  if (id) return <OpportunityDetail id={id} />;
  return <><Header title="Opportunities" text="Review source evidence and the available application routes."><button className="primary" onClick={() => go("intake")}>Add opportunities</button></Header>
    <Panel title="Opportunity explorer"><div className="toolbar">
      <label>Search<input type="search" placeholder="Employer or role" value={filters.query || ""} onChange={(e) => change("query", e.target.value)} /></label>
      <label>Route<select aria-label="Route" value={filters.route || ""} onChange={(e) => change("route", e.target.value)}><option value="">All routes</option>
        {routeNames.map((route) => <option key={route} value={route}>{pretty(route)}</option>)}</select></label>
      <label>Sort<select value={filters.sort || "latest"} onChange={(e) => change("sort", e.target.value)}>
        {["latest", "oldest", "employer", "deadline", "compatibility"].map((sort) => <option key={sort} value={sort}>{pretty(sort)}</option>)}</select></label>
    </div>
    <details className="details filters"><summary>More filters</summary><div className="form-row">
      {Object.entries({ employer: "Employer", role: "Role", employment: "Employment type", location: "Location", source: "Source",
        availability: "Availability", eligibility: "Eligibility", capability: "Capability", deadline: "Deadline (YYYY-MM-DD)",
        imported: "Imported (YYYY-MM-DD)", review: "Review status", minimum: "Minimum compatibility" }).map(([key, name]) =>
        <label key={key}>{name}<input value={filters[key] || ""} onChange={(e) => change(key, e.target.value)} /></label>)}
    </div></details>
    <Notice error={listing.error} loading={listing.loading} />
    {listing.data && <><OpportunityTable rows={listing.data.items} onSelect={(identity) => go("opportunities", identity)} />
      <PageLinks offset={offset} size={25} total={listing.data.total} change={setOffset} /></>}
    </Panel></>;
}

function OpportunityDetail({ id }: { id: string }) {
  const resource = useResource("opportunity/" + id);
  const operation = useOperation(resource.refresh);
  const [recipient, setRecipient] = useState("");
  const [documents, setDocuments] = useState<File[]>([]);
  const [result, setResult] = useState<RecordData | null>(null);
  const [assisted, setAssisted] = useState<RecordData | null>(null);
  const [error, setError] = useState("");
  const row = resource.data;
  if (!row) return <Notice error={resource.error} loading={resource.loading} />;
  const plan = row.proposal;
  const reviewed = row.reviewed;
  const pack = row.application_detail;
  const fit = row.fit_current === false ? null : pack?.intelligence || reviewed?.fit;
  const source = row.source_record;
  const route = reviewed?.route || plan.route;
  async function draft(email: string | null) {
    try { await operation.run("axon-outreach", { id, recipient: email, documents: await Promise.all(documents.map(upload)) }, setResult); }
    catch (failure) { setError(String(failure)); }
  }
  return <><button className="breadcrumb" onClick={() => go("opportunities")}>← Opportunities</button>
    <Header title={label(row)} text={reviewed?.employer || plan.employer || "Confirm employer from the source evidence."}>
      <Status value={route} />
      {row.application && reviewed?.application_ledger === "applicant_jobs" && <button className="primary" onClick={() => go("applications", row.application)}>Open application</button>}
    </Header>
    {operation.feedback}<Notice error={error} />
    <div className="split"><div className="stack">
      <Panel title="Source and supporting evidence">
        <Definition rows={[["Source", pretty(source.kind)], ["Provenance", pretty(source.provenance)], ["Captured", clock(source.captured_at)], ["Evidence checksum", <code>{source.original_sha256}</code>]]} />
        <div className="actions"><External url={plan.source_url || source.source_url}>Open original page</External><a className="button" href={"/api/source/" + source.id + "/original"} download>Download original evidence</a></div>
        <CodeDetails title="Original extracted text" data={source.text} />
        <CodeDetails title="Screenshot regions" data={source.regions?.length ? source.regions : null} />
        <div className="evidence-list">{plan.evidence.map((item: RecordData, index: number) =>
          <div key={index}><small>{pretty(item.field)} · characters {item.start}–{item.end}</small><p>{item.quote}</p></div>)}</div>
      </Panel>
      <Panel title="Job requirements">
        <CodeDetails title="Job description" data={pack?.posting?.description || plan.summary} />
        <CodeDetails title="Candidate matching evidence and requirements" data={fit} />
        <CodeDetails title="Deadlines extracted from source" data={plan.deadlines} />
        {pack?.description_origin === "verified-public-listing" && <button disabled={operation.busy}
          onClick={() => void operation.run("opportunity-assistance", { id }, setAssisted)}>Recheck using the saved provider</button>}
        <CodeDetails title="Reviewed analysis result" data={assisted} />
      </Panel></div>
      <div className="stack"><Panel title="Application route">
        <Definition rows={[["Route", <Status value={route} />], ["Review", reviewed ? pretty(reviewed.result) : "Pending"],
          ["Eligibility", fit?.eligibility ? pretty(fit.eligibility) : "Unknown"],
          ["Compatibility", fit?.compatibility ?? "Missing evidence"], ["Recommended résumé", pack?.resume?.label || "Review candidate documents"]]} />
        <External url={reviewed?.handoff || reviewed?.link} />
        <CodeDetails title="Instructions and unresolved items" data={plan.review.join("\n")} />
        {!reviewed && <button onClick={() => go("intake")}>Review in Universal Intake</button>}
      </Panel>
      <Panel title="Alternatives and communications">
        <div className="stack">
          <button disabled={operation.busy || (!row.application && !(reviewed?.employer || plan.employer))}
            onClick={() => void operation.run(row.application ? "discovery-alternatives" : "discovery-company",
              { id: row.application || reviewed?.employer || plan.employer }, setResult)}>Find employer alternatives</button>
          <button onClick={() => go("communications", row.application ? "app-" + row.application : undefined)}>View associated communications</button>
          {reviewed && ["EMAIL_APPLICATION", "RECRUITER_OUTREACH", "REFERRAL_REQUEST"].includes(route) && <>
            {route !== "EMAIL_APPLICATION" && <button disabled={operation.busy} onClick={() => void draft(null)}>Prepare platform message</button>}
            {plan.contacts.length > 0 && <><label>Reviewed recipient<select value={recipient} onChange={(e) => setRecipient(e.target.value)}>
              <option value="">Select a published address</option>{plan.contacts.map((email: string) => <option key={email}>{email}</option>)}</select></label>
              <label>Required documents<input type="file" accept=".pdf" multiple onChange={(e) => setDocuments(Array.from(e.target.files || []).slice(0, 4))} /></label>
              <button disabled={operation.busy || !recipient} onClick={() => void draft(recipient)}>Prepare exact email draft</button></>}
          </>}
          {result?.mode === "platform-handoff" ? <><textarea readOnly rows={8} value={result.text} aria-label="Copyable outreach draft" /><External url={result.url}>Open post to contact the author</External></>
            : result?.manifest?.id ? <button onClick={() => go("communications", result.manifest.id)}>Review exact email draft</button> : <CodeDetails title="Discovery results" data={result} />}
        </div>
      </Panel></div>
    </div></>;
}
