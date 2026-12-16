import { useEffect, useRef, useState, type ChangeEvent, type FormEvent, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";
import "./shorts.css";
import { ShortsLibrary } from "./ShortsLibrary";
import { previewShortNarration, renderShort } from "./services/trainingService";

type NarrationSample = { url: string; text: string; audio: Blob; duration?: number };

export function ShortsExport({ orgId = null }: { orgId?: string | null } = {}) {
  const { t } = useTranslation("trainingStudio");
  const [scenes, setScenes] = useState([0]);
  const [synthesize, setSynthesize] = useState(false);
  const [speechProvider, setSpeechProvider] = useState("openai");
  const nextId = useRef(1);
  const active = useRef<AbortController | null>(null);
  const [operation, setOperation] = useState<"export" | "preview" | null>(null);
  const busy = operation !== null;
  const [samples, setSamples] = useState(new Map<number, NarrationSample>());
  const currentSamples = useRef(samples);
  const [error, setError] = useState("");
  const [download, setDownload] = useState<{ url: string; blob: Blob } | null>(null);
  const measured = scenes.flatMap(id => {
    const duration = samples.get(id)?.duration;
    return duration === undefined ? [] : [duration];
  });
  const frames = measured.reduce((total, duration) => total + Math.ceil(duration * 30), 0);
  const totalSeconds = (frames / 30).toFixed(2);
  const durationHint = frames > 1800 ? "durationTooLong"
    : measured.length < scenes.length ? "durationPartial"
    : frames < 900 ? "durationTooShort" : "durationReady";

  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => () => {
    if (download) URL.revokeObjectURL(download.url);
  }, [download]);

  useEffect(() => () => {
    for (const sample of currentSamples.current.values()) URL.revokeObjectURL(sample.url);
    currentSamples.current.clear();
  }, []);

  function updateSample(id: number, sample?: NarrationSample) {
    const next = new Map(currentSamples.current);
    const previous = next.get(id);
    if (previous) URL.revokeObjectURL(previous.url);
    if (sample) next.set(id, sample);
    else next.delete(id);
    currentSamples.current = next;
    setSamples(next);
  }

  function recordDuration(id: number, url: string, duration: number) {
    const sample = currentSamples.current.get(id);
    if (!sample || sample.url !== url || sample.duration === duration
        || !Number.isFinite(duration) || duration <= 0) return;
    const next = new Map(currentSamples.current);
    next.set(id, { ...sample, duration });
    currentSamples.current = next;
    setSamples(next);
  }

  function clearSamples() {
    for (const sample of currentSamples.current.values()) URL.revokeObjectURL(sample.url);
    currentSamples.current = new Map();
    setSamples(currentSamples.current);
  }

  function narrationText(scene: HTMLFieldSetElement | null) {
    const speech = scene?.querySelector<HTMLTextAreaElement>('[name="speech_texts"]')?.value.trim();
    const caption = scene?.querySelector<HTMLTextAreaElement>('[name="captions"]')?.value.trim();
    return speech || caption;
  }

  function clearOutdatedSample(event: ChangeEvent<HTMLTextAreaElement>, id: number) {
    const sample = samples.get(id);
    if (sample && sample.text !== narrationText(event.currentTarget.closest("fieldset"))) {
      updateSample(id);
    }
  }

  async function requestPreview(event: MouseEvent<HTMLButtonElement>, id: number) {
    if (active.current) return;
    const text = narrationText(event.currentTarget.closest("fieldset"));
    if (!text) {
      setError(t("shorts.previewNeedsText"));
      return;
    }
    const request = new AbortController();
    active.current = request;
    setOperation("preview");
    setError("");
    try {
      const audio = await previewShortNarration(text, request.signal);
      if (!request.signal.aborted) updateSample(id, { url: URL.createObjectURL(audio), text, audio });
    } catch (cause) {
      if (!request.signal.aborted) setError(cause instanceof Error ? cause.message : t("shorts.failed"));
    } finally {
      active.current = null;
      if (!request.signal.aborted) setOperation(null);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.current) return;
    const body = new FormData(event.currentTarget);
    if (synthesize && speechProvider === "piper") {
      const speeches = body.getAll("speech_texts");
      const captions = body.getAll("captions");
      scenes.forEach((id, index) => {
        const sample = samples.get(id);
        const text = String(speeches[index] ?? "").trim() || String(captions[index] ?? "").trim();
        if (sample && sample.text === text) {
          body.append("preview_audio", sample.audio, "preview.wav");
          body.append("preview_scene", String(index));
        }
      });
    }
    const request = new AbortController();
    active.current = request;
    setOperation("export");
    setError("");
    try {
      const video = await renderShort(body, request.signal);
      if (!request.signal.aborted) setDownload({ url: URL.createObjectURL(video), blob: video });
    } catch (cause) {
      if (!request.signal.aborted) {
        setError(cause instanceof Error ? cause.message : t("shorts.failed"));
      }
    } finally {
      active.current = null;
      if (!request.signal.aborted) setOperation(null);
    }
  }

  return (
    <section className="shorts-export" aria-label={t("shorts.title")}>
      <h3>{t("shorts.title")}</h3>
      <p>{t("shorts.requirements")}</p>
      <form onSubmit={submit}>
        <label>
          <input type="checkbox" name="synthesize" value="true" checked={synthesize}
            disabled={busy} onChange={event => { clearSamples(); setSynthesize(event.target.checked); }} />
          {t("shorts.synthesize")}
        </label>
        {synthesize && (
          <>
            <label>
              {t("shorts.speechProvider")}
              <select name="speech_provider" value={speechProvider} disabled={busy}
                onChange={event => { clearSamples(); setSpeechProvider(event.target.value); }}>
                <option value="openai">OpenAI</option>
                <option value="piper">{t("shorts.piper")}</option>
              </select>
            </label>
            <p>{t(speechProvider === "piper" ? "shorts.piperDisclosure" : "shorts.synthDisclosure")}</p>
          </>
        )}
        {scenes.map((id, index) => {
          const sample = samples.get(id);
          return (
            <fieldset key={id} disabled={busy} style={{ display: "grid", gap: 8, marginBlockEnd: 12 }}>
              <legend>{t("shorts.scene", { number: index + 1 })}</legend>
              <label>{t("shorts.visual")} <input name="visuals" type="file" accept="image/png,image/jpeg,video/mp4,video/webm" required /></label>
              <label hidden={synthesize}>{t("shorts.audio")} <input name="narration" type="file" accept="audio/mpeg,audio/wav,audio/aac,audio/ogg,audio/mp4,audio/webm,audio/flac,.wav,.m4a,.webm,.flac,.opus" required={!synthesize} disabled={synthesize} /></label>
              <label>{t("shorts.caption")} <textarea name="captions" maxLength={220} required onChange={event => clearOutdatedSample(event, id)} /></label>
              <label hidden={!synthesize}>
                {t("shorts.speechText")}
                <textarea name="speech_texts" maxLength={220} disabled={!synthesize}
                  onChange={event => clearOutdatedSample(event, id)} />
              </label>
              {synthesize && speechProvider === "piper" && (
                <>
                  <button type="button" onClick={event => void requestPreview(event, id)}>
                    {t("shorts.previewNarration")}
                  </button>
                  {sample && (
                    <div>
                      {/* The speech transcript is in the narration or caption field in this scene. */}
                      {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
                      <audio controls preload="metadata" src={sample.url} aria-label={t("shorts.previewNarration")}
                        onLoadedMetadata={event => recordDuration(id, sample.url, event.currentTarget.duration)} />
                      <a href={sample.url} download={`narration-scene-${index + 1}.wav`}>
                        {t("shorts.downloadNarration")}
                      </a>
                      <p>{t("shorts.reuseNarration")}</p>
                    </div>
                  )}
                </>
              )}
              {scenes.length > 1 && (
                <button type="button" onClick={() => {
                  if (sample) updateSample(id);
                  setScenes(scenes.filter(scene => scene !== id));
                }}>
                  {t("shorts.remove", { number: index + 1 })}
                </button>
              )}
            </fieldset>
          );
        })}
        {synthesize && speechProvider === "piper" && measured.length > 0 && (
          <p role="status">{t(`shorts.${durationHint}`, {
            seconds: totalSeconds, measured: measured.length, total: scenes.length,
          })}</p>
        )}
        <button type="button" disabled={busy || scenes.length >= 6} onClick={() => {
          const id = nextId.current++;
          setScenes(current => [...current, id]);
        }}>{t("shorts.add")}</button>{" "}
        <button type="submit" disabled={busy}>{t("shorts.export")}</button>
      </form>
      {busy && <p role="status">{t(operation === "preview" ? "shorts.previewGenerating" : "shorts.rendering")}</p>}
      {error && <p role="alert">{error}</p>}
      {download && (
        <div>
          {/* Flow burns the scene captions into every exported MP4. */}
          {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
          <video controls playsInline src={download.url} aria-label={t("shorts.preview")}
            style={{ display: "block", width: "100%", maxWidth: 240 }} />
          <p><a href={download.url} download="short.mp4">{t("shorts.download")}</a></p>
        </div>
      )}
      <ShortsLibrary orgId={orgId} rendered={download?.blob ?? null} />
    </section>
  );
}
