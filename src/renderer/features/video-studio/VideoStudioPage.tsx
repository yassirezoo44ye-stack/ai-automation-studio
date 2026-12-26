import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { APIError, apiFetch, apiJSON } from "../../shared/utils/api";
import { useOrg } from "../../contexts/OrgContext";
import { ActingEngine } from "./ActingEngine";
import { LOOKS, PLACES } from "./types";
import type { Capabilities, Character, Mode, Project, ProjectSummary, Quality, Scene, Story } from "./types";
import "./video-studio.css";

const BASE = "/api/cinema";
const MODES: Mode[] = ["video", "cinematic", "anime", "action", "series", "product_ad", "shorts"];
const CAMERAS = ["static", "pan", "tilt", "zoom", "dolly", "tracking", "orbit", "close_up", "wide"];
const LIGHTS = ["dawn", "day", "golden", "dusk", "night", "studio"];
const BUSY = new Set(["queued", "running"]);
type Tab = "story" | "characters" | "timeline" | "render" | "lab";

export function VideoStudioPage() {
  const orgId = useOrg({ optional: true })?.currentOrg?.id ?? null;
  return <VideoStudio key={orgId ?? "no-org"} orgId={orgId} />;
}

export function VideoStudio({ orgId }: { orgId: string | null }) {
  const { t } = useTranslation("videoStudio");
  const headers = useMemo(() => (orgId ? { "X-Organization-Id": orgId } : {}), [orgId]) as Record<string, string>;
  const [mode, setMode] = useState<Mode>("cinematic");
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [library, setLibrary] = useState<Character[]>([]);
  const [stories, setStories] = useState<Story[]>([]);
  const [tab, setTab] = useState<Tab>("story");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const call = useCallback(async <T,>(path: string, init?: RequestInit): Promise<T> => {
    return apiJSON<T>(`${BASE}${path}`, {
      ...init, headers: { ...headers, ...(init?.body ? { "Content-Type": "application/json" } : {}) },
    });
  }, [headers]);

  const pictures = useMemo(() => ({
    load: async (projectId: string, id: string) => {
      const res = await apiFetch(`${BASE}/projects/${projectId}/pictures/${id}`, { headers });
      if (!res.ok) throw new Error(String(res.status));
      return URL.createObjectURL(await res.blob());
    },
    add: async (projectId: string, sceneId: string, file: File) => {
      const res = await apiFetch(`${BASE}/projects/${projectId}/scenes/${sceneId}/pictures`, {
        method: "POST", headers: { ...headers, "Content-Type": file.type || "application/octet-stream" }, body: file,
      });
      if (!res.ok) throw new Error(String(res.status));
    },
    remove: async (projectId: string, sceneId: string, id: string) => {
      const res = await apiFetch(`${BASE}/projects/${projectId}/scenes/${sceneId}/pictures/${id}`, { method: "DELETE", headers });
      if (!res.ok) throw new Error(String(res.status));
    },
  }), [headers]);

  const fail = useCallback((cause: unknown) => {
    const code = cause instanceof APIError ? cause.details.status : null;
    setError(t(code === 409 ? "errors.conflict" : code === 402 ? "errors.approval" : code === 403 ? "errors.notAllowed" : code === 503 ? "errors.unavailable" : code === 404 ? "errors.missing" : "errors.failed"));
  }, [t]);

  const refreshList = useCallback(async () => {
    if (!orgId) return;
    try { setProjects(await call<ProjectSummary[]>("/projects")); } catch (e) { fail(e); }
  }, [orgId, call, fail]);

  useEffect(() => {
    if (!orgId) return;
    call<ProjectSummary[]>("/projects").then(setProjects).catch(fail);
    call<Capabilities>("/capabilities").then(setCaps).catch(() => undefined);
    call<Character[]>("/characters").then(setLibrary).catch(() => undefined);
    call<Story[]>("/stories").then(setStories).catch(() => undefined);
  }, [orgId, call, fail]);

  const open = useCallback(async (id: string) => {
    setError("");
    try { setProject(await call<Project>(`/projects/${id}`)); } catch (e) { fail(e); }
  }, [call, fail]);

  // Poll while the render queue works on this project.
  const polling = project && (BUSY.has(project.status) || (project.queue && BUSY.has(project.queue.status)));
  useEffect(() => {
    if (!polling || !project) return;
    const id = window.setInterval(() => { void open(project.id); }, 3000);
    return () => window.clearInterval(id);
  }, [polling, project, open]);

  async function act(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError("");
    try { await fn(); } catch (e) { fail(e); } finally { setBusy(false); }
  }

  const saveLook = (p: Project, look: string, place: string) => void act(async () => {
    setProject(await call<Project>(`/projects/${p.id}/look`, { method: "PUT", body: JSON.stringify({ look, place }) }));
  });

  if (!orgId) return <div className="vs-empty">{t("noOrg")}</div>;

  return (
    <div className="vs" dir="auto">
      <header className="vs-head">
        <div>
          <h1>{t("title")}</h1>
          <p>{t("subtitle")}</p>
        </div>
        <nav className="vs-modes" aria-label={t("studios")}>
          {MODES.map(m => (
            <button key={m} type="button" aria-pressed={mode === m} onClick={() => setMode(m)}>{t(`modes.${m}`)}</button>
          ))}
        </nav>
      </header>
      {error && <p role="alert" className="vs-error">{error}</p>}
      <div className="vs-body">
        <aside className="vs-side">
          <NewProject mode={mode} projects={projects} library={library} busy={busy} onCreate={body => act(async () => {
            const p = await call<Project>("/projects", { method: "POST", body: JSON.stringify(body) });
            setProject(p); setTab("story"); await refreshList();
          })} />
          {stories.length > 0 && (
            <details className="vs-stories" open={projects.length < 2}>
              <summary>{t("stories.title")}</summary>
              <p className="vs-muted">{t("stories.what")}</p>
              <ul className="vs-list">
                {stories.map(s => (
                  <li key={s.id}>
                    <button type="button" disabled={busy} onClick={() => void act(async () => {
                      const p = await call<Project>(`/stories/${s.id}/projects`, { method: "POST" });
                      setProject(p); setTab("story"); await refreshList();
                    })}>
                      <strong>{s.title}</strong>
                      <span>{s.logline}</span>
                      <span>{t(`stories.genres.${s.genre}`)} · {t("stories.length", { characters: s.characters, scenes: s.scenes, seconds: s.seconds })}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </details>
          )}
          <h2>{t("projects")}</h2>
          {projects.length === 0 ? <p className="vs-muted">{t("noProjects")}</p> : (
            <ul className="vs-list">
              {projects.map(p => (
                <li key={p.id}>
                  <button type="button" aria-current={project?.id === p.id} onClick={() => void open(p.id)}>
                    <strong>{p.title || t("untitled")}</strong>
                    <span>{t(`modes.${p.mode}`)} · {p.duration}s · {t(`status.${p.status}`, { defaultValue: p.status })}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>
        <main className="vs-main">
          {!project ? <p className="vs-muted">{t("pick")}</p> : (
            <>
              <div className="vs-project-head">
                <h2>{project.title}</h2>
                <span className={`vs-badge vs-badge--${project.status}`}>{t(`status.${project.status}`, { defaultValue: project.status })}</span>
                {project.series && project.series.episode > 1 && <span className="vs-badge">{t("episode", { n: project.series.episode })}</span>}
              </div>
              <div className="vs-tabs" role="tablist">
                {(["story", "characters", "timeline", "render", "lab"] as Tab[]).map(k => (
                  <button key={k} role="tab" type="button" aria-selected={tab === k} onClick={() => setTab(k)}>{t(`tabs.${k}`)}</button>
                ))}
              </div>
              {project.script?.ai_failed && <p role="status" className="vs-error">{t("aiWriterFailed")}</p>}
              {project.problem?.code === "low_memory" && !polling && (
                <p role="alert" className="vs-error">
                  {t(project.problem.quality === "enhanced" ? "lowMemoryEnhanced" : project.problem.quality === "preview" ? "lowMemoryPreview" : "lowMemoryFinal", { free: project.problem.free_gb, need: project.problem.need_gb })}
                </p>
              )}
              {project.problem?.code === "acting" && !polling && <p role="alert" className="vs-error">{project.problem.message}</p>}
              {tab === "story" && project.mode === "action" && <p className="vs-muted">{t("actionHint")}</p>}
              {tab === "story" && (
                <fieldset className="vs-look" disabled={busy || !!polling}>
                  <legend>{t("look.title")}</legend>
                  <label>{t("look.style")}
                    <select value={project.look ?? "flat"} onChange={e => saveLook(project, e.target.value, project.place ?? "")}>
                      {LOOKS.map(k => <option key={k} value={k}>{t(`look.styles.${k}`)}</option>)}
                    </select>
                  </label>
                  <label>{t("look.place")}
                    <select value={project.place ?? ""} onChange={e => saveLook(project, project.look ?? "flat", e.target.value)}>
                      {PLACES.map(k => <option key={k} value={k}>{t(`look.places.${k || "auto"}`)}</option>)}
                    </select>
                  </label>
                  <p className="vs-muted">{t("look.hint")}</p>
                </fieldset>
              )}
              {tab === "story" && <SceneLibrary project={project} busy={busy || !!polling} loadPicture={pictures.load}
                onAddPictures={(id, files) => act(async () => {
                  try { for (const file of files) await pictures.add(project.id, id, file); }
                  catch { setError(t("pictureFailed")); }
                  setProject(await call<Project>(`/projects/${project.id}`));
                })}
                onRemovePicture={(id, picture) => act(async () => { await pictures.remove(project.id, id, picture); await open(project.id); })}
                onSave={(id, patch) => act(async () => {
                await call(`/projects/${project.id}/scenes/${id}`, { method: "PATCH", body: JSON.stringify(patch) });
                await open(project.id);
              })} onRegenerate={id => act(async () => {
                await call(`/projects/${project.id}/scenes/${id}/regenerate`, { method: "POST", body: JSON.stringify({ quality: "preview" }) });
                await open(project.id); setTab("render");
              })} />}
              {tab === "characters" && <CharacterLibrary characters={project.characters} orgHeaders={headers} busy={busy || !!polling} onVoice={(id, voiceId) => act(async () => {
                await call(`/projects/${project.id}/characters/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ voice_id: voiceId }) });
                await open(project.id);
              })} onSave={c => act(async () => {
                const saved = await call<Character>("/characters", { method: "POST", body: JSON.stringify(c) });
                setLibrary(prev => [saved, ...prev]);
              })} />}
              {tab === "timeline" && <Timeline scenes={project.scenes} />}
              {tab === "render" && caps?.acting?.allowed && (
                <ActingEngine key={project.id} project={project} acting={caps.acting} busy={busy || !!polling} call={call}
                  onProject={setProject} act={act} />
              )}
              {tab === "render" && <RenderQueue project={project} tooHeavy={caps?.too_heavy ?? []} orgHeaders={headers} busy={busy || !!polling}
                onRender={(q: Quality) => act(async () => {
                  await call(`/projects/${project.id}/render`, { method: "POST", body: JSON.stringify({ quality: q }) });
                  await open(project.id);
                })}
                onCancel={() => act(async () => { await call(`/projects/${project.id}/cancel`, { method: "POST" }); await open(project.id); })} />}
              {tab === "lab" && <ModelLab caps={caps} />}
            </>
          )}
        </main>
      </div>
    </div>
  );
}

function NewProject({ mode, projects, library, busy, onCreate }: {
  mode: Mode; projects: ProjectSummary[]; library: Character[]; busy: boolean;
  onCreate: (body: Record<string, unknown>) => void;
}) {
  const { t } = useTranslation("videoStudio");
  const [idea, setIdea] = useState("");
  const [duration, setDuration] = useState(30);
  const [scenes, setScenes] = useState(5);
  const [aiWriter, setAiWriter] = useState(true);
  const [continueFrom, setContinueFrom] = useState("");
  const [cast, setCast] = useState<string[]>([]);
  return (
    <form className="vs-new" onSubmit={e => {
      e.preventDefault();
      if (idea.trim().length < 3) return;
      onCreate({
        idea: idea.trim(), mode, duration, scenes, use_ai_writer: aiWriter,
        ...(mode === "series" && continueFrom ? { continue_from: continueFrom } : {}),
        ...(cast.length ? { library_characters: cast } : {}),
      });
    }}>
      <label>{t("idea")}
        <textarea value={idea} maxLength={600} rows={3} onChange={e => setIdea(e.target.value)} placeholder={t("ideaHint")} />
      </label>
      <div className="vs-row">
        <label>{t("duration")}<input type="number" min={6} max={300} value={duration} onChange={e => setDuration(Number(e.target.value))} /></label>
        <label>{t("sceneCount")}<input type="number" min={1} max={12} value={scenes} onChange={e => setScenes(Number(e.target.value))} /></label>
      </div>
      {mode === "series" && (
        <label>{t("continueFrom")}
          <select value={continueFrom} onChange={e => setContinueFrom(e.target.value)}>
            <option value="">{t("newSeries")}</option>
            {projects.map(p => <option key={p.id} value={p.id}>{p.title}</option>)}
          </select>
        </label>
      )}
      {library.length > 0 && (
        <fieldset className="vs-cast"><legend>{t("castFromLibrary")}</legend>
          {library.map(c => (
            <label key={c.library_id}><input type="checkbox" checked={cast.includes(c.library_id!)} onChange={e =>
              setCast(prev => e.target.checked ? [...prev, c.library_id!].slice(0, 6) : prev.filter(x => x !== c.library_id))} /> {c.name}</label>
          ))}
        </fieldset>
      )}
      <label className="vs-check"><input type="checkbox" checked={aiWriter} onChange={e => setAiWriter(e.target.checked)} /> {t("aiWriter")}</label>
      <button type="submit" className="vs-primary" disabled={busy || idea.trim().length < 3}>{t("create")}</button>
    </form>
  );
}

interface PictureActions {
  loadPicture: (projectId: string, id: string) => Promise<string>;
  onAddPictures: (sceneId: string, files: File[]) => void;
  onRemovePicture: (sceneId: string, id: string) => void;
}

function SceneLibrary({ project, busy, loadPicture, onAddPictures, onRemovePicture, onSave, onRegenerate }: PictureActions & {
  project: Project; busy: boolean; onSave: (id: string, patch: Partial<Scene>) => void; onRegenerate: (id: string) => void;
}) {
  const names = Object.fromEntries(project.characters.map(c => [c.id, c.name]));
  return (
    <ol className="vs-scenes">
      {project.scenes.map(s => <SceneCard key={`${s.id}-${s.version}`} scene={s} names={names} busy={busy}
        onSave={patch => onSave(s.id, patch)} onRegenerate={() => onRegenerate(s.id)}>
        <ScenePictures ids={s.pictures ?? []} busy={busy} load={id => loadPicture(project.id, id)}
          onAdd={files => onAddPictures(s.id, files)} onRemove={id => onRemovePicture(s.id, id)} />
      </SceneCard>)}
    </ol>
  );
}

const MAX_PICTURES = 4;

function ScenePictures({ ids, busy, load, onAdd, onRemove }: {
  ids: string[]; busy: boolean; load: (id: string) => Promise<string>;
  onAdd: (files: File[]) => void; onRemove: (id: string) => void;
}) {
  const { t } = useTranslation("videoStudio");
  const room = MAX_PICTURES - ids.length;
  return (
    <div className="vs-pictures">
      {ids.map((id, i) => <Picture key={id} n={i + 1} busy={busy} load={() => load(id)} onRemove={() => onRemove(id)} />)}
      {room > 0 && (
        <label className="vs-picture-add">{t("addPictures", { count: room })}
          <input type="file" accept="image/jpeg,image/png,image/webp" multiple disabled={busy} onChange={e => {
            const files = Array.from(e.target.files ?? []).slice(0, room);
            e.target.value = "";
            if (files.length) onAdd(files);
          }} />
        </label>
      )}
    </div>
  );
}

function Picture({ n, busy, load, onRemove }: { n: number; busy: boolean; load: () => Promise<string>; onRemove: () => void }) {
  const { t } = useTranslation("videoStudio");
  const [url, setUrl] = useState("");
  const loader = useRef(load);
  useEffect(() => {
    let live = true, made = "";
    loader.current().then(u => { made = u; if (live) setUrl(u); else URL.revokeObjectURL(u); }).catch(() => undefined);
    return () => { live = false; if (made) URL.revokeObjectURL(made); };
  }, []);
  return (
    <figure className="vs-picture">
      {url ? <img src={url} alt={t("pictureN", { n })} /> : <span className="vs-muted">{n}</span>}
      <button type="button" disabled={busy} onClick={onRemove} aria-label={t("removePicture", { n })}>×</button>
    </figure>
  );
}

function SceneCard({ scene, names, busy, onSave, onRegenerate, children }: {
  scene: Scene; names: Record<string, string>; busy: boolean; onSave: (p: Partial<Scene>) => void;
  onRegenerate: () => void; children?: ReactNode;
}) {
  const { t } = useTranslation("videoStudio");
  const [narration, setNarration] = useState(scene.narration);
  const [acting, setActing] = useState(scene.acting ?? "");
  const [camera, setCamera] = useState(scene.camera);
  const [lighting, setLighting] = useState(scene.lighting);
  const [dialogue, setDialogue] = useState(scene.dialogue);
  const linesChanged = dialogue.some((d, i) => d.line !== scene.dialogue[i]?.line);
  const dirty = narration !== scene.narration || acting !== (scene.acting ?? "") || linesChanged || camera !== scene.camera || lighting !== scene.lighting;
  return (
    <li className="vs-scene">
      <div className="vs-scene-head">
        <strong>{scene.index + 1}. {scene.title}</strong>
        <span className="vs-muted">{t(`beats.${scene.beat}`, { defaultValue: scene.beat })} · {scene.duration.toFixed(1)}s · v{scene.version}</span>
        <span className={`vs-badge vs-badge--${scene.status}`}>{t(`status.${scene.status}`, { defaultValue: scene.status })}</span>
      </div>
      <p className="vs-muted">{scene.characters.map(id => names[id]).filter(Boolean).join("، ")}</p>
      {children}
      <label>{t("narration")}<textarea rows={2} maxLength={220} value={narration} onChange={e => setNarration(e.target.value)} /></label>
      {dialogue.map((d, i) => (
        <label key={i}>{t("lineOf", { name: d.character })}
          <textarea rows={2} maxLength={140} value={d.line}
            onChange={e => setDialogue(prev => prev.map((x, k) => (k === i ? { ...x, line: e.target.value } : x)))} />
        </label>
      ))}
      <label>{t("acting.direction")}<textarea rows={3} maxLength={700} value={acting} dir="auto" onChange={e => setActing(e.target.value)} /></label>
      <div className="vs-row">
        <label>{t("camera")}<select value={camera} onChange={e => setCamera(e.target.value)}>
          {CAMERAS.map(c => <option key={c} value={c}>{t(`cameras.${c}`)}</option>)}</select></label>
        <label>{t("lighting")}<select value={lighting} onChange={e => setLighting(e.target.value)}>
          {LIGHTS.map(l => <option key={l} value={l}>{t(`lights.${l}`)}</option>)}</select></label>
      </div>
      {scene.qa && !scene.qa.passed && <p role="status" className="vs-error">{scene.qa.issues.join(" · ")}</p>}
      {scene.qa?.warnings?.some(w => w.includes("may be cut")) && <p role="status" className="vs-error">{t("speechCut")}</p>}
      <div className="vs-actions">
        <button type="button" disabled={busy || !dirty} onClick={() => onSave({ narration, ...(acting !== (scene.acting ?? "") ? { acting } : {}), camera, lighting, ...(linesChanged ? { dialogue } : {}) })}>{t("saveScene")}</button>
        <button type="button" disabled={busy} onClick={onRegenerate}>{t("regenerate")}</button>
      </div>
    </li>
  );
}

const VOICES: Record<string, string> = {
  "woman-1": "ar+f3:p45:s160", "woman-2": "ar+f2:p25:s150", "woman-3": "ar+f5:p70:s170",
  "man-1": "ar+m3:p50:s162", "man-2": "ar+m7:p15:s148", "man-3": "ar+m4:p85:s170",
  girl: "ar+f2:p99:s170", boy: "ar+f4:p75:s176", "elder-woman": "ar+f1:p20:s136", "elder-man": "ar+m8:p35:s136",
  robot: "ar+m5:p5:s150",
};

function CharacterLibrary({ characters, orgHeaders, busy, onVoice, onSave }: {
  characters: Character[]; orgHeaders: Record<string, string>; busy: boolean;
  onVoice: (id: string, voiceId: string) => void; onSave: (c: Character) => void;
}) {
  const { t } = useTranslation("videoStudio");
  const [failed, setFailed] = useState(false);
  async function listen(voiceId: string) {
    setFailed(false);
    try {
      const res = await apiFetch(`${BASE}/voices/${voiceId}/sample`, { headers: orgHeaders });
      if (!res.ok) throw new Error(String(res.status));
      const url = URL.createObjectURL(await res.blob());
      const audio = new Audio(url);
      audio.onended = () => URL.revokeObjectURL(url);
      await audio.play();
    } catch { setFailed(true); }
  }
  return (
    <>
    {failed && <p role="alert" className="vs-error">{t("voiceFailed")}</p>}
    <ul className="vs-chars">
      {characters.map(c => {
        const voiceId = Object.keys(VOICES).find(k => VOICES[k] === c.voice) ?? "";
        return (
        <li key={c.id} className="vs-char">
          <div className="vs-swatches" aria-hidden="true">{c.palette.map(p => <span key={p} style={{ background: p }} />)}</div>
          <strong>{c.name}</strong> <span className="vs-muted">{c.role}</span>
          <p>{c.appearance}</p>
          <p className="vs-muted">{c.outfit}</p>
          <label>{t("voice")}
            <select value={voiceId} disabled={busy} onChange={e => onVoice(c.id, e.target.value)}>
              {!voiceId && <option value="" disabled>{t("oldVoice")}</option>}
              {Object.keys(VOICES).map(k => <option key={k} value={k}>{t(`voices.${k}`)}</option>)}
            </select>
          </label>
          <button type="button" disabled={!voiceId} onClick={() => void listen(voiceId)}>{t("listen")}</button>
          <button type="button" onClick={() => onSave(c)}>{t("saveToLibrary")}</button>
        </li>
        );
      })}
    </ul>
    </>
  );
}

function Timeline({ scenes }: { scenes: Scene[] }) {
  const { t } = useTranslation("videoStudio");
  const total = scenes.reduce((a, s) => a + s.duration, 0) || 1;
  return (
    <div className="vs-timeline" role="list" aria-label={t("tabs.timeline")}>
      {scenes.map(s => (
        <div key={s.id} role="listitem" className={`vs-clip vs-clip--${s.status}`} style={{ flexGrow: s.duration / total }}
             title={`${s.title} · ${s.duration.toFixed(1)}s`}>
          <span>{s.index + 1}. {s.title}</span>
          <small>{t(`cameras.${s.camera}`)} · {t(`lights.${s.lighting}`)} → {s.transition}</small>
        </div>
      ))}
    </div>
  );
}

function RenderQueue({ project, tooHeavy, orgHeaders, busy, onRender, onCancel }: {
  project: Project; tooHeavy: Quality[]; orgHeaders: Record<string, string>; busy: boolean;
  onRender: (q: Quality) => void; onCancel: () => void;
}) {
  const { t } = useTranslation("videoStudio");
  const [url, setUrl] = useState<string | null>(null);
  const urlRef = useRef<string | null>(null);
  useEffect(() => () => { if (urlRef.current) URL.revokeObjectURL(urlRef.current); }, []);
  const running = BUSY.has(project.status);
  const last = project.versions[project.versions.length - 1];
  async function play(n: number) {
    const res = await apiFetch(`${BASE}/projects/${project.id}/versions/${n}/video`, { headers: orgHeaders });
    if (!res.ok) return;
    const next = URL.createObjectURL(await res.blob());
    if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    urlRef.current = next; setUrl(next);
  }
  return (
    <section className="vs-render">
      <p className="vs-cost">{t("cost", { usd: (project.cost.estimated_usd ?? 0).toFixed(2) })}</p>
      <div className="vs-actions">
        <button type="button" className="vs-primary" disabled={busy} onClick={() => onRender("preview")}>{t("renderPreview")}</button>
        <button type="button" disabled={busy} onClick={() => onRender("final")}>{t("renderFinal")}</button>
        {!tooHeavy.includes("enhanced") && <button type="button" disabled={busy} onClick={() => onRender("enhanced")}>{t("renderEnhanced")}</button>}
        {running && <button type="button" onClick={onCancel}>{t("cancel")}</button>}
      </div>
      <p className="vs-muted">{t("finalTakesLonger")}</p>
      {project.queue && <p role="status">{t("queue", { status: t(`status.${project.queue.status}`, { defaultValue: project.queue.status }), position: project.queue.position ?? "-" })}</p>}
      <ol className="vs-stages">
        {Object.entries(project.stages).map(([k, v]) => (
          <li key={k} className={`vs-stage vs-stage--${v.status}`}>{t(`stages.${k}`)}</li>
        ))}
      </ol>
      {last && (
        <div className="vs-versions">
          <h3>{t("versions")}</h3>
          <ul>{project.versions.map(v => (
            <li key={v.n}>
              <button type="button" disabled={v.stored === false} onClick={() => void play(v.n)}>
                {t("version", { n: v.n, quality: t(`quality.${v.quality}`), seconds: v.duration.toFixed(1) })}
              </button>
              {!v.passed && <span className="vs-error"> {t("qaFailed")}</span>}
            </li>
          ))}</ul>
          {project.metrics?.total_seconds !== undefined && (
            <p className="vs-muted">{t("metrics", { seconds: project.metrics.total_seconds, mb: project.metrics.peak_rss_mb, engine: project.metrics.generator })}</p>
          )}
          {project.stages.voice?.backend === "piper" && <p className="vs-muted">{t("voiceCredit")}</p>}
          {project.stages.voice?.backend === "espeak-ng" && <p className="vs-error">{t("voiceUnclear")}</p>}
          {/* Captions are burned into the picture by the composer, so there is no separate track. */}
          {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
          {url && <video src={url} controls playsInline className="vs-video" aria-label={t("player")} />}
        </div>
      )}
      <details><summary>{t("log")}</summary>
        <ul className="vs-log">{project.events.slice().reverse().map((e, i) => <li key={i}><time>{e.at.slice(11, 19)}</time> {e.msg}</li>)}</ul>
      </details>
    </section>
  );
}

function ModelLab({ caps }: { caps: Capabilities | null }) {
  const { t } = useTranslation("videoStudio");
  if (!caps) return <p className="vs-muted">{t("loading")}</p>;
  const host = caps.model_lab.host;
  return (
    <section className="vs-lab">
      <p>{t("host", { cpu: host.cpu_count, ram: host.ram_available_gb, gpu: host.gpus.length ? `${host.gpus[0].name} (${host.gpu_vram_gb} GB)` : t("noGpu") })}</p>
      <div className="vs-table-wrap">
        <table>
          <thead><tr><th>{t("model")}</th><th>{t("task")}</th><th>{t("licence")}</th><th>{t("state")}</th></tr></thead>
          <tbody>{caps.model_lab.models.map(m => (
            <tr key={m.id}>
              <td>{m.name}{m.adopted && <span className="vs-badge">{t("adopted")}</span>}</td>
              <td>{m.task}</td>
              <td>{m.license} ({t(`commercial.${m.commercial_use}`)})</td>
              <td>{m.runnable ? t("runnable") : <span className="vs-muted">{m.reasons.join(" · ")}</span>}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      <details><summary>{t("paidProviders")}</summary>
        <p className="vs-muted">{t("paidNote")}</p>
        <ul>{caps.commercial_providers.map(p => <li key={p.id}>{p.name}: {p.status}</li>)}</ul>
      </details>
    </section>
  );
}
