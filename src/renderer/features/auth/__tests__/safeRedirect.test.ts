import { describe, it, expect, beforeEach } from "vitest";
import { isSafeInternalPath, saveReturnTo, consumeReturnTo, initialAuthView } from "../safeRedirect";

describe("isSafeInternalPath", () => {
  it.each([
    "/home", "/project/abc/design", "/feed/123?x=1", "/settings#security",
  ])("accepts %s", p => expect(isSafeInternalPath(p)).toBe(true));

  it.each([
    "", "home", "//evil.com", "/\\evil.com", "https://evil.com", "javascript:alert(1)",
    "/oauth-callback?code=1", "/reset-password?token=x", "/", "/a\nb", "/" + "a".repeat(600),
  ])("rejects %s", p => expect(isSafeInternalPath(p)).toBe(false));
});

describe("return-to storage", () => {
  beforeEach(() => sessionStorage.clear());
  it("round-trips once, then falls back to /home", () => {
    saveReturnTo("/project/p1/build");
    expect(consumeReturnTo()).toBe("/project/p1/build");
    expect(consumeReturnTo()).toBe("/home");
  });
  it("never stores an unsafe path", () => {
    saveReturnTo("//evil.com");
    expect(sessionStorage.length).toBe(0);
    expect(consumeReturnTo()).toBe("/home");
  });
});

describe("initialAuthView", () => {
  it("opens the auth form directly for reset and OAuth-callback links", () => {
    expect(initialAuthView("/reset-password")).toBe("login");
    expect(initialAuthView("/oauth-callback")).toBe("login");
  });

  it("opens the matching form on /login and /register", () => {
    expect(initialAuthView("/login")).toBe("login");
    expect(initialAuthView("/login/")).toBe("login");
    expect(initialAuthView("/register")).toBe("register");
    expect(initialAuthView("/login-help")).toBe("landing");
  });
  it("keeps the landing page for everything else", () => {
    expect(initialAuthView("/")).toBe("landing");
    expect(initialAuthView("/project/x/design")).toBe("landing");
  });
});
