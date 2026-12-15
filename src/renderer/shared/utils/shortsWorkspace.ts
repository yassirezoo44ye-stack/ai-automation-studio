export const SHORTS_WORKSPACE_URL = "/training?view=shorts";

export function isShortsWorkspace(search: string): boolean {
  return new URLSearchParams(search).get("view") === "shorts";
}

/** Show a local navigation hint, never run anything based on chat text. */
export function isVideoCreationRequest(text: string): boolean {
  const words = text.normalize("NFD").replace(/\p{M}|ـ/gu, "").toLowerCase();
  const arabic = /فيديو|ڤيديو|يوتيوب|شورت/.test(words) &&
    /صناع|اصنع|تصميم|صمم|انتاج|انتج|انشا|انشئ|انشاء|اعمل|تصدير|جهز|مونتاج|تحرير/.test(words);
  const english = /\b(?:videos?|youtube|shorts|reels)\b/.test(words) &&
    /\b(?:make|making|create|creating|produce|producing|design|edit|export|generate|build|craft)\b/.test(words);
  return arabic || english;
}
