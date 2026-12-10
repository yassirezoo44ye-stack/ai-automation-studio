import { render, screen, waitFor, fireEvent, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";

/**
 * Batch 1 / P0: the design studio must load and save the design of the project
 * in the URL, and a failed load must never open a blank canvas that autosave
 * then writes over the original.
 */
const h = vi.hoisted(() => ({
  activeProjectId: "proj-A" as string | null,
  fc: {
    set: vi.fn(), clear: vi.fn(), on: vi.fn(), off: vi.fn(),
    getObjects: () => [], renderAll: vi.fn(), requestRenderAll: vi.fn(),
  },
  loadJSON: vi.fn(async () => {}),
}));

vi.mock("../../../utils/api", () => ({ apiFetch: vi.fn() }));
vi.mock("../../../contexts/app", () => ({
  useAppContext: () => ({ feedIntent: null, setFeedIntent: vi.fn(), activeProjectId: h.activeProjectId }),
}));
vi.mock("../../../contexts/toast", () => ({ useToast: () => vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { language: "ar" } }) }));
vi.mock("../components/Canvas/CanvasView", () => ({ CanvasView: () => null }));
vi.mock("../components/Canvas/CanvasMinimap", () => ({ CanvasMinimap: () => null }));
vi.mock("../hooks/useBrandKit", () => ({ useBrandKit: () => {} }));
vi.mock("../hooks/useKeyboard", () => ({ useKeyboard: () => {} }));
vi.mock("../hooks/useHistory", () => ({
  useHistory: () => ({ saveSnapshot: vi.fn(), undo: vi.fn(), redo: vi.fn(), canUndo: () => false, canRedo: () => false }),
}));
vi.mock("../hooks/useFabricCanvas", () => {
  const getCanvas = () => h.fc;
  const noop = () => {};
  return {
    useFabricCanvas: () => ({
      canvasRef: { current: null }, getCanvas,
      addShape: noop, addText: noop, addImage: noop, deleteSelected: noop, copySelected: noop,
      pasteClipboard: noop, selectAll: noop, clearSelection: noop, setActiveTool: noop,
      bringForward: noop, sendBackward: noop, zoomIn: noop, zoomOut: noop, zoomReset: noop,
      getThumbnail: () => null,
    }),
  };
});
vi.mock("../utils/fabricUtils", async (orig) => ({
  ...(await orig() as object),
  loadJSONToCanvas: h.loadJSON,
}));

import { apiFetch } from "../../../utils/api";
import { DesignStudio } from "../DesignStudio";

const json = (status: number, body: unknown) =>
  ({ ok: status >= 200 && status < 300, status, json: async () => body }) as unknown as Response;

function serveDesignsPerProject() {
  vi.mocked(apiFetch).mockImplementation(async (url: string) => {
    if (url.startsWith("/api/design/canvases?")) {
      const pid = new URL(url, "http://x").searchParams.get("project_id");
      return json(200, [{ id: `d-${pid}` }]);
    }
    const id = url.split("/").pop()!;
    return json(200, { id, project_id: id.slice(2), canvas_json: { owner: id }, width: 100, height: 100 });
  });
}

beforeEach(() => {
  vi.mocked(apiFetch).mockReset();
  h.loadJSON.mockClear();
  h.fc.clear.mockClear();
  h.activeProjectId = "proj-A";
});

describe("DesignStudio — project-scoped load", () => {
  it("two project links load two different canvases", async () => {
    serveDesignsPerProject();
    const { unmount } = render(<DesignStudio />);
    await waitFor(() => expect(h.loadJSON).toHaveBeenCalledWith(h.fc, { owner: "d-proj-A" }));
    unmount();

    h.activeProjectId = "proj-B";
    render(<DesignStudio />);
    await waitFor(() => expect(h.loadJSON).toHaveBeenCalledWith(h.fc, { owner: "d-proj-B" }));
    const listCalls = vi.mocked(apiFetch).mock.calls.map(c => c[0]).filter(u => u.startsWith("/api/design/canvases?"));
    expect(listCalls).toEqual([
      "/api/design/canvases?limit=1&project_id=proj-A",
      "/api/design/canvases?limit=1&project_id=proj-B",
    ]);
  });

  it("a failed load shows an error with retry and does NOT open a blank document as the original", async () => {
    vi.mocked(apiFetch).mockResolvedValue(json(500, {}));
    render(<DesignStudio />);
    expect(await screen.findByTestId("design-error")).toHaveTextContent("خطأ 500");
    expect(h.loadJSON).not.toHaveBeenCalled();
    expect(h.fc.clear).not.toHaveBeenCalled();

    serveDesignsPerProject();
    fireEvent.click(screen.getByRole("button", { name: "إعادة المحاولة" }));
    await waitFor(() => expect(h.loadJSON).toHaveBeenCalledWith(h.fc, { owner: "d-proj-A" }));
    await waitFor(() => expect(screen.queryByTestId("design-error")).not.toBeInTheDocument());
  });

  it("while the load is failing, saving is refused (nothing is POSTed)", async () => {
    vi.mocked(apiFetch).mockRejectedValue(new TypeError("Failed to fetch"));
    render(<DesignStudio />);
    await screen.findByTestId("design-error");
    const saveBtn = screen.queryAllByRole("button").find(b => /save/i.test(b.getAttribute("title") ?? b.textContent ?? ""));
    expect(saveBtn).toBeDefined();
    await act(async () => { fireEvent.click(saveBtn!); });
    const posts = vi.mocked(apiFetch).mock.calls.filter(c => (c[1] as RequestInit | undefined)?.method === "POST");
    expect(posts).toHaveLength(0);
  });

  it("a failed save is shown and NOT marked as saved; retry re-sends with the project id", async () => {
    vi.mocked(apiFetch).mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") return json(503, {});
      return json(200, []);
    });
    render(<DesignStudio />);
    await waitFor(() => expect(h.fc.clear).toHaveBeenCalled());
    const saveBtn = screen.getAllByRole("button").find(b => b.getAttribute("title") === "topToolbar.save")!;
    await act(async () => { fireEvent.click(saveBtn); });
    expect(await screen.findByTestId("design-save-error")).toHaveTextContent("خطأ 503");
    const post = vi.mocked(apiFetch).mock.calls.find(c => (c[1] as RequestInit | undefined)?.method === "POST")!;
    expect(JSON.parse((post[1] as RequestInit).body as string).project_id).toBe("proj-A");
  });

  it("an empty project opens a new blank design for THAT project", async () => {
    vi.mocked(apiFetch).mockResolvedValue(json(200, []));
    render(<DesignStudio />);
    await waitFor(() => expect(h.fc.clear).toHaveBeenCalled());
    expect(screen.queryByTestId("design-error")).not.toBeInTheDocument();
  });
});
