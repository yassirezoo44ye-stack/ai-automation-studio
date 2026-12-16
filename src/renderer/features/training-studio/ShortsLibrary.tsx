import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { useTranslation } from "react-i18next";
import { APIError, apiFetch, apiJSON, parseJSON } from "../../shared/utils/api";
import "./shorts-library.css";

const PATH = "/api/training/shorts/saved";
const MAX_BYTES = 4 * 1024 * 1024;
type Saved = { id: string; name: string; size: number; created_at: string };
type Clip = { blob: Blob; name: string; url: string };

export function ShortsLibrary({ orgId, rendered }: { orgId: string | null; rendered: Blob | null }) {
  const { t } = useTranslation("trainingStudio");
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<Saved[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [confirm, setConfirm] = useState<string | null>(null);
  const [clip, setClip] = useState<Clip | null>(null);
  const [busy, setBusy] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const active = useRef<AbortController | null>(null);
  const shareActive = useRef(false);
  useEffect(() => () => { if (clip) URL.revokeObjectURL(clip.url); }, [clip]);
  useEffect(() => () => active.current?.abort(), []);

  async function work(fn: (signal: AbortSignal, headers: Record<string, string>) => Promise<void>) {
    if (active.current || !orgId) return;
    const op = new AbortController();
    active.current = op;
    setBusy(true); setError(""); setStatus("");
    try {
      await fn(op.signal, { "X-Organization-Id": orgId });
    } catch (cause) {
      if (!op.signal.aborted) {
        const code = cause instanceof APIError ? cause.details.status : null;
        const reason = code === 409 ? "full" : code === 413 ? "size" : code === 415 || code === 422 ? "invalid" : "failed";
        setError(t(`shortsLibrary.${reason}`));
      }
    } finally {
      if (!op.signal.aborted) setBusy(false);
      if (active.current === op) active.current = null;
    }
  }

  function list() {
    setOpen(true);
    return work(async (signal, headers) => {
      const next = await apiJSON<Saved[]>(PATH, { headers, signal });
      if (signal.aborted) return;
      setRows(next); setLoaded(true);
    });
  }

  function save(blob: Blob, name: string) {
    if (blob.size > MAX_BYTES) { setError(t("shortsLibrary.size")); return; }
    if (!blob.size) { setError(t("shortsLibrary.invalid")); return; }
    return work(async (signal, headers) => {
      const found = await apiJSON<Saved>(`${PATH}?${new URLSearchParams({ name: name.slice(0, 120) })}`, {
        method: "POST", headers: { ...headers, "Content-Type": "video/mp4" }, body: blob, signal,
      });
      if (signal.aborted) return;
      setRows(prev => [found, ...prev.filter(row => row.id !== found.id)]);
      setStatus(t("shortsLibrary.saved"));
    });
  }

  function openVideo(row: Saved) {
    return work(async (signal, headers) => {
      const endpoint = `${PATH}/${row.id}`;
      const response = await apiFetch(endpoint, { headers, signal });
      if (!response.ok) await parseJSON<never>(response, endpoint);
      if (response.headers.get("content-type")?.split(";")[0] !== "video/mp4") throw new Error("Expected MP4");
      const blob = await response.blob();
      if (signal.aborted) return;
      setClip({ blob, name: row.name, url: URL.createObjectURL(blob) });
    });
  }

  function remove(row: Saved) {
    return work(async (signal, headers) => {
      const endpoint = `${PATH}/${row.id}`;
      const response = await apiFetch(endpoint, { method: "DELETE", headers, signal });
      if (!response.ok) await parseJSON<never>(response, endpoint);
      if (signal.aborted) return;
      setRows(prev => prev.filter(v => v.id !== row.id));
      setClip(null); setConfirm(null); setStatus(t("shortsLibrary.removed"));
    });
  }

  function importClip(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (!file) return;
    if (!/\.mp4$/i.test(file.name)) { setError(t("shortsLibrary.invalid")); return; }
    void save(file, file.name);
  }

  async function share(blob: Blob, name: string) {
    if (shareActive.current) return;
    setStatus(""); setError("");
    const file = new File([blob], name, { type: "video/mp4" });
    try {
      if (!navigator.share || !navigator.canShare?.({ files: [file] })) {
        setStatus(t("shortsLibrary.shareFallback")); return;
      }
      shareActive.current = true; setSharing(true);
      await navigator.share({ files: [file] });
      // A share sheet result isn't proof that the destination sent anything.
      setStatus(t("shortsLibrary.shareHandedOff"));
    } catch (cause) {
      if (!(cause instanceof DOMException && cause.name === "AbortError")) setStatus(t("shortsLibrary.shareFallback"));
    } finally {
      shareActive.current = false; setSharing(false);
    }
  }

  return <section className="flow-shorts-library" aria-label={t("shortsLibrary.title")}>
    {rendered && <div className="flow-shorts-library__actions">
      <button type="button" disabled={busy || !orgId} onClick={() => void save(rendered, "flow-short.mp4")}>{t("shortsLibrary.save")}</button>
      <button type="button" disabled={sharing} onClick={() => void share(rendered, "flow-short.mp4")}>{t("shortsLibrary.share")}</button>
    </div>}
    <button type="button" disabled={busy || !orgId} aria-expanded={open}
      onClick={() => { if (open) setOpen(false); else void list(); }}>
      {t("shortsLibrary.title")}
    </button>
    {!orgId && <p>{t("shortsLibrary.noOrg")}</p>}
    {open && orgId && <div>
      <p>{t("shortsLibrary.privacy")}</p>
      <label>{t("shortsLibrary.import")} <input type="file" accept=".mp4,video/mp4" disabled={busy} onChange={importClip} /></label>
      {!loaded && !busy && <button type="button" onClick={() => void list()}>{t("shortsLibrary.retry")}</button>}
      {loaded && rows.length === 0 && <p>{t("shortsLibrary.empty")}</p>}
      <ul>{rows.map(row => <li key={row.id}>
        <p><bdi>{row.name}</bdi> · {new Date(row.created_at).toLocaleString()}</p>
        <div className="flow-shorts-library__actions">
          <button type="button" disabled={busy} onClick={() => void openVideo(row)}>{t("shortsLibrary.open")}</button>
          {confirm === row.id ? <>
            <button type="button" disabled={busy} onClick={() => void remove(row)}>{t("shortsLibrary.confirmRemove")}</button>
            <button type="button" disabled={busy} onClick={() => setConfirm(null)}>{t("shortsLibrary.cancel")}</button>
          </> : <button type="button" disabled={busy} onClick={() => setConfirm(row.id)}>{t("shortsLibrary.remove")}</button>}
        </div>
      </li>)}</ul>
      {clip && <div>
        {/* Flow-generated MP4 has burned-in captions; uploaded files are played as supplied. */}
        {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
        <video controls playsInline preload="metadata" src={clip.url} aria-label={t("shortsLibrary.preview")} />
        <div className="flow-shorts-library__actions">
          <a href={clip.url} download={clip.name}>{t("shortsLibrary.download")}</a>
          <button type="button" disabled={sharing} onClick={() => void share(clip.blob, clip.name)}>{t("shortsLibrary.share")}</button>
        </div>
      </div>}
    </div>}
    {busy && <p role="status">{t("shortsLibrary.loading")}</p>}
    {status && <p role="status">{status}</p>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
