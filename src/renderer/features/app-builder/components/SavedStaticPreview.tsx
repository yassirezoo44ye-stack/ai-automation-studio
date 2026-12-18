import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiFetch, parseJSON } from "../../../utils/api";
import { canPreviewStaticHtml } from "../services/staticPreview";
import { StaticPreviewFrame } from "./StaticPreviewFrame";

export function SavedStaticPreview({ projectId }: { projectId: string }) {
  const { t } = useTranslation("appBuilder");
  const inFlight = useRef<AbortController | null>(null);
  const [status, setStatus] = useState<"idle" | "loading" | "failed" | "missing">("idle");
  const [html, setHtml] = useState<string | null>(null);
  useEffect(() => () => inFlight.current?.abort(), []);

  async function open() {
    if (inFlight.current) return;
    const ctrl = new AbortController();
    inFlight.current = ctrl;
    setStatus("loading");
    try {
      const path = `/api/projects/${encodeURIComponent(projectId)}/files/index.html`;
      const response = await apiFetch(path, { signal: ctrl.signal, cache: "no-store" });
      if (ctrl.signal.aborted) return;
      if (response.status === 404) { setStatus("missing"); return; }
      if (!response.ok) throw new Error("File unavailable");
      const data = await parseJSON<{ path: string; content: string }>(response, path);
      if (ctrl.signal.aborted) return;
      if (data.path !== "index.html" || data.content === "<binary file>" || !canPreviewStaticHtml(data.content)) {
        setStatus("failed");
        return;
      }
      setHtml(data.content);
      setStatus("idle");
    } catch {
      if (!ctrl.signal.aborted) setStatus("failed");
    } finally {
      if (inFlight.current === ctrl) inFlight.current = null;
    }
  }

  return (
    <section aria-label={t("staticPreview.saved")} style={{ marginBlockStart: 16 }}>
      <button type="button" className="ab-entry-suggestion" style={{ minHeight: 44 }}
        disabled={status === "loading"} onClick={() => html ? setHtml(null) : void open()}>
        {t(html ? "staticPreview.close" : status === "loading" ? "staticPreview.loading" : "staticPreview.saved")}
      </button>
      {status === "missing" && <p role="status">{t("staticPreview.missing")}</p>}
      {status === "failed" && <p role="alert">{t("staticPreview.fileFailed")}</p>}
      {html && (
        <>
          <p>{t("staticPreview.savedHint")}</p>
          <div style={{ height: "min(55vh, 480px)", width: "100%", border: "1px solid var(--b1)" }}>
            <StaticPreviewFrame html={html} />
          </div>
        </>
      )}
    </section>
  );
}
