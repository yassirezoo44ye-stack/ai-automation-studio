import { apiFetch, parseJSON } from "../../shared/utils/api";

const BASE = "/api/video-factory";

export type VideoFormat = "cinematic" | "anime" | "series" | "product_ad" | "shorts";
export type Aspect = "9:16" | "16:9" | "1:1";

export interface ProviderRecord {
  id: string;
  name: string;
  kind: string;
  capabilities: string[];
  cost_per_second_usd: number | null;
  max_seconds_per_clip: number | null;
  hardware: string | null;
  status: "ready" | "not_configured" | "adapter_not_implemented" | "unavailable";
  status_detail: string;
  notes: string;
}

export interface ProjectSummary {
  id: string;
  title: string;
  format: VideoFormat;
  aspect: Aspect;
  stage: string;
  status: string;
  budget_usd: number;
  spent_usd: number;
  updated_at: string;
  versions: number;
}

export interface SceneState {
  scene_id: string;
  position: number;
  status: string;
  provider_id: string | null;
  attempts: number;
  cost_usd: number;
  last_error: string | null;
  has_clip: boolean;
  qa?: { ok?: boolean; native?: { prompt_alignment?: number; peak_rss_gb?: number } } | null;
}

export interface JobLogEntry { msg: string; [key: string]: unknown }

export interface Job {
  id: string;
  status: string;
  stage: string | null;
  quality: string;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  log: JobLogEntry[];
}

export interface Version {
  id: string;
  version: number;
  seconds: number;
  bytes: number;
  quality: string;
  cost_usd: number;
  sha256: string;
  created_at: string;
}

export interface Approval {
  id: string;
  kind: string;
  amount_usd: number;
  detail: { scene_id?: string; provider_id?: string; seconds?: number };
  status: string;
}

export interface StoryboardScene {
  id: string;
  title: string;
  seconds: number;
  plate: string;
  camera?: string;
  mode?: "plate" | "t2v" | "i2v_depth";
  prompt?: string;
  lighting?: string;
  narration?: string;
  caption?: string;
  characters?: { character_id: string; motion?: string; x?: number; scale?: number }[];
  [key: string]: unknown;
}

export interface Storyboard {
  title: string;
  language: "ar" | "en";
  format: VideoFormat;
  aspect: Aspect;
  transition_seconds: number;
  scenes: StoryboardScene[];
  [key: string]: unknown;
}

export interface Project extends Omit<ProjectSummary, "versions"> {
  idea: string;
  language: "ar" | "en";
  storyboard: Storyboard | null;
  storyboard_rev: number;
  last_error: string | null;
  scenes: SceneState[];
  jobs: Job[];
  versions: Version[];
  approvals: Approval[];
  stages: string[];
  voice_recordings?: VoiceRecording[];
}

export interface VoiceRecording {
  scene_id: string;
  duration_ms: number;
  enabled: boolean;
  can_enable: boolean;
  effective_seconds: number | null;
  updated_at: string;
}

export interface Asset {
  id: string;
  kind: "character" | "plate";
  name: string;
  description: string;
  bytes: number;
}

export interface CostSummary {
  budget_usd: number;
  spent_usd: number;
  items: { item: string; provider_id: string; n: number; seconds: number; cost_usd: number }[];
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await apiFetch(`${BASE}${path}`, init);
  return parseJSON<T>(res, `${BASE}${path}`);
}

const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

export const videoStudio = {
  providers: () => call<{ providers: ProviderRecord[] }>("/providers").then(r => r.providers),
  projects: () => call<{ projects: ProjectSummary[] }>("/projects").then(r => r.projects),
  project: (id: string) => call<Project>(`/projects/${id}`),
  create: (body: { title: string; idea: string; format: VideoFormat; aspect: Aspect; language: "ar" | "en"; budget_usd: number }) =>
    call<Project>("/projects", json("POST", body)),
  saveStoryboard: (id: string, board: Storyboard) => call<Project>(`/projects/${id}/storyboard`, json("PUT", board)),
  uploadVoice: (id: string, revision: number, file: File, sceneId?: string) => {
    const form = new FormData();
    form.append("revision", String(revision));
    form.append("file", file);
    return call<Project>(`/projects/${id}/voices${sceneId ? `/${encodeURIComponent(sceneId)}` : ""}`,
      { method: "POST", body: form });
  },
  toggleVoice: (id: string, revision: number, sceneId: string, enabled: boolean) =>
    call<Project>(`/projects/${id}/voices/${encodeURIComponent(sceneId)}/enabled`, json("PUT", { revision, enabled })),
  deleteVoice: (id: string, revision: number, sceneId: string) =>
    call<Project>(`/projects/${id}/voices/${encodeURIComponent(sceneId)}?revision=${revision}`, { method: "DELETE" }),
  writeScript: (id: string) => call<Project>(`/projects/${id}/script`, json("POST", { scenes: 5, seconds: 30 })),
  render: (id: string, quality: "preview" | "final") =>
    call<{ job_id: string }>(`/projects/${id}/render`, json("POST", { quality })),
  cancel: (id: string) => call<{ cancel_requested: boolean }>(`/projects/${id}/cancel`, json("POST", {})),
  regenerate: (id: string, sceneId: string) =>
    call<{ status: string }>(`/projects/${id}/scenes/${encodeURIComponent(sceneId)}/regenerate`, json("POST", {})),
  decide: (id: string, approvalId: string, approve: boolean) =>
    call<{ status: string }>(`/projects/${id}/approvals/${approvalId}`, json("POST", { approve })),
  costs: (id: string) => call<CostSummary>(`/projects/${id}/costs`),
  assets: () => call<{ assets: Asset[] }>("/assets").then(r => r.assets),
  uploadAsset: async (kind: "character" | "plate", name: string, file: File) => {
    const form = new FormData();
    form.append("kind", kind);
    form.append("name", name);
    form.append("file", file);
    return call<Asset>("/assets", { method: "POST", body: form });
  },
  createCharacter: (name: string, prompt: string) =>
    call<Asset & { generate_s?: number }>("/characters", json("POST", { name, prompt })),
  /** Authenticated media: fetched as a blob because <video>/<img> can't send the auth header. */
  blobUrl: async (path: string) => {
    const res = await apiFetch(`${BASE}${path}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return URL.createObjectURL(await res.blob());
  },
};

export const ACTIVE_STATUSES = new Set(["queued", "rendering"]);
