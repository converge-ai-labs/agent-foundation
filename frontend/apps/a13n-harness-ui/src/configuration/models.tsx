import { sourceQuery, subscriptionBinding } from "./credential-sources";
import { useSubscriptions } from "../setup/subscription-catalog";
import { accountStatus, accountReadyForUse } from "../setup/account-status";

import { ResourceDescriptionField } from "./resource-description";
import { useTranslation } from "react-i18next";
import { ModelIdentity } from "../shell/model-identity";
import { useContext, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Link,
  Navigate,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router";
import {
  Button,
  Skeleton,
  ModalFrame,
  Menu,
  MenuTrigger,
  MenuPopup,
  MenuItem,
} from "a13n-ui";
import { useSelectors, useSources, useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { EmptyList, ErrorNotice, PageHeader, SearchField } from "../shell/ui";
import { TextField } from "../shell/ui";
import { DraftLinks, SourceDocument } from "./sources";
import { DraftContext } from "./drafts";
import { mediaKinds, mediaLabels } from "./media-understanding";
import { ModelEditor } from "./model-editor";
import { readDocument, updateDocument } from "./documents";
import { DotsThree, Plus, Copy } from "@phosphor-icons/react";
import management from "./management.module.css";
import layout from "./settings.module.css";
import styles from "../shell/workbench.module.css";
import { SettingsTabBar, useSettingsTab } from "./settings-tab-bar";
import { accountPath, groupPath, settingsTabSections } from "./settings-tabs";

class ModelLocalError extends Error {}

export function ModelsPage() {
  const location = useLocation();
  const [params] = useSearchParams();
  const rawTab = params.get("tab");
  const accounts = settingsTabSections.accounts;
  if (
    location.hash === "#accounts" ||
    accounts.tabs.some((tab) => tab.key === rawTab)
  ) {
    return <Navigate to={`${accounts.path}${location.search}`} replace />;
  }
  return <ModelsPageContent />;
}

function ModelsPageContent() {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const sources = useSources();
  const { client } = useTransport();
  const drafts = useContext(DraftContext);
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const queries = useQueryClient();
  const selectedTab = useSettingsTab(settingsTabSections.models);
  const root = sources.data?.sources.find(
    (source) => source.resource_kind === "root",
  );
  const clone = useMutation({
    mutationFn: async ({ path, name }: { path: string; name: string }) => {
      const saved = await result(
        client.GET("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
        }),
      );
      if (!saved.content)
        throw new ModelLocalError(
          "This model source is unavailable for cloning.",
        );
      const id = `model-${crypto.randomUUID().slice(0, 8)}`;
      const content = updateDocument(
        updateDocument(saved.content, ["id"], id),
        ["name"],
        `${name} copy`,
      );
      const destination = `models/${id}.yaml`;
      drafts.set(destination, {
        content,
        base: null,
        digest: null,
        replacement: true,
      });
      navigate(
        `/settings/source?path=${encodeURIComponent(destination)}&new=1`,
      );
    },
  });
  const filteredModels = (selectors.data?.models ?? []).filter((model) =>
    `${model.name} ${model.route} ${model.model_id}`
      .toLowerCase()
      .includes(search.toLowerCase()),
  );
  const error = selectors.error || sources.error || clone.error;
  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Models")}
        actions={
          selectedTab === "models" ? (
            <AddModelButton
              variant="default"
              onSaved={() => void queries.invalidateQueries()}
            />
          ) : undefined
        }
      />
      <SettingsTabBar
        section={settingsTabSections.models}
        activeTab={selectedTab}
      />
      <ErrorNotice
        error={error}
        message={
          error instanceof ModelLocalError ? t(error.message) : undefined
        }
      />
      {selectedTab === "models" ? (
        <div className={layout.collection}>
          <div className={layout.toolbar}>
            <SearchField
              label={t("Search models")}
              value={search}
              onChange={setSearch}
            />
            <Link className={layout.hint} to="/settings/models?tab=defaults">
              {t("Manage caching & media")}
            </Link>
          </div>
          <DraftLinks kinds={["model"]} search={search} />
          {selectors.isPending && (
            <div role="status" aria-label={t("Loading models")}>
              <Skeleton className="h-20 w-full" />
            </div>
          )}
          <div className={management.modelList}>
            {filteredModels.map((model) => {
              const source = sources.data?.sources.find(
                (item) =>
                  item.resource_kind === "model" &&
                  item.resource_ids.includes(model.model_id),
              );
              const canClone =
                source?.content_available && source.resource_ids.length === 1;
              return (
                <div
                  key={model.model_id}
                  className={`${styles.resourceRow} ${management.modelRow}`}
                >
                  <div className={management.resourceIdentity}>
                    <div className={management.resourceInfo}>
                      {source ? (
                        <Link
                          className={management.modelLink}
                          to={`/settings/source?path=${encodeURIComponent(source.relative_path)}`}
                        >
                          <strong>
                            <ModelIdentity model={model} />
                          </strong>
                        </Link>
                      ) : (
                        <strong>
                          <ModelIdentity model={model} />
                        </strong>
                      )}
                      <small>{model.route}</small>
                      {mediaKinds.some(
                        (kind) =>
                          selectors.data?.media_understanding?.[kind] ===
                          model.model_id,
                      ) && (
                        <small>
                          {t("Default:")}{" "}
                          {mediaKinds
                            .filter(
                              (kind) =>
                                selectors.data?.media_understanding?.[kind] ===
                                model.model_id,
                            )
                            .map((kind) => t(mediaLabels[kind]))
                            .join(", ")}
                        </small>
                      )}
                    </div>
                  </div>
                  <div className={management.resourceMeta}>
                    {source?.content_available && (
                      <ModelCredentialSummary path={source.relative_path} />
                    )}
                    <small className={management.metadata}>
                      <span>
                        {selectors.data?.agents
                          .filter((agent) => agent.model_id === model.model_id)
                          .map((agent) => agent.name)
                          .join(", ") || t("No agents using this model")}
                      </span>
                    </small>
                  </div>
                  {source && !source.writable && (
                    <span className={styles.tag}>{t("Read only")}</span>
                  )}
                  {canClone && (
                    <Menu>
                      <MenuTrigger
                        render={
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={t("Actions for {{name}}", {
                              name: model.name,
                            })}
                          />
                        }
                      >
                        <DotsThree />
                      </MenuTrigger>
                      <MenuPopup align="end">
                        <MenuItem
                          disabled={clone.isPending}
                          onClick={() =>
                            clone.mutate({
                              path: source.relative_path,
                              name: model.name,
                            })
                          }
                        >
                          <Copy aria-hidden="true" />
                          {t("Clone model")}
                        </MenuItem>
                      </MenuPopup>
                    </Menu>
                  )}
                </div>
              );
            })}
          </div>
          {!!selectors.data?.models?.length && !filteredModels.length && (
            <EmptyList>{t("No matching models.")}</EmptyList>
          )}
          {selectors.data && !selectors.data.models?.length && (
            <EmptyList>
              {t(
                "No models yet. Add a subscription or API connection to get started.",
              )}
            </EmptyList>
          )}
        </div>
      ) : root ? (
        <div className={layout.formWidth}>
          <SourceDocument
            key={root.relative_path}
            path={root.relative_path}
            title={null}
            group="model-defaults"
            embedded
          />
        </div>
      ) : sources.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : null}
    </div>
  );
}

function ModelCredentialSummary({ path }: { path: string }) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const source = useQuery(sourceQuery(client, path));
  const auth = readDocument(source.data?.content ?? "")?.toJS().authentication;
  const keys = useQuery({
    queryKey: ["keys"],
    enabled: auth?.kind === "api_key" && !!auth.credential_ref,
    queryFn: ({ signal }) => result(client.GET("/api/auth/keys", { signal })),
  });
  if (source.error || keys.error)
    return <small>{t("Credential status unavailable")}</small>;
  const binding = subscriptionBinding(auth);
  if (binding) return <SubscriptionSummary {...binding} />;
  if (auth?.kind !== "api_key") return null;
  return (
    <small className={management.metadata}>
      <span>
        {auth.env
          ? t("Environment - {{name}}", { name: auth.env })
          : keys.data
            ? keys.data.some(
                (key) => key.credential_ref === auth.credential_ref,
              )
              ? t("API key saved")
              : t("API key missing")
            : t("API key reference")}
      </span>
    </small>
  );
}

function SubscriptionSummary({
  provider,
  group,
}: {
  provider: string;
  group?: string | null;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const catalog = useSubscriptions();
  const connection = catalog.data?.providers?.find(
    (item) => item.provider === provider,
  );
  const singleton = useQuery({
    queryKey: ["account", provider],
    enabled: !!connection && !connection.managed_accounts,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/auth/accounts/{provider}", {
          params: { path: { provider } },
          signal,
        }),
      ),
  });
  const groupId = group ?? `${provider}-default`;
  const saved = catalog.data?.groups.find(
    (item) => item.provider === provider && item.id === groupId,
  );
  const members = (saved?.accounts ?? []).flatMap(
    (member) =>
      catalog.data?.accounts.filter(
        (item) =>
          item.account.id === member.account &&
          item.account.provider === provider,
      ) ?? [],
  );
  const best =
    members.find(accountReadyForUse) ??
    members.find(
      (item) =>
        item.account.enabled &&
        item.authentication.required_action === "reauthenticate",
    ) ??
    members.find((item) => item.account.enabled) ??
    members[0];
  const label = () => {
    if (catalog.error || singleton.error)
      return t("Credential status unavailable");
    if (!catalog.data) return t("Checking account…");
    if (!connection) return t("Provider details unavailable");
    if (!connection.managed_accounts)
      return singleton.data
        ? t(accountStatus(singleton.data).label)
        : t("Checking account…");
    if (!saved) return t("Group missing");
    if (!best) return t("This group needs a connected member account.");
    return t(
      accountStatus(best.authentication, best.account.enabled, best.usage)
        .label,
    );
  };
  const providerLabel = connection?.label ?? provider;
  const groupLabel = saved?.name.startsWith(providerLabel + " ")
    ? saved.name
    : [providerLabel, saved?.name].filter(Boolean).join(" · ");
  return (
    <small className={management.metadata}>
      <Link
        to={
          best && !accountReadyForUse(best)
            ? accountPath(best.account.id)
            : connection?.supports_groups
              ? groupPath(saved?.id)
              : settingsTabSections.accounts.path
        }
      >
        {groupLabel} · {label()}
      </Link>
    </small>
  );
}

/** Add a Model without discarding the Agent draft or selecting an unsaved ID. */
export function AddModelButton({
  onSaved,
  variant = "outline",
  compact = false,
}: {
  onSaved: (id: string) => void;
  variant?: "default" | "outline";
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        variant={compact ? "ghost" : variant}
        size={compact ? "icon-sm" : "default"}
        aria-label={t("Add model")}
        title={compact ? t("Add model") : undefined}
        onClick={() => setOpen(true)}
      >
        <Plus aria-hidden="true" />
        {!compact && t("Add model")}
      </Button>
      {open && (
        <AddModelDialog onClose={() => setOpen(false)} onSaved={onSaved} />
      )}
    </>
  );
}
function AddModelDialog({
  onClose,
  onSaved,
}: {
  onClose: () => void;
  onSaved: (id: string) => void;
}) {
  const { t } = useTranslation();
  const title = useRef<HTMLSpanElement>(null);
  const { client } = useTransport();
  const queries = useQueryClient();
  const [id] = useState(() => `model-${crypto.randomUUID().slice(0, 8)}`);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [recipe, setRecipe] = useState<Schema<"ModelRecipe"> | null>(null);
  const [recipeReady, setRecipeReady] = useState(false);
  const save = useMutation({
    mutationFn: async () => {
      const publication = await result(
        client.POST("/api/setup/apply", {
          body: {
            selection: {
              model: recipe!,
              new_model_id: id,
              new_model_name: name.trim() || recipe!.route,
              new_model_description: description.trim()
                ? description
                : undefined,
              environment_profile: "environment-native",
              enable_live: false,
            },
          },
        }),
      );
      if (!publication.completed) {
        if (publication.error_message)
          throw new Error(publication.error_message);
        throw new ModelLocalError("Couldn't finish saving the model.");
      }
    },
    onSuccess: async () => {
      await queries.invalidateQueries();
      onSaved(id);
      onClose();
    },
  });
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open && !save.isPending) onClose();
      }}
      title={
        <span ref={title} tabIndex={-1}>
          {t("Add model")}
        </span>
      }
      initialFocus={title}
      disablePointerDismissal
      closeLabel={t("Close")}
      footer={
        <>
          <Button variant="outline" disabled={save.isPending} onClick={onClose}>
            {t("Cancel")}
          </Button>
          <Button
            disabled={!recipe || !recipeReady}
            loading={save.isPending}
            onClick={() => save.mutate()}
          >
            {t("Save")}
          </Button>
        </>
      }
    >
      <div className={styles.stack}>
        <ErrorNotice
          error={save.error}
          message={
            save.error instanceof ModelLocalError
              ? t(save.error.message)
              : undefined
          }
        />
        <ModelEditor
          nameField={
            <TextField
              label={t("Model name")}
              value={name}
              onChange={setName}
            />
          }
          descriptionField={
            <ResourceDescriptionField
              model
              value={description}
              onChange={setDescription}
            />
          }
          value={recipe}
          onChange={setRecipe}
          onRecipeReady={setRecipeReady}
        />
      </div>
    </ModalFrame>
  );
}
