import { useState, type FormEvent } from "react";
import { upload, useResource, type RecordData } from "./api";
import { clock, CodeDetails, Definition, Dialog, Empty, go, Header, Notice, Panel, pretty, Status, useOperation } from "./ui";

export const careerRoles = ["quantitative-research", "quantitative-development", "machine-learning-research", "machine-learning-engineering",
  "ai-engineering", "software-engineering", "systems-engineering", "research-internship"];
function fileOf(form: FormData, key: string) {
  const file = form.get(key);
  if (!(file instanceof File) || !file.size) throw new Error("Choose a local file.");
  return file;
}
export function Candidate() {
  const resource = useResource("candidate");
  const operation = useOperation(resource.refresh);
  const [stage, setStage] = useState<RecordData | null>(null);
  const [selected, select] = useState<number[]>([]);
  const [replacements, replace] = useState<number[]>([]);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");
  async function importEvidence(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    try { await operation.run("candidate-stage", await upload(fileOf(new FormData(event.currentTarget), "evidence")), (result) => {
      setStage(result); select([]); replace([]);
    }); } catch (failure) { setError(String(failure)); }
  }
  async function resume(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    try {
      const form = new FormData(event.currentTarget);
      await operation.run("candidate-resume", { ...await upload(fileOf(form, "pdf")), label: form.get("label"),
        roles: form.getAll("role"), revision: resource.data?.profile.revision });
    } catch (failure) { setError(String(failure)); }
  }
  const data = resource.data;
  return <><Header title="Candidate Intelligence" text="Build a reviewed profile with traceable facts and role-specific documents." />
    {operation.feedback}<Notice error={error || resource.error} loading={resource.loading} />
    <div className="split"><div className="stack">
      <Panel title="Candidate evidence">
        <form className="stack" onSubmit={importEvidence}><label>Import evidence document<input type="file" name="evidence" accept=".pdf,.docx,.json,.md,.txt" required /></label>
          <button className="primary" disabled={operation.busy}>Extract facts for review</button></form>
        {stage && <>
          <Definition rows={[["Staged document", stage.document], ["Base revision", stage.profile_revision], ["Checksum", <code>{stage.sha256}</code>]]} />
          <ul className="plain-list">{stage.claims.map((row: RecordData) => <li key={row.index}>
            <div><label className="check"><input type="checkbox" checked={selected.includes(row.index)}
              disabled={row.disposition === "duplicate" || row.claim.findings?.length > 0}
              onChange={(e) => select((old) => e.target.checked ? [...old, row.index] : old.filter((value) => value !== row.index))} />
              {row.claim.key} · {Array.isArray(row.claim.value) ? row.claim.value.join(", ") : String(row.claim.value)}</label>
              <small>{row.claim.origin?.excerpt || row.claim.origin?.document}</small>
              {row.disposition === "conflict" && <label className="check"><input type="checkbox" checked={replacements.includes(row.index)}
                onChange={(e) => replace((old) => e.target.checked ? [...old, row.index] : old.filter((value) => value !== row.index))} /> Resolve this conflict with the selected claim</label>}</div>
            <Status value={row.disposition} /></li>)}</ul>
          {!stage.claims.length && <Empty>No recognized claims. Add explicit facts with their evidence to the document.</Empty>}
          <button disabled={!selected.length || operation.busy} onClick={() => void operation.run("candidate-facts",
            { id: stage.stage, indexes: selected, replace: replacements.filter((item) => selected.includes(item)), revision: stage.profile_revision }, () => setStage(null))}>Verify selected facts</button>
        </>}
      </Panel>
      <Panel title="Verified profile" action={<span className="mono">REV {data?.profile.revision ?? "—"}</span>}>
        <label className="body-label">Filter profile facts<input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Education, projects, skills…" /></label>
        {data?.profile.facts.length ? <ul className="plain-list">{data.profile.facts.filter((item: RecordData) => !filter || item.key.includes(filter.toLowerCase())).map((item: RecordData) =>
          <li key={item.id}><div><strong>{item.key} · {Array.isArray(item.value) ? item.value.join(", ") : String(item.value)}</strong>
            <small>{item.source}</small><small className="mono">{item.id}</small></div><Status value={item.verified ? "Verified" : "Review"} /></li>)}</ul>
          : <Empty>Import an evidence document or review your existing HERMES profile.</Empty>}
        <CodeDetails title="Revision history" data={data?.revisions} />
        <CodeDetails title="Screening answer memory" data={data?.profile.answers} />
      </Panel>
    </div><div className="stack">
      <Panel title="Résumé variants">
        <form className="stack" onSubmit={resume}><label>Reviewed PDF<input type="file" accept=".pdf" required name="pdf" /></label>
          <label>Label<input maxLength={150} required name="label" /></label>
          <fieldset><legend>Target roles</legend>{careerRoles.map((role) => <label key={role} className="check"><input type="checkbox" name="role" value={role} />{pretty(role)}</label>)}</fieldset>
          <button disabled={operation.busy || !data}>Register approved résumé</button></form>
        <ul className="plain-list">{data?.profile.resumes.map((row: RecordData) => <li key={row.id}><div><strong>{row.label}</strong><small>{row.roles.map(pretty).join(", ")}</small></div></li>)}</ul>
      </Panel>
      <Panel title="Role readiness"><CodeDetails title="Readiness, missing evidence and documents" data={data?.readiness} />
        <button onClick={() => go("settings")}>Configure career preferences</button></Panel>
    </div></div>
  </>;
}

export function Communications({ id }: { id?: string }) {
  const account = useResource("communications");
  const applications = useResource("applications");
  const operation = useOperation(account.refresh);
  const [selection, setMessage] = useState<RecordData | null>(null);
  const filter = id?.startsWith("app-") ? id.slice(4) : undefined;
  const messageId = id?.startsWith("message-") ? id.slice(8) : undefined;
  const data = account.data;
  const linkedMessage = messageId && data?.messages.find((row: RecordData) => row.classification.message_id === messageId);
  const message = selection || (linkedMessage && { ...linkedMessage, scope: data?.association_scope });
  if (id && !filter && !messageId) return <Draft id={id} />;
  function closeMessage() {
    setMessage(null);
    if (messageId) go("communications");
  }
  function newContact(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget));
    void operation.run("contact-register", { ...form, id: crypto.randomUUID(), verification: "owner-provided" });
  }
  function draft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void operation.run("mail-draft", { application: form.get("application"), contact: form.get("contact"),
      category: form.get("category"), subject: form.get("subject") || null, include_resume: form.has("include_resume") },
      (result) => go("communications", result.manifest.id));
  }
  function associate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const decision = form.get("decision");
    void operation.run("mail-associate", { id: message?.classification.message_id, scope: message?.scope, decision,
      application: decision === "confirm" ? form.get("application") : null }, closeMessage);
  }
  return <><Header title="Communications" text="Review recruitment mail and prepare exact recipient-scoped drafts.">
    <button disabled={operation.busy || !data?.status.connected || !data.status.capabilities.includes("read")} onClick={() => void operation.run("mail-sync")}>Sync Gmail</button>
    <button onClick={() => go("settings")}>Gmail settings</button>
  </Header>
    {!message && operation.feedback}<Notice error={account.error} loading={account.loading} />
    <div className="split"><div className="stack">
      <Panel title="Recruitment inbox" action={<Status value={data?.status.connected ? "Connected" : "Disconnected"} />}>
        {filter && <button className="text-button" onClick={() => go("communications")}>Clear application filter</button>}
        {data?.messages.filter((row: RecordData) => !filter || row.association?.app === filter).length ? <ul className="plain-list">
          {data.messages.filter((row: RecordData) => !filter || row.association?.app === filter).map((row: RecordData) =>
            <li key={row.classification.message_id}><div><strong>{row.classification.subject || "Recruitment message"}</strong>
              <small>{clock(row.classification.received)} · {pretty(row.classification.category)}</small></div>
              <button onClick={() => setMessage({ ...row, scope: data.association_scope })}>Review message</button></li>)}</ul>
          : <Empty>{data?.status.connected ? "No messages match this view." : "Connect Gmail to sync and classify your recruitment mail."}</Empty>}
      </Panel>
      <Panel title="Drafts and send history">
        {data?.drafts.filter((row: RecordData) => !filter || row.app === filter).length ? <ul className="plain-list">{data.drafts.filter((row: RecordData) => !filter || row.app === filter).map((row: RecordData) =>
          <li key={row.id}><button className="text-button" onClick={() => go("communications", row.id)}>{pretty(row.kind)}</button>
            <div className="actions"><Status value={row.state} />{row.gmail_draft && <Status value={"Gmail draft " + row.gmail_draft} />}</div></li>)}</ul>
          : <Empty>No drafts or recorded sends.</Empty>}
        <CodeDetails title="Follow-up recommendations" data={data?.followups} />
      </Panel>
    </div><div className="stack">
      <Panel title="Prepare an outreach draft">
        <form className="stack" onSubmit={draft}><label>Application<select required name="application" defaultValue={filter || ""}><option value="">Choose application</option>
          {applications.data?.items.map((row: RecordData) => <option key={row.id} value={row.id}>{row.role} · {row.employer}</option>)}</select></label>
          <label>Reviewed contact<select required name="contact"><option value="">Choose contact</option>
            {data?.contacts.map((row: RecordData) => <option key={row.id} value={row.id}>{row.name} · {row.email}</option>)}</select></label>
          <label>Message type<select name="category">{["recruiter", "hiring-manager", "research-inquiry", "referral", "follow-up", "assessment-clarification",
            "interview-response", "thank-you", "alternative-role"].map((item) => <option value={item} key={item}>{pretty(item)}</option>)}</select></label>
          <label>Subject override<input name="subject" maxLength={220} /></label><label className="check"><input type="checkbox" name="include_resume" />Include reviewed résumé</label>
          <button disabled={operation.busy}>Prepare local draft</button>
        </form>
      </Panel>
      <Panel title="Reviewed contacts">
        <form className="stack" onSubmit={newContact}><label>Contact name<input name="name" required maxLength={150} /></label>
          <label>Employer<input name="employer" required maxLength={150} /></label><label>Professional email<input type="email" name="email" required /></label>
          <label>Source or verification note<input name="source" required maxLength={500} /></label>
          <button disabled={operation.busy}>Register verified contact</button></form>
        <ul className="plain-list">{data?.contacts.map((row: RecordData) => <li key={row.id}><div><strong>{row.name}</strong><small>{row.employer} · {row.email}</small></div></li>)}</ul>
      </Panel>
    </div></div>
    {message && <Dialog title="Review recruitment message" close={closeMessage}>
      {operation.feedback}
      <Definition rows={[["Subject", message.classification.subject], ["Category", pretty(message.classification.category)],
        ["Association", message.association?.reason], ["Evidence", message.classification.evidence]]} />
      <CodeDetails title="Classification and deadline evidence" data={message.classification} />
      <form className="stack" onSubmit={associate}><label>Decision<select name="decision"><option>confirm</option><option>reject</option><option>unrelated</option></select></label>
        <label>Application<select name="application"><option value="">Choose application</option>
          {applications.data?.items.map((row: RecordData) => <option key={row.id} value={row.id}>{row.role} · {row.employer}</option>)}</select></label>
        <button disabled={operation.busy}>Save association review</button></form>
    </Dialog>}
  </>;
}

function Draft({ id }: { id: string }) {
  const resource = useResource("draft/" + id);
  const mail = useResource("communications");
  const operation = useOperation(resource.refresh);
  const [dialog, setDialog] = useState<"approve" | "send" | "publish" | null>(null);
  const [grant, setGrant] = useState("");
  const draft = resource.data;
  if (!draft) return <Notice error={resource.error} loading={resource.loading} />;
  const plan = draft.manifest;
  const allowSend = mail.data?.status.connected && mail.data.status.capabilities.includes("send");
  const allowDraft = mail.data?.status.connected && mail.data.status.capabilities.includes("draft");
  return <><button className="breadcrumb" onClick={() => go("communications")}>← Communications</button>
    <Header title="Exact message review" text={plan.subject}><Status value={draft.state} /></Header>
    {operation.feedback}
    <Panel title="Message manifest">
      <Definition rows={[["From", plan.sender], ["To", plan.recipients.join(", ")], ["CC", plan.cc.join(", ") || "None"], ["BCC", plan.bcc.join(", ") || "None"],
        ["Subject", plan.subject], ["Attachments", plan.attachments.map(([name, hash]: [string, string]) => <span key={hash}>{name} <code>{hash}</code><br /></span>)],
        ["Manifest digest", <code>{draft.digest}</code>]]} />
      <pre className="message-body">{draft.body}</pre>
      <CodeDetails title="Draft provenance" data={draft.provenance} /><CodeDetails title="Recorded delivery evidence" data={draft.receipt} />
      <div className="actions">
        {allowDraft && plan.account !== "offline" && ["DRAFT_PREPARED", "APPROVAL_REQUIRED", "APPROVED"].includes(draft.state)
          && <button disabled={operation.busy} onClick={() => setDialog("publish")}>Create Gmail draft</button>}
        {allowSend && plan.account !== "offline" && ["APPROVAL_REQUIRED", "APPROVED"].includes(draft.state) && <>
          <button disabled={operation.busy} onClick={() => setDialog("approve")}>Review send approval</button>
          {grant && <button className="danger" disabled={operation.busy} onClick={() => setDialog("send")}>Send reviewed email</button>}
        </>}
        {["SEND_AMBIGUOUS", "SENT_UNVERIFIED", "SENT_VERIFIED"].includes(draft.state) && <button disabled={operation.busy} onClick={() => void operation.run("mail-reconcile", { id })}>Reconcile with Gmail</button>}
        {["DRAFT_PREPARED", "APPROVAL_REQUIRED", "APPROVED"].includes(draft.state) && <button disabled={operation.busy} onClick={() => void operation.run("mail-cancel", { id })}>Cancel draft</button>}
      </div>
    </Panel>
    {dialog && <Dialog title={dialog === "approve" ? "Authorize this exact message" : dialog === "publish" ? "Create a Gmail draft?" : "Send this email externally?"} close={() => setDialog(null)}>
      <Definition rows={[["To", plan.recipients.join(", ")], ["Subject", plan.subject], ["Attachments", plan.attachments.map((item: string[]) => item[0]).join(", ") || "None"], ["Digest", <code>{draft.digest}</code>]]} />
      <pre className="message-body">{draft.body}</pre>
      <button className={dialog === "send" ? "danger" : "primary"} disabled={operation.busy}
        onClick={() => void operation.run(dialog === "publish" ? "mail-publish" : dialog === "approve" ? "mail-approve" : "mail-send",
          dialog === "send" ? { id, grant } : { id, digest: draft.digest }, (result) => {
            if (dialog === "approve") setGrant(result.grant);
            if (dialog === "send") setGrant("");
            setDialog(null);
          })}>{dialog === "approve" ? "Approve exact message" : dialog === "publish" ? "Confirm Gmail draft creation" : "Confirm external email send"}</button>
    </Dialog>}
  </>;
}
