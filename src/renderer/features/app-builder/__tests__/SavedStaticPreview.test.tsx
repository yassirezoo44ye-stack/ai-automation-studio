import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SavedStaticPreview } from "../components/SavedStaticPreview";
import { apiFetch, parseJSON } from "../../../utils/api";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../../utils/api", () => ({ apiFetch: vi.fn(), parseJSON: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe("saved HTML preview", () => {
  it("reads only the selected project's saved index on request", async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response(null));
    vi.mocked(parseJSON).mockResolvedValue({ path: "index.html", content: "<h1>Saved counter</h1>" });
    render(<SavedStaticPreview projectId="selected-project" />);
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.saved" }));
    expect(await screen.findByRole("button", { name: "staticPreview.close" })).toBeEnabled();
    expect(apiFetch).toHaveBeenCalledExactlyOnceWith("/api/projects/selected-project/files/index.html", {
      cache: "no-store", signal: expect.any(AbortSignal),
    });
    const frame = screen.getByTitle("staticPreview.frame");
    expect(frame).toHaveAttribute("sandbox", "allow-scripts");
    expect(frame).not.toHaveAttribute("srcdoc");
    expect(screen.getByText("staticPreview.savedHint")).toBeVisible();
  });

  it("distinguishes a missing file from an inaccessible file", async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(new Response(null, { status: 403 }));
    render(<SavedStaticPreview projectId="selected-project" />);
    const action = screen.getByRole("button", { name: "staticPreview.saved" });
    fireEvent.click(action);
    expect(await screen.findByRole("status")).toHaveTextContent("staticPreview.missing");
    fireEvent.click(action);
    expect(await screen.findByRole("alert")).toHaveTextContent("staticPreview.fileFailed");
    expect(screen.queryByTitle("staticPreview.frame")).not.toBeInTheDocument();
  });

  it("does not display stale HTML after leaving a project", async () => {
    let resolve: (r: Response) => void = () => { throw new Error("not called"); };
    vi.mocked(apiFetch).mockImplementationOnce(() => new Promise(r => { resolve = r; }));
    const view = render(<SavedStaticPreview key="first" projectId="first" />);
    fireEvent.click(screen.getByRole("button", { name: "staticPreview.saved" }));
    const signal = vi.mocked(apiFetch).mock.calls[0][1]?.signal;
    expect(signal?.aborted).toBe(false);
    view.rerender(<SavedStaticPreview key="second" projectId="second" />);
    expect(signal?.aborted).toBe(true);
    resolve(new Response(null));
    await waitFor(() => expect(screen.getByRole("button", { name: "staticPreview.saved" })).toBeEnabled());
    expect(parseJSON).not.toHaveBeenCalled();
    expect(screen.queryByTitle("staticPreview.frame")).not.toBeInTheDocument();
  });
});
