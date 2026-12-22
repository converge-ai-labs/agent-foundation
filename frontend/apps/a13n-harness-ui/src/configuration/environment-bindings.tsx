import { SettingsDisclosure } from "../shell/settings";
import { useTranslation } from "../i18n";
import {
  SettingsTextField as TextField,
  SettingsChoice as ChoiceField,
  SettingsSection,
  SettingsRow,
} from "../shell/settings";
import { type ReactNode, useId, useState } from "react";
import { Button, ModalFrame, Switch } from "a13n-ui";
import {
  DesktopIcon,
  FolderIcon,
  GlobeIcon,
  ArrowsClockwise,
  CheckCircle,
  WarningCircle,
  PlusIcon,
} from "@phosphor-icons/react";
import styles from "./environments.module.css";
import type { Schema } from "../transport/client";
import {
  deviceBrowserIssue,
  useDeviceBrowserStatus,
} from "../browser/device-status";
import { ErrorNotice } from "../shell/ui";
import { DeviceDirectory, useDeviceInfo, useDevices } from "./device-directory";
import { DeviceBrowserHelp } from "./device-setup-guide";
import { ConnectDevice } from "./connect-device";
import {
  fullControl,
  readOnly,
  permissionLabel,
  permissionPreset,
} from "./environment-permissions";
import {
  deviceEnvironments,
  directoryCount,
  hasCustomDeviceRules,
  HOST_BROWSER,
  localAliases,
  replaceDeviceEnvironment,
  remapLocalDefault,
  sessionPolicyKey,
  selectedWorkingDirectory,
  suggestAlias,
  validDirectoryAlias,
  workingDirectories,
  type DeviceEnvironment,
  type EnvironmentBinding,
  type EnvironmentSelection,
} from "./environment-selection";

export type { EnvironmentBinding } from "./environment-selection";

export function DefaultWorkingDirectory({
  value,
  allowUnsetDefault = false,
  onChange,
  children,
}: {
  value: EnvironmentSelection;
  allowUnsetDefault?: boolean;
  onChange: (alias: string | null) => void;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const devices = useDevices(!!value.environment_bindings?.length);
  const choices = workingDirectories(value, devices.data);
  const selected =
    value.default_environment == null && allowUnsetDefault
      ? ""
      : selectedWorkingDirectory(value);
  const missing =
    !!selected && !choices.some((item) => item.value === selected);
  const showChoice = choices.length > 1 || missing || allowUnsetDefault;
  if (!showChoice && !children) return null;
  return (
    <div className={styles.defaultDirectory}>
      {showChoice && (
        <ChoiceField
          label={t("Default directory")}
          popupClassName={styles.directoryOptions}
          value={selected}
          onValueChange={(alias) => onChange(alias || null)}
          options={[
            ...(allowUnsetDefault && !value.environment_bindings?.length
              ? [
                  {
                    value: "",
                    label: t("Use chat default"),
                  },
                ]
              : []),
            ...(missing
              ? [
                  {
                    value: selected,
                    label: t("Removed directory - Choose a replacement"),
                    disabled: true,
                  },
                ]
              : []),
            ...choices,
          ]}
        />
      )}
      {missing && (
        <p role="alert">{t("Choose a default directory before saving.")}</p>
      )}
      {children}
    </div>
  );
}

export function BindingSummary({
  bindings,
  defaultEnvironment,
}: {
  bindings: readonly EnvironmentBinding[];
  defaultEnvironment?: string | null;
}) {
  const { t } = useTranslation();
  const devices = useDevices(bindings.length > 0);
  return (
    <>
      {deviceEnvironments(bindings).map((group) => (
        <section key={group.key} className={styles.summaryEnvironment}>
          <p className="font-medium">
            {devices.data?.find((item) => item.id === group.deviceId)?.name ??
              group.deviceId}
            {" - "}
            {permissionLabel(group.directories[0].permission_ceiling)}
          </p>
          <p className="text-muted-foreground">
            {directoryCount(group.directories.length)}
          </p>
          {group.directories.map((binding) => (
            <p key={binding.alias} className={styles.summaryPath}>
              {binding.working_directory}
              {binding.alias === defaultEnvironment && (
                <span className="ml-2 text-muted-foreground">
                  {t("Default")}
                </span>
              )}
            </p>
          ))}
        </section>
      ))}
    </>
  );
}

type EditingEnvironment = {
  group?: DeviceEnvironment;
  deviceId?: string;
  addDirectory?: boolean;
};

export function EnvironmentBindings({
  bindings,
  defaultEnvironment,
  localRoots,
  allowEmpty = true,
  browserBindings,
  onBrowsersChange,
  onChange,
}: {
  bindings: EnvironmentBinding[];
  defaultEnvironment?: string | null;
  localRoots: readonly string[];
  allowEmpty?: boolean;
  browserBindings: readonly string[];
  onBrowsersChange: (keys: string[]) => void;
  onChange: (
    bindings: EnvironmentBinding[],
    defaultEnvironment: string | null,
  ) => void;
}) {
  const { t } = useTranslation();
  const devices = useDevices();
  const [editing, setEditing] = useState<EditingEnvironment>();
  const [removing, setRemoving] = useState<EnvironmentBinding>();
  const [replacement, setReplacement] = useState("");
  const value = {
    local_roots: [...localRoots],
    environment_bindings: bindings,
    default_environment: defaultEnvironment,
  };
  const choices = workingDirectories(value, devices.data);
  const selectedDefault = selectedWorkingDirectory(value);
  const removingDefault = removing?.alias === selectedDefault;
  const editedAliases = new Set(
    editing?.group?.directories.map((binding) => binding.alias),
  );
  const groupsByDevice = new Map<string, DeviceEnvironment[]>();
  for (const group of deviceEnvironments(bindings)) {
    const deviceGroups = groupsByDevice.get(group.deviceId) ?? [];
    deviceGroups.push(group);
    groupsByDevice.set(group.deviceId, deviceGroups);
  }
  const deviceIds = new Set([
    ...(devices.data?.map((device) => device.id) ?? []),
    ...groupsByDevice.keys(),
    ...browserBindings.filter((key) => key !== HOST_BROWSER),
  ]);
  const deviceName = (key: string) =>
    devices.data?.find((device) => device.id === key)?.name ?? key;
  const toggleBrowser = (key: string, checked: boolean) =>
    onBrowsersChange(
      checked
        ? [...browserBindings, key]
        : browserBindings.filter((item) => item !== key),
    );
  const active = (id: string) =>
    groupsByDevice.has(id) || browserBindings.includes(id);
  const ordered = [...deviceIds].sort(
    (a, b) => Number(active(b)) - Number(active(a)),
  );
  return (
    <section className={styles.remote} aria-label={t("Remote environments")}>
      <ErrorNotice error={devices.error} />
      <SettingsSection title={t("Browser")}>
        <SettingsRow label={t("Host Browser")}>
          <Switch
            aria-label={t("Host Browser")}
            checked={browserBindings.includes(HOST_BROWSER)}
            disabled={
              !browserBindings.includes(HOST_BROWSER) &&
              browserBindings.length >= 64
            }
            onCheckedChange={(checked) => toggleBrowser(HOST_BROWSER, checked)}
          />
        </SettingsRow>
        {browserBindings.length >= 2 && (
          <ChoiceField
            label={t("Default browser")}
            value={browserBindings[0]}
            onValueChange={(key) =>
              onBrowsersChange([
                key,
                ...browserBindings.filter((item) => item !== key),
              ])
            }
            options={browserBindings.map((key) => ({
              value: key,
              label: key === HOST_BROWSER ? t("Host Browser") : deviceName(key),
            }))}
          />
        )}
      </SettingsSection>
      {ordered.length > 0 && (
        <SettingsSection title={t("Devices")}>
          {ordered.map((deviceId) => {
            const name = deviceName(deviceId);
            const configured = devices.data?.some(
              (device) => device.id === deviceId,
            );
            const groups = groupsByDevice.get(deviceId) ?? [];
            const browserOn = browserBindings.includes(deviceId);
            return (
              <section
                key={deviceId}
                aria-label={name}
                className={styles.deviceRow}
              >
                <div className={styles.remoteCardHeader}>
                  <div className={styles.heading}>
                    <DesktopIcon aria-hidden />
                    <div>
                      <h3 title={name}>{name}</h3>
                      {configured === false && (
                        <p>{t("Device not configured")}</p>
                      )}
                    </div>
                  </div>
                  <div className={styles.deviceActions}>
                    <DeviceActions
                      deviceId={deviceId}
                      name={name}
                      checked={browserOn}
                      configured={configured === true}
                      canAdd={browserBindings.length < 64}
                      onChange={(checked) => toggleBrowser(deviceId, checked)}
                    />
                    {!groups.length && configured && (
                      <Button
                        className={styles.addDirectory}
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        disabled={bindings.length >= 64}
                        aria-label={t("Add directory to {{name}}", { name })}
                        title={t("Add directory")}
                        onClick={() => setEditing({ deviceId })}
                      >
                        <PlusIcon />
                      </Button>
                    )}
                  </div>
                </div>
                {!groups.length && browserOn && (
                  <p className={styles.policySummary}>
                    {t("No directories mounted from this Device")}
                  </p>
                )}
                {groups.map((group) => {
                  const policy = group.directories[0];
                  const customPermissions =
                    !!policy.permission_ceiling &&
                    !permissionPreset(policy.permission_ceiling);
                  const customRules = hasCustomDeviceRules(policy);
                  return (
                    <section
                      key={group.key}
                      className={styles.environment}
                      aria-label={t("{{name}} environment", { name })}
                    >
                      <div className={styles.remoteCardHeader}>
                        <p className="text-sm text-muted-foreground">
                          {!customPermissions &&
                            `${permissionLabel(policy.permission_ceiling)} · `}
                          {directoryCount(group.directories.length)}
                        </p>
                        <Button
                          className={styles.edgeAction}
                          type="button"
                          size="sm"
                          variant="ghost"
                          onClick={() => setEditing({ group })}
                          aria-label={t("Edit {{name}} environment", { name })}
                        >
                          {t("Edit")}
                        </Button>
                      </div>
                      {(customPermissions || customRules) && (
                        <p className={styles.policySummary}>
                          {customPermissions &&
                            t("Custom permissions: {{summary}}", {
                              summary: permissionLabel(
                                policy.permission_ceiling,
                              ),
                            })}
                          {customPermissions && customRules && " · "}
                          {customRules &&
                            t("Custom network and access rules are kept.")}
                        </p>
                      )}
                      <ul className={styles.directoryList}>
                        {group.directories.map((binding) => (
                          <li key={binding.alias} className={styles.directory}>
                            <div className={styles.heading}>
                              <FolderIcon aria-hidden />
                              <div className="min-w-0 text-sm">
                                <p className="break-all">
                                  {binding.working_directory}
                                </p>
                                {binding.alias === selectedDefault && (
                                  <span className="text-xs text-muted-foreground">
                                    {t("Default directory")}
                                  </span>
                                )}
                              </div>
                            </div>
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className={styles.edgeAction}
                              aria-label={t("Remove directory {{path}}", {
                                path: binding.working_directory,
                              })}
                              disabled={!allowEmpty && bindings.length === 1}
                              onClick={() => {
                                setRemoving(binding);
                                setReplacement("");
                              }}
                            >
                              {t("Remove")}
                            </Button>
                          </li>
                        ))}
                      </ul>
                      <div className={styles.directoryActions}>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          disabled={bindings.length >= 64}
                          className={styles.edgeAction}
                          aria-label={t("Add directory to {{name}}", { name })}
                          onClick={() =>
                            setEditing({ group, addDirectory: true })
                          }
                        >
                          <PlusIcon />
                          {t("Add directory")}
                        </Button>
                      </div>
                    </section>
                  );
                })}
              </section>
            );
          })}
        </SettingsSection>
      )}
      <div className={styles.remoteHeading}>
        <ConnectDevice compact />
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={bindings.length >= 64}
          onClick={() => setEditing({})}
        >
          <PlusIcon />
          {t("Add remote environment")}
        </Button>
      </div>
      <ModalFrame
        open={editing !== undefined}
        onOpenChange={(open) => {
          if (!open) setEditing(undefined);
        }}
        title={editing?.group ? t("Edit environment") : t("Add environment")}
        closeLabel={t("Close")}
      >
        {editing && (
          <DeviceEnvironmentEditor
            initial={editing.group?.directories ?? []}
            initialDeviceId={editing.deviceId}
            addDirectory={editing.addDirectory}
            devices={devices.data ?? []}
            otherBindings={bindings.filter(
              (binding) => !editedAliases.has(binding.alias),
            )}
            localRoots={localRoots}
            save={(next) => {
              const patch = replaceDeviceEnvironment(
                bindings,
                editing.group?.directories ?? [],
                next,
                defaultEnvironment ??
                  (localRoots.length ? selectedDefault : null),
              );
              onChange(
                patch.environment_bindings,
                remapLocalDefault(
                  localRoots,
                  bindings,
                  patch.environment_bindings,
                  patch.default_environment,
                ),
              );
              setEditing(undefined);
            }}
            cancel={() => setEditing(undefined)}
          />
        )}
      </ModalFrame>
      <ModalFrame
        open={!!removing}
        onOpenChange={(open) => {
          if (!open) setRemoving(undefined);
        }}
        title={t("Remove directory?")}
        closeLabel={t("Close")}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setRemoving(undefined)}
            >
              {t("Cancel")}
            </Button>
            <Button
              type="button"
              disabled={removingDefault && !replacement}
              onClick={() => {
                const next = bindings.filter(
                  (item) => item.alias !== removing?.alias,
                );
                onChange(
                  next,
                  remapLocalDefault(
                    localRoots,
                    bindings,
                    next,
                    removingDefault
                      ? replacement
                      : (defaultEnvironment ?? selectedDefault),
                  ),
                );
                setRemoving(undefined);
              }}
            >
              {t("Remove")}
            </Button>
          </>
        }
      >
        <p className="break-all">{removing?.working_directory}</p>
        {removingDefault && (
          <ChoiceField
            label={t("New default directory")}
            placeholder={t("Choose a directory")}
            value={replacement}
            onValueChange={setReplacement}
            options={choices.filter((item) => item.value !== removing?.alias)}
          />
        )}
      </ModalFrame>
    </section>
  );
}

function DeviceEnvironmentEditor({
  initial,
  initialDeviceId = "",
  addDirectory = false,
  devices,
  otherBindings,
  localRoots,
  save,
  cancel,
}: {
  initial: EnvironmentBinding[];
  initialDeviceId?: string;
  addDirectory?: boolean;
  devices: Schema<"DeviceSummary">[];
  otherBindings: EnvironmentBinding[];
  localRoots: readonly string[];
  save: (bindings: EnvironmentBinding[]) => void;
  cancel: () => void;
}) {
  const { t } = useTranslation();
  const first = initial[0];
  const [deviceId, setDeviceId] = useState(first?.device_id ?? initialDeviceId);
  const [directories, setDirectories] = useState(() => [
    ...initial.map((item) => ({
      path: item.working_directory,
      alias: item.alias,
    })),
    ...(!initial.length || addDirectory ? [{ path: "", alias: "" }] : []),
  ]);
  const [permission, setPermission] = useState<string | undefined>(
    first ? permissionPreset(first.permission_ceiling) : "full",
  );
  const [invalidAlias, setInvalidAlias] = useState(false);
  const [connected, setConnected] = useState<Schema<"DeviceSummary">>();
  const availableDevices =
    connected && !devices.some((item) => item.id === connected.id)
      ? [...devices, connected]
      : devices;
  const deviceLabel = availableDevices.find(
    (item) => item.id === deviceId,
  )?.name;
  const devicePolicy = otherBindings.find(
    (item) => item.device_id === deviceId,
  );
  const conflictingPolicy =
    first &&
    devicePolicy &&
    sessionPolicyKey(first) !== sessionPolicyKey(devicePolicy);
  const selectDevice = (id: string) => {
    setDeviceId(id);
    // Existing directory references are retained; changing a Device is an explicit group edit.
    if (!first) setDirectories([{ path: "", alias: "" }]);
  };
  const updateDirectory = (
    index: number,
    patch: Partial<(typeof directories)[number]>,
  ) =>
    setDirectories(
      directories.map((item, i) =>
        i === index ? { ...item, ...patch } : item,
      ),
    );
  return (
    <div className={styles.editor}>
      <SettingsSection>
        <ChoiceField
          label={t("Device")}
          placeholder={
            availableDevices.length
              ? t("Choose a device")
              : t("No devices connected")
          }
          disabled={!availableDevices.length && !deviceId}
          description={
            !availableDevices.length && !deviceId
              ? t("Connect a device to add a remote environment.")
              : undefined
          }
          value={deviceId}
          onValueChange={selectDevice}
          options={[
            ...(deviceId &&
            !availableDevices.some((item) => item.id === deviceId)
              ? [
                  {
                    value: deviceId,
                    label: t("{{name}} - Not configured", { name: deviceId }),
                  },
                ]
              : []),
            ...availableDevices.map((item) => ({
              value: item.id,
              label: item.name,
            })),
          ]}
        />
        {deviceId && (
          <ChoiceField
            label={t("Allowed actions")}
            value={permission}
            onValueChange={setPermission}
            placeholder={t("Keep existing permissions")}
            options={[
              { value: "read_only", label: t("Read only") },
              { value: "full", label: t("Full control") },
            ]}
            description={
              permission === "full"
                ? t(
                    "Files, commands and enabled desktop controls can reach beyond this directory. Screenshots may go to the model and chat history.",
                  )
                : permission === "read_only"
                  ? t(
                      "Read files allowed by the device and its sandbox. No file changes, commands, or desktop access.",
                    )
                  : t(
                      "Keep each directory's current permissions unless you choose an option.",
                    )
            }
          />
        )}
      </SettingsSection>
      <div>
        <ConnectDevice
          label={t("Connect new device")}
          onConnected={(device) => {
            setConnected(device);
            selectDevice(device.id);
          }}
        />
      </div>
      {deviceId &&
        directories.map((directory, index) => (
          <div key={`${deviceId}:${index}`} className={styles.draftDirectory}>
            <DeviceDirectory
              deviceId={deviceId}
              value={directory.path}
              onChange={(path) => updateDirectory(index, { path })}
              label={
                index === 0
                  ? t("Working directory")
                  : t("Working directory {{number}}", { number: index + 1 })
              }
            />
            <SettingsDisclosure
              label={t("Advanced routing")}
              customized={!!directory.alias}
            >
              <TextField
                label={
                  index === 0
                    ? t("Directory alias")
                    : t("Directory alias {{number}}", { number: index + 1 })
                }
                value={directory.alias}
                onChange={(alias) => updateDirectory(index, { alias })}
                description={t(
                  "The alias the agent uses for this directory. Leave blank to use the directory name.",
                )}
              />
            </SettingsDisclosure>
            {index >= initial.length &&
              directories.length > Math.max(initial.length, 1) && (
                <Button
                  className={styles.edgeAction}
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() =>
                    setDirectories(directories.filter((_, i) => i !== index))
                  }
                >
                  {t("Remove directory")}
                </Button>
              )}
          </div>
        ))}
      {deviceId && (
        <div className={styles.directoryActions}>
          <Button
            className={styles.edgeAction}
            type="button"
            variant="ghost"
            size="sm"
            disabled={directories.length + otherBindings.length >= 64}
            onClick={() =>
              setDirectories([...directories, { path: "", alias: "" }])
            }
          >
            <PlusIcon />
            {t("Add directory")}
          </Button>
        </div>
      )}
      <ErrorNotice
        error={
          invalidAlias
            ? new Error(
                t(
                  "Use a unique alias with lowercase letters, digits, hyphens, underscores, and dots. Start and end with a letter or digit. Built-in names and local directory aliases are reserved.",
                ),
              )
            : undefined
        }
      />
      {conflictingPolicy && (
        <p role="alert">
          {t(
            "This device already uses a different session configuration or expected boundary.",
          )}
        </p>
      )}
      <div data-a13n-form-actions className={styles.actions}>
        <Button type="button" variant="outline" onClick={cancel}>
          {t("Cancel")}
        </Button>
        <Button
          type="button"
          disabled={
            !deviceId ||
            conflictingPolicy ||
            directories.some((item) => !item.path.trim())
          }
          onClick={() => {
            const aliases = new Set([
              ...localAliases(
                localRoots,
                [...otherBindings, ...initial].map((item) => item.alias),
              ),
              ...otherBindings.map((item) => item.alias),
            ]);
            const explicit = directories
              .filter((item) => item.alias)
              .map((item) => ({
                alias: item.alias,
                working_directory: item.path,
                device_id: deviceId,
              }));
            const used = new Set([
              ...aliases,
              ...explicit.map((item) => item.alias),
            ]);
            const next: EnvironmentBinding[] = [];
            for (const [index, directory] of directories.entries()) {
              const alias =
                directory.alias ||
                suggestAlias(directory.path, used, {
                  deviceId,
                  deviceLabel,
                  bindings: [...otherBindings, ...explicit, ...next],
                });
              if (aliases.has(alias) || !validDirectoryAlias(alias)) {
                setInvalidAlias(true);
                return;
              }
              aliases.add(alias);
              used.add(alias);
              const existing = initial[index] ?? first;
              next.push({
                ...existing,
                device_id: deviceId,
                alias,
                working_directory: directory.path,
                session: (first ? existing : devicePolicy)?.session,
                expected_boundary: (first ? existing : devicePolicy)
                  ?.expected_boundary,
                permission_ceiling:
                  permission === permissionPreset(existing?.permission_ceiling)
                    ? existing?.permission_ceiling
                    : permission === "read_only"
                      ? { operations: readOnly }
                      : permission === "full"
                        ? { operations: fullControl }
                        : existing?.permission_ceiling,
              });
            }
            save(next);
          }}
        >
          {initial.length ? t("Save") : t("Add environment")}
        </Button>
      </div>
    </div>
  );
}

function DeviceActions({
  deviceId,
  name,
  checked,
  configured,
  canAdd,
  onChange,
}: {
  deviceId: string;
  name: string;
  checked: boolean;
  configured: boolean;
  canAdd: boolean;
  onChange: (checked: boolean) => void;
}) {
  const { t } = useTranslation();
  const hintId = useId();
  const info = useDeviceInfo(deviceId, false);
  const browser = useDeviceBrowserStatus(deviceId, { enabled: configured });
  const issue = browser.isError
    ? { label: t("Status unavailable"), guidance: t("Retry connection") }
    : deviceBrowserIssue(browser.data, t);
  const status = info.data
    ? info.data.available
      ? t("Online · Recheck")
      : t("Offline · Retry")
    : t("Check connection");
  return (
    <>
      {issue && (
        <>
          <span id={hintId} className="sr-only">
            {issue.label}
          </span>
          <DeviceBrowserHelp issue={issue} />
        </>
      )}
      {configured && (
        <Button
          className={styles.refresh}
          type="button"
          size="icon-sm"
          variant="ghost"
          title={status}
          aria-label={status}
          loading={info.isFetching}
          onClick={() => {
            void info.refetch();
            void browser.refetch();
          }}
        >
          {info.data ? (
            info.data.available ? (
              <CheckCircle />
            ) : (
              <WarningCircle />
            )
          ) : (
            <ArrowsClockwise />
          )}
        </Button>
      )}
      <div className={styles.browserControl}>
        <GlobeIcon size={16} aria-hidden />
        <span className={styles.browserLabel}>{t("Browser")}</span>
        <Switch
          aria-label={t("Browser control for {{name}}", { name })}
          aria-describedby={issue ? hintId : undefined}
          checked={checked}
          disabled={
            !checked && (!configured || !canAdd || !browser.data || !!issue)
          }
          onCheckedChange={onChange}
        />
      </div>
    </>
  );
}
