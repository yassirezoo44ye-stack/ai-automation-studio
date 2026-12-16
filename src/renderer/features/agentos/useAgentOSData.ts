import { useCallback, useState } from "react";
import { useScopedList } from "../../shared/hooks/useScopedList";
import { agentOsApi } from "./api";

async function fetchAgents(signal: AbortSignal) {
  const data = await agentOsApi.agents(signal);
  if (!Array.isArray(data.agents)) throw new Error("Invalid agent list");
  return data.agents;
}

async function fetchStatus(signal: AbortSignal) {
  return [await agentOsApi.status(signal)];
}

async function fetchMemory(signal: AbortSignal) {
  const data = await agentOsApi.memory(50, signal);
  if (!Array.isArray(data.records)) throw new Error("Invalid memory list");
  return data.records;
}

async function fetchPerformance(signal: AbortSignal) {
  return [await agentOsApi.performance(signal)];
}

/** Load each section independently and discard responses from a previous organization. */
export function useAgentOSData(scope: string) {
  const [revision, setRevision] = useState(0);
  const agents = useScopedList(scope, fetchAgents, revision);
  const status = useScopedList(scope, fetchStatus, revision);
  const memory = useScopedList(scope, fetchMemory, revision);
  const performance = useScopedList(scope, fetchPerformance, revision);
  const refresh = useCallback(() => setRevision(value => value + 1), []);
  return { agents, status, memory, performance, refresh };
}
