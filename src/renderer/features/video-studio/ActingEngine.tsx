import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { Capabilities, Estimate, Project } from "./types";

type Call = <T>(path: string, init?: RequestInit) => Promise<T>;

/** Chooses between Flow's free engines and paid real acting; nothing is bought without the amount being approved. */
export function ActingEngine({ project, acting, busy, call, onProject, act }: {
  project: Project; acting: NonNullable<Capabilities["acting"]>; busy: boolean; call: Call;
  onProject: (p: Project) => void; act: (fn: () => Promise<void>) => Promise<void>;
}) {
  const { t } = useTranslation("videoStudio");
  const on = project.provider === "acting";
  const [actor, setActor] = useState(project.actor?.key ?? acting.actors[0]?.id ?? "");
  const [voice, setVoice] = useState<"actor" | "flow">(project.actor?.voice ?? "actor");
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const versions = project.scenes.map(s => s.version).join();
  useEffect(() => {
    if (!on) return;
    let live = true;
    call<Estimate>(`/projects/${project.id}/estimate`, { method: "POST" })
      .then(e => { if (live) setEstimate(e); }).catch(() => { if (live) setEstimate(null); });
    return () => { live = false; };
  }, [on, project.id, project.status, versions, call]);

  const choose = (engine: "flow" | "acting") => act(async () => {
    const res = await call<{ project: Project; estimate: Estimate }>(`/projects/${project.id}/engine`, {
      method: "PUT", body: JSON.stringify({ engine, actor, voice }),
    });
    setEstimate(res.estimate); onProject(res.project);
  });
  const buy = () => act(async () => {
    if (!estimate?.usd) return;
    await call(`/projects/${project.id}/approvals`, {
      method: "POST", body: JSON.stringify({ provider: "acting", usd: estimate.usd, confirm: true }),
    });
    await call(`/projects/${project.id}/render`, { method: "POST", body: JSON.stringify({ quality: "preview" }) });
    onProject(await call<Project>(`/projects/${project.id}`));
  });

  const changed = !on || actor !== project.actor?.key || voice !== project.actor?.voice;
  const bare = project.scenes.filter(s => !s.pictures?.length).length;
  return (
    <section className="vs-acting" aria-labelledby="vs-acting-title">
      <h3 id="vs-acting-title">{t("acting.title")}</h3>
      <p className="vs-muted">{t("acting.what")}</p>
      {!acting.configured ? <p role="status">{t("acting.notConnected")}</p> : (
        <>
          <div className="vs-row">
            <label>{t("acting.actor")}<select value={actor} disabled={busy} onChange={e => setActor(e.target.value)}>
              {acting.actors.map(a => <option key={a.id} value={a.id}>{t("acting.actorOption", { name: a.name, seconds: a.max_seconds })}</option>)}</select></label>
            <label>{t("acting.voice")}<select value={voice} disabled={busy} onChange={e => setVoice(e.target.value as "actor" | "flow")}>
              <option value="actor">{t("acting.voiceActor")}</option>
              <option value="flow">{t("acting.voiceFlow")}</option></select></label>
          </div>
          <div className="vs-actions">
            {changed && <button type="button" disabled={busy} onClick={() => void choose("acting")}>{t("acting.showPrice")}</button>}
            {on && <button type="button" disabled={busy} onClick={() => void choose("flow")}>{t("acting.backToFree")}</button>}
          </div>
          {on && !changed && estimate && (estimate.needs_approval && estimate.usd ? (
            <>
              {bare > 0 && <p className="vs-muted">{t("acting.noPicture", { count: bare })}</p>}
              <button type="button" className="vs-primary" disabled={busy} onClick={() => void buy()}>
                {t("acting.buy", { usd: estimate.usd.toFixed(2), clips: estimate.clips })}
              </button>
            </>
          ) : <p role="status">{t("acting.paid")}</p>)}
        </>
      )}
    </section>
  );
}
