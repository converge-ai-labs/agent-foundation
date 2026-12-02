import { ResourceDescriptionField } from "./resource-description";
import { useTranslation } from "react-i18next";
import { ModelIdentity } from "../shell/model-identity";
import { useContext, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";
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
import { SettingsChoice, SettingsSection } from "../shell/settings";
import { useRootConfiguration } from "./root-configuration";
import {
  editAutoPromptCache,
  readAutoPromptCacheSource,
  type AutoPromptCacheEdit,
} from "./prompt-cache";
import { DraftLinks, SourceDocument } from "./sources";
import { DraftContext } from "./drafts";
import { mediaKinds, mediaLabels } from "./media-understanding";
import { ModelEditor } from "./model-editor";
import { readDocument, updateDocument } from "./documents";
import { DotsThree, Plus, Copy, Image } from "@phosphor-icons/react";
import management from "./management.module.css";
import layout from "./settings.module.css";
import styles from "../shell/workbench.module.css";

class ModelLocalError extends Error {}

export function ModelsPage() {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const sources = useSources();
  const rootConfiguration = useRootConfiguration();
  const { client } = useTransport();
  const drafts = useContext(DraftContext);
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const queries = useQueryClient();
  const root = sources.data?.sources.find(
    (source) => source.resource_kind === "root",
  );
  const updateRootSetting = useMutation({
    mutationFn: async (
      change:
        | { cache: AutoPromptCacheEdit }
        | { field: string[]; value: string | null },
    ) => {
      if (!root?.writable)
        throw new ModelLocalError("Global settings are read-only.");
      const path = root.relative_path;
      const draft = drafts.get(path);
      if (draft && draft.content !== draft.base)
        throw new ModelLocalError(
          "Save or discard your global settings changes first.",
        );
      const saved = await result(
        client.GET("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
        }),
      );
      if (!saved.content)
        throw new ModelLocalError("Couldn't load global settings.");
      const current = drafts.get(path);
      if (current && current.content !== current.base)
        throw new ModelLocalError(
          "Save or discard your global settings changes first.",
        );
      const content =
        "cache" in change
          ? editAutoPromptCache(saved.content, change.cache)
          : updateDocument(saved.content, change.field, change.value);
      const publication = await result(
        client.PUT("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
          body: { content },
        }),
      );
      const latest = drafts.get(path);
      drafts.set(path, {
        content:
          latest && latest.content !== latest.base ? latest.content : content,
        base: content,
        digest: publication.source_digest,
        replacement: false,
      });
    },
    onSuccess: () => queries.invalidateQueries(),
  });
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
  const error =
    selectors.error ||
    sources.error ||
    clone.error ||
    rootConfiguration.error ||
    updateRootSetting.error;
  const cache = readAutoPromptCacheSource(
    rootConfiguration.data?.content ?? "",
  );
  const cacheDisabled =
    !root?.writable ||
    !rootConfiguration.configuration ||
    updateRootSetting.isPending;
  const retentionLabels = {
    "5m": t("5 min"),
    "30m": t("30 min"),
    "1h": t("1 hour"),
    "12h": t("12 hours"),
  };
  const defaultOptions = [
    { value: "provider", label: t("Provider default") },
    { value: "off", label: t("Off") },
  ];
  const cacheValue = (value: boolean | string | null) =>
    value === null
      ? "inherit"
      : value === true
        ? "provider"
        : value === false
          ? "off"
          : value;
  const longDefault = cache.default === "1h" || cache.default === "12h";
  const inheritedAnthropic =
    cache.default === false
      ? t("Off")
      : retentionLabels[longDefault ? "1h" : "5m"];
  const inheritedOpenAI =
    cache.default === false
      ? t("Off")
      : retentionLabels[cache.default === "12h" ? "12h" : "30m"];
  const placeholder = t(
    sources.isPending || rootConfiguration.isFetching
      ? "Loading…"
      : "Unavailable",
  );
  const selectedCache = (value: boolean | string | null) =>
    rootConfiguration.configuration ? cacheValue(value) : undefined;
  const savingCache =
    updateRootSetting.isPending &&
    updateRootSetting.variables &&
    "cache" in updateRootSetting.variables;
  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Models")}
        description={t("Choose the models your agents can use.")}
        actions={
          <AddModelButton
            variant="default"
            onSaved={() => void queries.invalidateQueries()}
          />
        }
      />
      <SettingsSection title={t("Prompt caching")}>
        <SettingsChoice
          label={t("Default for supported models")}
          placeholder={placeholder}
          value={selectedCache(cache.default)}
          options={
            typeof cache.default === "string"
              ? [
                  ...defaultOptions,
                  {
                    value: cache.default,
                    label: retentionLabels[cache.default],
                  },
                ]
              : defaultOptions
          }
          disabled={cacheDisabled}
          onValueChange={(mode) => {
            if (mode === "provider" || mode === "off")
              updateRootSetting.mutate({
                cache: { slot: "default", value: mode === "provider" },
              });
          }}
        />
        <SettingsChoice
          label={t("Anthropic")}
          description={t("Anthropic API and OpenRouter Claude routes.")}
          placeholder={placeholder}
          value={selectedCache(cache.anthropic)}
          options={[
            {
              value: "inherit",
              label: t("Follow default ({{retention}})", {
                retention: inheritedAnthropic,
              }),
            },
            { value: "5m", label: retentionLabels["5m"] },
            { value: "1h", label: retentionLabels["1h"] },
            { value: "off", label: t("Off") },
            ...(cache.anthropic === true ? defaultOptions.slice(0, 1) : []),
          ]}
          disabled={cacheDisabled}
          onValueChange={(mode) => {
            if (
              mode === "inherit" ||
              mode === "off" ||
              mode === "5m" ||
              mode === "1h"
            ) {
              updateRootSetting.mutate({
                cache: {
                  slot: "anthropic",
                  value:
                    mode === "inherit" ? null : mode === "off" ? false : mode,
                },
              });
            }
          }}
        />
        <SettingsChoice
          label={t("OpenAI")}
          description={t("OpenAI API models with explicit caching.")}
          placeholder={placeholder}
          value={selectedCache(cache.openai)}
          options={[
            {
              value: "inherit",
              label: t("Follow default ({{retention}})", {
                retention: inheritedOpenAI,
              }),
            },
            { value: "30m", label: retentionLabels["30m"] },
            { value: "12h", label: retentionLabels["12h"] },
            { value: "off", label: t("Off") },
            ...(cache.openai === true ? defaultOptions.slice(0, 1) : []),
          ]}
          disabled={cacheDisabled}
          onValueChange={(mode) => {
            if (
              mode === "inherit" ||
              mode === "off" ||
              mode === "30m" ||
              mode === "12h"
            ) {
              updateRootSetting.mutate({
                cache: {
                  slot: "openai",
                  value:
                    mode === "inherit" ? null : mode === "off" ? false : mode,
                },
              });
            }
          }}
        />
        {savingCache && <small role="status">{t("Saving…")}</small>}
      </SettingsSection>
      <ErrorNotice
        error={error}
        message={
          error instanceof ModelLocalError ? t(error.message) : undefined
        }
      />
      <div className={layout.collection}>
        <div className={layout.toolbar}>
          <SearchField
            label={t("Search models")}
            value={search}
            onChange={setSearch}
          />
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
                    {source?.content_available &&
                      source.resource_ids.length === 1 && (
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
                      )}
                    {mediaKinds.map((kind) => (
                      <MenuItem
                        key={kind}
                        disabled={
                          !root?.writable ||
                          updateRootSetting.isPending ||
                          !model.media_capabilities?.includes(kind)
                        }
                        onClick={() =>
                          updateRootSetting.mutate({
                            field: ["media_understanding", kind],
                            value:
                              selectors.data?.media_understanding?.[kind] ===
                              model.model_id
                                ? null
                                : model.model_id,
                          })
                        }
                      >
                        <Image aria-hidden="true" />
                        {selectors.data?.media_understanding?.[kind] ===
                        model.model_id
                          ? t("Clear {{media}} understanding", {
                              media: t(mediaLabels[kind]).toLocaleLowerCase(),
                            })
                          : t("Default {{media}} understanding", {
                              media: t(mediaLabels[kind]).toLocaleLowerCase(),
                            })}
                      </MenuItem>
                    ))}
                  </MenuPopup>
                </Menu>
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
      {root && (
        <details className={layout.disclosure}>
          <summary>
            <span>{t("Media models")}</span>
            <small>{t("Used when your main model can't read media.")}</small>
          </summary>
          <SourceDocument
            key={root.relative_path}
            path={root.relative_path}
            title={null}
            mediaOnly
            embedded
          />
        </details>
      )}
    </div>
  );
}

function ModelCredentialSummary({ path }: { path: string }) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const source = useQuery({
    queryKey: ["source", path],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/configuration/sources/{relative_path}", {
          params: { path: { relative_path: path } },
          signal,
        }),
      ),
  });
  const auth = readDocument(source.data?.content ?? "")?.toJS().authentication;
  const keys = useQuery({
    queryKey: ["keys"],
    enabled: auth?.kind === "api_key" && !!auth.credential_ref,
    queryFn: ({ signal }) => result(client.GET("/api/auth/keys", { signal })),
  });
  if (source.error || keys.error)
    return <small>{t("Credential status unavailable")}</small>;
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
