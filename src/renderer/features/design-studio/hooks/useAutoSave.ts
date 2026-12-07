import { useEffect, useRef, useCallback } from "react";
import type { DesignProject } from "../types/canvas.types";

const DEBOUNCE_MS = 2000;

interface UseAutoSaveOptions {
  project: DesignProject;
  unsaved: boolean;
  onSave: (project: DesignProject) => Promise<void>;
  onSaved: () => void;
  onError?: (err: Error) => void;
  enabled?: boolean;
}

export function useAutoSave({
  project, unsaved, onSave, onSaved, onError, enabled = true,
}: UseAutoSaveOptions): () => Promise<void> {
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const runningRef = useRef(false);
  const queuedRef = useRef<DesignProject | null>(null);
  const latestRef = useRef(project);
  const mountedRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; queuedRef.current = null; };
  }, []);
  useEffect(() => { latestRef.current = project; }, [project]);

  const save = useCallback(async (snapshot: DesignProject) => {
    if (runningRef.current) {
      queuedRef.current = snapshot;
      return;
    }
    runningRef.current = true;
    let pending: DesignProject | null = snapshot;
    try {
      while (pending && mountedRef.current) {
        const saving: DesignProject = pending;
        queuedRef.current = null;
        try {
          await onSave(saving);
          if (mountedRef.current && latestRef.current === saving) onSaved();
        } catch (err) {
          if (mountedRef.current) onError?.(err instanceof Error ? err : new Error(String(err)));
        }
        // A repeated click for the same snapshot must not send a second request.
        pending = queuedRef.current === saving ? null : queuedRef.current;
      }
    } finally {
      runningRef.current = false;
    }
  }, [onSave, onSaved, onError]);

  useEffect(() => {
    if (!enabled || !unsaved) return;
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      void save(project);
    }, DEBOUNCE_MS);
    return () => {
      if (timerRef.current !== null) clearTimeout(timerRef.current);
      timerRef.current = null;
    };
  }, [enabled, unsaved, project, save]);

  return useCallback(async () => {
    if (timerRef.current !== null) clearTimeout(timerRef.current);
    timerRef.current = null;
    await save(project);
  }, [project, save]);
}
