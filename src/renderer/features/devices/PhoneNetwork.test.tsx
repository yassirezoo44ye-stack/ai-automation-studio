import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PhoneNetwork } from "./PhoneNetwork";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

describe("Phone network UI", () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
  it("makes no background probe; verifies frontend on explicit action", async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ schema: "flow.network-probe.v1", service: "flow-frontend" })));
    vi.stubGlobal("fetch", fetcher);
    const { container } = render(<PhoneNetwork />);
    const details = container.querySelector("details");
    if (details) details.open = true;
    expect(fetcher).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "phoneNetwork.check" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("phoneNetwork.reachable"));
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("shows an unverified result rather than false success", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 503 })));
    const { container } = render(<PhoneNetwork />);
    const details = container.querySelector("details");
    if (details) details.open = true;
    fireEvent.click(screen.getByRole("button", { name: "phoneNetwork.check" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("phoneNetwork.unexpected"));
  });
});
