import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SavedStaticPreview } from "../components/SavedStaticPreview";
import { apiFetch, parseJSON } from "../../../utils/api";

const revision = "a".repeat(64);

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../../utils/api", () => ({ apiFetch: vi.fn(), parseJSON: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function view(id = "selected-project", editing = false, onEdit = vi.fn()) {
  return (
    <SavedStaticPreview key={id} projectId={id} editing={editing} onEdit={onEdit}>
      <textarea aria-label="Idea" />
    </SavedStaticPreview>
  );
}

describe("saved HTML preview", () => {
  it("offers a completed snapshot first, without running it until requested", async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response(null));
    vi.mocked(parseJSON).mockResolvedValue({ path: "index.html", content: "<h1>Durable counter</h1>", revision });
    const onEdit = vi.fn();
    const rendered = render(view("selected-project", false, onEdit));
    expect(await screen.findByRole("heading", { name: "staticPreview.resumeTitle" })).toBeVisible();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByTitle("staticPreview.frame")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.resumeAction" }));
    const frame = await screen.findByTitle("staticPreview.frame");
    expect(frame).toHaveAttribute("sandbox", "allow-scripts");
    expect(frame).not.toHaveAttribute("srcdoc");
    expect(apiFetch).toHaveBeenCalledExactlyOnceWith("/api/projects/selected-project/static-preview", {
      cache: "no-store", signal: expect.any(AbortSignal),
    });
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.close" }));
    expect(screen.queryByTitle("staticPreview.frame")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.editIdea" }));
    expect(onEdit).toHaveBeenCalledTimes(1);
    rendered.rerender(view("selected-project", true, onEdit));
    expect(screen.getByRole("textbox")).toBeVisible();
  });

  it("exposes the idea if no saved snapshot exists and only checks old workspace files on request", async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(new Response(null));
    vi.mocked(parseJSON).mockResolvedValue({ path: "index.html", content: "<h1>Legacy counter</h1>" });
    render(view());
    expect(await screen.findByRole("textbox")).toBeVisible();
    expect(apiFetch).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.saved" }));
    expect(await screen.findByText("staticPreview.savedHint")).toBeVisible();
    expect(apiFetch).toHaveBeenLastCalledWith("/api/projects/selected-project/files/index.html", {
      cache: "no-store", signal: expect.any(AbortSignal),
    });
  });

  it("keeps editing available on error and never falls back on permission errors", async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response(null, { status: 403 }));
    render(view());
    expect(await screen.findByRole("alert")).toHaveTextContent("staticPreview.fileFailed");
    expect(screen.getByRole("textbox")).toBeVisible();
    expect(screen.queryByTitle("staticPreview.frame")).not.toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledTimes(1);
  });

  it("keeps the saved preview available when its ZIP download fails", async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(new Response(null))
      .mockResolvedValueOnce(new Response(null, { status: 404 }));
    vi.mocked(parseJSON).mockResolvedValue({ path: "index.html", content: "<h1>Durable counter</h1>", revision });
    render(view());
    fireEvent.click(await screen.findByRole("button", { name: "staticPreview.download" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("staticPreview.downloadFailed");
    expect(apiFetch).toHaveBeenLastCalledWith(`/api/projects/selected-project/static-preview/download?revision=${revision}`, {
      cache: "no-store", signal: expect.any(AbortSignal),
    });
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.resumeAction" }));
    expect(await screen.findByTitle("staticPreview.frame")).toHaveAttribute("sandbox", "allow-scripts");
  });

  it("requires an explicit refresh when the saved version has changed", async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(new Response(null))
      .mockResolvedValueOnce(new Response(null, { status: 409 })).mockResolvedValueOnce(new Response(null));
    vi.mocked(parseJSON).mockResolvedValueOnce({ path: "index.html", content: "<h1>Old</h1>", revision })
      .mockResolvedValueOnce({ path: "index.html", content: "<h1>New</h1>", revision: "b".repeat(64) });
    render(view());
    fireEvent.click(await screen.findByRole("button", { name: "staticPreview.download" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("staticPreview.versionChanged");
    expect(apiFetch).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.refreshVersion" }));
    expect(await screen.findByRole("button", { name: "staticPreview.download" })).toBeEnabled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(apiFetch).toHaveBeenLastCalledWith("/api/projects/selected-project/static-preview", {
      cache: "no-store", signal: expect.any(AbortSignal),
    });
  });

  it("never shows a snapshot download for a legacy workspace preview", async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(new Response(null, { status: 404 })).mockResolvedValueOnce(new Response(null));
    vi.mocked(parseJSON).mockResolvedValue({ path: "index.html", content: "<h1>Workspace draft</h1>" });
    render(view());
    fireEvent.click(await screen.findByRole("button", { name: "staticPreview.saved" }));
    expect(await screen.findByText("staticPreview.savedHint")).toBeVisible();
    expect(screen.queryByRole("button", { name: "staticPreview.download" })).not.toBeInTheDocument();
  });

  it("offers editing even when a snapshot check is still pending", () => {
    vi.mocked(apiFetch).mockImplementation(() => new Promise(() => {}));
    const onEdit = vi.fn();
    render(view("selected-project", false, onEdit));
    expect(screen.getByRole("status")).toHaveTextContent("staticPreview.checking");
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.editIdea" }));
    expect(onEdit).toHaveBeenCalledTimes(1);
  });

  it("discards an in-flight snapshot response after leaving a project", async () => {
    let resolve: (r: Response) => void = () => { throw new Error("not called"); };
    vi.mocked(apiFetch).mockImplementationOnce(() => new Promise(r => { resolve = r; }))
      .mockResolvedValueOnce(new Response(null, { status: 404 }));
    const rendered = render(view("first"));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    const signal = vi.mocked(apiFetch).mock.calls[0][1]?.signal;
    expect(signal?.aborted).toBe(false);
    rendered.rerender(view("second"));
    expect(signal?.aborted).toBe(true);
    resolve(new Response(null));
    await waitFor(() => expect(screen.getByRole("textbox")).toBeVisible());
    expect(parseJSON).not.toHaveBeenCalled();
    expect(screen.queryByTitle("staticPreview.frame")).not.toBeInTheDocument();
  });
});
