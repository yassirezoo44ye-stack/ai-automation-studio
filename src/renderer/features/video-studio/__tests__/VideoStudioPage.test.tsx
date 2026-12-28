import { act, render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { ToastCtx } from "../../../contexts/toast";
import type * as Service from "../videoStudioService";

let orgId: string | null = "org-1";
vi.mock("../../../contexts/OrgContext", () => ({
  useOrg: () => ({ currentOrgId: orgId }),
}));

vi.mock("../videoStudioService", async () => {
  const actual = await vi.importActual<typeof Service>("../videoStudioService");
  return {
    ...actual,
    videoStudio: {
      providers: vi.fn(), projects: vi.fn(), project: vi.fn(), create: vi.fn(), saveStoryboard: vi.fn(),
      writeScript: vi.fn(), render: vi.fn(), cancel: vi.fn(), regenerate: vi.fn(), decide: vi.fn(),
      costs: vi.fn(), assets: vi.fn(), uploadAsset: vi.fn(), blobUrl: vi.fn(), createCharacter: vi.fn(),
      uploadVoice: vi.fn(), toggleVoice: vi.fn(), deleteVoice: vi.fn(),
    },
  };
});

import { VideoStudioPage } from "../VideoStudioPage";
import { videoStudio, type Project } from "../videoStudioService";

const vs = vi.mocked(videoStudio);
const toast = vi.fn();

const STAGES = ["idea", "script", "storyboard", "characters", "scenes", "motion", "voice", "editing",
  "quality_review", "export"];

function project(over: Partial<Project> = {}): Project {
  return {
    id: "p1", title: "The Last Lantern", idea: "", format: "cinematic", aspect: "9:16", language: "en",
    stage: "export", status: "ready", budget_usd: 0, spent_usd: 0, updated_at: "2026-12-22T10:00:00Z",
    storyboard: {
      title: "The Last Lantern", language: "en", format: "cinematic", aspect: "9:16", transition_seconds: 0.6,
      scenes: [
        { id: "s1", title: "Dusk", seconds: 6, mode: "t2v", prompt: "a traveller on a dune", camera: "wide_shot", plate: "" },
        { id: "s2", title: "Ruins", seconds: 6, plate: "ruins", camera: "tracking" },
      ],
    },
    storyboard_rev: 1, last_error: null,
    scenes: [
      { scene_id: "s1", position: 0, status: "done", provider_id: "flow_native", attempts: 1, cost_usd: 0, last_error: null, has_clip: true,
        qa: { ok: true, native: { prompt_alignment: 0.3357 } } },
      { scene_id: "s2", position: 1, status: "failed", provider_id: "flow_local", attempts: 3, cost_usd: 0, last_error: "bad frame", has_clip: false },
    ],
    jobs: [], versions: [], approvals: [], stages: STAGES,
    ...over,
  };
}

function setup() {
  return render(<ToastCtx.Provider value={toast}><VideoStudioPage /></ToastCtx.Provider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  orgId = "org-1";
  vs.projects.mockResolvedValue([{ id: "p1", title: "The Last Lantern", format: "cinematic", aspect: "9:16",
    stage: "export", status: "ready", budget_usd: 0, spent_usd: 0, updated_at: "", versions: 1 }]);
  vs.project.mockResolvedValue(project());
  vs.assets.mockResolvedValue([]);
  vs.providers.mockResolvedValue([]);
});

describe("VideoStudioPage", () => {
  it("asks for an organization before loading anything", () => {
    orgId = null;
    setup();
    expect(screen.getByText("Choose an organization")).toBeInTheDocument();
    expect(vs.projects).not.toHaveBeenCalled();
  });

  it("discards a late project list from a previous organization", async () => {
    const oldList = [{ id: "old", title: "Private old project", format: "cinematic" as const,
      aspect: "9:16" as const, stage: "idea", status: "ready", budget_usd: 0,
      spent_usd: 0, updated_at: "", versions: 0 }];
    let resolveOld!: (list: typeof oldList) => void;
    vs.projects.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve; }));
    const view = setup();
    expect(vs.projects).toHaveBeenCalledTimes(1);
    orgId = "org-2";
    view.rerender(<ToastCtx.Provider value={toast}><VideoStudioPage /></ToastCtx.Provider>);
    await screen.findByRole("heading", { name: "The Last Lantern" });
    await act(async () => { resolveOld(oldList); });
    expect(screen.queryByText("Private old project")).not.toBeInTheDocument();
    expect(vs.project).not.toHaveBeenCalledWith("old");
  });

  it("shows the pipeline and a timeline with per-scene status and errors", async () => {
    setup();
    expect(await screen.findByRole("heading", { name: "The Last Lantern" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Production pipeline" })).toBeInTheDocument();
    expect(screen.getByText("Export").closest("li")).toHaveAttribute("aria-current", "step");
    const timeline = screen.getByRole("list", { name: "Timeline" });
    const items = within(timeline).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(within(items[1]).getByText("bad frame")).toBeInTheDocument();
    expect(within(items[0]).getByText("Generated (open model)")).toBeInTheDocument();
    expect(within(items[0]).getByText(/match 0\.34/)).toBeInTheDocument();
    expect(within(items[1]).getByText("Still + camera")).toBeInTheDocument();
  });

  it("re-renders a single scene", async () => {
    vs.regenerate.mockResolvedValue({ status: "pending" });
    setup();
    await screen.findByRole("list", { name: "Timeline" });
    fireEvent.click(screen.getAllByRole("button", { name: "Re-render this scene only" })[1]);
    await waitFor(() => expect(vs.regenerate).toHaveBeenCalledWith("p1", "s2"));
  });

  it("starts preview and final renders", async () => {
    vs.render.mockResolvedValue({ job_id: "j1" });
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /Preview \(720p\)/ }));
    await waitFor(() => expect(vs.render).toHaveBeenCalledWith("p1", "preview"));
  });

  it("never spends without an explicit approval", async () => {
    vs.project.mockResolvedValue(project({
      status: "awaiting_approval",
      approvals: [{ id: "a1", kind: "spend", amount_usd: 1.25, status: "pending",
        detail: { scene_id: "s2", provider_id: "kling", seconds: 5 } }],
    }));
    vs.decide.mockResolvedValue({ status: "approved" });
    setup();
    expect(await screen.findByText("Approve $1.25 for a paid scene?")).toBeInTheDocument();
    expect(vs.decide).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Approve and continue/ }));
    await waitFor(() => expect(vs.decide).toHaveBeenCalledWith("p1", "a1", true));
  });

  it("keeps a bad storyboard edit local and explains why", async () => {
    setup();
    await screen.findByRole("list", { name: "Timeline" });
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Storyboard (JSON)"), { target: { value: "{ nope" } });
    fireEvent.click(screen.getByRole("button", { name: /Save storyboard/ }));
    expect(await screen.findByText(/Storyboard is not valid JSON/)).toBeInTheDocument();
    expect(vs.saveStoryboard).not.toHaveBeenCalled();
  });

  it("keeps the storyboard draft editable after a failed save", async () => {
    vs.saveStoryboard.mockRejectedValueOnce(new Error("Save unavailable"));
    setup();
    await screen.findByRole("list", { name: "Timeline" });
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const draft = JSON.stringify({ ...project().storyboard, title: "Edited draft" });
    fireEvent.change(screen.getByLabelText("Storyboard (JSON)"), { target: { value: draft } });
    fireEvent.click(screen.getByRole("button", { name: /Save storyboard/ }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Save unavailable", "err"));
    const editor = screen.getByLabelText("Storyboard (JSON)");
    expect(editor).toHaveValue(draft);
    expect(editor).not.toHaveAttribute("readonly");
    expect(screen.getByRole("button", { name: /Save storyboard/ })).toBeEnabled();
  });

  it("validates the new-project form", async () => {
    vs.create.mockResolvedValue(project({ id: "p2" }));
    setup();
    fireEvent.click(await screen.findByRole("button", { name: /New video/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Create$/ }));
    expect(await screen.findByText("Give the video a title.")).toBeInTheDocument();
    expect(vs.create).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Ad" } });
    fireEvent.click(screen.getByRole("button", { name: /^Create$/ }));
    await waitFor(() => expect(vs.create).toHaveBeenCalledWith(expect.objectContaining({ title: "Ad", budget_usd: 0 })));
  });

  it("plays a version with a captions track", async () => {
    vs.project.mockResolvedValue(project({
      versions: [{ id: "v1", version: 1, seconds: 30, bytes: 11_000_000, quality: "final", cost_usd: 0, sha256: "x", created_at: "" }],
    }));
    vs.blobUrl.mockImplementation(async (path: string) => (path.endsWith(".vtt") ? "blob:vtt" : "blob:video"));
    setup();
    fireEvent.click(await screen.findByRole("tab", { name: "Versions" }));
    const video = await screen.findByLabelText("Video version 1");
    await waitFor(() => expect(video.querySelector("track")).toHaveAttribute("src", "blob:vtt"));
    expect(video).toHaveAttribute("src", "blob:video");
  });

  it("does not show a late video from a previously selected version", async () => {
    const v1 = { id: "v1", version: 1, seconds: 30, bytes: 100, quality: "final", cost_usd: 0, sha256: "x", created_at: "" };
    vs.project.mockResolvedValue(project({ versions: [v1, { ...v1, id: "v2", version: 2 }] }));
    let resolveOld!: (url: string) => void;
    vs.blobUrl.mockImplementation(path => {
      if (path.endsWith("/1/video")) return new Promise(resolve => { resolveOld = resolve; });
      return Promise.resolve(path.endsWith(".vtt") ? "blob:captions" : "blob:new-video");
    });
    setup();
    fireEvent.click(await screen.findByRole("tab", { name: "Versions" }));
    await waitFor(() => expect(vs.blobUrl).toHaveBeenCalledWith("/projects/p1/versions/1/video"));
    fireEvent.click(screen.getByRole("button", { name: /v2/ }));
    const video = await screen.findByLabelText("Video version 2");
    await act(async () => { resolveOld("blob:old-video"); });
    expect(video).toHaveAttribute("src", "blob:new-video");
    expect(screen.queryByLabelText("Video version 1")).not.toBeInTheDocument();
  });
});

describe("Private recorded voice", () => {
  function spoken(over: Partial<Project> = {}) {
    const base = project();
    return project({ voice_recordings: [], storyboard: { ...base.storyboard!,
      scenes: base.storyboard!.scenes.map(s => ({ ...s, narration: `Narration ${s.title}` })) }, ...over });
  }

  it("uploads one episode or one line with the exact current revision", async () => {
    vs.project.mockResolvedValue(spoken());
    vs.uploadVoice.mockResolvedValue(spoken());
    setup();
    const episode = await screen.findByLabelText("Upload whole episode recording");
    const file = new File(["fixture"], "episode.m4a", { type: "audio/mp4" });
    fireEvent.change(episode, { target: { files: [file] } });
    await waitFor(() => expect(vs.uploadVoice).toHaveBeenCalledWith("p1", 1, file, undefined));
    await waitFor(() => expect(episode).toBeEnabled());
    const line = screen.getByLabelText("Upload recording: Dusk");
    fireEvent.change(line, { target: { files: [file] } });
    await waitFor(() => expect(vs.uploadVoice).toHaveBeenCalledWith("p1", 1, file, "s1"));
  });

  it("displays extended time, previews private audio, and reverts to generated voice", async () => {
    const v = { scene_id: "s1", duration_ms: 6200, enabled: true, can_enable: true,
      effective_seconds: 7.4, updated_at: "2026-12-28T10:00:00Z" };
    vs.project.mockResolvedValue(spoken({ voice_recordings: [v] }));
    vs.toggleVoice.mockResolvedValue(spoken({ voice_recordings: [{ ...v, enabled: false, effective_seconds: 6 }] }));
    vs.blobUrl.mockResolvedValue("blob:private-audio");
    setup();
    expect(await screen.findByText("Your voice")).toBeInTheDocument();
    expect(screen.getByText(/Scene extended to 7.4s/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Listen to recording" }));
    await waitFor(() => expect(vs.blobUrl).toHaveBeenCalledWith("/projects/p1/voices/s1/audio"));
    expect(await screen.findByLabelText("Listen to recording")).toHaveAttribute("src", "blob:private-audio");
    vs.project.mockResolvedValue(spoken({ voice_recordings: [{ ...v, enabled: false, effective_seconds: 6 }] }));
    fireEvent.click(screen.getByRole("button", { name: "Use generated voice" }));
    await waitFor(() => expect(vs.toggleVoice).toHaveBeenCalledWith("p1", 1, "s1", false));
    expect(await screen.findByRole("button", { name: "Use saved recording" })).toBeInTheDocument();
  });

  it("does not expose upload controls while the video is rendering", async () => {
    vs.project.mockResolvedValue(spoken({ status: "rendering" }));
    setup();
    expect(await screen.findByLabelText("Upload whole episode recording")).toBeDisabled();
    expect(screen.getByLabelText("Upload recording: Dusk")).toBeDisabled();
  });
});

describe("Character Engine in the library", () => {
  it("offers AI character creation only when the native engine is ready", async () => {
    vs.providers.mockResolvedValue([{ id: "flow_native", name: "Flow native", kind: "local", capabilities: [],
      cost_per_second_usd: 0, max_seconds_per_clip: 20, hardware: null, status: "ready", status_detail: "", notes: "" }]);
    vs.createCharacter.mockResolvedValue({ id: "c1", kind: "character", name: "noor", description: "", bytes: 1 });
    setup();
    await screen.findByRole("heading", { name: "The Last Lantern" });
    fireEvent.click(document.querySelectorAll(".workspace-details summary")[0]);   // open the library section
    const btn = await screen.findByRole("button", { name: "Create with AI" });
    expect(btn).toBeDisabled();
    fireEvent.change(screen.getByLabelText("New character name"), { target: { value: "noor" } });
    fireEvent.change(screen.getByLabelText("Describe the character"), { target: { value: "a hooded traveller with a lantern" } });
    fireEvent.click(btn);
    await waitFor(() => expect(vs.createCharacter).toHaveBeenCalledWith("noor", "a hooded traveller with a lantern"));
  });

  it("hides it when the native engine is not configured", async () => {
    setup();
    await screen.findByRole("heading", { name: "The Last Lantern" });
    fireEvent.click(document.querySelectorAll(".workspace-details summary")[0]);
    await screen.findByText(/Character Library and Scene Library/);
    expect(screen.queryByRole("button", { name: "Create with AI" })).not.toBeInTheDocument();
  });
});
