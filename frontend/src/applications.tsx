import { useState, type FormEvent } from "react";
import { get, useResource, type RecordData } from "./api";
import { clock, CodeDetails, Definition, Dialog, Empty, External, go, Header, Notice, PageLinks, Panel, pretty, Status, useOperation } from "./ui";

export function ApplicationTable({ rows, selected, toggle }: { rows: RecordData[]; selected?: string[]; toggle?: (id: string) => void }) {
  if (!rows.length) return <Empty>No applications in this view. Review an opportunity in Universal Intake to prepare it.</Empty>;
  return <div className="table-wrap"><table><thead><tr>{toggle && <th aria-label="Select" />}<th>Role / Employer</th><th>Execution</th><th>Capability</th><th>Updated</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.id}>
      {toggle && <td><input type="checkbox" aria-label={"Select " + row.role + " at " + row.employer} checked={selected?.includes(row.id) || false} onChange={() => toggle(row.id)} /></td>}
      <td><button className="text-button align-left" onClick={() => go("applications", row.id)}>{row.role}<small>{row.employer}</small></button></td>
      <td><Status value={row.state} /></td><td><span className="mono">{row.level}</span></td><td>{clock(row.updated)}</td>
    </tr>)}</tbody></table></div>;
}

export function Applications({ id }: { id?: string }) {
  const [query, setQuery] = useState("");
  const [state, setState] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [batch, setBatch] = useState<RecordData[]>([]);
  const [batchError, setBatchError] = useState("");
  const [batchResult, setBatchResult] = useState<RecordData[] | null>(null);
  const listing = useResource(id ? null : "applications?" + new URLSearchParams({ query, state, offset: String(offset) }));
  const operation = useOperation(listing.refresh);
  if (id) return <ApplicationDetail id={id} key={id} />;
  async function reviewBatch() {
    setBatchError("");
    try { setBatch(await Promise.all(selected.map((key) => get("application/" + key)))); }
    catch (failure) { setBatchError(failure instanceof Error ? failure.message : "Could not read the reviewed applications"); }
  }
  function executeBatch(mode: "fill" | "submit") {
    const entries = batch.map((entry) => ({ id: entry.application.id, digest: entry.application.digest }));
    void operation.run("applications-execute", { operation: mode, entries }, (result) => {
      setBatch([]);
      setSelected([]);
      setBatchResult(result);
    });
  }
  return <><Header title="Applications" text="Prepare applications, review exact manifests, and track recorded outcomes." />
    {operation.feedback}<Notice error={batchError} />
    <Panel title="Application queue" action={<div className="actions"><button disabled={!selected.length || operation.busy}
      onClick={() => void operation.run("applications-prepare", { ids: selected }, () => setSelected([]))}>Prepare selected ({selected.length})</button>
      <button disabled={!selected.length || selected.length > 10 || operation.busy} onClick={() => void reviewBatch()}>Review batch execution</button></div>}>
      <div className="toolbar"><label>Search<input type="search" placeholder="Employer or role" value={query} onChange={(e) => { setQuery(e.target.value); setOffset(0); }} /></label>
        <label>Execution state<select value={state} onChange={(e) => { setState(e.target.value); setOffset(0); }}><option value="">All states</option>
          {["JOB_EXTRACTED", "APPLICATION_PREPARED", "APPROVAL_REQUIRED", "HUMAN_INPUT_REQUIRED", "SUBMISSION_VERIFIED",
            "SUBMISSION_AMBIGUOUS", "CLOSED", "INELIGIBLE", "CANCELLED"].map((item) => <option value={item} key={item}>{pretty(item)}</option>)}
        </select></label></div>
      <Notice error={listing.error} loading={listing.loading} />
      {listing.data && <><ApplicationTable rows={listing.data.items} selected={selected}
        toggle={(identity) => setSelected((items) => items.includes(identity) ? items.filter((value) => value !== identity) : items.length < 25 ? [...items, identity] : items)} />
        <PageLinks total={listing.data.total} size={30} offset={offset} change={setOffset} /></>}
    </Panel>
    {batchResult && <Panel title="Batch outcomes"><CodeDetails title="Operation evidence" data={batchResult} /></Panel>}
    {batch.length > 0 && <Dialog title="Review exact batch actions" close={() => setBatch([])}>
      <p>Each application needs its own current approval. Confirm the destinations and manifests before running the batch.</p>
      <div className="review-manifest">{batch.map((entry) => <CodeDetails key={entry.application.id}
        title={(entry.checklist.posting?.role || "Application") + " · " + (entry.manifest?.destination || "Permission unavailable")}
        data={{ approvals: entry.authorization, digest: entry.application.digest, manifest: entry.manifest }} />)}</div>
      <div className="actions">
        <button disabled={operation.busy || !batch.every((entry) => entry.authorization.fill)} onClick={() => executeBatch("fill")}>Run approved batch fills</button>
        <button className="danger" disabled={operation.busy || !batch.every((entry) => entry.authorization.submit)}
          onClick={() => executeBatch("submit")}>Confirm external batch submissions</button>
      </div>
    </Dialog>}
  </>;
}

function ApplicationDetail({ id }: { id: string }) {
  const resource = useResource("application/" + id);
  const operation = useOperation(resource.refresh);
  const [approval, setApproval] = useState<"fill" | "submit" | "execute" | "cancel" | null>(null);
  const [alternatives, setAlternatives] = useState<RecordData | null>(null);
  const data = resource.data;
  if (!data) return <Notice error={resource.error} loading={resource.loading} />;
  const row = data.application;
  const plan = data.checklist;
  const fit = data.fit_current ? plan.intelligence : null;
  const manifest = data.manifest;
  const rights = data.authorization;
  const checkpoint = data.report.checkpoint;
  const submitted = ["SUBMISSION_IN_PROGRESS", "SUBMISSION_VERIFIED", "SUBMISSION_AMBIGUOUS", "SUBMITTED_UNVERIFIED", "CANCELLED", "CLOSED", "INELIGIBLE"].includes(row.state);
  const activePermission = Boolean(row.permission) && !submitted && row.reason !== "owner-paused";
  const run = (action: string, payload: unknown = { id }) => {
    setApproval(null);
    void operation.run(action, payload).then((complete) => {
      if (!complete && ["application-approve", "application-fill", "application-submit"].includes(action)) resource.refresh();
    });
  };
  function record(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    run("application-manual", { id, ...fields });
  }
  function updateLifecycle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    run("application-event", { id, ...Object.fromEntries(new FormData(event.currentTarget)) });
  }
  const digest = row.digest;
  const job = plan.posting || {};
  return <><button className="breadcrumb" onClick={() => go("applications")}>← Applications</button>
    <Header title={job.role || "Application review"} text={job.employer}>
      <Status value={row.state} /><External url={plan.handoff_url} />
    </Header>
    {operation.feedback}
    <div className="split"><div className="stack">
      <Panel title="Application review" action={<button disabled={operation.busy || submitted} onClick={() => run("applications-prepare", { ids: [id] })}>Prepare application</button>}>
        <Definition rows={[["Recruitment", <Status value={data.recruitment.current} />], ["Capability", row.level],
          ["Authorization", rights.submit ? "Submission authorized" : rights.fill ? "Fill authorized" : "No active approval"],
          ["Destination", manifest?.destination || plan.handoff_url], ["Candidate revision", plan.profile_revision],
          ["Résumé", plan.resume?.label], ["Eligibility", fit?.eligibility ? pretty(fit.eligibility) : "Review required"],
          ["Compatibility", fit?.compatibility ?? "Missing evidence"]]} />
        {!data.fit_current && <p className="notice" role="status">Candidate evidence changed or expired. Prepare the application again for a current assessment.</p>}
        <CodeDetails title="Required answers and evidence" data={manifest?.fields || plan.reviewed_job_answers} />
        <CodeDetails title="Unresolved requirements" data={plan.unresolved?.join("\n")} />
        <CodeDetails title="Supporting documents and drafts" data={plan.supporting_drafts} />
        <CodeDetails title="Candidate fit and criteria" data={fit} />
        {plan.resume && <a className="button" href={"/api/application/" + id + "/resume"} download>Export approved résumé</a>}
      </Panel>
      <Panel title="Recruitment timeline">
        <CodeDetails title="Source-backed lifecycle events" data={data.recruitment.events} />
        <CodeDetails title="Execution history" data={data.report.events} />
        <CodeDetails title="Submission and owner evidence" data={{ receipt: data.report.evidence, owner: data.report.owner_evidence, attempt: data.report.attempt }} />
        <form className="stack" onSubmit={updateLifecycle}>
          <div className="form-row"><label>Recruitment outcome<select name="outcome">
            {["EMPLOYER_ACKNOWLEDGED", "ASSESSMENT_PENDING", "ASSESSMENT_COMPLETED", "INTERVIEW_REQUESTED", "INTERVIEW_SCHEDULED",
              "INTERVIEW_COMPLETED", "REJECTED", "OFFER_RECEIVED", "OFFER_ACCEPTED", "OFFER_DECLINED", "WITHDRAWN"].map((item) => <option value={item} key={item}>{pretty(item)}</option>)}
          </select></label><label>Owner evidence<input name="evidence" maxLength={300} required placeholder="What confirmed this?" /></label></div>
          <button disabled={operation.busy}>Record recruitment outcome</button>
        </form>
      </Panel></div>
      <div className="stack"><Panel title="Browser operations">
        <Definition rows={[["Browser permission", row.permission || "Manual workflow"], ["Last checkpoint", checkpoint?.stage ? pretty(checkpoint.stage) : "No browser checkpoint"],
          ["Next action", checkpoint?.next_action ? pretty(checkpoint.next_action) : pretty(row.reason)]]} />
        <div className="actions">
          {activePermission && <button disabled={operation.busy} onClick={() => run("application-inspect")}>Inspect application form</button>}
          {activePermission && manifest && ["L2", "L3"].includes(row.level) && <button disabled={operation.busy} onClick={() => setApproval("fill")}>Review fill approval</button>}
          {activePermission && manifest && row.level === "L3" && !manifest.unresolved?.length && <button disabled={operation.busy} onClick={() => setApproval("submit")}>Review submission approval</button>}
          {rights.fill && <button disabled={operation.busy} onClick={() => run("application-fill", { id, digest })}>Run authorized fill</button>}
          {rights.submit && <button className="danger" disabled={operation.busy} onClick={() => setApproval("execute")}>Submit externally</button>}
          {(rights.fill || rights.submit) && <button disabled={operation.busy} onClick={() => run("application-revoke")}>Revoke approval</button>}
          {!submitted && <button disabled={operation.busy} onClick={() => run(row.reason === "owner-paused" ? "application-resume" : "application-pause")}>{row.reason === "owner-paused" ? "Resume" : "Pause"}</button>}
          {!submitted && <button disabled={operation.busy} onClick={() => setApproval("cancel")}>Cancel application</button>}
          <button disabled={operation.busy} onClick={() => run("application-reconcile")}>Check recorded submission evidence</button>
        </div>
        <CodeDetails title="Exact current browser manifest" data={manifest} />
      </Panel>
      <Panel title="Manual outcome">
        <form className="stack" onSubmit={record}><label>Evidence source<input name="evidence" required maxLength={160} placeholder="Employer portal or confirmation email" /></label>
          <label>Reference<input name="reference" required maxLength={300} /></label><button disabled={operation.busy}>Record owner-reported submission</button></form>
      </Panel>
      <Panel title="Related records"><div className="actions"><button onClick={() => go("communications", "app-" + id)}>Open communications</button>
        <button disabled={operation.busy} onClick={() => void operation.run("discovery-alternatives", { id }, setAlternatives)}>Discover alternatives</button></div>
        <CodeDetails title="Alternative results" data={alternatives} /></Panel></div>
    </div>
    {approval && <Dialog close={() => setApproval(null)} title={approval === "cancel" ? "Cancel this application?" : approval === "execute" ? "Submit this application externally?" : approval === "submit" ? "Authorize external submission" : "Authorize browser fill"}>
      {approval !== "cancel" && <>
        <Definition rows={[["Destination", manifest?.destination], ["Reviewed digest", <code>{digest}</code>],
          ["Candidate revision", manifest?.revision], ["Résumé checksum", manifest?.resume_sha256]]} />
        <div className="review-manifest"><pre>{JSON.stringify(manifest, null, 2)}</pre></div>
      </>}
      {approval === "execute" && <p>HERMES will submit your reviewed application to this employer. It will stop for review if the result is ambiguous.</p>}
      {approval === "fill" && <p>Fill approval covers the reviewed fields in the isolated browser session. The submission action requires separate approval.</p>}
      <div className="actions"><button onClick={() => setApproval(null)}>Back</button>
        <button className={approval === "execute" || approval === "cancel" ? "danger" : "primary"} disabled={operation.busy}
          onClick={() => approval === "cancel" ? run("application-cancel") : approval === "execute" ? run("application-submit", { id, digest })
            : run("application-approve", { id, digest, operation: approval })}>
          {approval === "execute" ? "Confirm external application submission" : approval === "cancel" ? "Confirm cancellation" : "Approve exact " + approval}</button></div>
    </Dialog>}
  </>;
}

export function Interventions() {
  const resource = useResource<RecordData[]>("interventions");
  const operation = useOperation(resource.refresh);
  const [selected, select] = useState<RecordData | null>(null);
  const [kind, filter] = useState("");
  const items = resource.data?.filter((row) => !kind || kind === row.type) || [];
  function decide(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    void operation.run("screening-review", { id: selected?.id, reuse: values.get("reuse"), answer: values.get("answer") || null,
      facts: String(values.get("facts") || "").split(",").map((item) => item.trim()).filter(Boolean) }, () => select(null));
  }
  return <><Header title="Interventions" text="Resolve only the decisions and evidence that require your review." />
    {operation.feedback}
    <Panel title="Review inbox"><div className="toolbar"><label>Type<select value={kind} onChange={(event) => filter(event.target.value)}>
      <option value="">All interventions</option>{["screening", "application", "opportunity", "deadline", "mail", "mail-send"].map((item) => <option key={item} value={item}>{pretty(item)}</option>)}</select></label></div>
      <Notice error={resource.error} loading={resource.loading} />
      {items.length ? <ul className="plain-list">{items.map((row, index) =>
        <li key={row.id || index}><div><strong>{row.title}</strong><small>{row.reason || pretty(row.type)}</small></div>
          <div className="actions"><button onClick={() => {
            if (row.type === "screening") select(row);
            if (row.type === "application") go("applications", row.id);
            if (row.type === "opportunity") go("opportunities", row.id);
            if (row.type === "deadline") go("deadlines", row.id);
            if (row.type === "mail") go("communications", "message-" + row.id);
            if (row.type === "mail-send") go("communications", row.id);
          }}>Review</button>{row.id && <button disabled={operation.busy} onClick={() => void operation.run("intervention-defer", { id: row.id })}>Defer 24h</button>}</div></li>)}</ul>
        : !resource.loading && <Empty>No unresolved interventions in this view.</Empty>}
    </Panel>
    {selected && <Dialog title="Review screening question" close={() => select(null)}>
      <p>{selected.question}</p><p className="muted">{[selected.employer, selected.section, selected.context].filter(Boolean).join(" · ")}</p>
      <form className="stack" onSubmit={decide}>
        <label>Decision<select name="reuse">{(selected.sensitivity === "review" ? ["never"] : ["once", "equivalent", "employer", "role", "context", "never"]).map((value) => <option key={value} value={value}>{value === "never" ? "Reject inferred answer" : pretty(value)}</option>)}</select></label>
        {selected.sensitivity !== "review" && <>
          <label>Reviewed answer<input name="answer" maxLength={500} /></label>
          <label>Verified candidate fact IDs<input name="facts" placeholder="Comma-separated IDs from Candidate Intelligence" /></label>
        </>}
        <div className="actions"><button className="primary" disabled={operation.busy}>Record scoped decision</button><button type="button" onClick={() => go("candidate")}>Edit candidate evidence</button></div>
      </form>
    </Dialog>}
  </>;
}
