import { apiJSON } from "../../../shared/utils/api";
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
  return apiJSON<ListProjectsResponse>(`${BASE}/projects`);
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

export async function deleteProject(id: string): Promise<void> {
  await apiJSON(`${BASE}/projects/${id}`, { method: "DELETE" });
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
