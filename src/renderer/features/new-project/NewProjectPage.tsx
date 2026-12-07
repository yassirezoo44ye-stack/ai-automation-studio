import { useTranslation } from "react-i18next";
import { useAppContext } from "../../contexts/app";
import { Icons } from "../../icons";
import type { Page } from "../../types";
import "./new-project.css";

type ProjectTypeConfig = {
  id: "business" | "application" | "saas" | "design" | "automation";
  page: Page;
  iconKey: keyof typeof Icons;
};

const PROJECT_TYPES: ProjectTypeConfig[] = [
  { id: "business",    page: "business-lab", iconKey: "business-lab" },
  { id: "application", page: "app-builder",  iconKey: "app-builder" },
  { id: "saas",        page: "saas-factory", iconKey: "saas-factory" },
  { id: "design",      page: "design",       iconKey: "design" },
  { id: "automation",  page: "automation",   iconKey: "automation" },
];

export function NewProjectPage() {
  const { t } = useTranslation("common");
  const { setPage } = useAppContext();

  return (
    <div className="new-project">
      <h1>{t("newProject.pageTitle")}</h1>
      <p>{t("newProject.subtitle")}</p>
      <div className="new-project__grid">
        {PROJECT_TYPES.map(({ id, page, iconKey }) => {
          const Icon = Icons[iconKey];
          const titleId = `new-project-${id}-title`;
          const descriptionId = `new-project-${id}-description`;
          return (
            <button
              type="button"
              key={id}
              className="new-project__card"
              aria-labelledby={titleId}
              aria-describedby={descriptionId}
              onClick={() => setPage(page, { freshProject: true })}
            >
              <span aria-hidden="true" className="new-project__icon"><Icon /></span>
              <span id={titleId} className="new-project__title">{t(`newProject.types.${id}.title`)}</span>
              <span id={descriptionId} className="new-project__description">{t(`newProject.types.${id}.desc`)}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
