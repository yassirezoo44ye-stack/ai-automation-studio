/**
 * Design Studio persistence, bound to ONE project id (Batch 1 / P0).
 *
 * Before: the studio loaded "the latest canvas" with no project_id and saved
 * with no project_id, so every /project/:id/design URL showed — and wrote to —
 * the same per-user "Demo Project" canvas; a failed load opened a blank canvas
 * that autosave could then persist as if it were the original, and a failed
 * save still flipped the UI to "saved".
 *
 * After: load and save always carry the project id from the URL (or the
 * explicit personal default when there is no project in the URL), failures
 * throw so callers can show them, and the caller blocks autosave until a load
 * has succeeded.
 */
import { apiFetch } from "../../../utils/api";

export type DesignDoc = {
  id: string;
  project_id?: string;
  canvas_json: object;
  width: number;
  height: number;
};

export type LoadResult =
  | { kind: "found"; design: DesignDoc }
  | { kind: "empty" };   // the project has no design yet — a new one is legitimate

export class DesignPersistenceError extends Error {
  constructor(message: string, readonly status: number | null) {
    super(message);
    this.name = "DesignPersistenceError";
  }
}

function withProject(path: string, projectId: string | null): string {
  if (!projectId) return path;
  const sep = path.includes("?") ? "&" : "?";
  return `${path}${sep}project_id=${encodeURIComponent(projectId)}`;
}

/** Load the most recent design of `projectId` (null = the user's personal default). */
export async function loadProjectDesign(projectId: string | null): Promise<LoadResult> {
  let listRes: Response;
  try {
    listRes = await apiFetch(withProject("/api/design/canvases?limit=1", projectId));
  } catch {
    throw new DesignPersistenceError("network", null);
  }
  if (!listRes.ok) throw new DesignPersistenceError(`list ${listRes.status}`, listRes.status);
  const list = await listRes.json() as { id: string }[];
  if (!Array.isArray(list) || list.length === 0) return { kind: "empty" };

  let detailRes: Response;
  try {
    detailRes = await apiFetch(`/api/design/canvases/${encodeURIComponent(list[0].id)}`);
  } catch {
    throw new DesignPersistenceError("network", null);
  }
  if (!detailRes.ok) throw new DesignPersistenceError(`detail ${detailRes.status}`, detailRes.status);
  const design = await detailRes.json() as DesignDoc;
  if (projectId && design.project_id && design.project_id !== projectId) {
    // Defence in depth: never show another project's canvas under this URL.
    throw new DesignPersistenceError("project mismatch", 409);
  }
  return { kind: "found", design };
}

export type SavePayload = {
  projectId: string | null;
  designId: string | null;
  name: string;
  canvasJson: object;
  thumbnail: string | null;
  width: number;
  height: number;
};

/** Create/update a design under `projectId`. Throws on any failure (never "saved" on error). */
export async function saveProjectDesign(p: SavePayload): Promise<{ id: string }> {
  let r: Response;
  try {
    r = await apiFetch("/api/design/canvases", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...(p.projectId ? { project_id: p.projectId } : {}),
        design_id:   p.designId,
        name:        p.name,
        canvas_json: p.canvasJson,
        thumbnail:   p.thumbnail,
        width:       p.width,
        height:      p.height,
      }),
    });
  } catch {
    throw new DesignPersistenceError("network", null);
  }
  if (!r.ok) throw new DesignPersistenceError(`save ${r.status}`, r.status);
  const data = await r.json() as { id: string };
  return { id: data.id };
}

export function describePersistenceError(err: unknown, op: "load" | "save"): string {
  const status = err instanceof DesignPersistenceError ? err.status : null;
  const what = op === "load" ? "تحميل التصميم" : "حفظ التصميم";
  if (status === null) return `تعذّر ${what}: لا يوجد اتصال بالخادم.`;
  if (status === 401 || status === 403) return `تعذّر ${what}: انتهت الجلسة أو لا تملك صلاحية على هذا المشروع.`;
  if (status === 404) return `تعذّر ${what}: المشروع أو التصميم غير موجود ضمن حسابك.`;
  return `تعذّر ${what} (خطأ ${status}).`;
}
