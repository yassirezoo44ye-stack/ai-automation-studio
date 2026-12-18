import { beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { TrainingStudioPage } from "./TrainingStudioPage";
import * as service from "./services/trainingService";
import i18n from "../../i18n";
const toast = vi.hoisted(() => vi.fn());
vi.mock("../../contexts/toast", () => ({ useToast: () => toast }));
vi.mock("./ShortsExport", () => ({ ShortsExport: () => null }));
vi.mock("./services/trainingService", () => ({
  listCourses: vi.fn(), listLearners: vi.fn(), listJobs: vi.fn(), listLessons: vi.fn(),
  listScripts: vi.fn(), listVideos: vi.fn(), listQuizzes: vi.fn(),
  createVideo: vi.fn(), generateVideo: vi.fn(),
  updateCourse: vi.fn(), createLesson: vi.fn(),
}));
const course = { id: "c1", title: "Example Course", description: "Practice", status: "draft", language: "en", updated_at: "2026-11-01T08:00:00Z" } as service.Course;
beforeEach(async () => {
  vi.resetAllMocks(); await i18n.changeLanguage("en");
  vi.mocked(service.listCourses).mockResolvedValue([course]);
  vi.mocked(service.listLearners).mockResolvedValue([]); vi.mocked(service.listJobs).mockResolvedValue([]); vi.mocked(service.listLessons).mockResolvedValue([]);
  vi.mocked(service.listScripts).mockResolvedValue([]); vi.mocked(service.listVideos).mockResolvedValue([]); vi.mocked(service.listQuizzes).mockResolvedValue([]);
});
async function openCourse() {
  render(<TrainingStudioPage />);
  fireEvent.click(screen.getByRole("button", { name: /^Courses$/ }));
  fireEvent.click(await screen.findByText("Example Course"));
  await screen.findByRole("button", { name: /^Publish$/ });
}
it("updates publish and unpublish actions from the confirmed server status", async () => {
  vi.mocked(service.updateCourse).mockResolvedValueOnce({ ...course, status: "published" }).mockResolvedValueOnce(course);
  await openCourse(); fireEvent.click(screen.getByRole("button", { name: /^Publish$/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Unpublish$/ }));
  await screen.findByRole("button", { name: /^Publish$/ });
  expect(service.updateCourse).toHaveBeenNthCalledWith(1, "c1", { status: "published" });
  expect(service.updateCourse).toHaveBeenNthCalledWith(2, "c1", { status: "draft" });
});
it("reports rejected publishing and leaves the original action available", async () => {
  vi.mocked(service.updateCourse).mockRejectedValue(new Error("Denied"));
  await openCourse(); fireEvent.click(screen.getByRole("button", { name: /^Publish$/ }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Could not complete the action. Check the connection and try again.", "err"));
  expect(screen.getByRole("button", { name: /^Publish$/ })).toBeEnabled();
  expect(screen.queryByRole("button", { name: /^Unpublish$/ })).not.toBeInTheDocument();
});

const lesson = { id: "l1", course_id: "c1", title: "First Lesson", status: "draft", position: 0, description: null } as service.Lesson;
const secondLesson = { ...lesson, id: "l2", title: "Second Lesson", position: 1 };
const video = { id: "v1", title: "First video", status: "draft", language: "en", provider: "test" } as service.Video;
const secondVideo = { ...video, id: "v2", title: "Second video" };

it("shows a lesson loading error and recovers on retry", async () => {
  vi.mocked(service.listLessons).mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce([lesson]);
  await openCourse();
  expect(await screen.findByText("Could not load lessons. Please retry.")).toBeInTheDocument();
  expect(screen.queryByText(/No lessons yet/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("textbox", { name: "Lesson Title" })).toHaveValue("First Lesson");
});

it("keeps lesson content actions hidden when its data fails and restores them on retry", async () => {
  vi.mocked(service.listLessons).mockResolvedValue([lesson]);
  vi.mocked(service.listVideos).mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce([video]);
  await openCourse();
  expect(await screen.findByText("Could not load lesson content. Please retry.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Add Video/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("First video")).toBeInTheDocument();
});

it("retries a failed video library load before allowing generation", async () => {
  vi.mocked(service.listLessons).mockResolvedValue([lesson]);
  vi.mocked(service.listVideos).mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce([video]);
  render(<TrainingStudioPage />);
  fireEvent.click(screen.getByRole("button", { name: "Video Studio" }));
  expect(await screen.findByText("Could not load videos. Please retry.")).toBeInTheDocument();
  expect(screen.queryByText(/No video yet/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("First video")).toBeInTheDocument();
});

it("ignores a late video response after changing lessons", async () => {
  let resolveFirst!: (value: service.Video[]) => void;
  const first = new Promise<service.Video[]>(resolve => { resolveFirst = resolve; });
  vi.mocked(service.listLessons).mockResolvedValue([lesson, secondLesson]);
  vi.mocked(service.listVideos).mockImplementation(id => id === "l1" ? first : Promise.resolve([secondVideo]));
  render(<TrainingStudioPage />);
  fireEvent.click(screen.getByRole("button", { name: "Video Studio" }));
  fireEvent.click(await screen.findByRole("button", { name: "Second Lesson" }));
  expect(await screen.findByText("Second video")).toBeInTheDocument();
  await act(async () => { resolveFirst([video]); await first; });
  expect(screen.queryByText("First video")).not.toBeInTheDocument();
  expect(screen.getByText("Second video")).toBeInTheDocument();
});

it("does not show a newly created video in a different lesson", async () => {
  let resolveCreated!: (value: service.Video) => void;
  const pending = new Promise<service.Video>(resolve => { resolveCreated = resolve; });
  vi.mocked(service.listLessons).mockResolvedValue([lesson, secondLesson]);
  vi.mocked(service.listVideos).mockImplementation(id => Promise.resolve(id === "l2" ? [secondVideo] : []));
  vi.mocked(service.createVideo).mockReturnValue(pending);
  vi.mocked(service.generateVideo).mockResolvedValue(video);
  render(<TrainingStudioPage />);
  fireEvent.click(screen.getByRole("button", { name: "Video Studio" }));
  await waitFor(() => expect(screen.getAllByRole("button", { name: "Generate Video" })[0]).toBeEnabled());
  fireEvent.click(screen.getAllByRole("button", { name: "Generate Video" })[0]);
  fireEvent.click(await screen.findByRole("button", { name: "Second Lesson" }));
  expect(await screen.findByText("Second video")).toBeInTheDocument();
  await act(async () => { resolveCreated(video); await pending; });
  await waitFor(() => expect(service.generateVideo).toHaveBeenCalledWith("v1"));
  expect(screen.queryByText("First video")).not.toBeInTheDocument();
  expect(screen.getByText("Second video")).toBeInTheDocument();
});

it("retries loading scripts without presenting an empty lesson", async () => {
  vi.mocked(service.listLessons).mockResolvedValue([lesson]);
  vi.mocked(service.listScripts).mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce([{
    id: "s1", lesson_id: "l1", content: "Saved script", language: "en", generated_by: "manual",
    created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
  } as service.Script]);
  render(<TrainingStudioPage />);
  fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
  expect(await screen.findByText("Could not load lesson content. Please retry.")).toBeInTheDocument();
  expect(screen.queryByText("No scripts for this lesson.")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Add Script/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Saved script")).toBeInTheDocument();
});

it("retries a failed quiz list before enabling quiz creation", async () => {
  vi.mocked(service.listLessons).mockResolvedValue([lesson]);
  vi.mocked(service.listQuizzes).mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce([{
    id: "q1", lesson_id: "l1", title: "Saved quiz", pass_score: 80,
  } as service.Quiz]);
  render(<TrainingStudioPage />);
  fireEvent.click(screen.getByRole("button", { name: "Quizzes" }));
  expect(await screen.findByText("Could not load lesson content. Please retry.")).toBeInTheDocument();
  expect(screen.queryByText("No quizzes yet.")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("button", { name: "Saved quiz" })).toBeInTheDocument();
});

it("ignores late lessons from a previously selected course", async () => {
  const secondCourse = { ...course, id: "c2", title: "Second Course" };
  let resolveFirst!: (value: service.Lesson[]) => void;
  const pending = new Promise<service.Lesson[]>(resolve => { resolveFirst = resolve; });
  vi.mocked(service.listCourses).mockResolvedValue([course, secondCourse]);
  vi.mocked(service.listLessons).mockImplementation(id => id === "c1" ? pending : Promise.resolve([secondLesson]));
  render(<TrainingStudioPage />);
  fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
  const courses = await screen.findByRole("combobox", { name: "Courses" });
  fireEvent.change(courses, { target: { value: "c2" } });
  const lessons = await screen.findByRole("combobox", { name: "Lessons" });
  expect(lessons).toHaveValue("l2");
  await act(async () => { resolveFirst([lesson]); await pending; });
  expect(screen.getByRole("combobox", { name: "Lessons" })).toHaveValue("l2");
  expect(screen.queryByRole("option", { name: "First Lesson" })).not.toBeInTheDocument();
});
