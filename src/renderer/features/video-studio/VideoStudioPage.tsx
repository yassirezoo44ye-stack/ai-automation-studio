import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { GoldButton, GlassCard, Dialog } from "../../shared/ui/gold";
import { EmptyState } from "../../shared/ui/EmptyState";
import { WorkspaceDetails } from "../../shared/ui/WorkspaceDetails";
import { useToast } from "../../contexts/toast";
import { useOrg } from "../../contexts/OrgContext";
import {
  ACTIVE_STATUSES, videoStudio,
  type Aspect, type Asset, type CostSummary, type Project, type ProjectSummary,
  type ProviderRecord, type Storyboard, type Version, type VideoFormat, type VoiceRecording,
} from "./videoStudioService";
import "./video-studio.css";

const FORMATS: VideoFormat[] = ["cinematic", "anime", "series", "product_ad", "shorts"];
const ASPECTS: Aspect[] = ["9:16", "16:9", "1:1"];
const POLL_MS = 2000;

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

export function VideoStudioPage() {
  const { t } = useTranslation("videoStudio");
  const org = useOrg({ optional: true });
  const orgId = org?.currentOrgId ?? null;
  if (!orgId) {
    return <div className="vs-page"><EmptyState title={t("needOrg.title")} description={t("needOrg.body")} /></div>;
  }
  return <VideoStudioWorkspace key={orgId} />;
}

function VideoStudioWorkspace() {
  const { t } = useTranslation("videoStudio");
  const toast = useToast();
  const [projects, setProjects] = useState<ProjectSummary[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const listRequest = useRef<symbol | null>(null);
  const mounted = useRef(false);

  const refreshList = useCallback(() => {
    if (!mounted.current) return;
    const request = Symbol();
    listRequest.current = request;
    void videoStudio.projects().then(list => {
      if (!mounted.current || request !== listRequest.current) return;
      setProjects(list);
      setLoadError(null);
      setSelected(cur => list.some(p => p.id === cur) ? cur : list[0]?.id ?? null);
    }, err => {
      if (!mounted.current || request !== listRequest.current) return;
      setLoadError(errorText(err));
      setProjects([]);
      setSelected(null);
    });
  }, []);

  useEffect(() => {
    mounted.current = true;
    refreshList();
    return () => { mounted.current = false; listRequest.current = null; };
  }, [refreshList]);

  return (
    <div className="vs-page">
      <header className="vs-header">
        <div>
          <h1 className="vs-title">{t("title")}</h1>
          <p className="vs-sub">{t("subtitle")}</p>
        </div>
        <GoldButton emoji="🎬" onClick={() => setCreating(true)}>{t("newVideo")}</GoldButton>
      </header>

      {loadError && <div className="vs-alert" role="alert">{t("errors.load")}: {loadError}</div>}

      <div className="vs-layout">
        <nav className="vs-projects" aria-label={t("projects")}>
          {projects === null && <div className="vs-muted">{t("loading")}</div>}
          {projects?.length === 0 && (
            <EmptyState compact title={t("empty.title")} description={t("empty.body")} />
          )}
          {projects?.map(p => (
            <button key={p.id} type="button"
              className={`vs-project${p.id === selected ? " vs-project--active" : ""}`}
              aria-current={p.id === selected ? "true" : undefined}
              onClick={() => setSelected(p.id)}>
              <span className="vs-project__title">{p.title}</span>
              <span className="vs-project__meta">
                {t(`formats.${p.format}`)} · {p.aspect} · {t(`status.${p.status}`, { defaultValue: p.status })}
              </span>
            </button>
          ))}
        </nav>

        <main className="vs-main">
          {selected
            ? <ProjectView key={selected} projectId={selected} onChanged={refreshList} />
            : projects && projects.length > 0 && <div className="vs-muted">{t("pick")}</div>}
        </main>
      </div>

      <WorkspaceDetails kind="setup">
        <LibraryPanel />
      </WorkspaceDetails>
      <WorkspaceDetails kind="technical">
        <ProvidersPanel />
      </WorkspaceDetails>

      {creating && (
        <CreateDialog onClose={() => setCreating(false)} onCreated={p => {
          setCreating(false);
          setSelected(p.id);
          void refreshList();
          toast(t("created"), "ok");
        }} />
      )}
    </div>
  );
}

// ─── New project ────────────────────────────────────────────────────────────

function CreateDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (p: Project) => void }) {
  const { t, i18n } = useTranslation("videoStudio");
  const [title, setTitle] = useState("");
  const [idea, setIdea] = useState("");
  const [format, setFormat] = useState<VideoFormat>("cinematic");
  const [aspect, setAspect] = useState<Aspect>("9:16");
  const [language, setLanguage] = useState<"ar" | "en">(i18n.language === "ar" ? "ar" : "en");
  const [budget, setBudget] = useState("0");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!title.trim()) { setError(t("errors.titleRequired")); return; }
    const budgetUsd = Number(budget);
    if (!Number.isFinite(budgetUsd) || budgetUsd < 0) { setError(t("errors.budget")); return; }
    setBusy(true);
    setError(null);
    try {
      onCreated(await videoStudio.create({ title: title.trim(), idea, format, aspect, language, budget_usd: budgetUsd }));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onClose={onClose} title={t("newVideo")}>
      <form className="vs-form" onSubmit={e => { e.preventDefault(); void submit(); }}>
        <label>{t("fields.title")}<input value={title} onChange={e => setTitle(e.target.value)} maxLength={160}
          aria-invalid={error === t("errors.titleRequired") ? true : undefined} /></label>
        <label>{t("fields.idea")}<textarea value={idea} onChange={e => setIdea(e.target.value)} maxLength={2000} rows={3} /></label>
        <div className="vs-form__row">
          <label>{t("fields.format")}
            <select value={format} onChange={e => setFormat(e.target.value as VideoFormat)}>
              {FORMATS.map(f => <option key={f} value={f}>{t(`formats.${f}`)}</option>)}
            </select>
          </label>
          <label>{t("fields.aspect")}
            <select value={aspect} onChange={e => setAspect(e.target.value as Aspect)}>
              {ASPECTS.map(a => <option key={a} value={a}>{a}</option>)}
            </select>
          </label>
          <label>{t("fields.language")}
            <select value={language} onChange={e => setLanguage(e.target.value as "ar" | "en")}>
              <option value="ar">العربية</option>
              <option value="en">English</option>
            </select>
          </label>
        </div>
        <label>{t("fields.budget")}
          <input type="number" min={0} step="0.5" value={budget} onChange={e => setBudget(e.target.value)} />
          <span className="vs-hint">{t("fields.budgetHint")}</span>
        </label>
        {error && <div className="vs-alert" role="alert">{error}</div>}
        <div className="vs-form__actions">
          <GoldButton variant="ghost" onClick={onClose}>{t("cancel")}</GoldButton>
          <GoldButton type="submit" disabled={busy}>{busy ? t("saving") : t("create")}</GoldButton>
        </div>
      </form>
    </Dialog>
  );
}

// ─── One project ────────────────────────────────────────────────────────────

type Tab = "timeline" | "queue" | "versions" | "costs";

function ProjectView({ projectId, onChanged }: { projectId: string; onChanged: () => void }) {
  const { t } = useTranslation("videoStudio");
  const toast = useToast();
  const [project, setProject] = useState<Project | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("timeline");
  const [busy, setBusy] = useState<string | null>(null);
  const alive = useRef(true);
  const projectRequest = useRef<symbol | null>(null);

  const load = useCallback(() => {
    if (!alive.current) return Promise.resolve(null);
    const request = Symbol();
    projectRequest.current = request;
    return videoStudio.project(projectId).then(p => {
      if (!alive.current || request !== projectRequest.current) return null;
      setProject(p);
      setError(null);
      return p;
    }, err => {
      if (alive.current && request === projectRequest.current) setError(errorText(err));
      return null;
    });
  }, [projectId]);

  useEffect(() => {
    alive.current = true;
    void load();
    return () => { alive.current = false; projectRequest.current = null; };
  }, [load]);

  const active = project ? ACTIVE_STATUSES.has(project.status) : false;
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => {
      void load().then(p => { if (p && !ACTIVE_STATUSES.has(p.status)) onChanged(); });
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [active, load, onChanged]);

  const run = async (label: string, fn: () => Promise<unknown>, ok?: string) => {
    setBusy(label);
    try {
      await fn();
      if (!alive.current) return false;
      if (ok) toast(ok, "ok");
      await load();
      if (alive.current) onChanged();
      return true;
    } catch (err) {
      if (alive.current) toast(errorText(err), "err");
      return false;
    } finally {
      if (alive.current) setBusy(null);
    }
  };

  if (error && !project) return <div className="vs-alert" role="alert">{t("errors.load")}: {error}</div>;
  if (!project) return <div className="vs-muted">{t("loading")}</div>;

  const pending = project.approvals.filter(a => a.status === "pending");
  const stageIndex = project.stages.indexOf(project.stage);

  return (
    <div className="vs-project-view">
      <div className="vs-project-head">
        <div>
          <h2 className="vs-h2">{project.title}</h2>
          <div className="vs-muted">
            {t(`formats.${project.format}`)} · {project.aspect} · {t(`status.${project.status}`, { defaultValue: project.status })}
          </div>
        </div>
        <div className="vs-actions">
          {!project.storyboard && (
            <GoldButton variant="ghost" disabled={!!busy}
              onClick={() => run("script", () => videoStudio.writeScript(project.id), t("scriptReady"))}>
              {busy === "script" ? t("working") : t("writeScript")}
            </GoldButton>
          )}
          {active ? (
            <GoldButton variant="danger" disabled={!!busy}
              onClick={() => run("cancel", () => videoStudio.cancel(project.id), t("cancelRequested"))}>
              {t("cancelRender")}
            </GoldButton>
          ) : (
            <>
              <GoldButton variant="ghost" disabled={!!busy || !project.storyboard}
                onClick={() => run("preview", () => videoStudio.render(project.id, "preview"), t("queued"))}>
                {t("renderPreview")}
              </GoldButton>
              <GoldButton emoji="🎞️" disabled={!!busy || !project.storyboard}
                onClick={() => run("final", () => videoStudio.render(project.id, "final"), t("queued"))}>
                {t("renderFinal")}
              </GoldButton>
            </>
          )}
        </div>
      </div>

      <ol className="vs-stages" aria-label={t("pipeline")}>
        {project.stages.map((s, i) => (
          <li key={s} className={i < stageIndex ? "done" : i === stageIndex ? "current" : ""}
            aria-current={i === stageIndex ? "step" : undefined}>
            {t(`stages.${s}`, { defaultValue: s })}
          </li>
        ))}
      </ol>

      {project.last_error && project.status === "failed" && (
        <div className="vs-alert" role="alert">{t("lastError")}: {project.last_error}</div>
      )}

      {pending.map(a => (
        <GlassCard key={a.id} lift={false} className="vs-approval">
          <div>
            <strong>{t("approval.title", { amount: a.amount_usd.toFixed(2) })}</strong>
            <div className="vs-muted">
              {t("approval.body", { scene: a.detail.scene_id ?? "?", provider: a.detail.provider_id ?? "?" })}
            </div>
          </div>
          <div className="vs-actions">
            <GoldButton variant="ghost" disabled={!!busy}
              onClick={() => run("reject", () => videoStudio.decide(project.id, a.id, false))}>{t("approval.reject")}</GoldButton>
            <GoldButton disabled={!!busy}
              onClick={() => run("approve", () => videoStudio.decide(project.id, a.id, true), t("approval.approved"))}>
              {t("approval.approve")}
            </GoldButton>
          </div>
        </GlassCard>
      ))}

      <div className="vs-tabs" role="tablist">
        {(["timeline", "queue", "versions", "costs"] as Tab[]).map(id => (
          <button key={id} role="tab" type="button" aria-selected={tab === id}
            className={`vs-tab${tab === id ? " vs-tab--active" : ""}`} onClick={() => setTab(id)}>
            {t(`tabs.${id}`)}
          </button>
        ))}
      </div>

      {tab === "timeline" && (
        <Timeline project={project} locked={active || !!busy}
          onRegenerate={id => run(`regen-${id}`, () => videoStudio.regenerate(project.id, id), t("sceneQueued"))}
          onSave={board => run("save", () => videoStudio.saveStoryboard(project.id, board), t("saved"))}
          onUploadVoice={(file, sceneId) => run("voice", () => videoStudio.uploadVoice(project.id, project.storyboard_rev, file, sceneId), t("voice.saved"))}
          onToggleVoice={(sceneId, enabled) => run("voice", () => videoStudio.toggleVoice(project.id, project.storyboard_rev, sceneId, enabled), t("voice.saved"))}
          onDeleteVoice={sceneId => run("voice", () => videoStudio.deleteVoice(project.id, project.storyboard_rev, sceneId), t("voice.deleted"))} />
      )}
      {tab === "queue" && <RenderQueue project={project} />}
      {tab === "versions" && <Versions project={project} />}
      {tab === "costs" && <Costs projectId={project.id} />}
    </div>
  );
}

// ─── Timeline editor ────────────────────────────────────────────────────────

function Timeline({ project, locked, onRegenerate, onSave, onUploadVoice, onToggleVoice, onDeleteVoice }: {
  project: Project; locked: boolean;
  onRegenerate: (sceneId: string) => void; onSave: (board: Storyboard) => Promise<boolean>;
  onUploadVoice: (file: File, sceneId?: string) => Promise<boolean>;
  onToggleVoice: (sceneId: string, enabled: boolean) => Promise<boolean>;
  onDeleteVoice: (sceneId: string) => Promise<boolean>;
}) {
  const { t } = useTranslation("videoStudio");
  const board = project.storyboard;
  const [draft, setDraft] = useState<string | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);
  const editing = draft !== null || !board;
  const editorValue = draft ?? (board ? JSON.stringify(board, null, 2) : "");
  const states = useMemo(() => new Map(project.scenes.map(s => [s.scene_id, s])), [project.scenes]);
  const voiceMap = useMemo(() => new Map((project.voice_recordings ?? []).map(v => [v.scene_id, v])), [project.voice_recordings]);
  const sceneSeconds = (s: Storyboard["scenes"][number]) => voiceMap.get(s.id)?.effective_seconds ?? s.seconds;

  const total = board ? board.scenes.reduce((sum, s) => sum + sceneSeconds(s), 0) : 0;

  const save = async () => {
    try {
      const parsed = JSON.parse(editorValue) as Storyboard;
      setParseError(null);
      if (await onSave(parsed)) setDraft(null);
    } catch (err) {
      setParseError(errorText(err));
    }
  };

  return (
    <div className="vs-timeline-wrap">
      {board ? (
        <div className="vs-timeline" role="list" aria-label={t("tabs.timeline")}>
          {board.scenes.map((s, i) => {
            const st = states.get(s.id);
            return (
              <div key={s.id} role="listitem" className={`vs-scene vs-scene--${st?.status ?? "pending"}`}
                style={{ flexGrow: sceneSeconds(s) / Math.max(total, 1) }}>
                <div className="vs-scene__num">{i + 1}</div>
                <div className="vs-scene__title">{s.title}</div>
                <div className="vs-scene__meta">
                  {sceneSeconds(s)}s · {t(`camera.${s.camera ?? "static"}`, { defaultValue: s.camera ?? "static" })}
                </div>
                <div className="vs-scene__meta">
                  <span className={`vs-pill vs-pill--mode-${s.mode ?? "plate"}`}>{t(`mode.${s.mode ?? "plate"}`)}</span>
                  {typeof st?.qa?.native?.prompt_alignment === "number" &&
                    ` · ${t("alignment", { score: st.qa.native.prompt_alignment.toFixed(2) })}`}
                </div>
                <div className="vs-scene__status">
                  {t(`sceneStatus.${st?.status ?? "pending"}`, { defaultValue: st?.status ?? "pending" })}
                  {st?.provider_id ? ` · ${st.provider_id}` : ""}
                </div>
                {st?.last_error && <div className="vs-scene__error" title={st.last_error}>{st.last_error}</div>}
                <button type="button" className="vs-link" disabled={locked || !st}
                  onClick={() => onRegenerate(s.id)}>{t("regenerate")}</button>
              </div>
            );
          })}
        </div>
      ) : (
        <EmptyState compact title={t("noStoryboard.title")} description={t("noStoryboard.body")} />
      )}

      {board && project.voice_recordings !== undefined && <VoicePanel project={project} locked={locked || editing}
        onUpload={onUploadVoice} onToggle={onToggleVoice} onDelete={onDeleteVoice} />}

      <div className="vs-editor">
        <div className="vs-editor__bar">
          <strong>{t("storyboard")}</strong>
          {!editing
            ? <GoldButton variant="ghost" disabled={locked} onClick={() => setDraft(editorValue)}>{t("edit")}</GoldButton>
            : <GoldButton disabled={locked || !editorValue.trim()} onClick={save}>{t("saveStoryboard")}</GoldButton>}
        </div>
        <p className="vs-hint">{t("storyboardHint")}</p>
        <textarea className="vs-code" dir="ltr" spellCheck={false} rows={editing ? 18 : 8}
          readOnly={!editing} value={editorValue} disabled={locked && editing} onChange={e => setDraft(e.target.value)}
          aria-label={t("storyboard")} />
        {parseError && <div className="vs-alert" role="alert">{t("errors.json")}: {parseError}</div>}
      </div>
    </div>
  );
}

function VoicePanel({ project, locked, onUpload, onToggle, onDelete }: {
  project: Project; locked: boolean;
  onUpload: (file: File, sceneId?: string) => Promise<boolean>;
  onToggle: (sceneId: string, enabled: boolean) => Promise<boolean>;
  onDelete: (sceneId: string) => Promise<boolean>;
}) {
  const { t } = useTranslation("videoStudio");
  const scenes = (project.storyboard?.scenes ?? []).filter(s => s.narration?.trim());
  const library = project.voice_recordings ?? [];
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  if (!scenes.length && !library.length) return null;

  const upload = (file: File | undefined, sceneId?: string) => {
    if (!file) return;
    if (!file.size || file.size > 16 * 1024 * 1024) { setFileError(t("voice.sizeError")); return; }
    setFileError(null);
    void onUpload(file, sceneId);
  };
  const picker = (label: string, sceneId?: string) => <label className="vs-voice-upload">
    <span>{label}</span><input type="file" aria-label={label} disabled={locked}
      accept="audio/wav,audio/mpeg,audio/mp4,audio/ogg,.wav,.mp3,.m4a,.ogg"
      onChange={e => { const file = e.currentTarget.files?.[0]; e.currentTarget.value = ""; upload(file, sceneId); }} />
  </label>;
  const savedActions = (v: VoiceRecording) => <>
    <div className="vs-voice-actions">
      <span className="vs-muted">{(v.duration_ms / 1000).toFixed(1)}s</span>
      <button type="button" className="vs-link" onClick={() => setPreview(p => p === v.scene_id ? null : v.scene_id)}>
        {preview === v.scene_id ? t("voice.closePreview") : t("voice.listen")}</button>
      <button type="button" className="vs-link" disabled={locked} onClick={() => setConfirmDelete(v.scene_id)}>{t("voice.remove")}</button>
    </div>
    {preview === v.scene_id && <VoicePreview key={`${v.scene_id}:${v.updated_at}`} projectId={project.id} sceneId={v.scene_id} />}
    {confirmDelete === v.scene_id && <div className="vs-alert" role="alert">
      {t("voice.removeConfirm")}
      <button type="button" className="vs-link" onClick={() => setConfirmDelete(null)}>{t("cancel")}</button>
      <button type="button" className="vs-link" disabled={locked} onClick={() => void onDelete(v.scene_id).then(ok => {
        if (ok) { setConfirmDelete(null); setPreview(null); }
      })}>{t("voice.confirmRemove")}</button>
    </div>}
  </>;

  return <section className="vs-voice-panel" aria-label={t("voice.title")}>
    <h3>{t("voice.title")}</h3>
    {scenes.length > 0 && <>
      <p className="vs-hint">{t("voice.instructions", { count: scenes.length })}</p>
      {picker(t("voice.episode"))}
      {fileError && <div className="vs-alert" role="alert">{fileError}</div>}
      <ul className="vs-voice-lines">
        {scenes.map(s => {
          const v = library.find(r => r.scene_id === s.id);
          return <li key={s.id}>
            <div className="vs-voice-line-head"><strong>{s.title}</strong>
              <span className="vs-pill">{t(v?.enabled ? "voice.recorded" : "voice.generated")}</span></div>
            <p>{s.narration}</p>
            {v && v.enabled && v.effective_seconds !== null && v.effective_seconds > s.seconds &&
              <p className="vs-muted">{t("voice.extended", { seconds: v.effective_seconds })}</p>}
            {picker(t("voice.line", { title: s.title }), s.id)}
            {v && <>
              {v.can_enable && <button type="button" className="vs-link" disabled={locked}
                onClick={() => void onToggle(s.id, !v.enabled)}>{t(v.enabled ? "voice.useGenerated" : "voice.useSaved")}</button>}
              {savedActions(v)}
            </>}
          </li>;
        })}
      </ul>
    </>}
    {library.some(v => v.effective_seconds === null) && <details>
      <summary>{t("voice.unused")}</summary>
      {library.filter(v => v.effective_seconds === null).map(v => <div key={v.scene_id}><strong>{v.scene_id}</strong>{savedActions(v)}</div>)}
    </details>}
  </section>;
}

function VoicePreview({ projectId, sceneId }: { projectId: string; sceneId: string }) {
  const { t } = useTranslation("videoStudio");
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    let objectUrl: string | null = null;
    videoStudio.blobUrl(`/projects/${projectId}/voices/${encodeURIComponent(sceneId)}/audio`).then(u => {
      if (cancelled) URL.revokeObjectURL(u);
      else { objectUrl = u; setUrl(u); }
    }).catch(err => { if (!cancelled) setError(errorText(err)); });
    return () => { cancelled = true; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [projectId, sceneId]);
  if (error) return <p className="vs-alert" role="alert">{error}</p>;
  // Uploaded audio has no verified transcript. Show the intended script above
  // playback when available rather than inventing a time-coded caption track.
  // eslint-disable-next-line jsx-a11y/media-has-caption
  return url ? <audio controls src={url} aria-label={t("voice.listen")} /> : <p className="vs-muted">{t("loading")}</p>;
}

// ─── Render queue ───────────────────────────────────────────────────────────

function RenderQueue({ project }: { project: Project }) {
  const { t } = useTranslation("videoStudio");
  if (project.jobs.length === 0) return <EmptyState compact title={t("queue.empty")} />;
  return (
    <ul className="vs-jobs">
      {project.jobs.map(j => (
        <li key={j.id} className={`vs-job vs-job--${j.status}`}>
          <div className="vs-job__head">
            <strong>{t(`jobStatus.${j.status}`, { defaultValue: j.status })}</strong>
            <span className="vs-muted">{t(`quality.${j.quality}`)} · {new Date(j.created_at).toLocaleString()}</span>
          </div>
          {j.stage && <div className="vs-muted">{t("stage")}: {t(`stages.${j.stage}`, { defaultValue: j.stage })}</div>}
          {j.error && <div className="vs-scene__error">{j.error}</div>}
          {j.log.length > 0 && (
            <details>
              <summary>{t("queue.log", { count: j.log.length })}</summary>
              <ol className="vs-log">
                {j.log.map((e, i) => (
                  <li key={i}><code>{e.msg}</code>{" "}
                    {typeof e.scene === "string" && <span>{e.scene}</span>}{" "}
                    {typeof e.via === "string" && <span className="vs-muted">({e.via})</span>}
                    {typeof e.error === "string" && <span className="vs-scene__error"> {e.error}</span>}
                  </li>
                ))}
              </ol>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
}

// ─── Versions (player) ──────────────────────────────────────────────────────

function Versions({ project }: { project: Project }) {
  const { t } = useTranslation("videoStudio");
  const [current, setCurrent] = useState<number | null>(null);
  const v = project.versions.find(x => x.version === current) ?? project.versions[0];
  if (!v) return <EmptyState compact title={t("versions.empty")} />;
  return <VersionDisplay key={`${project.id}:${v.version}`} project={project} v={v} onSelect={setCurrent} />;
}

function VersionDisplay({ project, v, onSelect }: { project: Project; v: Version; onSelect: (version: number) => void }) {
  const { t } = useTranslation("videoStudio");
  const [url, setUrl] = useState<string | null>(null);
  const [captionsUrl, setCaptionsUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let revoked: string | null = null;
    let cancelled = false;
    let revokedVtt: string | null = null;
    videoStudio.blobUrl(`/projects/${project.id}/versions/${v.version}/video`)
      .then(u => { if (cancelled) URL.revokeObjectURL(u); else { revoked = u; setUrl(u); } })
      .catch(err => { if (!cancelled) setError(errorText(err)); });
    videoStudio.blobUrl(`/projects/${project.id}/versions/${v.version}/captions.vtt`)
      .then(u => { if (cancelled) URL.revokeObjectURL(u); else { revokedVtt = u; setCaptionsUrl(u); } })
      .catch(() => { /* captions are optional for versions made before they existed */ });
    return () => {
      cancelled = true;
      if (revoked) URL.revokeObjectURL(revoked);
      if (revokedVtt) URL.revokeObjectURL(revokedVtt);
    };
  }, [project.id, v.version]);
  return (
    <div className="vs-versions">
      <div className={`vs-player vs-player--${project.aspect.replace(":", "x")}`}>
        {url ? (
          <video src={url} controls playsInline aria-label={t("versions.player", { version: v.version })}>
            <track kind="captions" src={captionsUrl ?? undefined} srcLang={project.language}
              label={t("versions.captions")} default />
          </video>
        )
          : error ? <div className="vs-alert" role="alert">{error}</div>
            : <div className="vs-muted">{t("loading")}</div>}
      </div>
      <div className="vs-version-list">
        {project.versions.map(x => (
          <button key={x.id} type="button" className={`vs-version${x.version === v.version ? " vs-version--active" : ""}`}
            onClick={() => onSelect(x.version)}>
            <strong>v{x.version}</strong> · {t(`quality.${x.quality}`)} · {x.seconds.toFixed(1)}s ·{" "}
            {(x.bytes / 1e6).toFixed(1)} MB · ${x.cost_usd.toFixed(2)}
          </button>
        ))}
        {url && <a className="vs-link" href={url} download={`${project.title}-v${v.version}.mp4`}>{t("versions.download")}</a>}
      </div>
    </div>
  );
}

// ─── Costs ──────────────────────────────────────────────────────────────────

function Costs({ projectId }: { projectId: string }) {
  const { t } = useTranslation("videoStudio");
  const [data, setData] = useState<CostSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    videoStudio.costs(projectId).then(setData).catch(err => setError(errorText(err)));
  }, [projectId]);
  if (error) return <div className="vs-alert" role="alert">{error}</div>;
  if (!data) return <div className="vs-muted">{t("loading")}</div>;
  return (
    <div>
      <p>{t("costs.summary", { spent: data.spent_usd.toFixed(2), budget: data.budget_usd.toFixed(2) })}</p>
      <table className="vs-table">
        <thead><tr><th>{t("costs.item")}</th><th>{t("costs.provider")}</th><th>{t("costs.count")}</th>
          <th>{t("costs.seconds")}</th><th>{t("costs.cost")}</th></tr></thead>
        <tbody>
          {data.items.map(i => (
            <tr key={`${i.item}-${i.provider_id}`}>
              <td>{t(`costs.items.${i.item}`, { defaultValue: i.item })}</td><td>{i.provider_id}</td>
              <td>{i.n}</td><td>{Number(i.seconds).toFixed(1)}</td><td>${Number(i.cost_usd).toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ─── Character & Scene library ──────────────────────────────────────────────

function LibraryPanel() {
  const { t } = useTranslation("videoStudio");
  const toast = useToast();
  const [assets, setAssets] = useState<Asset[] | null>(null);
  const [kind, setKind] = useState<"character" | "plate">("plate");
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [nativeReady, setNativeReady] = useState(false);
  const [charName, setCharName] = useState("");
  const [charPrompt, setCharPrompt] = useState("");
  const [creating, setCreating] = useState(false);

  const load = useCallback(() => {
    videoStudio.assets().then(setAssets).catch(err => toast(errorText(err), "err"));
  }, [toast]);
  useEffect(load, [load]);
  useEffect(() => {
    videoStudio.providers()
      .then(ps => setNativeReady(ps.some(p => p.id === "flow_native" && p.status === "ready")))
      .catch(() => setNativeReady(false));
  }, []);

  const createCharacter = async () => {
    if (!/^[a-z0-9_-]+$/.test(charName) || charPrompt.trim().length < 12) {
      toast(t("library.characterInvalid"), "err");
      return;
    }
    setCreating(true);
    try {
      await videoStudio.createCharacter(charName, charPrompt.trim());
      setCharName(""); setCharPrompt("");
      toast(t("library.characterCreated"), "ok");
      load();
    } catch (err) {
      toast(errorText(err), "err");
    } finally {
      setCreating(false);
    }
  };

  const upload = async () => {
    if (!file || !/^[a-z0-9_-]+$/.test(name)) { toast(t("library.invalid"), "err"); return; }
    setBusy(true);
    try {
      await videoStudio.uploadAsset(kind, name, file);
      setName(""); setFile(null);
      toast(t("library.added"), "ok");
      load();
    } catch (err) {
      toast(errorText(err), "err");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="vs-library">
      <p className="vs-hint">{t("library.hint")}</p>
      <div className="vs-form__row">
        <label>{t("library.kind")}
          <select value={kind} onChange={e => setKind(e.target.value as "character" | "plate")}>
            <option value="plate">{t("library.plate")}</option>
            <option value="character">{t("library.character")}</option>
          </select>
        </label>
        <label>{t("library.name")}
          <input dir="ltr" value={name} onChange={e => setName(e.target.value.toLowerCase())} placeholder="noor" maxLength={64} />
        </label>
        <label>{t("library.file")}
          <input type="file" accept={kind === "character" ? "image/png" : "image/png,image/jpeg"}
            onChange={e => setFile(e.target.files?.[0] ?? null)} />
        </label>
        <GoldButton disabled={busy || !file || !name} onClick={() => void upload()}>{t("library.upload")}</GoldButton>
      </div>
      {nativeReady && (
        <div className="vs-form__row">
          <label>{t("library.characterName")}
            <input dir="ltr" value={charName} onChange={e => setCharName(e.target.value.toLowerCase())}
              placeholder="noor" maxLength={64} />
          </label>
          <label style={{ flexGrow: 3 }}>{t("library.characterPrompt")}
            <input value={charPrompt} onChange={e => setCharPrompt(e.target.value)} maxLength={600}
              placeholder={t("library.characterPlaceholder")} />
          </label>
          <GoldButton disabled={creating || !charName || charPrompt.trim().length < 12}
            onClick={() => void createCharacter()}>
            {creating ? t("library.characterWorking") : t("library.characterCreate")}
          </GoldButton>
        </div>
      )}
      {assets && assets.length > 0 && (
        <ul className="vs-assets">
          {assets.map(a => (
            <li key={a.id}><strong dir="ltr">{a.name}</strong> · {t(`library.${a.kind}`)} · {(a.bytes / 1024).toFixed(0)} KB</li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ─── Providers ──────────────────────────────────────────────────────────────

function ProvidersPanel() {
  const { t } = useTranslation("videoStudio");
  const [rows, setRows] = useState<ProviderRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { videoStudio.providers().then(setRows).catch(err => setError(errorText(err))); }, []);
  if (error) return <div className="vs-alert" role="alert">{error}</div>;
  if (!rows) return <div className="vs-muted">{t("loading")}</div>;
  return (
    <div>
      <p className="vs-hint">{t("providers.hint")}</p>
      <table className="vs-table">
        <thead><tr><th>{t("providers.name")}</th><th>{t("providers.status")}</th><th>{t("providers.cost")}</th>
          <th>{t("providers.max")}</th><th>{t("providers.hardware")}</th></tr></thead>
        <tbody>
          {rows.map(p => (
            <tr key={p.id}>
              <td>{p.name}</td>
              <td title={p.status_detail}><span className={`vs-pill vs-pill--${p.status}`}>{t(`providers.statuses.${p.status}`)}</span></td>
              <td>{p.cost_per_second_usd == null ? t("providers.unknown") : `$${p.cost_per_second_usd}/s`}</td>
              <td>{p.max_seconds_per_clip == null ? t("providers.unknown") : `${p.max_seconds_per_clip}s`}</td>
              <td>{p.hardware ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
