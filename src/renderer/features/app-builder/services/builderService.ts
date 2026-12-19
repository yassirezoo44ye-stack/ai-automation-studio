import { readSSE } from "../../../shared/utils/sse";
import { loadPrefs } from "../../../shared/utils/preferences";
/**
 * Builder service — wraps the streaming build API.
 *
 * The backend endpoint is POST /api/build/stream, which emits SSE in the form:
 *   data: {"type": "status"|"heartbeat"|"file"|"done"|"error", ...}\n\n
 *
 * This module provides:
 *  - createProjectAndBuild(): creates a project then streams the build
 *  - parseBuildSSE(): reads a ReadableStream of bytes into typed BuildEvent
 *
 * No fake data, no setTimeout simulation, no placeholder percentages.
 */
import { apiFetch, parseJSON, APIError, BillingRequiredError } from "../../../shared/utils/api";
import type { Project } from "../../../shared/types";

/* ── Types ─────────────────────────────────────────────────────── */
export type BuildEventStatus    = { type: "status";    message: string };
export type BuildEventHeartbeat = { type: "heartbeat"; ts: number };
export type BuildEventFile      = { type: "file";      path: string; content: string };
export type BuildEventDone      = { type: "done";      description: string; files: string[]; run_command: string; language: string; static_preview_saved?: boolean };
export type BuildEventError     = { type: "error";     message: string; code?: string };
export type BuildEventDevMode   = { type: "dev_mode";  provider: string };

export type BuildEvent =
  | BuildEventStatus
  | BuildEventHeartbeat
  | BuildEventFile
  | BuildEventDone
  | BuildEventError
  | BuildEventDevMode;

export class BuildStreamInterruptedError extends Error {
  constructor() {
    super("Build interrupted before completion");
    this.name = "BuildStreamInterruptedError";
  }
}

/* ── FastAPI detail normaliser ─────────────────────────────────── */
/**
 * Normalise a FastAPI `detail` payload to a human-readable string.
 *
 * FastAPI validation errors send `detail` as an array of objects with a
 * `msg` field. A plain string is used as-is. Anything else falls back to
 * `fallback` so the caller never surfaces `[object Object]`.
 */
export function normalizeApiDetail(detail: unknown, fallback: string): string {
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((e) =>
        typeof e === "object" && e !== null && "msg" in e
          ? String((e as { msg: unknown }).msg)
          : null,
      )
      .filter((m): m is string => m !== null && m.trim().length > 0);
    return msgs.length > 0 ? msgs.join("; ") : fallback;
  }
  if (typeof detail === "string" && detail.trim().length > 0) return detail;
  return fallback;
}

/* ── Project creation ───────────────────────────────────────────── */
export async function createProject(
  name: string, description: string, clientRequestId?: string,
): Promise<Project> {
  const r = await apiFetch("/api/projects", {
    method: "POST",
    body: JSON.stringify({
      name: name.slice(0, 100),
      description: description.slice(0, 500),
      client_request_id: clientRequestId,
    }),
  });
  return parseJSON<Project>(r, "/api/projects");
}

export async function getProject(projectId: string): Promise<Project> {
  const r = await apiFetch(`/api/projects/${projectId}`);
  return parseJSON<Project>(r, `/api/projects/${projectId}`);
}

/* ── Streaming build ────────────────────────────────────────────── */
/**
 * Stream a build for an existing project.
 *
 * Yields typed BuildEvent objects as they arrive from the server.
 * The caller drives the async iterator and can abort via an AbortSignal.
 *
 * Error handling:
 * - Network / HTTP errors throw an APIError.
 * - SSE `error` events yield BuildEventError (caller decides whether to throw).
 * - The server 409s if the project already has an active build — caller must
 *   check before submitting and show an appropriate UI state.
 */
export async function* streamBuild(
  projectId: string,
  prompt: string,
  signal?: AbortSignal,
  /** Optional: approved BuildPlan from /api/build/plan.
   *  When present, the backend injects it into the code-generation context so
   *  the generator produces files that match the pages, DB, and API routes the
   *  user reviewed — rather than a free-form interpretation of the raw prompt. */
  approvedPlan?: object | null,
): AsyncGenerator<BuildEvent> {
  const body: Record<string, unknown> = { project_id: projectId, prompt, model: loadPrefs().buildModel };
  if (approvedPlan) body.plan = approvedPlan;
  function interrupted(error: unknown): never {
    if (signal?.aborted || (error instanceof Error && error.name === "AbortError")) throw error;
    throw new BuildStreamInterruptedError();
  }
  const res = await apiFetch("/api/build/stream", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  }).catch(interrupted);

  if (!res.ok) {
    const body = await res.text().catch(() => "");

    // 402 — billing or auth failure detected before the stream opened.
    // Parse the structured body and surface it as a BillingRequiredError so
    // AppBuilderPage can show a targeted recovery UI instead of a generic banner.
    if (res.status === 402) {
      try {
        const j = JSON.parse(body) as {
          error?: { code?: string; provider?: string; message?: string; action?: string };
        };
        if (j?.error?.code === "AI_PROVIDER_BILLING_REQUIRED") {
          throw new BillingRequiredError(
            j.error.provider ?? "AI",
            j.error.message ?? "AI provider credits are exhausted.",
            "/api/build/stream",
            j.error.action,
          );
        }
      } catch (innerErr) {
        if (innerErr instanceof BillingRequiredError) throw innerErr;
      }
    }

    let detail = `HTTP ${res.status}`;
    try {
      const j = JSON.parse(body) as { detail?: unknown; message?: unknown };
      detail = normalizeApiDetail(j.detail ?? j.message, detail);
    } catch { /* ignore */ }
    throw new APIError(detail, {
      url: "/api/build/stream",
      status: res.status,
      contentType: res.headers.get("content-type") ?? "",
    });
  }

  if (!res.body) throw new BuildStreamInterruptedError();
  let complete = false;
  try {
    for await (const event of readSSE<BuildEvent>(res.body)) {
      if (event.type === "done" || event.type === "error") complete = true;
      yield event;
      if (complete) break;
    }
  } catch (error) {
    interrupted(error);
  }
  signal?.throwIfAborted();
  if (!complete) throw new BuildStreamInterruptedError();
}

/* ── Derive a project name from a free-form prompt ─────────────── */
export function promptToProjectName(prompt: string): string {
  // Strip leading "build a/an" verbs, take first ~40 chars, capitalise
  const clean = prompt
    .trim()
    .replace(/^(build|create|make|develop)\s+(a|an|the)?\s*/i, "")
    .split(/[.!?\n]/)[0]
    .slice(0, 45)
    .trim();
  // ProjectCreate.name requires >= 2 chars after strip; guard single-char
  // results (e.g. "1. Build…" → "1", "<?xml…" → "<") that the || "" fallback
  // wouldn't catch because a one-character string is truthy.
  const candidate = clean.charAt(0).toUpperCase() + clean.slice(1);
  return candidate.length >= 2 ? candidate : "New App";
}
