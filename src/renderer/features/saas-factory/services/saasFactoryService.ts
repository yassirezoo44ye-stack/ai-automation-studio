import { apiFetch, apiJSON, parseJSON } from "../../../shared/utils/api";
import type {
  FactoryProject,
  ListProjectsResponse,
  SubmitIdeaResponse,
} from "../types/saasFactory.types";

const BASE = "/api/saas-factory";

export async function submitIdea(idea: string): Promise<SubmitIdeaResponse> {
  return apiJSON<SubmitIdeaResponse>(`${BASE}/projects`, {
    method: "POST",
    body: JSON.stringify({ idea }),
  });
}

export async function listProjects(): Promise<ListProjectsResponse> {
  const response = await apiJSON<ListProjectsResponse>(`${BASE}/projects`);
  // Do not expose partial history as an empty or actionable list.
  if (!Array.isArray(response?.projects) || !response.projects.every(p =>
    p && typeof p.id === "string" && p.id.trim() &&
    typeof p.idea_text === "string" && typeof p.phase === "string" && p.phase.trim()
  )) {
    throw new Error("Project history is incomplete.");
  }
  return response;
}

export async function getProject(id: string): Promise<FactoryProject> {
  const project = await apiJSON<FactoryProject>(`${BASE}/projects/${id}`);
  // The list endpoint omits checkpoints; only a complete detail response
  // can render progress or expose security-review actions.
  if (project?.id !== id || !project.checkpoint ||
      typeof project.checkpoint !== "object" || Array.isArray(project.checkpoint)) {
    throw new Error("Project details are incomplete. Please reopen the project.");
  }
  return project;
}

export async function resumeProject(id: string): Promise<{ project_id: string; resumed_from: string }> {
  return apiJSON(`${BASE}/projects/${id}/resume`, { method: "POST" });
}

export class ProjectStillRunningError extends Error {}

export async function deleteProject(id: string): Promise<void> {
  const path = `${BASE}/projects/${id}`;
  const response = await apiFetch(path, { method: "DELETE" });
  if (response.status === 409) throw new ProjectStillRunningError();
  if (response.status === 204) return;
  await parseJSON(response, path);
}

export async function approveSecurityReview(id: string): Promise<{ project_id: string; resumed_from: string }> {
  return apiJSON(`${BASE}/projects/${id}/approve-security`, { method: "POST" });
}

export async function rejectSecurityReview(id: string, reason: string): Promise<{ project_id: string; status: string }> {
  return apiJSON(`${BASE}/projects/${id}/reject-security`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}
