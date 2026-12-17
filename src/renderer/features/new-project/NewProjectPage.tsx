import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useAppContext } from "../../contexts/app";
import BrandMark from "../../BrandMark";
import type { Page } from "../../types";
import "./new-project.css";

type ProjectTypeConfig = {
  id: "business" | "application" | "saas" | "design" | "automation";
  page: Page;
  emoji?: string;
};

const APPLICATION: ProjectTypeConfig = {
  id: "application", page: "app-builder",
};

const OTHER_TYPES: ProjectTypeConfig[] = [
  { id: "saas",       page: "saas-factory", emoji: "🧩" },
  { id: "design",     page: "design",       emoji: "🎨" },
  { id: "automation", page: "automation",   emoji: "⚡" },
  { id: "business",   page: "business-lab", emoji: "📊" },
];

const PROJECT_TYPES = [APPLICATION, ...OTHER_TYPES];
const LAYOUT_KEY = "flow.new-project.layout.v1";

type Layout = { order: ProjectTypeConfig["id"][]; showBrand: boolean };
const DEFAULT_ORDER = PROJECT_TYPES.map(({ id }) => id);
const DEFAULT_LAYOUT: Layout = { order: DEFAULT_ORDER, showBrand: true };

function isProjectId(value: unknown): value is ProjectTypeConfig["id"] {
  return PROJECT_TYPES.some(({ id }) => id === value);
}

const COMMAND_PROJECTS = new Map<string, ProjectTypeConfig["id"]>([
  ...DEFAULT_ORDER.map((id): [string, ProjectTypeConfig["id"]] => [id, id]),
  ["التطبيق", "application"], ["ساس", "saas"], ["التصميم", "design"],
  ["الأتمتة", "automation"], ["الأعمال", "business"],
]);

function previewCommand(text: string, layout: Layout): Layout | null {
  let first: ProjectTypeConfig["id"] | undefined;
  let last: ProjectTypeConfig["id"] | undefined;
  let showBrand: boolean | undefined;
  const parts = text.trim().toLowerCase().normalize("NFC").replace(/[\u064b-\u0652]/g, "").split(/[,،\n]/).map((part) => part.trim());
  for (const part of parts) {
    if (["show logo", "hide logo", "أظهر الشعار", "أخف الشعار"].includes(part)) {
      if (showBrand !== undefined) return null;
      showBrand = part === "show logo" || part === "أظهر الشعار";
      continue;
    }
    const match = /^(\S+)\s+(first|last|أولا|أخيرا)$/.exec(part);
    const id = match && COMMAND_PROJECTS.get(match[1]);
    if (!match || !id) return null;
    if (["first", "أولا"].includes(match[2])) {
      if (first) return null;
      first = id;
    } else {
      if (last) return null;
      last = id;
    }
  }
  if (first && first === last) return null;
  return {
    order: [
      ...(first ? [first] : []),
      ...layout.order.filter((id) => id !== first && id !== last),
      ...(last ? [last] : []),
    ],
    showBrand: showBrand ?? layout.showBrand,
  };
}

function readLayout(): Layout {
  try {
    const raw = localStorage.getItem(LAYOUT_KEY);
    if (!raw) return DEFAULT_LAYOUT;
    const value = JSON.parse(raw) as { order?: unknown; primary?: unknown; showBrand?: unknown } | null;
    if (typeof value?.showBrand !== "boolean") return DEFAULT_LAYOUT;
    const { order, primary, showBrand } = value;
    if (Array.isArray(order) && order.length === DEFAULT_ORDER.length
      && order.every(isProjectId) && new Set(order).size === DEFAULT_ORDER.length) {
      return { order, showBrand };
    }
    if (isProjectId(primary)) {
      return { order: [primary, ...DEFAULT_ORDER.filter((id) => id !== primary)], showBrand };
    }
  } catch {
    // Keep the default layout when browser storage is unavailable or invalid.
  }
  return DEFAULT_LAYOUT;
}

export function NewProjectPage() {
  const { t } = useTranslation("common");
  const { setPage } = useAppContext();

  const [saved, setSaved] = useState(readLayout);
  const [draft, setDraft] = useState<Layout | null>(null);
  const [saveError, setSaveError] = useState(false);
  const [previousLayout, setPreviousLayout] = useState<Layout | null>(null);
  const [layoutNotice, setLayoutNotice] = useState<"saved" | "restored" | null>(null);
  const [command, setCommand] = useState("");
  const [commandError, setCommandError] = useState(false);
  const current = draft ?? saved;
  const [primary, ...alternatives] = current.order.map(
    (id) => PROJECT_TYPES.find((project) => project.id === id)!,
  );

  function swapPosition(position: number, choice: string) {
    if (!draft || !isProjectId(choice)) return;
    const order = [...draft.order];
    const previousPosition = order.indexOf(choice);
    [order[position], order[previousPosition]] = [order[previousPosition], order[position]];
    setDraft({ ...draft, order });
  }

  function applyCommand() {
    if (!draft) return;
    const next = previewCommand(command, draft);
    setCommandError(next === null);
    if (next) setDraft(next);
  }

  function persistLayout(layout: Layout): boolean {
    try {
      localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout));
    } catch {
      setSaveError(true);
      return false;
    }
    setSaved(layout);
    setSaveError(false);
    return true;
  }

  function saveLayout() {
    if (!draft) return;
    if (draft.showBrand === saved.showBrand && draft.order.every((id, index) => id === saved.order[index])) {
      setDraft(null);
      setSaveError(false);
      return;
    }
    if (!persistLayout(draft)) return;
    setPreviousLayout(saved);
    setLayoutNotice("saved");
    setDraft(null);
  }

  function undoLayout() {
    if (!previousLayout || !persistLayout(previousLayout)) return;
    setPreviousLayout(null);
    setLayoutNotice("restored");
  }

  function renderCard({ id, page, emoji }: ProjectTypeConfig) {
    const titleId = `new-project-${id}-title`;
    const descriptionId = `new-project-${id}-description`;
    const actionId = `new-project-${id}-action`;
    return (
      <button
        type="button"
        key={id}
        className={`new-project__card${id === primary.id ? " new-project__card--featured" : ""}`}
        aria-labelledby={titleId}
        aria-describedby={`${descriptionId} ${actionId}`}
        disabled={draft !== null}
        onClick={() => setPage(page, { freshProject: true })}
      >
        <span aria-hidden="true" className="new-project__icon">
          {id === "application" && current.showBrand ? <BrandMark size={26} /> : emoji ?? "🚀"}
        </span>
        <span className="new-project__copy">
          <span id={titleId} className="new-project__title">{t(`newProject.types.${id}.title`)}</span>
          <span id={descriptionId} className="new-project__description">{t(`newProject.types.${id}.desc`)}</span>
          <span className="new-project__action">
            <span id={actionId}>{t(`newProject.types.${id}.action`)}</span>
            <span aria-hidden="true" className="new-project__arrow">→</span>
          </span>
        </span>
      </button>
    );
  }

  return (
    <div className="new-project">
      <header className="new-project__intro">
        <h1>{t("newProject.pageTitle")}</h1>
        <p>{t("newProject.subtitle")}</p>
      </header>
      {draft ? (
        <fieldset className="new-project__editor">
          <legend>{t("newProject.layout.preview")}</legend>
          <p>{t("newProject.layout.before", {
            choice: saved.order.map((id) => t(`newProject.types.${id}.title`)).join(" → "),
            brand: t(saved.showBrand ? "newProject.layout.brandShown" : "newProject.layout.brandHidden"),
          })}</p>
          <label htmlFor="new-project-layout-command">{t("newProject.layout.command")}</label>
          <input
            id="new-project-layout-command"
            value={command}
            maxLength={160}
            aria-describedby="new-project-layout-command-help"
            aria-invalid={commandError}
            onChange={(event) => { setCommand(event.target.value); setCommandError(false); }}
          />
          <p id="new-project-layout-command-help">{t("newProject.layout.commandExample")}</p>
          <button type="button" className="btn" disabled={!command.trim()} onClick={applyCommand}>
            {t("newProject.layout.previewCommand")}
          </button>
          {commandError && <p role="alert">{t("newProject.layout.commandError")}</p>}
          {draft.order.map((id, position) => (
            <label key={position}>
              {t("newProject.layout.position", { position: position + 1 })}
              <select value={id} onChange={(event) => swapPosition(position, event.target.value)}>
                {PROJECT_TYPES.map(({ id: option }) => (
                  <option key={option} value={option}>{t(`newProject.types.${option}.title`)}</option>
                ))}
              </select>
            </label>
          ))}
          <label>
            <input
              type="checkbox"
              checked={draft.showBrand}
              onChange={(event) => setDraft({ ...draft, showBrand: event.target.checked })}
            />
            {t("newProject.layout.showBrand")}
          </label>
          <div className="new-project__editor-actions">
            <button type="button" className="btn btn-primary" onClick={saveLayout}>
              {t("newProject.layout.save")}
            </button>
            <button type="button" className="btn" onClick={() => setDraft(DEFAULT_LAYOUT)}>
              {t("newProject.layout.reset")}
            </button>
            <button type="button" className="btn" onClick={() => { setDraft(null); setSaveError(false); }}>
              {t("newProject.layout.cancel")}
            </button>
          </div>
          {saveError && <p role="alert">{t("newProject.layout.saveError")}</p>}
        </fieldset>
      ) : (
        <>
          <div className="new-project__editor-actions">
            <button type="button" className="btn" onClick={() => {
              setDraft(saved);
              setCommand("");
              setCommandError(false);
              setSaveError(false);
              setLayoutNotice(null);
            }}>
              {t("newProject.layout.edit")}
            </button>
            {previousLayout && (
              <button type="button" className="btn" onClick={undoLayout}>
                {t("newProject.layout.undo")}
              </button>
            )}
          </div>
          {layoutNotice && <p role="status">{t(`newProject.layout.${layoutNotice}`)}</p>}
          {saveError && <p role="alert">{t("newProject.layout.saveError")}</p>}
        </>
      )}
      {renderCard(primary)}
      <section className="new-project__alternatives" aria-labelledby="new-project-other">
        <h2 id="new-project-other">{t("newProject.otherTitle")}</h2>
        <div className="new-project__grid">{alternatives.map(renderCard)}</div>
      </section>
      <p className="new-project__hint">{t("newProject.hint")}</p>
    </div>
  );
}
