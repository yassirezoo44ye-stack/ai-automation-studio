import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { IdeaInput } from "./components/IdeaInput";
import { PipelineView } from "./components/PipelineView";
import { useSaasFactory } from "./hooks/useSaasFactory";
import { useOrg } from "../../contexts/OrgContext";
import { useAppContext } from "../../contexts/app";
import "./SaasFactoryPage.css";

export function SaasFactoryPage() {
  const { t } = useTranslation("saas-factory");
  const { loading: orgLoading, currentOrgId } = useOrg();
  const { setPage, freshProjectEntry } = useAppContext();
  const orgReady = !orgLoading && !!currentOrgId;
  const {
    project, history: projectHistory, loading, error,
    submit, resume, remove, loadProjects, openProject,
    approveReview, rejectReview,
  } = useSaasFactory();

  useEffect(() => {
    if (orgReady && currentOrgId) loadProjects(currentOrgId);
  }, [loadProjects, orgReady, currentOrgId]);

  const currentHistory = orgReady && projectHistory?.orgId === currentOrgId ? projectHistory : null;
  const projects = currentHistory?.projects ?? [];
  const history = projects.length > 0 && !project ? (
    <section className="sf-page__history" aria-label={t("history.label")}>
      {!freshProjectEntry && <h3 className="sf-page__history-title">{t("history.title")}</h3>}
      <div className="sf-page__history-list">
        {projects.map(p => (
          <button
            key={p.id}
            className={`sf-history-item sf-history-item--${p.phase.toLowerCase()}`}
            disabled={loading || !orgReady}
            onClick={() => openProject(p)}
          >
            <span className="sf-history-item__idea">{p.idea_text.slice(0, 80)}</span>
            <span className="sf-history-item__phase">{p.phase}</span>
          </button>
        ))}
      </div>
    </section>
  ) : null;

  return (
    <div className="sf-page" role="main" aria-label={t("page.ariaLabel")}>

      {/* Top bar */}
      <div className="sf-page__topbar">
        {freshProjectEntry && !project && !loading && (
          <button type="button" className="sf-page__back" onClick={() => setPage("new-project")}>
            {t("input.backToNewProject")}
          </button>
        )}
        <h2 className="sf-page__heading">{t("page.heading")}</h2>
      </div>

      {/* Error banner */}
      {error && (
        <div className="sf-page__error" role="alert">
          {error}
        </div>
      )}

      {currentHistory?.failed && !project && (
        <div className="sf-page__error" role="alert">
          <p>{t("history.loadError")}</p>
          <button type="button" className="sf-btn sf-btn--ghost"
            onClick={() => currentOrgId && loadProjects(currentOrgId)}>
            {t("history.retry")}
          </button>
        </div>
      )}

      {/* Main content: idea input OR active pipeline */}
      <div className="sf-page__body">
        {!project ? (
          <>
            {!orgLoading && !currentOrgId && (
              <div className="sf-page__error" role="status">
                <p>{t("page.orgRequired")}</p>
                <button type="button" className="sf-btn sf-btn--primary" onClick={() => setPage("organizations")}>
                  {t("page.chooseOrg")}
                </button>
              </div>
            )}
            <IdeaInput onSubmit={submit} loading={loading} orgReady={orgReady} orgLoading={orgLoading} fresh={freshProjectEntry} />
          </>
        ) : (
          <PipelineView
            project={project}
            onResume={() => resume(project.id)}
            onDelete={() => remove(project.id)}
            onApprove={() => approveReview(project.id)}
            onReject={(reason) => rejectReview(project.id, reason)}
          />
        )}
      </div>

      {/* Keep history reachable without competing with a deliberately fresh start. */}
      {freshProjectEntry && history ? (
        <details className="sf-page__history-details">
          <summary>{t("history.title")}</summary>
          {history}
        </details>
      ) : history}
    </div>
  );
}
