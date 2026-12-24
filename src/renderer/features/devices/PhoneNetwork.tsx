import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { probeFlowNetwork, type FlowNetworkResult } from "./flowNetworkProbe";

const button = { padding: "9px 12px", background: "var(--bg-input)", border: "1px solid var(--b1)", color: "var(--t1)", borderRadius: 8, cursor: "pointer" };

export function PhoneNetwork() {
  const { t } = useTranslation("devices");
  const [result, setResult] = useState<FlowNetworkResult | null>(null);
  const [pending, setPending] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => { const old = active.current; active.current = null; old?.abort(); }, []);

  async function check() {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setPending(true);
    setResult(null);
    const base = new URL(import.meta.env.BASE_URL, window.location.origin).href;
    const output = await probeFlowNetwork(base, controller);
    if (active.current !== controller) return;
    active.current = null;
    setResult(output);
    setPending(false);
  }

  return <details style={{ borderTop: "1px solid var(--b1)", paddingTop: 12 }}>
    <summary style={{ cursor: "pointer", color: "var(--t1)", fontWeight: 600 }}>{t("phoneNetwork.title")}</summary>
    <div style={{ display: "grid", gap: 10, marginTop: 10, fontSize: 13 }}>
      <p style={{ margin: 0 }}>{t("phoneNetwork.browserHelp")}</p>
      <button type="button" disabled={pending} onClick={() => { void check(); }} style={{ ...button, width: "fit-content" }}>
        {pending ? t("phoneNetwork.checking") : t("phoneNetwork.check")}
      </button>
      {result && <p role={result.status === "reachable" ? "status" : "alert"} style={{ margin: 0 }}>
        {result.status === "reachable" ? t("phoneNetwork.reachable", { ms: result.elapsedMs }) : t(`phoneNetwork.${result.reason}`)}
      </p>}
      <p style={{ margin: 0 }}>{t("phoneNetwork.limit")}</p>
      <details>
        <summary style={{ cursor: "pointer" }}>{t("phoneNetwork.share")}</summary>
        <p>{t("phoneNetwork.hotspot")}</p>
        <p>{t("phoneNetwork.usbWarning")}</p>
        <a href="https://github.com/Genymobile/gnirehtet/releases/tag/v2.5.1" target="_blank" rel="noreferrer" style={{ color: "var(--accent)" }}>
          {t("phoneNetwork.officialRelease")}
        </a>
      </details>
    </div>
  </details>;
}
