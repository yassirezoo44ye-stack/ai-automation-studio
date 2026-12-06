import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useOrg } from "../../contexts/OrgContext";
import { useAuth } from "../../contexts/AuthContext";
import { apiFetch } from "../../shared/utils/api";
import { SecondaryActions } from "../../shared/ui/SecondaryActions";
import "./workforce.css";

type Kind = "ready" | "match" | "audit";
type Check = { prompt: string; correct: boolean; answer: string; evidence: string };
type Grade = { score: number; checks: Check[] };
type Candidate = { candidate_id: string; name: string; score: number; matched_skills: string[]; missing_skills: string[]; availability: string; location: string; eligibility: string; status: string };
type Shift = { shift_id: string; worker_id: string; planned_hours: string; actual_hours: string | null; difference_hours: string | null; amount: string | null; currency: string; flags: string[] };
type Run = { id: string; kind: Kind; title: string; fingerprint: string; created_at: string; output: { sections?: string[]; questions?: { prompt: string; options: string[] }[]; candidates?: Candidate[]; shifts?: Shift[] }; last_attempt?: Grade | null };
type Summary = Pick<Run, "id" | "kind" | "title" | "created_at">;
const kinds: Kind[] = ["ready", "match", "audit"];
const headers = {
  match: "candidate_id,name,skills,location,available_from,available_to,eligibility",
  audit: "shift_id,worker_id,planned_start,planned_end,actual_start,actual_end,hourly_rate",
};

async function responseBody(response: Response) {
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : Array.isArray(body.detail) ? body.detail.slice(0, 3).map((item: { loc: string[]; msg: string }) => `${item.loc.join(".")}: ${item.msg}`).join(" · ") : `HTTP ${response.status}`);
  return body;
}

export function WorkforcePage() {
  const { currentOrgId } = useOrg();
  const { user } = useAuth();
  const { t } = useTranslation("workforce");
  if (!currentOrgId || !user?.id) return <section className="workforce"><p>{t("chooseOrg")}</p></section>;
  return <Workspace key={`${currentOrgId}:${user.id}`} orgId={currentOrgId} />;
}

function CsvInput({ kind }: { kind: "match" | "audit" }) {
  const { t } = useTranslation("workforce");
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const reading = useRef(0);
  useEffect(() => () => { reading.current++; }, []);
  return <div className="workforce-csv">
    <label>{t("csv")}<textarea name="csv" required rows={6} maxLength={80000} value={text} onChange={e => { reading.current++; setText(e.target.value); setError(""); }} spellCheck={false} dir="ltr" /></label>
    <details><summary>{t("csvHelp")}</summary><p>{t(`${kind}CsvHelp`)}</p><code dir="ltr">{headers[kind]}</code><p>{t("csvLimit")}</p>
      <button type="button" onClick={() => {
        const url = URL.createObjectURL(new Blob([`\uFEFF${headers[kind]}\r\n`], { type: "text/csv;charset=utf-8" }));
        const link = document.createElement("a"); link.href = url; link.download = `flow-${kind}-template.csv`;
        document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }}>{t("downloadTemplate")}</button>
    </details>
    <label>{t("upload")}<input type="file" accept=".csv,text/csv" onChange={async e => {
      const file = e.target.files?.[0]; if (!file) return;
      const current = ++reading.current;
      if (file.size > 80000) { setError(t("fileTooLarge")); return; }
      try {
        const value = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
        if (current === reading.current) { setText(value); setError(""); }
      } catch { if (current === reading.current) setError(t("fileReadError")); }
    }} /></label>
    {error && <p role="alert">{error}</p>}
  </div>;
}

function TrainingQuestions() {
  const { t } = useTranslation("workforce");
  const [ids, setIds] = useState([0]);
  const nextId = useRef(1);
  return <fieldset><legend>{t("authorQuiz")}</legend>
    <input type="hidden" name="question_ids" value={JSON.stringify(ids)} />
    {ids.map((id, index) => <fieldset key={id}><legend>{t("questionNumber", { number: index + 1 })}</legend>
      <label>{t("question")}<input name={`question_${id}`} required minLength={3} maxLength={500} /></label>
      <label>{t("options")}<textarea name={`options_${id}`} required rows={3} maxLength={2000} /></label>
      <label>{t("correct")}<input name={`correct_${id}`} type="number" required min={1} max={4} step={1} /></label>
      <label>{t("evidence")}<textarea name={`evidence_${id}`} required minLength={3} maxLength={1000} rows={2} /></label>
      {ids.length > 1 && <button type="button" onClick={() => setIds(current => current.filter(value => value !== id))}>{t("removeQuestion", { number: index + 1 })}</button>}
    </fieldset>)}
    <button type="button" disabled={ids.length >= 10} onClick={() => { const id = nextId.current++; setIds(current => [...current, id]); }}>{t("addQuestion")}</button>
  </fieldset>;
}

function Workspace({ orgId }: { orgId: string }) {
  const { t, i18n } = useTranslation("workforce");
  const [active, setActive] = useState<Kind>("ready");
  const [runs, setRuns] = useState<Summary[]>([]);
  const [results, setResults] = useState<Partial<Record<Kind, Run>>>({});
  const [historyError, setHistoryError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const pending = useRef<AbortController | null>(null);
  const requests = useRef(new Map<string, string>());
  const orgHeaders = { "X-Organization-Id": orgId };
  useEffect(() => () => { pending.current?.abort(); }, []);
  useEffect(() => {
    const controller = new AbortController();
    apiFetch("/api/workforce/runs", { headers: { "X-Organization-Id": orgId }, signal: controller.signal }).then(responseBody).then(body => {
      if (!controller.signal.aborted) { setRuns(body.items); setHistoryError(""); }
    }).catch(() => { if (!controller.signal.aborted) setHistoryError(t("historyError")); });
    return () => controller.abort();
  }, [orgId, refresh, t]);

  async function task(action: (signal: AbortSignal) => Promise<void>) {
    if (pending.current) return;
    const controller = new AbortController(); pending.current = controller;
    setBusy(true); setError("");
    try { await action(controller.signal); }
    catch (cause) { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : t("requestError")); }
    finally { if (!controller.signal.aborted) setBusy(false); if (pending.current === controller) pending.current = null; }
  }

  async function submit(kind: Kind, event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const field = (name: string) => String(data.get(name) ?? "").trim();
    const payload = kind === "ready" ? {
      source: field("source"), questions: (JSON.parse(field("question_ids")) as number[]).map(id => ({ prompt: field(`question_${id}`), options: field(`options_${id}`).split("\n").map(s => s.trim()).filter(Boolean), correct: Number(field(`correct_${id}`)) - 1, evidence: field(`evidence_${id}`) })),
    } : kind === "match" ? {
      skills: field("skills").split(/[,،\n]/).map(s => s.trim()).filter(Boolean), location: field("location"), starts_at: field("starts_at"), ends_at: field("ends_at"), candidates_csv: field("csv"),
    } : { currency: field("currency"), shifts_csv: field("csv") };
    const body = { title: field("title"), data: payload };
    const key = JSON.stringify([kind, body]);
    let requestId = requests.current.get(key);
    if (!requestId) { requestId = crypto.randomUUID(); requests.current.set(key, requestId); }
    await task(async signal => {
      const run = await apiFetch(`/api/workforce/${kind}`, { method: "POST", headers: orgHeaders, signal, body: JSON.stringify({ ...body, request_id: requestId }) }).then(responseBody);
      if (!signal.aborted) { setResults(current => ({ ...current, [kind]: run })); setRefresh(x => x + 1); }
    });
  }

  async function open(id: string) {
    await task(async signal => {
      const run: Run = await apiFetch(`/api/workforce/runs/${id}`, { headers: orgHeaders, signal }).then(responseBody);
      if (!signal.aborted) { setResults(current => ({ ...current, [run.kind]: run })); setActive(run.kind); }
    });
  }

  async function exportRun(run: Run, format: string) {
    await task(async signal => {
      const res = await apiFetch(`/api/workforce/runs/${run.id}/export?format=${format}`, { headers: orgHeaders, signal });
      if (!res.ok) { await responseBody(res); return; }
      const blob = await res.blob(); if (signal.aborted) return;
      const url = URL.createObjectURL(blob); const link = document.createElement("a");
      link.href = url; link.download = `flow-${run.kind}-${run.id}.${format}`; document.body.appendChild(link); link.click(); link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  async function deleteRun(run: Run) {
    if (!window.confirm(t("deleteConfirm", { title: run.title }))) return;
    await task(async signal => {
      await apiFetch(`/api/workforce/runs/${run.id}`, { method: "DELETE", headers: orgHeaders, signal }).then(responseBody);
      if (!signal.aborted) {
        setResults(current => { const next = { ...current }; if (next[run.kind]?.id === run.id) delete next[run.kind]; return next; });
        setRuns(current => current.filter(item => item.id !== run.id)); setRefresh(value => value + 1);
      }
    });
  }

  return <section className="workforce" dir={i18n.dir()} aria-label={t("title")}>
    <header><span className="workforce-eyebrow">FLOW · WORKFORCE</span><h1>{t("title")}</h1><p>{t("intro")}</p></header>
    <nav className="workforce-tabs" aria-label={t("products")}>{kinds.map(kind => <button key={kind} aria-pressed={active === kind} onClick={() => setActive(kind)}>{t(`${kind}.name`)}</button>)}</nav>
    {error && <p className="workforce-error" role="alert">{error}</p>}
    {busy && <button onClick={() => { pending.current?.abort(); pending.current = null; setBusy(false); setError(t("cancelled")); setRefresh(x => x + 1); }}>{t("cancel")}</button>}
    {kinds.map(kind => <section key={kind} hidden={active !== kind} aria-label={t(`${kind}.name`)}>
      <h2>{t(`${kind}.name`)}</h2><p>{t(`${kind}.description`)}</p>
      <form onSubmit={event => void submit(kind, event)}>
        <label>{t("runTitle")}<input name="title" required maxLength={160} /></label>
        {kind === "ready" ? <>
          <label>{t("source")}<textarea name="source" required minLength={20} maxLength={20000} rows={7} /></label>
          <TrainingQuestions />
        </> : kind === "match" ? <>
          <div className="workforce-fields"><label>{t("skills")}<input name="skills" required maxLength={3000} /></label><label>{t("location")}<input name="location" required maxLength={120} /></label></div>
          <div className="workforce-fields"><label>{t("starts")}<input name="starts_at" required maxLength={40} placeholder="2026-12-02T09:00:00+03:00" dir="ltr" /></label><label>{t("ends")}<input name="ends_at" required maxLength={40} placeholder="2026-12-02T17:00:00+03:00" dir="ltr" /></label></div><p className="workforce-hint">{t("matchBasis")}</p><CsvInput kind="match" />
        </> : <><label>{t("currency")}<input name="currency" required pattern="[A-Z]{3}" maxLength={3} placeholder="SAR" dir="ltr" /></label><CsvInput kind="audit" /><p className="workforce-hint">{t("auditBasis")}</p></>}
        <button className="workforce-primary" type="submit" disabled={busy}>{t(busy ? "working" : `${kind}.action`)}</button>
      </form>
      {results[kind] && <Result key={results[kind]!.id} run={results[kind]!} orgId={orgId} busy={busy} onExport={format => void exportRun(results[kind]!, format)} onDelete={() => void deleteRun(results[kind]!)} />}
    </section>)}
    <details className="workforce-history"><summary>{t("history")}</summary>
      {historyError && <p role="alert">{historyError}</p>}<button disabled={busy} onClick={() => setRefresh(x => x + 1)}>{t("refresh")}</button>
      {!runs.length && !historyError && <p>{t("noRuns")}</p>}
      <ul>{runs.map(run => <li key={run.id}><button disabled={busy} onClick={() => void open(run.id)}>{run.title} · {t(`${run.kind}.name`)}</button><time dateTime={run.created_at}>{new Date(run.created_at).toLocaleString(i18n.language)}</time></li>)}</ul>
    </details>
    <details><summary>{t("boundaries")}</summary><p>{t("boundariesText")}</p></details>
  </section>;
}

function Result({ run, orgId, busy, onExport, onDelete }: { run: Run; orgId: string; busy: boolean; onExport: (format: string) => void; onDelete: () => void }) {
  const { t } = useTranslation("workforce");
  const [answers, setAnswers] = useState<Record<number, number>>({});
  const [result, setResult] = useState<Grade | null>(run.last_attempt ?? null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const request = useRef<AbortController | null>(null);
  const attemptIds = useRef(new Map<string, string>());
  useEffect(() => () => { request.current?.abort(); }, []);
  async function evaluate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (request.current) return;
    const values = (run.output.questions ?? []).map((_, i) => answers[i]);
    const key = JSON.stringify(values); let id = attemptIds.current.get(key);
    if (!id) { id = crypto.randomUUID(); attemptIds.current.set(key, id); }
    const controller = new AbortController(); request.current = controller; setSaving(true); setError("");
    try {
      const body = await apiFetch(`/api/workforce/runs/${run.id}/attempts`, { method: "POST", headers: { "X-Organization-Id": orgId }, signal: controller.signal, body: JSON.stringify({ request_id: id, answers: values }) }).then(responseBody);
      if (!controller.signal.aborted) setResult(body.result);
    } catch (cause) { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : t("requestError")); }
    finally { if (!controller.signal.aborted) setSaving(false); if (request.current === controller) request.current = null; }
  }
  return <article className="workforce-result" aria-label={t("result")}>
    <h3>{run.title}</h3><p className="workforce-hint">{t("saved")} · <code>{run.fingerprint.slice(0, 12)}</code></p>
    {run.output.sections?.map((text, i) => <div className="workforce-lesson" key={i}><span>{i + 1}</span><p>{text}</p></div>)}
    {run.output.questions && <form onSubmit={event => void evaluate(event)}>
      {run.output.questions.map((q, i) => <fieldset key={i}><legend>{q.prompt}</legend>{q.options.map((choice, n) => <label className="workforce-choice" key={n}><input type="radio" name={`answer-${run.id}-${i}`} required value={n} checked={answers[i] === n} onChange={() => setAnswers(current => ({ ...current, [i]: n }))} />{choice}</label>)}</fieldset>)}
      <button className="workforce-primary" disabled={saving} type="submit">{t(saving ? "working" : "checkAnswers")}</button>
      {saving && <button type="button" onClick={() => { request.current?.abort(); request.current = null; setSaving(false); setError(t("cancelled")); }}>{t("cancel")}</button>}
      {error && <p role="alert">{error}</p>}
      {result && <div role="status"><strong>{t("score", { score: result.score })}</strong><p>{t("notCertified")}</p>{result.checks.map((check, i) => <p key={i}>{t(check.correct ? "answerCorrect" : "answerWrong")} · {check.answer}<br /><q>{check.evidence}</q></p>)}</div>}
    </form>}
    {run.output.candidates && <><p>{t("reviewRequired")}</p><div className="workforce-table"><table><thead><tr>{["candidate", "scoreLabel", "matched", "missing", "availability", "location", "eligibility", "status"].map(k => <th key={k}>{t(k)}</th>)}</tr></thead><tbody>{run.output.candidates.map(c => <tr key={c.candidate_id}><td>{c.name}<small>{c.candidate_id}</small></td><td>{c.score}%</td><td>{c.matched_skills.join(", ") || "—"}</td><td>{c.missing_skills.join(", ") || "—"}</td><td>{t(`states.${c.availability}`)}</td><td>{t(`states.${c.location}`)}</td><td>{t(`states.${c.eligibility}`)}</td><td>{t(`states.${c.status}`)}</td></tr>)}</tbody></table></div></>}
    {run.output.shifts && <><p>{t("auditBasis")}</p><div className="workforce-table"><table><thead><tr>{["worker", "shift", "planned", "actual", "difference", "amount", "flags"].map(k => <th key={k}>{t(k)}</th>)}</tr></thead><tbody>{run.output.shifts.map(s => <tr key={`${s.worker_id}:${s.shift_id}`}><td>{s.worker_id}</td><td>{s.shift_id}</td><td>{s.planned_hours}</td><td>{s.actual_hours ?? "—"}</td><td>{s.difference_hours ?? "—"}</td><td>{s.amount === null ? "—" : `${s.amount} ${s.currency}`}</td><td>{s.flags.map(flag => t(`states.${flag}`)).join(" · ") || t("states.no_flags")}</td></tr>)}</tbody></table></div></>}
    <SecondaryActions label={t("exports")}><button disabled={busy} onClick={() => onExport("json")}>{t("exportJson")}</button><button disabled={busy} onClick={() => onExport("csv")}>{t("exportCsv")}</button><button disabled={busy || saving} onClick={onDelete}>{t("deleteReport")}</button></SecondaryActions>
  </article>;
}
