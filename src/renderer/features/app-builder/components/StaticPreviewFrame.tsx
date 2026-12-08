import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

function PreviewAttempt({ html, onRetry }: { html: string; onRetry: () => void }) {
  const { t } = useTranslation("appBuilder");
  const iframe = useRef<HTMLIFrameElement>(null);
  const sent = useRef(false);
  const [status, setStatus] = useState<"loading" | "loaded" | "failed">("loading");

  useEffect(() => {
    const timeout = window.setTimeout(() => setStatus("failed"), 8000);
    function onMessage(event: MessageEvent) {
      if (!sent.current || !iframe.current || event.source !== iframe.current.contentWindow ||
          event.origin !== "null" || event.data?.type !== "flow:static-preview:loaded") return;
      window.clearTimeout(timeout);
      setStatus(current => current === "loading" ? "loaded" : current);
    }
    window.addEventListener("message", onMessage);
    return () => {
      window.clearTimeout(timeout);
      window.removeEventListener("message", onMessage);
    };
  }, []);

  return (
    <div style={{ position: "relative", flex: 1, minHeight: 0, width: "100%", height: "100%" }}>
      {status !== "failed" && (
        <iframe
          ref={iframe}
          src="/flow-static-preview.html"
          title={t("staticPreview.frame")}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          style={{ display: "block", width: "100%", height: "100%", border: 0, visibility: status === "loaded" ? "visible" : "hidden" }}
          onLoad={() => {
            if (sent.current || !iframe.current?.contentWindow) return;
            sent.current = true;
            // The single sandboxed iframe has an opaque origin, so an exact
            // targetOrigin is not available. Send only HTML, never session data.
            iframe.current.contentWindow.postMessage({ type: "flow:static-preview:document", html }, "*");
          }}
        />
      )}
      {status === "loading" && (
        <p role="status" style={{ position: "absolute", inset: "12px auto auto 12px" }}>
          {t("staticPreview.loading")}
        </p>
      )}
      {status === "failed" && (
        <div role="alert" style={{ padding: 16 }}>
          <p>{t("staticPreview.failed")}</p>
          <button type="button" style={{ minHeight: 44 }} onClick={onRetry}>{t("staticPreview.retry")}</button>
        </div>
      )}
    </div>
  );
}

export function StaticPreviewFrame({ html }: { html: string }) {
  const [attempt, setAttempt] = useState(0);
  return <PreviewAttempt key={attempt} html={html} onRetry={() => setAttempt(n => n + 1)} />;
}
