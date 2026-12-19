import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { streamBuild, type BuildEvent } from "../services/builderService";

beforeEach(() => { vi.stubGlobal("fetch", vi.fn()); });
afterEach(() => { vi.unstubAllGlobals(); });
function response(events: object[], trailing = true) {
  return new Response(events.map(event => `data: ${JSON.stringify(event)}`).join("\n\n") + (trailing ? "\n\n" : ""), {headers:{"Content-Type":"text/event-stream"}});
}
it("preserves emitted source files but rejects a disconnected build without completion", async () => {
  const file = {type:"file",path:"main.py",content:"print('hello')"};
  vi.mocked(fetch).mockResolvedValueOnce(response([file]));
  const received: BuildEvent[] = [];
  await expect((async () => {for await (const event of streamBuild("owned-project","build")) received.push(event);})()).rejects.toThrow(/interrupted/);
  expect(received).toEqual([file]);
});
it("accepts an unpadded completion and never repeats generation after a stream disconnect", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(response([{type:"done",description:"complete",files:[],run_command:"",language:"python"}],false));
  const received: BuildEvent[] = [];
  for await (const event of streamBuild("owned-project","build")) received.push(event);
  expect(received[0].type).toBe("done");
  expect(fetch).toHaveBeenCalledOnce();
});

it("reports a transport failure without claiming draft files were saved", async () => {
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("Failed to fetch"));
  const events = streamBuild("owned-project", "build");
  await expect(events.next()).rejects.toMatchObject({ name: "BuildStreamInterruptedError" });
  expect(fetch).toHaveBeenCalledOnce();
});

it("keeps a user abort distinct from an interrupted connection", async () => {
  const control = new AbortController();
  control.abort();
  const error = new DOMException("aborted", "AbortError");
  vi.mocked(fetch).mockRejectedValueOnce(error);
  await expect(streamBuild("owned-project", "build", control.signal).next()).rejects.toBe(error);
});
