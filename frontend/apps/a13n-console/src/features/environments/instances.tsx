import { MonitorIcon, PlusIcon } from "@phosphor-icons/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  ChoiceField,
  FormField,
  Input,
  ModalFrame,
  SearchPicker,
  SegmentedControl,
} from "a13n-ui";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import {
  allPages,
  data,
  matchesSearch,
  matchingPage,
  type Schema,
} from "../../shared/api";
import {
  AppFilter,
  CollectionFooter,
  Empty,
  Pagination,
  ResourceIdentity,
  ResourceTable,
  Toolbar,
  useAppFilterParam,
  useCursor,
} from "../../shared/collection";
import {
  ErrorNotice,
  InlineLoading,
  Loading,
  Timestamp,
} from "../../shared/feedback";
import { FormActions, SchemaFields, SwitchField } from "../../shared/forms";
import { object } from "../../shared/forms/schema-definition";
import { AppBadge, ProviderIcon } from "../../shared/identity";
import { Page, PageActions } from "../../shared/page";
import styles from "../../shared/shared.module.css";
import { ManageProvidersLink } from "../providers/manage-link";
import {
  createManagedEnvironment,
  environmentApi,
  environmentTemplates,
} from "./api";
import instanceStyles from "./environments.module.css";
import { creationNotice } from "./creation-progress";
import { useEnvironmentTypes } from "./providers";
import { MapFields } from "./map-fields";
import { EnvironmentPanel } from "./instance-details";
import { EnvironmentStatus } from "./instance-status";
import { MetricsSourcePicker } from "../monitoring/environment";
import { ConnectComputer } from "./connect-computer";
import { EnvironmentRowMenu } from "./instance-row-menu";
import { idleLimit, IdleTimerFields } from "./idle-policy";
import { idleDraft, idlePolicy } from "./idle-policy-data";
import { TemplateConfig } from "./template-config";

const STATUSES = [
  "reserved",
  "creating",
  "starting",
  "ready",
  "stopping",
  "stopped",
  "deleting",
  "disabled",
] as const;

/** The environments that exist right now, with their lifecycle state. */
export function EnvironmentInstances() {
  const client = useClient(),
    { workspace, can } = useWorkspace(),
    { t } = useTranslation(),
    [selected, setSelected] = useState<Schema["EnvironmentView"]>();
  const [creating, setCreating] = useState(false);
  const createTrigger = useRef<HTMLButtonElement>(null);
  const createButton = () => (
    <Button
      type="button"
      onClick={(event) => {
        createTrigger.current = event.currentTarget;
        setCreating(true);
      }}
    >
      <PlusIcon aria-hidden="true" />
      {t("Create environment")}
    </Button>
  );
  const [appId, setAppId] = useAppFilterParam();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<(typeof STATUSES)[number]>();
  const term = search.trim().toLocaleLowerCase();
  const filtered = !!term || !!status || !!appId;
  const page = useCursor({ term, status, appId });
  const query = useQuery({
    queryKey: ["environments", workspace.id, page.cursor, term, status, appId],
    queryFn: ({ signal }) =>
      matchingPage(
        (cursor, limit) =>
          client
            .workspace(workspace.id)
            .GET("/api/v1/environments", {
              params: { query: { cursor, limit, status, app_id: appId } },
              signal,
            })
            .then(data),
        page.cursor,
        term
          ? (item) => matchesSearch(term, item.name, item.endpoint)
          : undefined,
      ),
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => item.operation_id != null)
        ? 2000
        : 15_000,
  });
  const providers = useQuery({
    queryKey: ["environment-provider-options", workspace.id],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        environmentApi(client, workspace.id).providers(signal, cursor),
      ),
    enabled: can("read"),
  });
  const templates = useQuery({
    queryKey: ["environment-template-options", workspace.id],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        environmentTemplates(client, workspace.id, signal, cursor),
      ),
    enabled: can("read"),
  });
  const providerById = new Map(
    providers.data?.map((provider) => [provider.id, provider]),
  );
  const templateById = new Map(
    templates.data?.map((template) => [template.id, template]),
  );
  function sourceName(item: Schema["EnvironmentView"]) {
    if (item.kind !== "managed") return t("External environment");
    if (!item.template_id) return t("Custom environment");
    const template = templateById.get(item.template_id);
    if (template) return template.name;
    return templates.isPending ? <InlineLoading width="6rem" /> : t("Managed");
  }
  return (
    <Page
      title={t("Environment instances")}
      description={t("Inspect the environments your agents are using.")}
      toolbar={
        <Toolbar
          search={search}
          onSearchChange={setSearch}
          searchLabel={t("Search environments")}
          filters={
            <>
              <ChoiceField
                label={t("Status")}
                variant="filter"
                value={status ?? "all"}
                onValueChange={(value) =>
                  setStatus(STATUSES.find((item) => item === value))
                }
                options={[
                  { value: "all", label: t("All statuses") },
                  ...STATUSES.map((value) => ({
                    value,
                    label: t(`state.${value}`),
                  })),
                ]}
              />
              <AppFilter value={appId} onChange={setAppId} />
            </>
          }
        />
      }
    >
      <PageActions secondary>
        {can("write") && <ConnectComputer />}
        <ManageProvidersLink category="environments" />
      </PageActions>
      <PageActions>{can("run") && createButton()}</PageActions>
      <ErrorNotice error={query.error} />
      {query.isPending ? (
        <Loading variant="table" columns={6} />
      ) : query.data?.items.length ? (
        <>
          <ResourceTable
            caption={t("Environment instances")}
            items={query.data.items}
            onRowActivate={(item) => setSelected(item)}
            rowMenuLabel={t("Environment actions")}
            rowMenuVisibility="always"
            rowMenu={(item) => (
              <EnvironmentRowMenu
                environment={item}
                providerType={providerById.get(item.provider_id ?? "")?.type}
                onDetails={() => setSelected(item)}
              />
            )}
            columns={[
              {
                label: t("Environment"),
                tone: "primary",
                render: (item) => (
                  <ResourceIdentity
                    name={item.name}
                    resourceId={item.id}
                    icon={
                      <MonitorIcon
                        aria-hidden="true"
                        className="size-4 text-muted-foreground"
                      />
                    }
                    description={sourceName(item)}
                    badge={item.app_id && <AppBadge appId={item.app_id} />}
                  />
                ),
              },
              {
                label: t("Source"),
                render: (item) => {
                  // An external target is reached at its own endpoint.
                  if (item.kind === "external")
                    return <span>{item.device_id}</span>;
                  if (item.endpoint) return <span>{item.endpoint}</span>;
                  const provider = item.provider_id
                    ? providerById.get(item.provider_id)
                    : undefined;
                  if (!provider)
                    return providers.isPending &&
                      providers.fetchStatus !== "idle" ? (
                      <InlineLoading width="5rem" />
                    ) : (
                      <span className={styles.muted}>{t("Not available")}</span>
                    );
                  return (
                    <span className={instanceStyles.providerCell}>
                      <ProviderIcon type={provider.type} />
                      <span>{provider.name}</span>
                    </span>
                  );
                },
              },
              {
                label: t("Status"),
                render: (item) => <EnvironmentStatus environment={item} />,
              },
              {
                label: t("Activity"),
                tone: "muted",
                render: (item) =>
                  item.last_used_at ? (
                    <Timestamp value={item.last_used_at} relative />
                  ) : (
                    t("Not used yet")
                  ),
              },
              {
                label: t("Updated"),
                tone: "muted",
                render: (item) => (
                  <Timestamp value={item.updated_at} relative />
                ),
              },
            ]}
          />
          <CollectionFooter
            count={t("{{count}} environments on this page", {
              count: query.data.items.length,
            })}
          >
            <Pagination page={page} next={query.data.next_cursor} />
          </CollectionFooter>
        </>
      ) : (
        !query.error && (
          <Empty
            icon={<MonitorIcon aria-hidden="true" />}
            title={
              filtered
                ? t("No matching environments")
                : t("No environments yet")
            }
            description={
              filtered
                ? t("Change or clear the search and filters.")
                : t(
                    "Create a reusable environment from a template or configure one directly.",
                  )
            }
            action={!filtered && can("run") && createButton()}
          />
        )
      )}
      {creating && (
        <CreateEnvironment
          onClose={() => setCreating(false)}
          finalFocus={() => createTrigger.current ?? false}
          onCreated={setSelected}
        />
      )}
      {selected && (
        <EnvironmentPanel
          key={selected.id}
          environment={selected}
          open
          onClose={() => setSelected(undefined)}
        />
      )}
    </Page>
  );
}

function CreateEnvironment({
  onClose,
  finalFocus,
  onCreated,
}: {
  onClose: () => void;
  finalFocus: () => HTMLElement | false;
  onCreated: (value: Schema["EnvironmentView"]) => void;
}) {
  const { t } = useTranslation();
  const { can } = useWorkspace();
  const [open, setOpen] = useState(true);
  const [mode, setMode] = useState("template");
  const [submissionLocked, setSubmissionLocked] = useState(false);
  const close = () => setOpen(false);
  const configure = can("write");
  const inline = configure && mode === "inline";
  return (
    <ModalFrame
      onOpenChange={(next, details) => {
        if (!next && submissionLocked) {
          details.cancel();
          return;
        }
        setOpen(next);
      }}
      onOpenChangeComplete={(next) => {
        if (!next) onClose();
      }}
      finalFocus={finalFocus}
      size="lg"
      placement="top"
      title={t("Create environment")}
      description={t("Choose how to set up this environment.")}
      closeLabel={t("Close")}
      open={open}
    >
      {open && (
        <div className={styles.stack}>
          <SegmentedControl
            label={t("Creation mode")}
            className={instanceStyles.creationMode}
            value={configure ? mode : "template"}
            onValueChange={setMode}
            options={[
              {
                value: "template",
                label: t("From template"),
                disabled: submissionLocked,
              },
              {
                value: "inline",
                label: t("Configure directly"),
                disabled: !configure,
              },
              {
                value: "external",
                label: t("External environment"),
                disabled: !configure || submissionLocked,
              },
            ]}
          />
          {inline ? (
            <TemplateConfig
              standalone
              close={close}
              onInstanceCreated={onCreated}
              onSubmissionLockChange={setSubmissionLocked}
            />
          ) : (
            <EnvironmentForm
              kind={configure && mode === "external" ? "external" : "managed"}
              close={close}
              onCreated={onCreated}
            />
          )}
        </div>
      )}
    </ModalFrame>
  );
}

function EnvironmentForm({
  close,
  kind,
  onCreated,
}: {
  close: () => void;
  kind: "managed" | "external";
  onCreated: (value: Schema["EnvironmentView"]) => void;
}) {
  const client = useClient(),
    { workspace } = useWorkspace(),
    cache = useQueryClient(),
    { t } = useTranslation();
  const templates = useQuery({
    queryKey: ["environment-template-options", workspace.id],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        environmentTemplates(client, workspace.id, signal, cursor),
      ),
  });
  const [volumeMounts, setVolumeMounts] = useState<Record<string, string>>();
  const [volumes, setVolumes] =
    useState<Schema["RecipeOverrides"]["volumes"]>();
  const [metricsSource, setMetricsSource] = useState("");
  const [name, setName] = useState(""),
    [idle, setIdle] = useState<ReturnType<typeof idleDraft>>(),
    [templateId, setTemplateId] = useState(""),
    [endpoint, setEndpoint] = useState(""),
    [token, setToken] = useState("");
  const selectedTemplate = templates.data?.find(
    (item) => item.id === templateId,
  );
  const selectedProvider = useQuery({
    queryKey: ["environment-provider", selectedTemplate?.provider_id],
    enabled: kind === "managed" && !!selectedTemplate?.provider_id,
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/environment-providers/{provider_id}", {
          params: { path: { provider_id: selectedTemplate!.provider_id } },
          signal,
        })
        .then(data),
  });
  const isE2B = selectedProvider.data?.type === "e2b";
  const providerType = selectedProvider.data?.type;
  const hasVolumeList =
    kind === "managed" &&
    (providerType === "daytona" ||
      providerType === "modal" ||
      (providerType === "boxd" &&
        !selectedTemplate?.config?.recipe?.from_snapshot));
  const canOverrideIdle =
    !!selectedTemplate && !selectedTemplate.config?.reclamation;
  const providerTypes = useEnvironmentTypes(
    hasVolumeList || (kind === "managed" && canOverrideIdle),
  );
  const capabilities = providerTypes.data?.items.find(
    (item) => item.type === providerType,
  );
  const recipeSchema = capabilities?.environment_schema;
  const volumesField =
    object(recipeSchema?.properties) && recipeSchema.properties.volumes;
  const templateMounts = selectedTemplate?.config?.recipe?.volume_mounts;
  const notice = creationNotice(
    selectedProvider.data?.type,
    selectedTemplate?.config?.recipe,
  );
  const save = useMutation({
    mutationFn: () => {
      const named = name.trim() ? { name: name.trim() } : {};
      if (kind === "managed") {
        if (!templateId) throw new Error(t("Select an environment template."));
        return createManagedEnvironment(client, workspace.id, {
          template_id: templateId,
          ...(canOverrideIdle && idle ? { idle_policy: idlePolicy(idle) } : {}),
          ...(isE2B &&
            volumeMounts && {
              recipe_overrides: { volume_mounts: volumeMounts },
            }),
          ...(hasVolumeList &&
            volumes && {
              recipe_overrides: { volumes },
            }),
          metrics_data_source_id: metricsSource || null,
          ...named,
        });
      }
      const body: Schema["ExternalTargetCreate"] = {
        endpoint: endpoint.trim(),
        metrics_data_source_id: metricsSource || null,
        token,
        ...named,
      };
      return client
        .workspace(workspace.id)
        .POST("/api/v1/environments", {
          body,
        })
        .then(data);
    },
    onSuccess: (value) => {
      void cache.invalidateQueries({ queryKey: ["environments"] });
      close();
      onCreated(value);
    },
  });
  const templateOptions =
    templates.data
      ?.filter((item) => item.enabled)
      .map((item) => ({
        value: item.id,
        label: item.name,
        description: item.description ?? undefined,
        badge: t("Version {{version}}", { version: item.version }),
      })) ?? [];
  return (
    <form
      className={styles.form}
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <FormField
        label={t("Name")}
        description={t("Leave empty to generate a name.")}
      >
        <Input
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={128}
        />
      </FormField>
      {kind === "managed" && <ErrorNotice error={templates.error} />}
      {kind === "managed" ? (
        <FormField label={t("Template")}>
          <SearchPicker
            label={t("Template")}
            placeholder={t("Select template")}
            emptyMessage={t("No matching templates")}
            value={templateId}
            onValueChange={(next) => {
              setTemplateId(next);
              setVolumeMounts(undefined);
              setVolumes(undefined);
              setIdle(undefined);
            }}
            groups={[{ label: t("Templates"), options: templateOptions }]}
          />
        </FormField>
      ) : (
        <>
          <FormField
            label={t("Endpoint URL")}
            description={t(
              "The origin the envd daemon serves, such as https://build-box.example.com:8443. Plain HTTP is accepted only for a loopback address.",
            )}
          >
            <Input
              required
              type="url"
              value={endpoint}
              onChange={(event) => setEndpoint(event.target.value)}
            />
          </FormField>
          <FormField
            label={t("Token")}
            description={t(
              "The token the daemon accepts. It is stored encrypted and never shown again.",
            )}
          >
            <Input
              required
              type="password"
              autoComplete="off"
              value={token}
              onChange={(event) => setToken(event.target.value)}
            />
          </FormField>
        </>
      )}
      {kind === "managed" && isE2B && (
        <MapFields
          key={templateId}
          label={t("E2B volumes")}
          description={t(
            "Mount existing volumes by name. Their files survive environment deletion.",
          )}
          keyLabel={t("Mount path")}
          valueLabel={t("Volume name")}
          requireValue
          value={volumeMounts ?? (object(templateMounts) ? templateMounts : {})}
          onChange={setVolumeMounts}
        />
      )}
      {hasVolumeList && <ErrorNotice error={providerTypes.error} />}
      {hasVolumeList && object(volumesField) && (
        <SchemaFields
          key={templateId}
          schema={{
            properties: { volumes: volumesField },
            $defs: recipeSchema?.$defs,
          }}
          value={{
            volumes: volumes ?? selectedTemplate?.config?.recipe?.volumes,
          }}
          onChange={(next) =>
            setVolumes(next.volumes as Schema["RecipeOverrides"]["volumes"])
          }
        />
      )}
      {kind === "managed" && canOverrideIdle && (
        <>
          <SwitchField
            label={t("Customize idle policy")}
            description={t(
              "Inherits template timers (Stop: {{stop}}, Delete: {{destroy}}).",
              {
                stop: idleLimit(
                  selectedTemplate?.config?.stop_after_seconds,
                  t,
                ),
                destroy: idleLimit(
                  selectedTemplate?.config?.delete_after_seconds,
                  t,
                ),
              },
            )}
            checked={!!idle}
            onCheckedChange={(checked) =>
              setIdle(checked ? idleDraft(selectedTemplate?.config) : undefined)
            }
          />
          {idle && (
            <IdleTimerFields
              value={idle}
              onChange={setIdle}
              capabilities={capabilities}
            />
          )}
        </>
      )}
      {kind === "managed" && notice && <p role="note">{t(notice)}</p>}
      <MetricsSourcePicker
        value={metricsSource}
        onChange={setMetricsSource}
        external={kind === "external"}
      />
      <ErrorNotice error={save.error} />
      <FormActions
        pending={save.isPending}
        onCancel={close}
        label={t("Create environment")}
      />
    </form>
  );
}
