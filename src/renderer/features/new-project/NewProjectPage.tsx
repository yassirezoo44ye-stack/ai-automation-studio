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
  { id: "design",     page: "design",       iconKey: "design",       emoji: "🎨" },
  { id: "automation", page: "automation",   iconKey: "automation",   emoji: "⚡" },
  { id: "business",   page: "business-lab", emoji: "📊" },
];

export function NewProjectPage() {
  const { t } = useTranslation("common");
  const { setPage } = useAppContext();

  function renderCard({ id, page, emoji }: ProjectTypeConfig) {
    const titleId = `new-project-${id}-title`;
    const descriptionId = `new-project-${id}-description`;
    const actionId = `new-project-${id}-action`;
    return (
      <button
        type="button"
        key={id}
        className={`new-project__card${id === "application" ? " new-project__card--featured" : ""}`}
        aria-labelledby={titleId}
        aria-describedby={`${descriptionId} ${actionId}`}
        onClick={() => setPage(page, { freshProject: true })}
      >
        <span aria-hidden="true" className="new-project__icon">
          {id === "application" ? <BrandMark size={26} /> : emoji}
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
      {renderCard(APPLICATION)}
      <section className="new-project__alternatives" aria-labelledby="new-project-other">
        <h2 id="new-project-other">{t("newProject.otherTitle")}</h2>
        <div className="new-project__grid">{OTHER_TYPES.map(renderCard)}</div>
      </section>
      <p className="new-project__hint">{t("newProject.hint")}</p>
    </div>
  );
}
