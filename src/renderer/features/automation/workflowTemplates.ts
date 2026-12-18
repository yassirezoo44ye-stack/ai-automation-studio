import { apiFetch } from "../../utils/api";

/**
 * Workflow templates on the Automation page.
 *
 * A run must come from a saved definition with real steps — the backend
 * refuses definition-less runs and fails empty ones (docs/REAL_EXECUTION.md).
 * These templates therefore save an actual definition in the organization and
 * run it. Their steps are explicit `noop` steps: the engine really executes and
 * records them (order, parallelism, approval gate), but they act on no external
 * system, and the UI says so.
 *
 * "saga" is not offered as runnable: definition runs do not wire compensation
 * steps yet, so a rollback demo would only pretend.
 */
export type RunnableTemplateKind = "sequential" | "parallel" | "approval";

type Step = { id: string; name: string; kind: "noop"; depends_on?: string[]; requires_approval?: boolean };

export const TEMPLATE_STEPS: Record<RunnableTemplateKind, Step[]> = {
  sequential: [
    { id: "fetch",   name: "Fetch",   kind: "noop" },
    { id: "process", name: "Process", kind: "noop", depends_on: ["fetch"] },
    { id: "store",   name: "Store",   kind: "noop", depends_on: ["process"] },
  ],
  parallel: [
    { id: "source-a", name: "Source A", kind: "noop" },
    { id: "source-b", name: "Source B", kind: "noop" },
    { id: "source-c", name: "Source C", kind: "noop" },
    { id: "merge",    name: "Merge",    kind: "noop", depends_on: ["source-a", "source-b", "source-c"] },
  ],
  approval: [
    { id: "prepare", name: "Prepare", kind: "noop" },
    { id: "review",  name: "Review",  kind: "noop", depends_on: ["prepare"], requires_approval: true },
    { id: "publish", name: "Publish", kind: "noop", depends_on: ["review"] },
  ],
};

export const templateDefinitionName = (kind: RunnableTemplateKind) => `Flow template · ${kind}`;

interface DefinitionSummary { id: string; name: string }

async function findTemplateDefinition(name: string, request?: RequestInit): Promise<string | undefined> {
  const listed = await apiFetch("/api/automations?limit=200", request);
  if (!listed.ok) throw new Error(`list definitions failed: ${listed.status}`);
  const data = (await listed.json()) as { items?: DefinitionSummary[] };
  if (!Array.isArray(data.items)) throw new Error("Invalid definition list");
  return data.items.find(d => d.name === name)?.id;
}

/** Return the id of this organization's saved definition for the template, creating it once. */
export async function ensureTemplateDefinition(kind: RunnableTemplateKind, request?: RequestInit): Promise<string> {
  const name = templateDefinitionName(kind);
  const existing = await findTemplateDefinition(name, request);
  if (existing) return existing;

  request?.signal?.throwIfAborted();
  const created = await apiFetch("/api/automations", {
    ...request,
    method: "POST",
    body: JSON.stringify({
      name,
      description: "Template from the Automation page. Demo steps — no external system is touched.",
      definition: { name, steps: TEMPLATE_STEPS[kind] },
      triggers: [],
      is_active: false,
    }),
  });
  if (created.ok) return ((await created.json()) as DefinitionSummary).id;
  // Created meanwhile (e.g. another tab) — reuse it.
  if (created.status === 409) {
    const raced = await findTemplateDefinition(name, request);
    if (raced) return raced;
  }
  throw new Error(`create definition failed: ${created.status}`);
}

/** Save (or reuse) the template's definition and start a run. Returns the run_id. */
export async function runTemplate(kind: RunnableTemplateKind, orgId: string, signal?: AbortSignal): Promise<string> {
  const request: RequestInit = { signal, headers: { "X-Organization-Id": orgId } };
  const definitionId = await ensureTemplateDefinition(kind, request);
  signal?.throwIfAborted();
  const r = await apiFetch("/api/automation-runs", {
    ...request,
    method: "POST",
    body: JSON.stringify({ definition_id: definitionId, name: templateDefinitionName(kind), triggered_by: "manual" }),
  });
  if (!r.ok) throw new Error(`start run failed: ${r.status}`);
  return ((await r.json()) as { run_id: string }).run_id;
}
