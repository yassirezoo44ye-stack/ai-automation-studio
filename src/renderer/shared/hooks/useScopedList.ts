import { useCallback, useEffect, useRef, useState } from "react";

type Snapshot<T> = { scope: string | null; items: T[]; loading: boolean; error: boolean };

/** Keep asynchronous lists isolated when the active scope changes. */
export function useScopedList<T>(scope: string | null, fetchItems: (signal: AbortSignal) => Promise<T[]>, revision = 0) {
  const [snapshot, setSnapshot] = useState<Snapshot<T>>({ scope: null, items: [], loading: false, error: false });
  const request = useRef<AbortController | null>(null);
  const activeScope = useRef<string | null>(null);

  const refresh = useCallback(async () => {
    if (scope === null || activeScope.current !== scope) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setSnapshot(previous => ({
      scope,
      items: previous.scope === scope ? previous.items : [],
      loading: true,
      error: false,
    }));
    try {
      const items = await fetchItems(controller.signal);
      if (!controller.signal.aborted) setSnapshot({ scope, items, loading: false, error: false });
    } catch {
      if (!controller.signal.aborted) {
        setSnapshot(previous => ({
          scope,
          items: previous.scope === scope ? previous.items : [],
          loading: false,
          error: true,
        }));
      }
    }
  }, [scope, fetchItems]);

  useEffect(() => {
    let active = true;
    activeScope.current = scope;
    void Promise.resolve().then(() => { if (active) void refresh(); });
    return () => {
      active = false;
      activeScope.current = null;
      request.current?.abort();
    };
  }, [scope, refresh, revision]);

  const update = useCallback((change: (items: T[]) => T[]) => {
    if (activeScope.current !== scope) return;
    setSnapshot(previous => previous.scope === scope
      ? { ...previous, items: change(previous.items) }
      : previous);
  }, [scope]);

  const visible = snapshot.scope === scope ? snapshot : {
    scope, items: [] as T[], loading: scope !== null, error: false,
  };
  return { ...visible, refresh, update };
}
