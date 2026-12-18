import { useCallback, useEffect, useRef, useState } from "react";
import { listCourses, listLessons, type Course, type Lesson } from "./services/trainingService";

type LoadStage = "courses" | "lessons" | "items";

/** Keeps lesson data scoped to the current selection and makes failed requests retryable. */
export function useLessonLibrary<T>(listItems: (lessonId: string) => Promise<T[]>) {
  const [courses, setCourses] = useState<Course[]>([]);
  const [lessons, setLessons] = useState<Lesson[]>([]);
  const [items, setItems] = useState<T[]>([]);
  const [courseId, setCourseId] = useState("");
  const [lessonId, setLessonId] = useState("");
  const currentLesson = useRef("");
  const [loading, setLoading] = useState<LoadStage | null>("courses");
  const [error, setError] = useState<LoadStage | null>(null);
  const [courseRevision, setCourseRevision] = useState(0);
  const [lessonRevision, setLessonRevision] = useState(0);
  const [itemRevision, setItemRevision] = useState(0);

  const selectLesson = useCallback((id: string) => {
    currentLesson.current = id;
    setLessonId(id);
    setItems([]);
    setError(null);
    setLoading(id ? "items" : null);
  }, []);

  const selectCourse = useCallback((id: string) => {
    setCourseId(id);
    setLessons([]);
    selectLesson("");
    setLoading(id ? "lessons" : null);
  }, [selectLesson]);

  useEffect(() => {
    let active = true;
    void listCourses({ limit: 100 })
      .then(cs => {
        if (!active) return;
        setCourses(cs);
        selectCourse(cs[0]?.id ?? "");
      })
      .catch(() => { if (active) { setError("courses"); setLoading(null); } });
    return () => { active = false; };
  }, [courseRevision, selectCourse]);

  useEffect(() => {
    if (!courseId) return;
    let active = true;
    void listLessons(courseId)
      .then(ls => {
        if (!active) return;
        setLessons(ls);
        selectLesson(ls[0]?.id ?? "");
      })
      .catch(() => { if (active) { setError("lessons"); setLoading(null); } });
    return () => { active = false; };
  }, [courseId, lessonRevision, selectLesson]);

  useEffect(() => {
    if (!lessonId) return;
    let active = true;
    void listItems(lessonId)
      .then(data => { if (active) { setItems(data); setLoading(null); } })
      .catch(() => { if (active) { setError("items"); setLoading(null); } });
    return () => { active = false; };
  }, [lessonId, itemRevision, listItems]);

  const retry = () => {
    if (!error) return;
    setLoading(error);
    setError(null);
    if (error === "courses") setCourseRevision(v => v + 1);
    if (error === "lessons") setLessonRevision(v => v + 1);
    if (error === "items") setItemRevision(v => v + 1);
  };

  const updateItemsFor = (id: string, update: (previous: T[]) => T[]) => {
    if (currentLesson.current === id) setItems(update);
  };

  return { courses, lessons, items, courseId, lessonId, selectCourse, selectLesson,
    loading, error, retry, updateItemsFor, ready: !!lessonId && !loading && !error };
}
