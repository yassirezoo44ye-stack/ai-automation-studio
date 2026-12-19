import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { BarrelButton } from "../../../shared/ui/BarrelButton";
import { apiFetch, parseJSON } from "../../../utils/api";
import { canPreviewStaticHtml } from "../services/staticPreview";
import { StaticPreviewFrame } from "./StaticPreviewFrame";

type Preview = { html: string; durable: boolean; revision?: string };
type Phase = "checking" | "idle" | "loading" | "missing" | "failed";

export function SavedStaticPreview({ projectId, editing, onEdit, children }: {
  projectId: string;
  editing: boolean;
  onEdit: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation("appBuilder");
  const inFlight = useRef<AbortController | null>(null);
  const downloadRequest = useRef<AbortController | null>(null);
  const [downloadStatus, setDownloadStatus] = useState<"idle" | "loading" | "failed" | "changed">("idle");
  const [phase, setPhase] = useState<Phase>("checking");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [visible, setVisible] = useState(false);

  const load = useCallback(async (manual: boolean) => {
    if (inFlight.current) return;
    const ctrl = new AbortController();
    inFlight.current = ctrl;
    setPhase(manual ? "loading" : "checking");
    try {
      const root = `/api/projects/${encodeURIComponent(projectId)}`;
      const options = { signal: ctrl.signal, cache: "no-store" } as const;
      let path = `${root}/static-preview`;
      let response = await apiFetch(path, options);
      if (ctrl.signal.aborted) return;
      const durable = response.status !== 404;
      if (!durable) {
        if (!manual) { setPhase("idle"); return; }
        // A workspace file is not proof of completed delivery. Only check it
        // on request and never fall back after a permission or server error.
        path = `${root}/files/index.html`;
        response = await apiFetch(path, options);
        if (ctrl.signal.aborted) return;
      }
      if (response.status === 404) { setPhase("missing"); return; }
      if (!response.ok) throw new Error("File unavailable");
      const data = await parseJSON<{ path: string; content: string; revision?: string }>(response, path);
      if (ctrl.signal.aborted) return;
      if (data.path !== "index.html" || data.content === "<binary file>" || !canPreviewStaticHtml(data.content)) {
        setPhase("failed");
        return;
      }
      const revision = durable && typeof data.revision === "string" && /^[a-f0-9]{64}$/.test(data.revision)
        ? data.revision : undefined;
      setPreview({ html: data.content, durable, revision });
      setVisible(manual);
      setPhase("idle");
    } catch {
      if (!ctrl.signal.aborted) setPhase("failed");
    } finally {
      if (inFlight.current === ctrl) inFlight.current = null;
    }
  }, [projectId]);

  useEffect(() => {
    let disposed = false;
    queueMicrotask(() => { if (!disposed) void load(false); });
    return () => {
      disposed = true;
      inFlight.current?.abort();
      inFlight.current = null;
      downloadRequest.current?.abort();
      downloadRequest.current = null;
    };
  }, [load]);

  const durable = preview?.durable === true;
  const showEditor = editing || (!durable && phase !== "checking");

  async function downloadSavedCopy() {
    if (!preview?.revision || downloadRequest.current) return;
    const ctrl = new AbortController();
    downloadRequest.current = ctrl;
    setDownloadStatus("loading");
    try {
      const path = `/api/projects/${encodeURIComponent(projectId)}/static-preview/download?revision=${preview.revision}`;
      const response = await apiFetch(path, { cache: "no-store", signal: ctrl.signal });
      if (ctrl.signal.aborted) return;
      if (response.status === 409) { setDownloadStatus("changed"); return; }
      if (!response.ok || response.headers.get("Content-Type") !== "application/zip") {
        throw new Error("Snapshot download unavailable");
      }
      const blob = await response.blob();
      if (ctrl.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `flow-html-${projectId.slice(0, 8)}.zip`;
      document.body.append(link);
      try {
        link.click();
      } finally {
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
      setDownloadStatus("idle");
    } catch {
      if (!ctrl.signal.aborted) setDownloadStatus("failed");
    } finally {
      if (downloadRequest.current === ctrl) downloadRequest.current = null;
    }
  }

  return (
    <>
      <section className="ab-entry-card ab-saved-preview" aria-label={t("staticPreview.resumeTitle")}>
        {durable && !showEditor && <h1>{t("staticPreview.resumeTitle")}</h1>}
        {durable && <p id="saved-project-preview-hint">{t("staticPreview.durableHint")}</p>}
        {phase === "checking" && <p role="status">{t("staticPreview.checking")}</p>}
        <div className="ab-saved-preview-actions">
          {phase !== "checking" && (
            <BarrelButton className={durable ? "ab-entry-primary" : "ab-entry-suggestion"}
              disabled={phase === "loading"} aria-describedby={durable ? "saved-project-preview-hint" : undefined}
              onClick={() => {
                if (preview) {
                  setVisible(!visible);
                  // Re-read a legacy workspace file instead of reopening cached bytes.
                  if (visible && !durable) setPreview(null);
                } else void load(true);
              }}>
              {t(visible ? "staticPreview.close" : phase === "loading" ? "staticPreview.loading"
                : durable ? "staticPreview.resumeAction" : "staticPreview.saved")}
            </BarrelButton>
          )}
          {preview?.revision && (
            <button type="button" className="ab-saved-preview-edit"
              disabled={downloadStatus === "loading"} onClick={() => {
                if (downloadStatus === "changed") {
                  setDownloadStatus("idle");
                  setPreview(null);
                  setVisible(false);
                  void load(false);
                } else void downloadSavedCopy();
              }}>
              {t(downloadStatus === "changed" ? "staticPreview.refreshVersion"
                : downloadStatus === "loading" ? "staticPreview.downloadLoading" : "staticPreview.download")}
            </button>
          )}
          {!showEditor && (
            <button type="button" className="ab-saved-preview-edit" onClick={onEdit}>
              {t("staticPreview.editIdea")}
            </button>
          )}
        </div>
        {downloadStatus === "changed" && <p role="alert">{t("staticPreview.versionChanged")}</p>}
        {downloadStatus === "failed" && <p role="alert">{t("staticPreview.downloadFailed")}</p>}
        {phase === "missing" && <p role="status">{t("staticPreview.missing")}</p>}
        {phase === "failed" && <p role="alert">{t("staticPreview.fileFailed")}</p>}
        {visible && preview && (
          <>
            {!durable && <p>{t("staticPreview.savedHint")}</p>}
            <div className="ab-saved-preview-frame"><StaticPreviewFrame html={preview.html} /></div>
          </>
        )}
      </section>
      {showEditor && children}
    </>
  );
}
