import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { apiFetch } from "../../../shared/utils/api";
import type * as ApiModule from "../../../shared/utils/api";
import i18n from "../../../i18n";
import { PackageTab } from "./PackageTab";

vi.mock("../../../shared/utils/api", async original => ({ ...await original<typeof ApiModule>(), apiFetch: vi.fn() }));

beforeEach(async () => {
  vi.clearAllMocks();
  await i18n.changeLanguage("en");
});

it("shows a retryable file load error instead of a zero-file result", async () => {
  let failFiles = true;
  vi.mocked(apiFetch).mockImplementation(async path => {
    if (path.includes("/files")) {
      return failFiles
        ? Response.json({ detail: "Forbidden" }, { status: 403 })
        : Response.json({ files: [{ path: "src/main.py", size: 1024 }] });
    }
    return Response.json({ ok: true, checks: [] });
  });

  render(<PackageTab projects={[]} projectId="project-1" onToast={vi.fn()} />);

  expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load project files/);
  expect(screen.queryByText("src/main.py")).not.toBeInTheDocument();

  failFiles = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("src/main.py")).toBeInTheDocument();
});
