import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useAppContext } from "../../contexts/app";
import { handOffToAssistant, peekAssistantHandoff } from "../../shared/utils/assistantHandoff";
import { PHONE_AI_SKILLS } from "./phoneSkillPrompts";
import { PhoneNetwork } from "./PhoneNetwork";

const panel = { background: "var(--bg-elevated)", border: "1px solid var(--b1)", borderRadius: 12, padding: 16 };
const action = { padding: "10px 12px", textAlign: "start" as const, background: "var(--bg-input)", border: "1px solid var(--b1)", color: "var(--t1)", borderRadius: 8, cursor: "pointer" };

export function PhoneSkills() {
  const { t } = useTranslation("devices");
  const { setPage } = useAppContext();
  const [expanded, setExpanded] = useState(() => window.location.hash === "#phone-skills");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState(false);
  const [selected, setSelected] = useState<(typeof PHONE_AI_SKILLS)[number]>("storage");

  function prepare() {
    // Only the chosen, user-visible text is handed off. The assistant still
    // requires an explicit Send and relies on its existing authorization.
    const prompt = [t(`phoneSkills.prompts.${selected}`), notes.trim()].filter(Boolean).join("\n\n");
    handOffToAssistant(prompt);
    if (peekAssistantHandoff() !== prompt) { setError(true); return; }
    setPage("ai");
  }

  return <details id="phone-skills" open={expanded} onToggle={event => setExpanded(event.currentTarget.open)} style={{ ...panel, marginBottom: 20 }}>
    <summary style={{ fontWeight: 700, cursor: "pointer", color: "var(--t1)" }}>{t("phoneSkills.title")}</summary>
    <div style={{ display: "grid", gap: 14, marginTop: 14, color: "var(--t2)" }}>
      <section aria-label={t("phoneSkills.agent")} style={{ display: "grid", gap: 10 }}>
        <h3 style={{ margin: 0, fontSize: 16, color: "var(--t1)" }}>{t("phoneSkills.agent")}</h3>
        <p style={{ margin: 0, fontSize: 13 }}>{t("phoneSkills.install")}</p>
        <label style={{ display: "grid", gap: 5 }}>
          {t("phoneSkills.choose")}
          <select value={selected} onChange={e => setSelected(e.target.value as typeof selected)} style={action}>
            {PHONE_AI_SKILLS.map(skill => <option value={skill} key={skill}>{t(`phoneSkills.skills.${skill}`)}</option>)}
          </select>
        </label>
        <label style={{ display: "grid", gap: 5 }}>
          {t("phoneSkills.notes")}
          <textarea maxLength={1500} rows={3} value={notes} onChange={e => setNotes(e.target.value)}
            style={{ ...action, width: "100%", cursor: "text", resize: "vertical" }} />
        </label>
        <p style={{ margin: 0, fontSize: 12 }}>{t("phoneSkills.draftNotice")}</p>
        <button type="button" style={{ ...action, background: "var(--accent)", color: "var(--on-accent)" }} onClick={prepare}>{t("phoneSkills.draft")}</button>
        {error && <p role="alert" style={{ margin: 0 }}>{t("phoneSkills.handoffError")}</p>}
      </section>
      <PhoneNetwork />
      <section aria-label={t("phoneSkills.usb")} style={{ display: "grid", gap: 8, borderTop: "1px solid var(--b1)", paddingTop: 14 }}>
        <h3 style={{ margin: 0, fontSize: 16, color: "var(--t1)" }}>{t("phoneSkills.usb")}</h3>
        <p style={{ margin: 0, fontSize: 13 }}>{t("phoneSkills.usbNotice")}</p>
        <a href={`${import.meta.env.BASE_URL}phone-skills.py`} download="phone-skills.py" style={{ color: "var(--accent)", width: "fit-content" }}>{t("phoneSkills.download")}</a>
        <code dir="ltr" style={{ background: "var(--bg-input)", padding: 10, overflowX: "auto" }}>python phone-skills.py list</code>
        <dl style={{ display: "grid", gap: 8, margin: 0, fontSize: 13 }}>
          <dt>{t("phoneSkills.inventory")}</dt><dd style={{ margin: 0 }}><code dir="ltr" style={{ display: "block", overflowX: "auto" }}>python phone-skills.py inventory</code></dd>
          <dt>{t("phoneNetwork.localSnapshot")}</dt><dd style={{ margin: 0 }}><code dir="ltr" style={{ display: "block", overflowX: "auto" }}>python phone-skills.py network</code></dd>
          <dt>{t("phoneNetwork.dataSettings")}</dt><dd style={{ margin: 0 }}><code dir="ltr" style={{ display: "block", overflowX: "auto" }}>python phone-skills.py settings data</code></dd>
          <dt>{t("phoneSkills.openSettings")}</dt><dd style={{ margin: 0 }}><code dir="ltr" style={{ display: "block", overflowX: "auto" }}>python phone-skills.py settings storage</code></dd>
          <dt>{t("phoneSkills.backupFile")}</dt><dd style={{ margin: 0 }}><code dir="ltr" style={{ display: "block", overflowX: "auto" }}>python phone-skills.py backup --source Download/example.pdf --output .\example-backup.pdf</code></dd>
        </dl>
        <p style={{ margin: 0, fontSize: 12 }}>{t("phoneSkills.backupLimit")}</p>
      </section>
    </div>
  </details>;
}

