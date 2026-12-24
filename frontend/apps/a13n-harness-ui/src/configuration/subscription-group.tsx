import { Link } from "react-router";
import { isSeq } from "yaml";
import { Button, FormField, Input } from "a13n-ui";
import { useTranslation } from "../i18n";
import {
  SettingsChoice as ChoiceField,
  SettingsTextField as TextField,
  SettingsSection,
} from "../shell/settings";
import { ErrorNotice } from "../shell/ui";
import type { Schema } from "../transport/client";
import { useSubscriptions } from "../setup/subscription-catalog";
import styles from "../setup/subscriptions.module.css";
import { readDocument } from "./documents";
import { useGroupModels } from "./credential-sources";
import { accountStatus } from "../setup/account-status";
import { compactAllowance } from "../setup/subscription-usage";
import { accountPath, settingsTabSections } from "./settings-tabs";

type Document = NonNullable<ReturnType<typeof readDocument>>;
type Group = Schema<"SubscriptionGroupResource">;

export function GroupMember({
  id,
  catalog,
}: {
  id: string;
  catalog: ReturnType<typeof useSubscriptions>;
}) {
  const { t } = useTranslation();
  const view = catalog.data?.accounts.find((item) => item.account.id === id);
  if (!view)
    return (
      <span>
        {catalog.isSuccess ? t("{{value}} (unavailable)", { value: id }) : id}
      </span>
    );
  const status = accountStatus(
    view.authentication,
    view.account.enabled,
    view.usage,
  );
  const allowance =
    status.canRefresh && !status.stale
      ? compactAllowance(view.usage?.usage)
      : "";
  return (
    <span className={styles.memberStatus}>
      <Link to={accountPath(id)}>{view.account.name || id}</Link> ·{" "}
      {t(status.label)}
      {allowance && ` · ${allowance}`}
    </span>
  );
}

export function appendGroupMember(doc: Document, account: string) {
  if (!doc.has("accounts")) doc.set("accounts", doc.createNode([]));
  const seq = doc.get("accounts");
  if (!isSeq(seq)) throw new Error("Invalid group members");
  if (
    seq.items.some((_, i) => doc.getIn(["accounts", i, "account"]) === account)
  )
    return null;
  seq.add(doc.createNode({ account, weight: 1 }));
  return doc.toString();
}

export function GroupModelLinks({
  id,
  provider,
}: {
  id: string;
  provider: string;
}) {
  const { t } = useTranslation();
  const { models, incomplete } = useGroupModels();
  const linked = models.filter(
    (item) => item.group === id && item.provider === provider,
  );
  return (
    <div className={styles.membership}>
      {linked.length > 0 && (
        <>
          {t("Used by")}
          {linked.map((item) => (
            <Link
              key={item.path}
              to={`/settings/source?path=${encodeURIComponent(item.path)}`}
            >
              {item.name}
            </Link>
          ))}
        </>
      )}
      {incomplete && (
        <span>{t("Some model references could not be verified.")}</span>
      )}
    </div>
  );
}

export function SubscriptionGroupFields({
  doc,
  isNew,
  onChange,
}: {
  doc: Document;
  isNew: boolean;
  onChange: (content: string) => void;
}) {
  const { t } = useTranslation();
  const catalog = useSubscriptions();
  const connections =
    catalog.data?.providers?.filter((item) => item.supports_groups) ?? [];
  const accounts = catalog.data?.accounts ?? [];
  const draft = doc.toJS() as Group;
  const members = draft.accounts ?? [];
  if (
    !Array.isArray(members) ||
    members.some((member) => typeof member?.account !== "string")
  )
    return <p>{t("Fix the YAML syntax before editing settings.")}</p>;
  const availableMembers = accounts.filter(
    ({ account }) =>
      account.provider === draft.provider &&
      !members.some((member) => member.account === account.id),
  );
  function set(key: string, value: string | boolean) {
    doc.set(key, value);
    onChange(doc.toString());
  }
  function updateMember(index: number, weight: number) {
    doc.setIn(["accounts", index, "weight"], weight);
    onChange(doc.toString());
  }
  function remove(index: number) {
    doc.deleteIn(["accounts", index]);
    onChange(doc.toString());
  }
  function move(index: number, offset: number) {
    const seq = doc.get("accounts");
    if (!isSeq(seq)) return;
    const [node] = seq.items.splice(index, 1);
    seq.items.splice(index + offset, 0, node);
    onChange(doc.toString());
  }
  return (
    <>
      {catalog.isPending && <p role="status">{t("Loading accounts…")}</p>}
      <ErrorNotice error={catalog.error} retry={() => void catalog.refetch()} />
      <SettingsSection>
        <TextField
          label={t("Group name")}
          value={draft.name}
          onChange={(name) => set("name", name)}
        />
        {connections.length &&
        (isNew ||
          connections.some((item) => item.provider === draft.provider)) ? (
          <ChoiceField
            placeholder={t("Choose a provider")}
            label={t("Provider")}
            value={
              connections.some((item) => item.provider === draft.provider)
                ? draft.provider
                : ""
            }
            disabled={!isNew}
            onValueChange={(provider) => {
              doc.set("provider", provider);
              doc.set("accounts", doc.createNode([]));
              set("allow_credits", false);
            }}
            options={connections.map((item) => ({
              value: item.provider,
              label: item.label,
            }))}
          />
        ) : catalog.isSuccess ? (
          <p>
            {draft.provider} {t("Provider details unavailable")}{" "}
            <Button variant="link" onClick={() => void catalog.refetch()}>
              {t("Retry")}
            </Button>
          </p>
        ) : null}
        <ChoiceField
          label={t("Scheduling")}
          value={draft.strategy ?? "ordered"}
          onValueChange={(strategy) => set("strategy", strategy)}
          options={[
            {
              value: "ordered",
              label: t("In order"),
            },
            {
              value: "weighted",
              label: t("By weight"),
            },
          ]}
        />
        {connections.some(
          (item) =>
            item.provider === draft.provider && item.supports_allow_credits,
        ) && (
          <ChoiceField
            label={t("Rechargeable credits")}
            value={draft.allow_credits ? "allow" : "deny"}
            onValueChange={(value) => set("allow_credits", value === "allow")}
            options={[
              { value: "deny", label: t("Included allowance only") },
              {
                value: "allow",
                label: t("Allow extra credits"),
              },
            ]}
          />
        )}
        {connections.some(
          (item) =>
            item.provider === draft.provider && item.supports_allow_credits,
        ) &&
          draft.allow_credits && (
            <p className={styles.help}>
              {t(
                "Uses credits after the included allowance. Usage may go slightly over the limit.",
              )}
            </p>
          )}
      </SettingsSection>
      <SettingsSection
        title={t("Accounts")}
        description={
          draft.strategy === "weighted"
            ? t(
                "Higher weights get more runs. A run keeps its account while it remains eligible.",
              )
            : t(
                "Tries accounts from top to bottom. Put your preferred account first.",
              )
        }
      >
        <FormField
          className={styles.memberField}
          hideLabel
          label={
            draft.strategy === "weighted"
              ? t("Members and weights")
              : t("Members in selection order")
          }
        >
          <div className={styles.form}>
            {members.map((member, index) => (
              <div className={styles.member} key={member.account}>
                <span className={styles.memberNumber}>{index + 1}</span>
                <GroupMember id={member.account} catalog={catalog} />
                {draft.strategy === "weighted" && (
                  <Input
                    aria-label={t("Weight for member {{number}}", {
                      number: index + 1,
                    })}
                    type="number"
                    min={1}
                    max={1000}
                    value={member.weight ?? 1}
                    onChange={(event) =>
                      updateMember(index, Number(event.target.value))
                    }
                  />
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                >
                  {t("Up")}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={index === members.length - 1}
                  onClick={() => move(index, 1)}
                >
                  {t("Down")}
                </Button>
                <Button variant="ghost" size="sm" onClick={() => remove(index)}>
                  {t("Remove")}
                </Button>
              </div>
            ))}
            {!members.length && catalog.isSuccess && (
              <p>
                {availableMembers.length
                  ? t("Choose the accounts this group can use.")
                  : t(
                      "Connect an account in Subscription accounts before using this group.",
                    )}
              </p>
            )}
            {availableMembers.length > 0 && (
              <ChoiceField
                label={t("Add member")}
                placeholder={t("Choose an account")}
                value=""
                onValueChange={(account) => {
                  const updated = account && appendGroupMember(doc, account);
                  if (updated) onChange(updated);
                }}
                options={availableMembers.map(({ account }) => ({
                  value: account.id,
                  label: account.name,
                }))}
              />
            )}
          </div>
        </FormField>
        <Link to={settingsTabSections.accounts.path}>
          {t("Manage accounts")}
        </Link>
      </SettingsSection>
      {!isNew && <GroupModelLinks provider={draft.provider} id={draft.id} />}
    </>
  );
}
