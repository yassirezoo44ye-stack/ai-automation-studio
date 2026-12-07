import { describe, it, expect, beforeEach } from "vitest";
import { migrateLegacyStorage } from "../legacyStorageMigration";

describe("legacy axon → flow storage migration", () => {
  beforeEach(() => localStorage.clear());

  it("moves pre-rename keys to the flow names and removes the old ones", () => {
    localStorage.setItem("axon_refresh_token", "rt-1");
    localStorage.setItem("axon-theme", "light");
    localStorage.setItem("axon-lang", "ar");
    migrateLegacyStorage(localStorage);
    expect(localStorage.getItem("flow_refresh_token")).toBe("rt-1");
    expect(localStorage.getItem("flow-theme")).toBe("light");
    expect(localStorage.getItem("flow-lang")).toBe("ar");
    expect(localStorage.getItem("axon_refresh_token")).toBeNull();
    expect(localStorage.getItem("axon-theme")).toBeNull();
  });

  it("never overwrites a value already stored under the flow name", () => {
    localStorage.setItem("axon-theme", "light");
    localStorage.setItem("flow-theme", "dark");
    migrateLegacyStorage(localStorage);
    expect(localStorage.getItem("flow-theme")).toBe("dark");
    expect(localStorage.getItem("axon-theme")).toBeNull();
  });
});
