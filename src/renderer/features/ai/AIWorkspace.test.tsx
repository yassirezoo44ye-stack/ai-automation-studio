import { beforeEach, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";
import { apiFetch } from "../../utils/api";
import type * as ApiModule from "../../utils/api";
import i18n from "../../i18n";
import { AIWorkspace } from "./AIWorkspace";

const toast = vi.hoisted(() => vi.fn());
vi.mock("../../utils/api", async original => ({ ...await original<typeof ApiModule>(), apiFetch: vi.fn() }));
vi.mock("../../contexts/toast", () => ({ useToast: () => toast }));
vi.mock("./tabs/ChatTab", () => ({ ChatTab: () => null }));
vi.mock("./tabs/PlansTab", () => ({ PlansTab: () => null }));
vi.mock("./tabs/AgentsTab", () => ({ AgentsTab: () => null }));

beforeEach(async () => {
  vi.clearAllMocks();
  await i18n.changeLanguage("en");
  vi.mocked(apiFetch).mockImplementation(async path => path === "/api/projects"
    ? Response.json({ detail: "Forbidden" }, { status: 403 })
    : Response.json([]));
});

it("reports a failed project list instead of silently treating it as empty", async () => {
  render(<AIWorkspace />);

  await waitFor(() => expect(toast).toHaveBeenCalledWith(
    "Could not load projects. Check your connection or access and try again.",
    "err",
  ));
});
