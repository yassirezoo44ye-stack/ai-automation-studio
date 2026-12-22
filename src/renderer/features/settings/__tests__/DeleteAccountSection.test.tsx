import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";

const logout = vi.fn(async () => {});
vi.mock("../../../contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: "u1", email: "owner@example.com" }, logout }),
}));
vi.mock("../../../utils/api", () => ({ apiFetch: vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

import { apiFetch } from "../../../utils/api";
import { DeleteAccountSection } from "../DeleteAccountSection";

const assign = vi.fn();

beforeEach(() => {
  vi.mocked(apiFetch).mockReset();
  logout.mockClear();
  assign.mockClear();
  Object.defineProperty(window, "location", { value: { ...window.location, assign }, writable: true });
});

function fill(email: string, password = "") {
  fireEvent.change(screen.getByLabelText(/account.confirmEmail/), { target: { value: email } });
  if (password) fireEvent.change(screen.getByLabelText(/account.password/), { target: { value: password } });
}

describe("DeleteAccountSection", () => {
  it("keeps the delete button disabled until the account email is typed", () => {
    render(<DeleteAccountSection />);
    const button = screen.getByRole("button", { name: "account.deleteButton" });
    expect(button).toBeDisabled();
    fill("someone@example.com");
    expect(button).toBeDisabled();
    fill("Owner@Example.com");
    expect(button).toBeEnabled();
  });

  it("deletes, signs out and leaves the app", async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response(JSON.stringify({ message: "Account deleted" }), { status: 200 }));
    render(<DeleteAccountSection />);
    fill("owner@example.com", "secret");
    fireEvent.click(screen.getByRole("button", { name: "account.deleteButton" }));
    await waitFor(() => expect(logout).toHaveBeenCalled());
    const [path, init] = vi.mocked(apiFetch).mock.calls[0];
    expect(path).toBe("/api/auth/me");
    expect(init?.method).toBe("DELETE");
    expect(JSON.parse(String(init?.body))).toEqual({ email: "owner@example.com", password: "secret" });
    expect(assign).toHaveBeenCalledWith("/");
  });

  it("explains a wrong password and stays signed in", async () => {
    vi.mocked(apiFetch).mockResolvedValue(new Response(JSON.stringify({ detail: "Invalid credentials" }), { status: 400 }));
    render(<DeleteAccountSection />);
    fill("owner@example.com", "wrong");
    fireEvent.click(screen.getByRole("button", { name: "account.deleteButton" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("account.wrongPassword");
    expect(logout).not.toHaveBeenCalled();
  });
});
