import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ShortsExport } from "./ShortsExport";
import { previewShortNarration, renderShort } from "./services/trainingService";
import i18n from "../../i18n";

vi.mock("./services/trainingService", () => ({ renderShort: vi.fn(), previewShortNarration: vi.fn() }));
afterEach(() => vi.unstubAllGlobals());

it("keeps scene captions in order and exposes the downloaded video after success", async () => {
  await i18n.changeLanguage("en");
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {
    createObjectURL: vi.fn(() => "blob:short"),
    revokeObjectURL: vi.fn(),
  }));
  vi.mocked(renderShort).mockResolvedValue(new Blob(["video"], { type: "video/mp4" }));
  const { unmount } = render(<ShortsExport />);
  fireEvent.click(screen.getByRole("button", { name: "Add scene" }));
  const captions = screen.getAllByLabelText("Caption");
  fireEvent.change(captions[0], { target: { value: "المشهد الأول" } });
  fireEvent.change(captions[1], { target: { value: "المشهد الثاني" } });
  fireEvent.submit(screen.getByRole("button", { name: "Export MP4" }).closest("form")!);
  expect(await screen.findByRole("link", { name: "Download MP4" })).toHaveAttribute("href", "blob:short");
  const [payload] = vi.mocked(renderShort).mock.calls[0];
  expect(payload.getAll("captions")).toEqual(["المشهد الأول", "المشهد الثاني"]);
  unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:short");
});

it("shows a rejected export and keeps the draft available for retry", async () => {
  await i18n.changeLanguage("en");
  vi.mocked(renderShort).mockRejectedValue(new Error("Video renderer is busy."));
  render(<ShortsExport />);
  fireEvent.change(screen.getByLabelText("Caption"), { target: { value: "المشهد الأول" } });
  const submit = screen.getByRole("button", { name: "Export MP4" });
  fireEvent.submit(submit.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("Video renderer is busy.");
  await waitFor(() => expect(submit).toBeEnabled());
  expect(screen.getByLabelText("Caption")).toHaveValue("المشهد الأول");
  expect(screen.queryByRole("link", { name: "Download MP4" })).toBeNull();
});

it("sends captions for AI narration only after the user opts in", async () => {
  await i18n.changeLanguage("en");
  vi.mocked(renderShort).mockClear();
  vi.mocked(renderShort).mockRejectedValue(new Error("AI narration is unavailable."));
  render(<ShortsExport />);
  const audio = document.querySelector<HTMLInputElement>('input[name="narration"]')!;
  expect(audio).toBeRequired();
  fireEvent.click(screen.getByRole("checkbox", { name: "Generate narration from captions" }));
  expect(audio).toBeDisabled();
  expect(screen.getByText(/Narration text is sent to OpenAI/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Caption"), { target: { value: "المشهد الأول" } });
  fireEvent.submit(screen.getByRole("button", { name: "Export MP4" }).closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("AI narration is unavailable.");
  const [payload] = vi.mocked(renderShort).mock.calls[0];
  expect(payload.get("synthesize")).toBe("true");
  expect(payload.get("speech_texts")).toBe("");
  expect(payload.has("narration")).toBe(false);
});

it("explicitly selects local Piper and sends its provider choice", async () => {
  await i18n.changeLanguage("en");
  vi.mocked(renderShort).mockClear();
  vi.mocked(renderShort).mockRejectedValue(new Error("Local Piper is unavailable."));
  render(<ShortsExport />);
  fireEvent.click(screen.getByRole("checkbox", { name: "Generate narration from captions" }));
  fireEvent.change(screen.getByRole("combobox", { name: "Narration engine" }), {
    target: { value: "piper" },
  });
  expect(screen.getByText(/Text stays on the server/)).toBeVisible();
  const submit = screen.getByRole("button", { name: "Export MP4" });
  fireEvent.submit(submit.closest("form")!);
  await screen.findByRole("alert");
  expect(vi.mocked(renderShort).mock.calls[0][0].get("speech_provider")).toBe("piper");
});

it("previews Piper audio using only the selected scene text", async () => {
  await i18n.changeLanguage("en");
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {
    createObjectURL: vi.fn(() => "blob:narration"),
    revokeObjectURL: vi.fn(),
  }));
  vi.mocked(previewShortNarration).mockResolvedValue(new Blob(["voice"], { type: "audio/wav" }));
  render(<ShortsExport />);
  fireEvent.click(screen.getByRole("checkbox", { name: "Generate narration from captions" }));
  fireEvent.change(screen.getByRole("combobox", { name: "Narration engine" }), {
    target: { value: "piper" },
  });
  fireEvent.change(screen.getByLabelText("Caption"), { target: { value: "افحص البطارية" } });
  fireEvent.click(screen.getByRole("button", { name: "Preview narration" }));
  expect(await screen.findByLabelText("Preview narration")).toHaveAttribute("src", "blob:narration");
  expect(previewShortNarration).toHaveBeenCalledWith("افحص البطارية", expect.any(AbortSignal));
  const download = screen.getByRole("link", { name: "Download narration sample (WAV)" });
  expect(download).toHaveAttribute("href", "blob:narration");
  expect(download).toHaveAttribute("download", "narration-scene-1.wav");
  vi.mocked(renderShort).mockClear();
  vi.mocked(renderShort).mockRejectedValue(new Error("Retry export"));
  const submit = screen.getByRole("button", { name: "Export MP4" });
  fireEvent.submit(submit.closest("form")!);
  await screen.findByRole("alert");
  const [payload] = vi.mocked(renderShort).mock.calls[0];
  expect(payload.get("preview_scene")).toBe("0");
  expect(payload.get("preview_audio")).toBeInstanceOf(File);
  fireEvent.change(screen.getByLabelText("Caption"), { target: { value: "تحقق من حالة البطارية" } });
  expect(screen.queryByRole("link", { name: "Download narration sample (WAV)" })).toBeNull();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:narration");
});

it("keeps separate audio previews and sends all matching scenes in order", async () => {
  await i18n.changeLanguage("en");
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {
    createObjectURL: vi.fn().mockReturnValueOnce("blob:first").mockReturnValueOnce("blob:second"),
    revokeObjectURL: vi.fn(),
  }));
  vi.mocked(previewShortNarration).mockResolvedValue(new Blob(["voice"], { type: "audio/wav" }));
  vi.mocked(renderShort).mockClear().mockRejectedValue(new Error("Test export"));
  render(<ShortsExport />);
  fireEvent.click(screen.getByRole("checkbox", { name: "Generate narration from captions" }));
  fireEvent.change(screen.getByRole("combobox", { name: "Narration engine" }), {
    target: { value: "piper" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add scene" }));
  const captions = screen.getAllByLabelText("Caption");
  fireEvent.change(captions[0], { target: { value: "المشهد الأول" } });
  fireEvent.change(captions[1], { target: { value: "المشهد الثاني" } });
  const previews = screen.getAllByRole("button", { name: "Preview narration" });
  fireEvent.click(previews[0]);
  await screen.findByRole("link", { name: "Download narration sample (WAV)" });
  const firstAudio = screen.getByLabelText("Preview narration");
  Object.defineProperty(firstAudio, "duration", { configurable: true, value: 12 });
  fireEvent.loadedMetadata(firstAudio);
  expect(screen.getByText(/Known duration: 12.00 seconds from 1 of 2/)).toBeVisible();
  fireEvent.click(previews[1]);
  await waitFor(() => expect(screen.getAllByRole("link", { name: "Download narration sample (WAV)" })).toHaveLength(2));
  const secondAudio = screen.getAllByLabelText("Preview narration")[1];
  for (const [duration, hint] of [
    [10, /22.00 seconds. Extend narration/],
    [18, /30.00 seconds. Within the 30–60/],
    [48, /60.00 seconds. Within the 30–60/],
    [49, /61.00 seconds, already over 60/],
  ] as const) {
    Object.defineProperty(secondAudio, "duration", { configurable: true, value: duration });
    fireEvent.loadedMetadata(secondAudio);
    expect(screen.getByText(hint)).toBeVisible();
  }
  fireEvent.submit(screen.getByRole("button", { name: "Export MP4" }).closest("form")!);
  await screen.findByRole("alert");
  const [payload] = vi.mocked(renderShort).mock.calls[0];
  expect(payload.getAll("preview_scene")).toEqual(["0", "1"]);
  expect(payload.getAll("preview_audio")).toHaveLength(2);
});

it("loads five editable scenes and exports the Flow promo preset", async () => {
  await i18n.changeLanguage("en");
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {
    createObjectURL: vi.fn(() => "blob:promo"),
    revokeObjectURL: vi.fn(),
  }));
  vi.mocked(renderShort).mockClear();
  vi.mocked(renderShort).mockResolvedValue(new Blob(["video"], { type: "video/mp4" }));

  render(<ShortsExport />);
  const opening = new Blob(["opening"], { type: "image/jpeg" });
  const fetchOpening = vi.fn().mockResolvedValue(new Response(opening, { headers: { "content-type": "image/jpeg" } }));
  vi.stubGlobal("fetch", fetchOpening);
  fireEvent.click(screen.getByRole("button", { name: "Cinematic Flow promo · 45 seconds" }));
  expect(screen.getByText("Opening · 4 s")).toBeInTheDocument();
  const captions = screen.getAllByLabelText("Caption");
  expect(captions).toHaveLength(5);
  expect(captions[0]).toHaveValue("Got a project idea? What’s your first step?");
  expect(screen.queryByRole("button", { name: "Add scene" })).toBeNull();
  fireEvent.change(captions[0], { target: { value: "ابدأ بفكرتك" } });
  fireEvent.submit(screen.getByRole("button", { name: "Export MP4" }).closest("form")!);

  expect(await screen.findByRole("link", { name: "Download MP4" }))
    .toHaveAttribute("download", "flow-promo.mp4");
  const [payload] = vi.mocked(renderShort).mock.calls[0];
  expect(fetchOpening).toHaveBeenCalledWith("/flow-promo-opening.jpg", expect.any(Object));
  expect(payload.getAll("visuals")).toHaveLength(5);
  expect((payload.getAll("visuals")[0] as File).name).toBe("flow-opening.jpg");
  expect(payload.get("preset")).toBe("flow-promo");
  expect(payload.getAll("captions")[0]).toBe("ابدأ بفكرتك");
});
