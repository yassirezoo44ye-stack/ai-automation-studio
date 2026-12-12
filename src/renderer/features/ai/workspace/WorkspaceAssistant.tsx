import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { APIError, apiJSON } from "../../../shared/utils/api";
import { copyText } from "../../../shared/utils/clipboard";
import "./workspace-assistant.css";

type Mode = "search" | "summary" | "catchup" | "draft" | "task";
type Source = { number: number; kind: "file" | "message" | "channel"; label: string; excerpt: string; conversation_id?: string; at?: string };
type Draft = { title: string; notes: string };
type Result = {
  status: "empty" | "limit" | "insufficient" | "unavailable" | "ok";
  text?: string; task?: Draft; sources: Source[];
  meta: { items: number; partial: boolean; project_id: string | null };
};
type Props = (
  { projectId: string; projectName: string; conversationId: string | null; onOpenConversation: (id: string) => void } |
  { organizationId: string; teamId: string | null; onUseDraft: (text: string) => boolean }
);
type TextFile = { name: string; text: string };
type TaskWrite = Draft & { project_id: string; conversation_id: string | null; request_id: string; approved: true };
const L = {
  ar: {
    entry: "مساعد مساحة العمل", search: "بحث بمصادر", summary: "تلخيص", catchup: "ما فاتني", draft: "مسودة رسالة", task: "اقتراح مهمة",
    scope: "النطاق", team: "قناة الفريق الحالية", general: "القناة العامة الحالية", mode: "العملية", brief: "السؤال أو المطلوب",
    searchHint: "مثال: متى موعد تسليم الفاتورة؟", summaryHint: "اختر محادثة من القائمة أولًا.", channelSummary: "ملخص للقناة المفتوحة فقط.",
    hours: "الفترة (بالساعات)", recent: "الفترة المحددة، وليس حالة الرسائل غير المقروءة.",
    files: "أرفق حتى ٤ ملفات نصية اختيارية (TXT، MD، CSV)", clearFiles: "إزالة المرفقات", badFiles: "اختر حتى ٤ ملفات UTF‑8 نصية، كل ملف غير فارغ وحتى ١٦ ألف حرف.",
    privacy: "عند التشغيل، تُرسل المقاطع ذات الصلة إلى مزوّد الذكاء الاصطناعي. لا ترفق أسرارًا أو بيانات لا يحق لك مشاركتها.",
    run: "تشغيل المساعد", loading: "جارٍ العمل…", noMatch: "ما وجدت مصادر مطابقة في هذا النطاق.", noAnswer: "المصادر المتاحة ما تكفي للإجابة. راجع المقتطفات.",
    unavailable: "ما قدر المساعد يرجع ردًا صالحًا. لم تُنفَّذ أي مهمة.", limit: "جاوزت أحدث رسالة حد التلخيص. ما تم توليد ملخص.",
    partial: "هذا ملخص جزئي لأحدث الرسائل ضمن حد التلخيص.", reviewed: "المصادر التي قرأها المساعد", evidence: "المصادر", open: "افتح المحادثة",
    copy: "انسخ المسودة", copied: "نُسخت المسودة.", copyError: "تعذر النسخ. يمكنك تحديد النص ونسخه يدويًا.", use: "انقل المسودة إلى محرّر القناة",
    inserted: "المسودة في المحرّر للمراجعة. لم تُرسل.", occupied: "المحرّر فيه نص. انسخ المسودة بدل استبدال النص.",
    title: "عنوان المهمة", notes: "ملاحظات المهمة", approve: "تأكيد وإنشاء مهمة", retry: "تحقّق من حفظ المهمة", saved: "حُفظت مهمة متابعة. لم يبدأ تشغيل آلي.",
    openTask: "افتح المهمة المحفوظة", missingProject: "اختر مشروعًا موجودًا أولًا لحفظ المهمة.", noAction: "المسودة لا ترسل رسائل ولا تبدأ أتمتة.", uncertain: "ما تأكد الحفظ. تحقق مرة أخرى بنفس الطلب حتى لا يتكرر.",
    failure: "تعذّر إكمال الطلب.", quota: "بلغت حد الاستخدام. راجع خطة الحساب قبل المحاولة.", conflict: "تعارض طلب الحفظ مع مهمة موجودة أو معدّلة. راجع قائمة المهام.",
  },
  en: {
    entry: "Workspace assistant", search: "Search with sources", summary: "Summarize", catchup: "Catch me up", draft: "Draft a message", task: "Propose a task",
    scope: "Scope", team: "Current team channel", general: "Current general channel", mode: "Action", brief: "Question or request",
    searchHint: "Example: When is the invoice due?", summaryHint: "Choose a conversation from the list first.", channelSummary: "Summarizes only the open channel.",
    hours: "Window in hours", recent: "Uses the selected period, not unread status.",
    files: "Attach up to four optional text files (TXT, MD, CSV)", clearFiles: "Remove attachments", badFiles: "Choose up to four nonempty UTF-8 text files of up to 16,000 characters each.",
    privacy: "Running this sends relevant excerpts to the configured AI provider. Do not attach secrets or data you cannot share.",
    run: "Run assistant", loading: "Working…", noMatch: "No matching sources in this scope.", noAnswer: "The sources don't support an answer. Review the excerpts.",
    unavailable: "The assistant couldn't return a valid response. No task was run.", limit: "The latest message exceeds the summary limit. No summary was generated.",
    partial: "Partial summary of the most recent messages within the summary limit.", reviewed: "Sources read by the assistant", evidence: "Sources", open: "Open conversation",
    copy: "Copy draft", copied: "Draft copied.", copyError: "Copy failed. You can select and copy the text.", use: "Move draft to channel composer",
    inserted: "Draft moved to the composer for review. It was not sent.", occupied: "The composer already has text. Copy the draft instead of replacing it.",
    title: "Task title", notes: "Task notes", approve: "Confirm and create task", retry: "Check task save", saved: "Follow-up task saved. No automation was started.",
    openTask: "Open saved task", missingProject: "Choose an existing project to save the task.", noAction: "Drafts do not send messages or start automations.", uncertain: "The save could not be confirmed. Retry the same request to prevent duplicates.",
    failure: "Couldn't complete the request.", quota: "Usage limit reached. Check the account plan before retrying.", conflict: "The save conflicts with an existing or edited task. Check the task list.",
  },
};

export function WorkspaceAssistant(props: Props) {
  const { i18n } = useTranslation();
  const language = i18n.resolvedLanguage?.startsWith("ar") ? "ar" : "en";
  const t = L[language];
  const base = useId();
  const room = "organizationId" in props ? props : null;
  const project = "projectId" in props ? props : null;
  const label = project?.projectName ?? (room?.teamId ? t.team : t.general);
  const api = room ? `/api/orgs/${room.organizationId}${room.teamId ? `/teams/${room.teamId}` : ""}/chat/assistant` : "/api/workspace-assistant/assist";
  const [mode, setMode] = useState<Mode>("search");
  const [open, setOpen] = useState(false);
  const [brief, setBrief] = useState("");
  const [hours, setHours] = useState(24);
  const [files, setFiles] = useState<TextFile[]>([]);
  const [result, setResult] = useState<Result>();
  const [draft, setDraft] = useState<Draft>();
  const [submitted, setSubmitted] = useState<TaskWrite>();
  const [savedId, setSavedId] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const inflight = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  useEffect(() => () => inflight.current?.abort(), []);

  async function readFiles(selected: File[]) {
    if (loadingFiles) return;
    setError("");
    setFiles([]);
    setResult(undefined);
    if (!selected.length) return;
    setLoadingFiles(true);
    try {
      if (selected.length > 4 || selected.some(f => !/\.(txt|md|csv)$/i.test(f.name) || f.size > 64000 || f.name.length > 150)) throw new Error();
      const decoder = new TextDecoder("utf-8", { fatal: true });
      const read = await Promise.all(selected.map(async f => ({ name: f.name, text: decoder.decode(await f.arrayBuffer()) })));
      if (read.some(f => !f.text.trim() || f.text.length > 16000 || f.text.includes("\0"))) throw new Error();
      setFiles(read);
    } catch {
      if (fileInput.current) fileInput.current.value = "";
      setError(t.badFiles);
    } finally {
      setLoadingFiles(false);
    }
  }

  function clearOutput() {
    setResult(undefined);
    setDraft(undefined);
    setSubmitted(undefined);
    setSavedId("");
    setStatus("");
    setError("");
  }

  async function run(e: FormEvent) {
    e.preventDefault();
    if (inflight.current || loadingFiles) return;
    const ctrl = new AbortController();
    inflight.current = ctrl;
    clearOutput();
    setBusy(true);
    try {
      const response = await apiJSON<Result>(api, {
        method: "POST", signal: ctrl.signal,
        headers: room ? { "X-Organization-Id": room.organizationId } : undefined,
        body: JSON.stringify({
          mode, language, hours, text: ["search", "task", "draft"].includes(mode) ? brief : "",
          ...(project ? {
            project_id: project.projectId,
            conversation_id: mode === "summary" || mode === "task" ? project.conversationId : null,
            files: mode === "search" ? files : [],
          } : {}),
        }),
      });
      if (!ctrl.signal.aborted) {
        setResult(response);
        setDraft(response.task);
      }
    } catch (err) {
      if (!ctrl.signal.aborted) setError(err instanceof APIError && err.details.status === 429 ? t.quota : t.failure);
    } finally {
      if (!ctrl.signal.aborted) setBusy(false);
      if (inflight.current === ctrl) inflight.current = null;
    }
  }

  async function approve() {
    if (inflight.current || !project || !draft?.title.trim() || !result?.meta.project_id || savedId) return;
    const body = submitted ?? {
      title: draft.title, notes: draft.notes, approved: true,
      project_id: result.meta.project_id, conversation_id: project.conversationId, request_id: crypto.randomUUID(),
    };
    const ctrl = new AbortController();
    inflight.current = ctrl;
    setSubmitted(body);
    setBusy(true);
    setError("");
    try {
      const receipt = await apiJSON<{ task: { id: string } }>("/api/workspace-assistant/tasks", {
        method: "POST", signal: ctrl.signal, body: JSON.stringify(body),
      });
      if (!receipt.task?.id) throw new Error("Missing receipt");
      if (!ctrl.signal.aborted) setSavedId(receipt.task.id);
    } catch (err) {
      if (!ctrl.signal.aborted) setError(err instanceof APIError && err.details.status === 409 ? t.conflict : t.uncertain);
    } finally {
      if (!ctrl.signal.aborted) setBusy(false);
      if (inflight.current === ctrl) inflight.current = null;
    }
  }

  const textModes = mode === "search" || mode === "draft" || mode === "task";
  const needsConversation = mode === "summary" && !!project && !project.conversationId;
  const saveUncertain = !!submitted && !savedId;
  const errors = { empty: t.noMatch, limit: t.limit, insufficient: t.noAnswer, unavailable: t.unavailable, ok: "" };

  return <section className="flow-wa" dir={language === "ar" ? "rtl" : "ltr"}>
    <button type="button" className="flow-wa-toggle" aria-expanded={open} aria-controls={base} onClick={() => setOpen(v => !v)}>
      {t.entry}
    </button>
    <div id={base} hidden={!open} className="flow-wa-body">
      <p>{t.scope}: <strong>{label}</strong></p>
      <form onSubmit={run}>
        <label>{t.mode}
          <select aria-label={t.mode} value={mode} disabled={busy || saveUncertain} onChange={e => { setMode(e.target.value as Mode); clearOutput(); }}>
            <option value="search">{t.search}</option><option value="summary">{t.summary}</option>
            <option value="catchup">{t.catchup}</option><option value="draft">{t.draft}</option>
            {project && <option value="task">{t.task}</option>}
          </select>
        </label>
        {textModes && <label>{t.brief}<textarea aria-label={t.brief} value={brief} required maxLength={1500} disabled={busy || saveUncertain}
          placeholder={mode === "search" ? t.searchHint : undefined} onChange={e => { setBrief(e.target.value); clearOutput(); }} /></label>}
        {mode === "catchup" && <><label>{t.hours}
          <select aria-label={t.hours} value={hours} disabled={busy} onChange={e => { setHours(Number(e.target.value)); clearOutput(); }}>
            <option value="24">24</option><option value="72">72</option><option value="168">168</option>
          </select></label><p>{t.recent}</p></>}
        {needsConversation && <p>{t.summaryHint}</p>}
        {mode === "summary" && room && <p>{t.channelSummary}</p>}
        {mode === "search" && project && <>
          <label>{t.files}<input ref={fileInput} type="file" multiple accept=".txt,.md,.csv" disabled={busy || loadingFiles}
            onChange={e => { void readFiles(Array.from(e.target.files ?? [])); }} /></label>
          {files.length > 0 && <div>
            <p>{files.map(f => f.name).join(" · ")}</p>
            <button type="button" disabled={busy} onClick={() => { setFiles([]); clearOutput(); if (fileInput.current) fileInput.current.value = ""; }}>{t.clearFiles}</button>
          </div>}
        </>}
        <p className="flow-wa-notice">{t.privacy}</p>
        {!saveUncertain && <button type="submit" disabled={busy || loadingFiles || needsConversation || (textModes && !brief.trim())}>{t.run}</button>}
      </form>
      {busy && <p role="status">{t.loading}</p>}
      {error && <p role="alert">{error}</p>}
      {result && <div className="flow-wa-result">
        {result.status !== "ok" && <p role="status">{errors[result.status]}</p>}
        {(mode === "summary" || mode === "catchup") && result.status === "ok" && <p>{t.reviewed}: {result.meta.items}{result.meta.partial && <> · {t.partial}</>}</p>}
        {result.text && <p className="flow-wa-text">{result.text}</p>}
        {mode === "draft" && result.text && <div className="flow-wa-actions">
          <button type="button" onClick={async () => { try { await copyText(result.text ?? ""); setStatus(t.copied); } catch { setStatus(t.copyError); } }}>{t.copy}</button>
          {room && <button type="button" onClick={() => setStatus(room.onUseDraft(result.text ?? "") ? t.inserted : t.occupied)}>{t.use}</button>}
        </div>}
        {result.sources.length > 0 && <details open={mode === "search"}><summary>{t.evidence} ({result.sources.length})</summary><ol>
          {result.sources.map(s => <li key={s.number}><span>{s.number}. {s.label}</span>
            {s.at && <time dateTime={s.at}> · {new Date(s.at).toLocaleString(language)}</time>}
            <p className="flow-wa-text">{s.excerpt}</p>
            {project && s.conversation_id && <button type="button" onClick={() => project.onOpenConversation(s.conversation_id!)}>{t.open}</button>}
          </li>)}
        </ol></details>}
        {draft && <>
          <label>{t.title}<input aria-label={t.title} value={draft.title} maxLength={300} disabled={!!submitted || busy} onChange={e => setDraft({ ...draft, title: e.target.value })} /></label>
          <label>{t.notes}<textarea aria-label={t.notes} value={draft.notes} maxLength={2000} disabled={!!submitted || busy} onChange={e => setDraft({ ...draft, notes: e.target.value })} /></label>
          <p>{t.noAction}</p>
          {!result.meta.project_id && <p>{t.missingProject}</p>}
          {!savedId && <button type="button" disabled={busy || !draft.title.trim() || !result.meta.project_id} onClick={() => void approve()}>
            {submitted ? t.retry : t.approve}
          </button>}
          {savedId && <>
            <p role="status">{t.saved}</p>
            <a href={`/automation?task=${encodeURIComponent(savedId)}`}>{t.openTask}</a>
          </>}
        </>}
        {status && <p role="status">{status}</p>}
      </div>}
    </div>
  </section>;
}
