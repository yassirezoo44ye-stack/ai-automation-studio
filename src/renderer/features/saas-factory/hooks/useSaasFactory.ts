import { useState, useCallback, useRef, useEffect } from "react";
import type { FactoryProject, FactoryProjectSummary, FactoryPhase } from "../types/saasFactory.types";
import {
  submitIdea,
  getProject,
  resumeProject,
  listProjects,
  deleteProject,
  approveSecurityReview,
  rejectSecurityReview,
} from "../services/saasFactoryService";

const TERMINAL_PHASES: FactoryPhase[] = ["LIVE", "FAILED", "CANCELLED"];
const POLL_MS = 4000;

export function useSaasFactory() {
  const [project, setProject] = useState<FactoryProject | null>(null);
  const [projects, setProjects] = useState<FactoryProjectSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const openRequest = useRef(0);

  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const startPolling = useCallback((id: string) => {
    stopPolling();
    const timer = setInterval(async () => {
      try {
        const p = await getProject(id);
        if (pollRef.current !== timer) return;
        setProject(p);
        if (TERMINAL_PHASES.includes(p.phase)) stopPolling();
      } catch {
        if (pollRef.current === timer) stopPolling();
      }
    }, POLL_MS);
    pollRef.current = timer;
  }, [stopPolling]);

  const submit = useCallback(async (idea: string) => {
    setLoading(true);
    setError(null);
    try {
      const res = await submitIdea(idea);
      const initial = await getProject(res.project_id);
      setProject(initial);
      startPolling(res.project_id);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to start pipeline");
    } finally {
      setLoading(false);
    }
  }, [startPolling]);

  const resume = useCallback(async (id: string) => {
    setError(null);
    try {
      await resumeProject(id);
      startPolling(id);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to resume");
    }
  }, [startPolling]);

  const loadProjects = useCallback(async () => {
    try {
      const res = await listProjects();
      setProjects(res.projects);
    } catch {
      /* ignore */
    }
  }, []);

  const remove = useCallback(async (id: string) => {
    await deleteProject(id);
    setProjects(prev => prev.filter(p => p.id !== id));
    if (project?.id === id) setProject(null);
  }, [project]);

  const openProject = useCallback(async (p: FactoryProjectSummary) => {
    const request = ++openRequest.current;
    stopPolling();
    setLoading(true);
    setError(null);
    try {
      const detail = await getProject(p.id);
      if (request !== openRequest.current) return;
      setProject(detail);
      if (!TERMINAL_PHASES.includes(detail.phase)) startPolling(detail.id);
    } catch (e: unknown) {
      if (request === openRequest.current) {
        setError(e instanceof Error ? e.message : "Failed to load project");
      }
    } finally {
      if (request === openRequest.current) setLoading(false);
    }
  }, [startPolling, stopPolling]);

  useEffect(() => () => {
    openRequest.current += 1;
    stopPolling();
  }, [stopPolling]);

  const approveReview = useCallback(async (id: string) => {
    setError(null);
    try {
      await approveSecurityReview(id);
      // DB is now DEPLOYING — fetch the updated state then resume polling
      const updated = await getProject(id);
      setProject(updated);
      startPolling(id);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to approve security review");
    }
  }, [startPolling]);

  const rejectReview = useCallback(async (id: string, reason: string) => {
    setError(null);
    try {
      await rejectSecurityReview(id, reason);
      // DB is now FAILED (terminal) — fetch the updated state then stop polling
      const updated = await getProject(id);
      setProject(updated);
      stopPolling();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to reject security review");
    }
  }, [stopPolling]);

  return {
    project, projects, loading, error,
    submit, resume, remove, loadProjects, openProject,
    approveReview, rejectReview,
    stopPolling,
  };
}
