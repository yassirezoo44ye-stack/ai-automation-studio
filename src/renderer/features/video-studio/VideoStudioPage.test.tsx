import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type * as Api from "../../shared/utils/api";
import { apiFetch, apiJSON } from "../../shared/utils/api";
import { VideoStudio } from "./VideoStudioPage";
import i18n from "../../i18n";

vi.mock("../../shared/utils/api", async load => ({ ...await load<typeof Api>(), apiFetch: vi.fn(), apiJSON: vi.fn() }));
vi.mock("../../contexts/OrgContext", () => ({ useOrg: () => ({ currentOrg: { id: "org-a" } }) }));
const json = vi.mocked(apiJSON);

const project = {
  id: "p1", title: "فانوس البحّار", idea: "x", mode: "cinematic", aspect: "16:9", duration: 30, status: "planned",
  characters: [{ id: "c1", name: "سلمى", role: "lead", appearance: "a", outfit: "o", palette: ["#112233"], voice: "ar", signature: "s" }],
  scenes: [{ id: "s1", index: 0, beat: "setup", title: "البداية", description: "", narration: "سرد", dialogue: [],
             duration: 6, framing: "wide", camera: "dolly", lighting: "dawn", transition: "fade", characters: ["c1"],
             status: "planned", attempts: 0, version: 1 }],
  versions: [], cost: { estimated_usd: 0, spent_usd: 0 }, events: [], stages: { idea: { status: "done" } }, queue: null,
};

beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage("en");
  json.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/capabilities")) return { model_lab: { host: { cpu_count: 4, ram_available_gb: 8, gpu_vram_gb: 0, gpus: [] }, models: [], capabilities: {} }, commercial_providers: [] };
    if (path.endsWith("/characters")) return [];
    if (path.endsWith("/projects") && init?.method === "POST") return project;
    if (path.endsWith("/projects")) return [];
    if (path.endsWith("/projects/p1")) return project;
    if (path.includes("/scenes/s1") && init?.method === "PATCH") return project.scenes[0];
    throw new Error(`unexpected ${path}`);
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("plans a film for the current organization and shows its scenes", async () => {
  render(<VideoStudio orgId="org-a" />);
  fireEvent.change(await screen.findByPlaceholderText("One or two sentences about your story"), { target: { value: "A lighthouse story" } });
  fireEvent.click(screen.getByRole("button", { name: "Plan the film" }));
  expect(await screen.findByText("1. البداية")).toBeInTheDocument();
  const post = json.mock.calls.find(([p, i]) => p === "/api/cinema/projects" && i?.method === "POST");
  expect(post?.[1]?.headers).toMatchObject({ "X-Organization-Id": "org-a" });
  expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({ idea: "A lighthouse story", mode: "cinematic", duration: 30, scenes: 5 });
});

it("saves only the edited scene", async () => {
  render(<VideoStudio orgId="org-a" />);
  fireEvent.change(await screen.findByPlaceholderText("One or two sentences about your story"), { target: { value: "A lighthouse story" } });
  fireEvent.click(screen.getByRole("button", { name: "Plan the film" }));
  await screen.findByText("1. البداية");
  const save = screen.getByRole("button", { name: "Save scene" });
  expect(save).toBeDisabled();
  fireEvent.change(screen.getByDisplayValue("Dolly"), { target: { value: "orbit" } });
  fireEvent.click(save);
  await waitFor(() => expect(json).toHaveBeenCalledWith("/api/cinema/projects/p1/scenes/s1",
    expect.objectContaining({ method: "PATCH", body: JSON.stringify({ narration: "سرد", camera: "orbit", lighting: "dawn" }) })));
});

it("fixes one line of dialogue and leaves the other as it was", async () => {
  const dialogue = [{ character: "سلمى", line: "جملة غلط" }, { character: "نور", line: "تمام" }];
  const talking = { ...project, scenes: [{ ...project.scenes[0], dialogue }] };
  const base = json.getMockImplementation()!;
  json.mockImplementation(async (path: string, init?: RequestInit) =>
    path.endsWith("/projects/p1") || (path.endsWith("/projects") && init?.method === "POST") ? talking : base(path, init));
  render(<VideoStudio orgId="org-a" />);
  fireEvent.change(await screen.findByPlaceholderText("One or two sentences about your story"), { target: { value: "A lighthouse story" } });
  fireEvent.click(screen.getByRole("button", { name: "Plan the film" }));
  fireEvent.change(await screen.findByLabelText("سلمى's line"), { target: { value: "جملة صحيحة" } });
  fireEvent.click(screen.getByRole("button", { name: "Save scene" }));
  await waitFor(() => expect(json.mock.calls.some(([, i]) => i?.method === "PATCH")).toBe(true));
  const patch = json.mock.calls.find(([, i]) => i?.method === "PATCH");
  expect(JSON.parse(String(patch?.[1]?.body)).dialogue).toEqual([{ character: "سلمى", line: "جملة صحيحة" }, dialogue[1]]);
});

it("changes the drawing style and the place", async () => {
  const base = json.getMockImplementation()!;
  json.mockImplementation(async (path: string, init?: RequestInit) =>
    path.endsWith("/look") ? { ...project, look: "flat", place: "oasis" } : base(path, init));
  render(<VideoStudio orgId="org-a" />);
  fireEvent.change(await screen.findByPlaceholderText("One or two sentences about your story"), { target: { value: "A lighthouse story" } });
  fireEvent.click(screen.getByRole("button", { name: "Plan the film" }));
  fireEvent.change(await screen.findByLabelText("Place"), { target: { value: "oasis" } });
  await waitFor(() => expect(json).toHaveBeenCalledWith("/api/cinema/projects/p1/look",
    expect.objectContaining({ method: "PUT", body: JSON.stringify({ look: "flat", place: "oasis" }) })));
  await waitFor(() => expect(screen.getByLabelText("Place")).toHaveValue("oasis"));
});

it("changes a character's voice", async () => {
  const base = json.getMockImplementation()!;
  json.mockImplementation(async (path: string, init?: RequestInit) => path.endsWith("/characters/c1") ? {} : base(path, init));
  render(<VideoStudio orgId="org-a" />);
  fireEvent.change(await screen.findByPlaceholderText("One or two sentences about your story"), { target: { value: "A lighthouse story" } });
  fireEvent.click(screen.getByRole("button", { name: "Plan the film" }));
  fireEvent.click(await screen.findByRole("tab", { name: "Characters" }));
  expect(screen.getByRole("button", { name: "Listen" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Voice"), { target: { value: "woman-2" } });
  await waitFor(() => expect(json).toHaveBeenCalledWith("/api/cinema/projects/p1/characters/c1",
    expect.objectContaining({ method: "PATCH", body: JSON.stringify({ voice_id: "woman-2" }) })));
});

it("asks for an organization first", () => {
  render(<VideoStudio orgId={null} />);
  expect(screen.getByText("Choose an organization to open the Video Studio.")).toBeInTheDocument();
});

it("adds pictures to an action scene and shows them", async () => {
  const action = { ...project, mode: "action", scenes: [{ ...project.scenes[0], pictures: ["pic-1"] }] };
  json.mockImplementation(async (path: string) => {
    if (path.endsWith("/projects")) return [{ id: "p1", title: project.title, mode: "action", status: "planned", duration: 30, scenes: 1, versions: 0 }];
    if (path.endsWith("/projects/p1")) return action;
    return [];
  });
  URL.createObjectURL = vi.fn(() => "blob:picture");
  URL.revokeObjectURL = vi.fn();
  const fetcher = vi.mocked(apiFetch);
  fetcher.mockImplementation(async () => new Response("x", { status: 200 }));
  render(<VideoStudio orgId="org-a" />);
  fireEvent.click(await screen.findByRole("button", { name: /فانوس/ }));
  expect(await screen.findByAltText("Picture 1")).toBeTruthy();
  const file = new File(["x"], "a.png", { type: "image/png" });
  fireEvent.change(screen.getByLabelText(/Add pictures \(3 left\)/), { target: { files: [file] } });
  await waitFor(() => expect(fetcher.mock.calls.some(([path, init]) =>
    String(path).endsWith("/projects/p1/scenes/s1/pictures") && init?.method === "POST" && init.body === file)).toBe(true));
});

it("shows the price of real acting and buys only that amount", async () => {
  let current: Record<string, unknown> = { ...project };
  json.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/capabilities")) return { model_lab: { host: { cpu_count: 1, ram_available_gb: 1, gpu_vram_gb: 0, gpus: [] }, models: [], capabilities: {} },
      commercial_providers: [], acting: { configured: true, allowed: true, actors: [{ id: "veo-lite", name: "Veo", max_seconds: 8 }] } };
    if (path.endsWith("/projects")) return [{ id: "p1", title: project.title, mode: "cinematic", status: "planned", duration: 30, scenes: 1, versions: 0 }];
    const estimate = { provider: "acting", seconds: 6, usd: 0.3, clips: 1, needs_approval: true };
    if (path.endsWith("/engine")) {
      current = { ...project, provider: "acting", actor: { key: "veo-lite", voice: "actor", ceiling: 0 } };
      return { project: current, estimate };
    }
    if (path.endsWith("/estimate")) return estimate;
    if (path.endsWith("/projects/p1")) return current;
    return init ? {} : [];
  });
  render(<VideoStudio orgId="org-a" />);
  fireEvent.click(await screen.findByRole("button", { name: /فانوس/ }));
  fireEvent.click(await screen.findByRole("tab", { name: "Render queue" }));
  fireEvent.click(await screen.findByRole("button", { name: "Show the price" }));
  expect(json.mock.calls.some(([path]) => String(path).endsWith("/approvals"))).toBe(false);
  fireEvent.click(await screen.findByRole("button", { name: /Approve \$0\.30 and start/ }));
  await waitFor(() => expect(json).toHaveBeenCalledWith("/api/cinema/projects/p1/approvals", expect.objectContaining({
    body: JSON.stringify({ provider: "acting", usd: 0.3, confirm: true }) })));
  await waitFor(() => expect(json.mock.calls.some(([path]) => String(path).endsWith("/render"))).toBe(true));
});
