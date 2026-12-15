import { describe, expect, it } from "vitest";
import { isShortsWorkspace, isVideoCreationRequest, SHORTS_WORKSPACE_URL } from "./shortsWorkspace";

describe("the optional video studio handoff", () => {
  it.each([
    "صناعة فيديوهات ل قناتي في اليوتيوب",
    "صمّم لي فيديو",
    "أنتج شورت لليوتيوب",
    "Create a YouTube Short video",
    "Export my Shorts",
  ])("recognizes an explicit video creation request: %s", input => {
    expect(isVideoCreationRequest(input)).toBe(true);
  });
  it.each([
    "ارفع الفيديو", "ما هو اليوتيوب؟", "Show my YouTube history", "Create a report", "",
  ])("does not suggest video production for a different task: %s", input => {
    expect(isVideoCreationRequest(input)).toBe(false);
  });
  it("selects only the explicit Shorts view", () => {
    const route = new URL(SHORTS_WORKSPACE_URL, "https://example.test");
    expect(isShortsWorkspace(route.search)).toBe(true);
    expect(isShortsWorkspace("?view=video")).toBe(false);
    expect(isShortsWorkspace("")).toBe(false);
  });
});
