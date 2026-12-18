/**
 * AgentOS API client — typed wrappers for /api/agentos/* endpoints.
 */

import { apiFetch, parseJSON } from "../../utils/api";

const BASE = "/api/agentos";

async function post<T>(path: string, body: unknown): Promise<T> {
  const url = BASE + path;
  const response = await apiFetch(url, { method: "POST", body: JSON.stringify(body) });
  return parseJSON<T>(response, url);
}

async function get<T>(path: string, params?: Record<string, string>, signal?: AbortSignal): Promise<T> {
  const query = params ? new URLSearchParams(params).toString() : "";
  const url = BASE + path + (query ? "?" + query : "");
  return parseJSON<T>(await apiFetch(url, { signal }), url);
}

// Download with the same session and organization headers as other requests.
async function downloadDeliverable(deliverableId: string, suggestedName: string): Promise<void> {
  const res = await apiFetch(BASE + "/deliverables/" + encodeURIComponent(deliverableId));
  if (!res.ok) throw new Error("Deliverable download failed: " + res.status);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = suggestedName;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

// ── Types ────────────────────────────────────────────────────────────────────

export interface AgentResult {
  agent      : string;
  success    : boolean;
  output     : string;
  data       : Record<string, unknown>;
  error?     : string;
  duration_ms: number;
}

export interface AgentStats {
  name        : string;
  call_count  : number;
  success_count: number;
  fail_count  : number;
  avg_ms      : number;
  success_rate: number;
  last_called : number | null;
}

export interface AgentLiveStatus {
  status        : "idle" | "running";
  running_since?: number;
  duration_s?   : number;
  success?      : boolean;
  duration_ms?  : number;
}

export interface AgentInfo {
  id?         : string;
  avatar?     : string | null;
  name        : string;
  description : string;
  group       : string;
  hints       : Record<string, unknown>;
  stats       : AgentStats;
  live        : AgentLiveStatus;
}

export interface MemoryRecord {
  agent      : string;
  input      : string;
  args       : string;
  success    : boolean;
  duration_ms: number;
  timestamp  : number;
  error?     : string;
}

export interface SystemStatus {
  agents       : number;
  agent_names  : string[];
  memory_count : number;
  booted       : boolean;
  llm_available: boolean;
  loop_stats   : {
    running         : boolean;
    tick_count      : number;
    interval_s      : number;
    evolution_cycles: number;
    last_tick       : unknown;
  };
  reflections : unknown[];
  suggestions : Suggestion[];
  performance : AgentStats[];
}

export interface Suggestion {
  index      : number;
  title      : string;
  description: string;
  agent_name : string;
  file       : string;
  priority   : number;
  implemented: boolean;
}

export interface DeliberationBid {
  agent     : string;
  score     : number;
  relevance : number;
  confidence: number;
  reasoning : string;
}

export interface DeliberateResult {
  result      : AgentResult;
  deliberation: {
    winner      : string;
    winner_score: number;
    consensus   : number;
    method      : string;
    bids        : DeliberationBid[];
  };
}

// ── API calls ────────────────────────────────────────────────────────────────

export const agentOsApi = {
  // run_id: client-generated, so the caller can subscribe to this run's
  // live narrated steps (see useAgentRunSteps) before firing the request —
  // it has to be known ahead of time, since this call blocks until the
  // agent finishes (see app/agents/kernel.py's AgentKernel.run() docstring).
  //
  // project_id: resolved here from sessionStorage so that agents like
  // run_agent.py that require a verified project context receive it — callers
  // may override it, but the default is always the currently active project.
  run: (input: string, workspace?: string, run_id?: string, project_id?: string, skill_id?: string) =>
    post<AgentResult>("/run", {
      input,
      workspace,
      skill_id,
      run_id,
      project_id: project_id ?? sessionStorage.getItem("flow_active_project") ?? undefined,
    }),

  collaborate: (tasks: string[], parallel = false) =>
    post<{ tasks: string[]; results: AgentResult[]; success: boolean }>(
      "/collaborate", { tasks, parallel }
    ),

  // run_id: same client-generated correlation id as run() above — lets a
  // watcher see the whole autonomous plan (decomposition + every step)
  // as one live narrated sequence instead of only the final summary.
  plan: (goal: string, run_id?: string, project_id?: string) =>
    post<{ plan: string[]; results: AgentResult[]; success: boolean }>(
      "/plan", {
        goal,
        run_id,
        project_id: project_id ?? sessionStorage.getItem("flow_active_project") ?? undefined,
      }
    ),

  // run_id: same client-generated correlation id as run()/plan() above.
  deliberate: (input: string, run_id?: string, project_id?: string) =>
    post<DeliberateResult>("/deliberate", {
      input,
      run_id,
      project_id: project_id ?? sessionStorage.getItem("flow_active_project") ?? undefined,
    }),

  downloadDeliverable,

  status: (signal?: AbortSignal) => get<SystemStatus>("/status", undefined, signal),

  agents: (signal?: AbortSignal) => get<{ count: number; agents: AgentInfo[] }>("/agents", undefined, signal),

  memory: (n = 50, signal?: AbortSignal) => get<{ count: number; records: MemoryRecord[] }>("/memory", { n: String(n) }, signal),

  performance: (signal?: AbortSignal) => get<{
    total_executions      : number;
    global_error_rate     : number;
    underperforming_agents: string[];
    agent_stats           : AgentStats[];
  }>("/performance", undefined, signal),

  evolve: (dry_run = false) => post<Record<string, unknown>>("/evolve", { dry_run }),

  generate: (description: string, agent_name?: string) =>
    post<{ status: string; agent_name?: string; file?: string; error?: string }>(
      "/generate", { description, agent_name }
    ),

  suggest: (n = 3) =>
    post<{ count: number; suggestions: Suggestion[] }>("/suggest", { n }),

  implement: (index: number) =>
    post<Record<string, unknown>>("/implement", { index }),

  loop: (cycles = 3) =>
    post<{ cycles: number; results: unknown[] }>("/loop", { cycles }),

  loopStats: () => get<Record<string, unknown>>("/loop/stats"),

  reflections: () => get<{ reflections: unknown[] }>("/reflections"),
};
