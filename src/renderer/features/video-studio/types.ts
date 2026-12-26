export type Mode = "video" | "cinematic" | "anime" | "action" | "series" | "product_ad" | "shorts";
export const LOOKS = ["flat", "story", "soft3d"] as const;
export type Look = (typeof LOOKS)[number];
export const PLACES = ["", "mountains", "oldtown", "farm", "oasis", "snow", "forest", "sea", "desert", "city"] as const;
export type Quality = "preview" | "final" | "enhanced";

export interface Character {
  id: string; name: string; role: string; appearance: string; outfit: string;
  palette: string[]; voice: string; signature: string; library_id?: string;
}
export interface Line { character: string; line: string }
export interface Scene {
  id: string; index: number; beat: string; title: string; description: string; narration: string;
  dialogue: Line[]; duration: number; framing: string; camera: string; lighting: string; transition: string;
  characters: string[]; status: string; attempts: number; version: number; pictures?: string[]; acting?: string; take?: { usd: number }; cached?: boolean; generator?: string;
  qa?: { passed: boolean; issues: string[]; warnings: string[] };
}
export interface Version { n: number; quality: Quality; duration: number; bytes?: number; passed: boolean; stored?: boolean; created_at: string }
export interface Project {
  id: string; title: string; idea: string; mode: Mode; aspect: string; duration: number; status: string;
  characters: Character[]; scenes: Scene[]; versions: Version[];
  cost: { estimated_usd: number | null; spent_usd: number };
  events: { at: string; msg: string }[];
  metrics?: { total_seconds?: number; peak_rss_mb?: number; generator?: string };
  stages: Record<string, { status: string; writer?: string; backend?: string }>;
  series?: { episode: number };
  script?: { ai_failed?: boolean };
  provider?: string;
  look?: Look; place?: string;
  actor?: { key: string; voice: "actor" | "flow"; ceiling: number };
  problem?: { code: string; quality?: Quality; free_gb?: number; need_gb?: number; message?: string };
  queue: { status: string; position: number | null } | null;
}
export interface Story { id: string; title: string; logline: string; mode: Mode; genre: string; characters: number; scenes: number; seconds: number }
export interface Estimate { provider: string; seconds: number; usd: number | null; needs_approval: boolean; clips?: number }
export interface ProjectSummary { id: string; title: string; mode: Mode; status: string; duration: number; scenes: number; versions: number }
export interface ModelRow {
  id: string; name: string; task: string; license: string; commercial_use: string; adopted: boolean;
  runnable: boolean; reasons: string[]; decision: string;
}
export interface Capabilities {
  model_lab: { host: { cpu_count: number; ram_available_gb: number; gpu_vram_gb: number; gpus: { name: string }[] };
               models: ModelRow[]; capabilities: Record<string, string> };
  too_heavy?: Quality[];
  acting?: { configured: boolean; allowed: boolean; actors: { id: string; name: string; max_seconds: number }[] };
  commercial_providers: { id: string; name: string; status: string; requires_approval: boolean }[];
}
