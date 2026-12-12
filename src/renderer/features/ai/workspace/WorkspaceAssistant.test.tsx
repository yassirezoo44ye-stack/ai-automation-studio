import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { WorkspaceAssistant } from "./WorkspaceAssistant";
import { apiJSON } from "../../../shared/utils/api";

const lang = vi.hoisted(() => ({ value: "ar" }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ i18n: { resolvedLanguage: lang.value } }) }));
vi.mock("../../../shared/utils/api", () => ({ apiJSON: vi.fn(), APIError: class extends Error {} }));
const api = vi.mocked(apiJSON);
const meta = { items: 1, partial: false, project_id: "e086c517-4a3e-4cc2-b0ad-4b4aa1340f37" };
const projectProps = { projectId: meta.project_id, projectName: "Operations", conversationId: "test-thread", onOpenConversation: vi.fn() };

describe("workspace assistant", () => {
  beforeEach(() => { lang.value = "ar"; api.mockReset(); });
  afterEach(cleanup);

  it("shows the real passage and opens its Flow conversation", async () => {
    api.mockResolvedValueOnce({ status: "ok", text: "الخميس", meta, sources: [
      { number: 1, kind: "message", label: "فاتورة", excerpt: "تسليم الفاتورة الخميس", conversation_id: "convo-1" },
    ] });
    render(<WorkspaceAssistant {...projectProps} />);
    fireEvent.click(screen.getByRole("button", { name: "مساعد مساحة العمل" }));
    fireEvent.change(screen.getByLabelText("السؤال أو المطلوب"), { target: { value: "متى تسليم الفاتورة؟" } });
    fireEvent.click(screen.getByRole("button", { name: "تشغيل المساعد" }));
    expect(await screen.findByText("تسليم الفاتورة الخميس")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "افتح المحادثة" }));
    expect(projectProps.onOpenConversation).toHaveBeenCalledWith("convo-1");
    expect(JSON.parse(api.mock.calls[0][1]?.body as string)).toMatchObject({ project_id: meta.project_id, mode: "search", language: "ar" });
  });

  it("sends the selected time window, and labels partial summaries", async () => {
    api.mockResolvedValueOnce({ status: "ok", text: "Decision", meta: { ...meta, partial: true }, sources: [] });
    render(<WorkspaceAssistant {...projectProps} />);
    fireEvent.click(screen.getByRole("button", { name: "مساعد مساحة العمل" }));
    fireEvent.change(screen.getByLabelText("العملية"), { target: { value: "catchup" } });
    fireEvent.change(screen.getByLabelText("الفترة (بالساعات)"), { target: { value: "72" } });
    fireEvent.click(screen.getByRole("button", { name: "تشغيل المساعد" }));
    expect(await screen.findByText(/ملخص جزئي/)).toBeTruthy();
    expect(JSON.parse(api.mock.calls[0][1]?.body as string)).toMatchObject({ mode: "catchup", hours: 72 });
  });

  it("only saves a reviewed task when explicitly confirmed and retries with the same request ID", async () => {
    api.mockResolvedValueOnce({ status: "ok", meta, sources: [], task: { title: "اتصل", notes: "مسودة" } });
    api.mockRejectedValueOnce(new Error("Network error after submit"));
    api.mockResolvedValueOnce({ task: { id: "persisted-id" } });
    render(<WorkspaceAssistant {...projectProps} />);
    fireEvent.click(screen.getByRole("button", { name: "مساعد مساحة العمل" }));
    fireEvent.change(screen.getByLabelText("العملية"), { target: { value: "task" } });
    fireEvent.change(screen.getByLabelText("السؤال أو المطلوب"), { target: { value: "مهمة متابعة" } });
    fireEvent.click(screen.getByRole("button", { name: "تشغيل المساعد" }));
    await screen.findByLabelText("عنوان المهمة");
    expect(api).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText("عنوان المهمة"), { target: { value: "تابع الفاتورة" } });
    fireEvent.click(screen.getByRole("button", { name: "تأكيد وإنشاء مهمة" }));
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "تحقّق من حفظ المهمة" }));
    await screen.findByText(/حُفظت مهمة متابعة/);
    expect(screen.getByRole("link", { name: "افتح المهمة المحفوظة" })).toHaveAttribute("href", "/automation?task=persisted-id");
    expect(api).toHaveBeenCalledTimes(3);
    const write = api.mock.calls[1][1]?.body as string;
    expect(JSON.parse(write)).toMatchObject({ title: "تابع الفاتورة", approved: true, conversation_id: "test-thread" });
    expect(api.mock.calls[2][1]?.body).toBe(write);
  });

  it("keeps a room draft private and only transfers text to the existing composer", async () => {
    lang.value = "en";
    const use = vi.fn().mockReturnValue(true);
    api.mockResolvedValueOnce({ status: "ok", text: "Thanks for the update.", meta, sources: [] });
    render(<WorkspaceAssistant organizationId="org" teamId="team" onUseDraft={use} />);
    fireEvent.click(screen.getByRole("button", { name: "Workspace assistant" }));
    const select = screen.getByLabelText("Action");
    expect(within(select).queryByText("Propose a task")).toBeNull();
    fireEvent.change(select, { target: { value: "draft" } });
    fireEvent.change(screen.getByLabelText("Question or request"), { target: { value: "Reply politely" } });
    fireEvent.click(screen.getByRole("button", { name: "Run assistant" }));
    fireEvent.click(await screen.findByRole("button", { name: "Move draft to channel composer" }));
    expect(await screen.findByText(/It was not sent/)).toBeTruthy();
    expect(use).toHaveBeenCalledWith("Thanks for the update.");
    expect(api).toHaveBeenCalledTimes(1);
    expect(api.mock.calls[0][0]).toBe("/api/orgs/org/teams/team/chat/assistant");
  });

  it("keeps an empty result distinct from a provider failure", async () => {
    api.mockResolvedValueOnce({ status: "empty", meta, sources: [] });
    api.mockResolvedValueOnce({ status: "unavailable", meta, sources: [] });
    render(<WorkspaceAssistant {...projectProps} />);
    fireEvent.click(screen.getByRole("button", { name: "مساعد مساحة العمل" }));
    fireEvent.change(screen.getByLabelText("السؤال أو المطلوب"), { target: { value: "فاتورة" } });
    const run = screen.getByRole("button", { name: "تشغيل المساعد" });
    fireEvent.click(run);
    await screen.findByText(/ما وجدت مصادر مطابقة/);
    await waitFor(() => expect((run as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(run);
    await screen.findByText(/ما قدر المساعد/);
  });
});
