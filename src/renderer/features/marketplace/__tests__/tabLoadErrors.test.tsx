/** A failed request must read as a failure with a retry, never as "nothing here". */
import { render, screen, fireEvent } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("../../../shared/utils/api", () => ({
  apiFetch,
  parseJSON: (r: { body: unknown }) => Promise.resolve(r.body),
}));
vi.mock("../../../contexts/toast", () => ({ useToast: () => vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));

import { DependenciesTab } from "../tabs/DependenciesTab";
import { ReviewsTab } from "../tabs/ReviewsTab";
import { VersionsTab } from "../tabs/VersionsTab";
import { ResourceUsageTab } from "../../sandbox/tabs/ResourceUsageTab";

const usage = { backend: "docker", status: "running", cpu_seconds_used: 1, memory_mb_peak: 2 };
const cases: [string, React.ReactElement, string, unknown, string][] = [
  ["reviews", <ReviewsTab key="r" listingId="1" />, "reviews.loadFailed", [], "reviews.empty"],
  ["versions", <VersionsTab key="v" listingId="1" currentVersion="1" canManage={false} onRolledBack={vi.fn()} />, "versions.loadFailed", [], "versions.empty"],
  ["dependencies", <DependenciesTab key="d" listingId="1" />, "dependencies.loadFailed", [], "dependencies.empty"],
  ["resource usage", <ResourceUsageTab key="u" workerId="1" />, "resourceUsage.loadFailed", usage, "docker"],
];

describe("load failures", () => {
  beforeEach(() => apiFetch.mockReset());

  it.each(cases)("%s: shows the error, then recovers on retry", async (_name, element, message, body, afterRetry) => {
    apiFetch.mockResolvedValueOnce({ ok: false }).mockResolvedValue({ ok: true, body });
    render(element);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(screen.queryByText(afterRetry)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "actions.retry" }));
    expect(await screen.findByText(afterRetry)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
