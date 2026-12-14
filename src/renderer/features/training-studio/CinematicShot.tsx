import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { renderCinematicShot } from "./services/trainingService";

export function CinematicShot() {
  const { t } = useTranslation("trainingStudio");
  const active = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState("");

  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => () => {
    if (preview) URL.revokeObjectURL(preview);
  }, [preview]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.current) return;
    const data = new FormData(event.currentTarget);
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError("");
    try {
      const video = await renderCinematicShot(data, controller.signal);
      if (!controller.signal.aborted) setPreview(URL.createObjectURL(video));
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(cause instanceof Error ? cause.message : t("cinematic.failed"));
      }
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <details>
      <summary>{t("cinematic.title")}</summary>
      <p>{t("cinematic.help")}</p>
      <form onSubmit={submit}>
        <fieldset disabled={busy}>
          <label>{t("cinematic.image")} <input name="image" type="file" accept="image/jpeg,image/png" required /></label>
          <label>{t("cinematic.motion")}
            <select name="motion">
              <option value="push-in">{t("cinematic.push")}</option>
              <option value="pull-out">{t("cinematic.pull")}</option>
              <option value="pan">{t("cinematic.pan")}</option>
            </select>
          </label>
          <label>{t("cinematic.orientation")}
            <select name="orientation">
              <option value="vertical">{t("cinematic.vertical")}</option>
              <option value="wide">{t("cinematic.wide")}</option>
            </select>
          </label>
          <label>{t("cinematic.seconds")} <input name="seconds" type="number" defaultValue={6} min={4} max={10} step={1} required /></label>
          <button type="submit">{t("cinematic.render")}</button>
        </fieldset>
      </form>
      {busy && <p role="status">{t("cinematic.rendering")}</p>}
      {error && <p role="alert">{error}</p>}
      {preview && (
        <>
          {/* eslint-disable-next-line jsx-a11y/media-has-caption -- silent clip */}
          <video controls muted playsInline src={preview} aria-label={t("cinematic.preview")}
            style={{ display: "block", width: "100%", maxWidth: 420 }} />
          <a href={preview} download="cinematic-shot.mp4">{t("cinematic.download")}</a>
        </>
      )}
    </details>
  );
}
