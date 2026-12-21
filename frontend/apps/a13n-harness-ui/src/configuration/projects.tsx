import { useTranslation } from "../i18n";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Button } from "a13n-ui";
import { Folder, CaretRight } from "@phosphor-icons/react";
import { useProjects, useSources } from "../transport/context";
import { ErrorNotice, PageHeader, Panel, SearchField } from "../shell/ui";
import { NewProject } from "../conversations/new-project";
import styles from "../shell/workbench.module.css";
import projectStyles from "./projects.module.css";
import collectionStyles from "./settings.module.css";
import { DraftLinks, SourceDocument } from "./sources";
import { deviceEnvironments } from "./environment-selection";

export function ProjectsPage() {
  const { t } = useTranslation();
  const projects = useProjects();
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const navigate = useNavigate();
  const filteredProjects = (projects.data ?? []).filter((project) =>
    `${project.name} ${project.roots.join(" ")}`
      .toLowerCase()
      .includes(search.toLowerCase()),
  );
  return (
    <div className={collectionStyles.collectionPage}>
      <PageHeader
        title={t("Projects")}
        description={t("Keep related chats, folders and defaults together.")}
        actions={
          <Button onClick={() => setCreating(true)}>{t("Add project")}</Button>
        }
      />
      <div className={collectionStyles.collection}>
        <div className={collectionStyles.toolbar}>
          <SearchField
            label={t("Search projects")}
            value={search}
            onChange={setSearch}
          />
        </div>
        <ErrorNotice
          error={projects.error}
          retry={() => void projects.refetch()}
        />
        <DraftLinks kinds={["project"]} search={search} />
        {projects.isPending && (
          <p role="status">{t("Loading projects\u2026")}</p>
        )}
        {!!filteredProjects.length && (
          <div className={projectStyles.list}>
            {filteredProjects.map((project) => (
              <Link
                className={projectStyles.project}
                key={project.project_id}
                to={`/projects/${encodeURIComponent(project.project_id)}`}
              >
                <Folder size={18} aria-hidden="true" />
                <div>
                  <strong title={project.name}>{project.name}</strong>
                  <span title={project.roots.join("\n")}>
                    {project.roots[0] || t("No local directory")}
                  </span>
                  {(project.roots.length > 1 ||
                    !!project.defaults?.environment_bindings?.length) && (
                    <small>
                      {t("{{count}} local directories", {
                        count: project.roots.length,
                      })}
                      {!!project.defaults?.environment_bindings?.length &&
                        ` - ${t("{{count}} remote environments", { count: deviceEnvironments(project.defaults.environment_bindings).length })}`}
                    </small>
                  )}
                </div>
                <CaretRight size={14} aria-hidden="true" />
              </Link>
            ))}
          </div>
        )}
        {projects.data && !filteredProjects.length && (
          <p className={styles.emptyList}>
            {search
              ? t("No projects match your search.")
              : t(
                  "No projects yet. Add one to group chats and share defaults.",
                )}
          </p>
        )}
      </div>
      {creating && (
        <NewProject
          close={() => setCreating(false)}
          created={(id) => navigate(`/projects/${encodeURIComponent(id)}`)}
        />
      )}
    </div>
  );
}

export function ProjectPage() {
  const { t } = useTranslation();
  const { projectId } = useParams();
  const projects = useProjects();
  const sources = useSources();
  const project = projects.data?.find((item) => item.project_id === projectId);
  const source = sources.data?.sources.find(
    (item) =>
      item.resource_kind === "project" &&
      item.resource_ids.includes(projectId ?? ""),
  );
  if (source && projectId)
    return (
      <SourceDocument
        key={source.relative_path}
        path={source.relative_path}
        title={project?.name ?? t("Project settings")}
        projectId={projectId}
      />
    );
  return (
    <>
      <ErrorNotice errors={[projects.error, sources.error]} />
      {projects.isPending || sources.isPending ? (
        <p role="status">{t("Loading Project…")}</p>
      ) : (
        !projects.error &&
        !sources.error && (
          <Panel title={t("Project unavailable")}>
            <p>
              {t(
                "This project is not in your saved configuration. It may have been removed or renamed.",
              )}
            </p>
            <Link to="/projects">{t("All Projects")}</Link>
          </Panel>
        )
      )}
    </>
  );
}
