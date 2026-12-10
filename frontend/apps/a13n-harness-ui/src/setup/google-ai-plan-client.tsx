import { Plus, X } from "@phosphor-icons/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, FormField, Input, ModalFrame } from "a13n-ui";
import { useId, useState } from "react";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import styles from "./accounts.module.css";

const clientPath = "/api/auth/google-ai-plan/client";
const headersPath = "/api/auth/google-ai-plan/inference";
const queryKey = ["google-ai-plan-settings"];
const headerName = /^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}$/;
const printable = /^[!-~](?:[ -~]*[!-~])?$/;
const oauthValue = /^[!-~]+$/;

type Settings = {
  registration: Schema<"GoogleAIPlanClientStatus">;
  headers: Schema<"GoogleAIPlanInferenceStatus">;
};
type HeaderRow = {
  id: string;
  savedName?: string;
  name: string;
  value: string;
};

function savedRows(status: Settings["headers"]): HeaderRow[] {
  return (status.header_names ?? []).map((name) => ({
    id: name,
    savedName: name,
    name,
    value: "",
  }));
}

export function GoogleAIPlanClientSettings() {
  const { t } = useTranslation();
  const { client } = useTransport();
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal }): Promise<Settings> => {
      const [registration, headers] = await Promise.all([
        result(client.GET(clientPath, { signal })),
        result(client.GET(headersPath, { signal })),
      ]);
      return { registration, headers };
    },
  });
  const source = query.data?.registration.source;
  const status =
    query.isError && !query.data
      ? t("Unavailable")
      : t(
          source === "stored"
            ? "Saved on this Host"
            : source === "deployment"
              ? "Deployment default"
              : source === "unconfigured"
                ? "Not configured"
                : "Loading…",
        );
  return (
    <section
      className={styles.googleSettings}
      aria-label={t("Google AI Plan settings")}
    >
      <div className={styles.googleSummary}>
        <div>
          <strong>{t("OAuth client")}</strong>
          {": "}
          <span>{status}</span>
          {(query.data?.headers.user_agent ||
            !!query.data?.headers.header_names?.length) && (
            <span className={styles.googleSummaryMeta}>
              {t("Custom request headers")}
            </span>
          )}
        </div>
        {query.data ? (
          <SettingsModal settings={query.data} />
        ) : query.isError ? (
          <Button variant="outline" onClick={() => void query.refetch()}>
            {t("Retry")}
          </Button>
        ) : (
          <Button variant="outline" disabled>
            {t("Configure")}
          </Button>
        )}
      </div>
      <p className={styles.googleNote}>
        {t(
          "Requires personal AI Ultra. Eligible apps and models share a monthly quota.",
        )}{" "}
        <a
          href="https://aistudio.google.com/docs/terms#unpaid-services"
          target="_blank"
          rel="noreferrer"
        >
          {t("Google’s Unpaid Services terms")}
        </a>
      </p>
    </section>
  );
}

function SettingsModal({ settings }: { settings: Settings }) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const cache = useQueryClient();
  const formId = useId();
  const [open, setOpen] = useState(false);
  const [initial, setInitial] = useState(settings);
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [clearClient, setClearClient] = useState(false);
  const [userAgent, setUserAgent] = useState("");
  const [rows, setRows] = useState<HeaderRow[]>([]);
  const [resetHeaders, setResetHeaders] = useState(false);
  const [headersSaved, setHeadersSaved] = useState(false);
  const [validate, setValidate] = useState(false);
  const [focusRow, setFocusRow] = useState<string>();
  const storedClient = initial.registration.source === "stored";
  const savedId = storedClient ? (initial.registration.client_id ?? "") : "";
  const changeClient = clearClient || clientId.trim() !== savedId || !!secret;
  const names = rows.map((row) => row.name.trim().toLowerCase());
  const existingNames = initial.headers.header_names ?? [];
  const headersChanged =
    resetHeaders ||
    userAgent !== (initial.headers.user_agent ?? "") ||
    rows.some((row, index) => row.savedName !== names[index] || row.value) ||
    existingNames.some((name) => !names.includes(name));
  const idError =
    changeClient && !clearClient && !oauthValue.test(clientId.trim())
      ? t("Enter a valid OAuth client ID without spaces.")
      : undefined;
  const secretError =
    changeClient && !clearClient && !oauthValue.test(secret)
      ? t("Enter a valid OAuth client secret without spaces.")
      : undefined;
  const uaError =
    !resetHeaders && userAgent && !printable.test(userAgent)
      ? t("Enter printable ASCII without leading or trailing spaces.")
      : undefined;
  const rowErrors = resetHeaders
    ? []
    : rows.map((row, index) => ({
        name: !headerName.test(names[index])
          ? t("Enter a valid HTTP header name.")
          : names.indexOf(names[index]) !== names.lastIndexOf(names[index])
            ? t("Header names must be unique.")
            : undefined,
        value:
          !row.value && row.savedName !== names[index]
            ? t("Enter a value for this header.")
            : row.value && !printable.test(row.value)
              ? t("Enter printable ASCII without leading or trailing spaces.")
              : undefined,
      }));
  const save = useMutation({
    gcTime: 0,
    async mutationFn() {
      if (headersChanged) {
        const patch: Schema<"GoogleAIPlanInferenceUpdate"> = {};
        if (userAgent !== (initial.headers.user_agent ?? ""))
          patch.user_agent = userAgent || null;
        const updates = new Map<string, string | null>();
        rows.forEach((row, index) => {
          if (row.value) updates.set(names[index], row.value);
        });
        existingNames.forEach((name) => {
          if (!names.includes(name)) updates.set(name, null);
        });
        if (updates.size) patch.extra_headers = Object.fromEntries(updates);
        const headers = await (resetHeaders
          ? result(client.DELETE(headersPath))
          : result(client.PUT(headersPath, { body: patch })));
        cache.setQueryData<Settings>(queryKey, (current) => ({
          ...(current ?? settings),
          headers,
        }));
        setInitial((current) => ({ ...current, headers }));
        setRows(savedRows(headers));
        setUserAgent(headers.user_agent ?? "");
        setResetHeaders(false);
        setHeadersSaved(true);
      }
      if (changeClient) {
        const registration = await (clearClient
          ? result(client.DELETE(clientPath))
          : result(
              client.PUT(clientPath, {
                body: { client_id: clientId.trim(), client_secret: secret },
              }),
            ));
        cache.setQueryData<Settings>(queryKey, (current) => ({
          ...(current ?? settings),
          registration,
        }));
        void cache.invalidateQueries({ queryKey: ["account"] });
        void cache.invalidateQueries({ queryKey: ["subscriptions"] });
      }
    },
    onSuccess() {
      setSecret("");
      setOpen(false);
    },
  });
  function changeOpen(next: boolean) {
    if (next) {
      setInitial(settings);
      setClientId(
        settings.registration.source === "stored"
          ? (settings.registration.client_id ?? "")
          : "",
      );
      setSecret("");
      setClearClient(false);
      setUserAgent(settings.headers.user_agent ?? "");
      setRows(savedRows(settings.headers));
      setResetHeaders(false);
      setHeadersSaved(false);
      setValidate(false);
      setFocusRow(undefined);
      save.reset();
    } else {
      setSecret("");
    }
    setOpen(next);
  }
  function editRow(id: string, field: "name" | "value", value: string) {
    setRows((current) =>
      current.map((row) => (row.id === id ? { ...row, [field]: value } : row)),
    );
  }
  const pending = save.isPending;
  return (
    <ModalFrame
      open={open}
      onOpenChange={(next, details) =>
        pending ? details.cancel() : changeOpen(next)
      }
      trigger={<Button variant="outline">{t("Configure")}</Button>}
      title={t("Google AI Plan settings")}
      closeLabel={t("Close")}
      footer={
        <>
          {initial.headers.saved && (
            <Button
              type="button"
              variant="ghost"
              className={styles.googleReset}
              disabled={pending}
              onClick={() => setResetHeaders(!resetHeaders)}
            >
              {t(resetHeaders ? "Undo reset" : "Reset headers")}
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            disabled={pending}
            onClick={() => changeOpen(false)}
          >
            {t("Cancel")}
          </Button>
          <Button
            type="submit"
            form={formId}
            loading={pending}
            disabled={pending || (!changeClient && !headersChanged)}
          >
            {t("Save")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        className={styles.googleForm}
        onSubmit={(event) => {
          event.preventDefault();
          setValidate(true);
          if (
            pending ||
            (!changeClient && !headersChanged) ||
            idError ||
            secretError ||
            uaError ||
            rowErrors.some((error) => error.name || error.value)
          )
            return;
          save.mutate();
        }}
      >
        <section className={styles.googleFormGroup}>
          <div className={styles.googleSectionTitle}>
            <h3>{t("OAuth client")}</h3>
            {storedClient && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={pending}
                onClick={() => setClearClient(!clearClient)}
              >
                {t(clearClient ? "Undo clear" : "Clear saved client")}
              </Button>
            )}
          </div>
          {clearClient ? (
            <p className={styles.googleNote}>
              {t(
                "Saving clears the Host client and requires signing in again.",
              )}
            </p>
          ) : (
            <>
              <p className={styles.googleNote}>
                {t(
                  "Use a Google-approved OAuth client. Changing it requires signing in again.",
                )}
              </p>
              <FormField
                label={t("Client ID")}
                error={validate ? idError : undefined}
              >
                <Input
                  value={clientId}
                  autoComplete="off"
                  spellCheck={false}
                  maxLength={256}
                  disabled={pending}
                  onChange={(event) => setClientId(event.target.value)}
                />
              </FormField>
              <FormField
                label={t("Client secret")}
                error={validate ? secretError : undefined}
              >
                <Input
                  value={secret}
                  type="password"
                  placeholder={storedClient ? t("Saved value") : undefined}
                  autoComplete="new-password"
                  maxLength={1024}
                  disabled={pending}
                  onChange={(event) => setSecret(event.target.value)}
                />
              </FormField>
            </>
          )}
        </section>
        <section className={styles.googleFormGroup}>
          <div className={styles.googleSectionTitle}>
            <h3>{t("Request headers")}</h3>
          </div>
          {resetHeaders ? (
            <p className={styles.googleNote}>
              {t(
                "Saving restores the deployment defaults for request headers.",
              )}
            </p>
          ) : (
            <>
              <FormField
                label={t("User-Agent")}
                error={validate ? uaError : undefined}
              >
                <Input
                  value={userAgent}
                  placeholder={t("agent-foundation/<version>")}
                  autoComplete="off"
                  spellCheck={false}
                  maxLength={256}
                  disabled={pending}
                  onChange={(event) => setUserAgent(event.target.value)}
                />
              </FormField>
              {rows.some((row) => row.savedName) && (
                <p className={styles.googleNote}>
                  {t("Leave saved values blank to keep them.")}
                </p>
              )}
              {rows.map((row, index) => (
                <div
                  key={row.id}
                  className={styles.googleHeaderRow}
                  data-leading={index === 0 || undefined}
                >
                  <FormField
                    label={t("Header name {{number}}", { number: index + 1 })}
                    hideLabel={index > 0}
                    error={validate ? rowErrors[index]?.name : undefined}
                  >
                    <Input
                      value={row.name}
                      placeholder={t("X-Custom-Header")}
                      autoFocus={focusRow === row.id}
                      autoComplete="off"
                      spellCheck={false}
                      maxLength={128}
                      disabled={pending}
                      onChange={(event) =>
                        editRow(row.id, "name", event.target.value)
                      }
                    />
                  </FormField>
                  <FormField
                    label={t("Header value {{number}}", { number: index + 1 })}
                    hideLabel={index > 0}
                    error={validate ? rowErrors[index]?.value : undefined}
                  >
                    <Input
                      value={row.value}
                      placeholder={
                        row.savedName === names[index]
                          ? t("Saved value")
                          : undefined
                      }
                      type="password"
                      autoComplete="new-password"
                      maxLength={2048}
                      disabled={pending}
                      onChange={(event) =>
                        editRow(row.id, "value", event.target.value)
                      }
                    />
                  </FormField>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className={styles.googleRemoveHeader}
                    aria-label={t("Remove header {{number}}", {
                      number: index + 1,
                    })}
                    disabled={pending}
                    onClick={() =>
                      setRows(rows.filter((item) => item.id !== row.id))
                    }
                  >
                    <X aria-hidden />
                  </Button>
                </div>
              ))}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className={styles.googleAddHeader}
                disabled={pending || rows.length >= 32}
                onClick={() => {
                  const id = crypto.randomUUID();
                  setRows([...rows, { id, name: "", value: "" }]);
                  setFocusRow(id);
                }}
              >
                <Plus aria-hidden />
                {t("Add header")}
              </Button>
            </>
          )}
        </section>
        {headersSaved && save.error && changeClient && (
          <p className={styles.googleNote} role="status">
            {t("Request headers were saved. The OAuth client was not saved.")}
          </p>
        )}
        <ErrorNotice inline error={save.error} />
      </form>
    </ModalFrame>
  );
}
