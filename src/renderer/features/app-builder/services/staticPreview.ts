export const STATIC_PREVIEW_MAX_CHARS = 2_000_000;
export function canPreviewStaticHtml(html: unknown): html is string {
  return typeof html === "string" && !!html.trim() && html.length <= STATIC_PREVIEW_MAX_CHARS;
}
