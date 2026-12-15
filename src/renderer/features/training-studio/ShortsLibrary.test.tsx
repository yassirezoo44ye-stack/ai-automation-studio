import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type * as Api from "../../shared/utils/api";
import { apiFetch, apiJSON } from "../../shared/utils/api";
import { ShortsLibrary } from "./ShortsLibrary";
import i18n from "../../i18n";

vi.mock("../../shared/utils/api", async load => ({ ...await load<typeof Api>(), apiFetch: vi.fn(), apiJSON: vi.fn() }));
const list = vi.mocked(apiJSON);
const request = vi.mocked(apiFetch);
const video = new Blob(["fixture"], { type: "video/mp4" });
const row = { id: "abc", name: "flow-short.mp4", size: video.size, created_at: "2026-12-13T09:45:00.000Z" };

beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage("en");
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {
    createObjectURL: vi.fn(() => "blob:saved-short"),
    revokeObjectURL: vi.fn(),
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("saves only on request and passes the real buffer to the scoped library", async () => {
  list.mockResolvedValueOnce(row);
  render(<ShortsLibrary orgId="org-a" rendered={video} />);
  expect(list).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Save in Flow" }));
  expect(await screen.findByText("Video saved privately in Flow.")).toBeInTheDocument();
  expect(list).toHaveBeenCalledWith(expect.stringMatching(/\/shorts\/saved\?name=/), expect.objectContaining({
    method: "POST", headers: { "X-Organization-Id": "org-a", "Content-Type": "video/mp4" }, body: video,
  }));
});

it("opens a saved video and passes its file to the share sheet only after click", async () => {
  const share = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { ...navigator, share, canShare: vi.fn(() => true) });
  list.mockResolvedValueOnce([row]);
  request.mockResolvedValueOnce({ ok: true, headers: new Headers({ "Content-Type": "video/mp4" }), blob: async () => video } as Response);
  render(<ShortsLibrary orgId="org-a" rendered={null} />);
  fireEvent.click(screen.getByRole("button", { name: "My saved videos" }));
  fireEvent.click(await screen.findByRole("button", { name: "Open" }));
  expect(await screen.findByRole("link", { name: "Download MP4" })).toHaveAttribute("href", "blob:saved-short");
  expect(share).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Share video file" }));
  await waitFor(() => expect(share).toHaveBeenCalledTimes(1));
  const file = share.mock.calls[0][0].files[0];
  expect(file).toMatchObject({ name: "flow-short.mp4", type: "video/mp4", size: video.size });
  expect(await screen.findByText("File handed to the share sheet.")).toBeInTheDocument();
});

it("offers downloading when sharing files is unavailable without writing anything", async () => {
  vi.stubGlobal("navigator", { ...navigator, share: undefined, canShare: undefined });
  render(<ShortsLibrary orgId="org-a" rendered={video} />);
  fireEvent.click(screen.getByRole("button", { name: "Share video file" }));
  expect(await screen.findByText(/Download the MP4/)).toBeInTheDocument();
  expect(request).not.toHaveBeenCalled();
  expect(list).not.toHaveBeenCalled();
});
