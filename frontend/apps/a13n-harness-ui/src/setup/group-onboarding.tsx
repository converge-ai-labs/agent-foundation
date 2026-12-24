import { useContext, useState } from "react";
import { Link } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, ModalFrame } from "a13n-ui";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import { SettingsChoice } from "../shell/settings";
import { NewResourceButton } from "../configuration/sources";
import {
  DraftContext,
  isDraftDirty,
  getSourcePublishState,
} from "../configuration/drafts";
import { isSourceConflictError } from "../configuration/use-source-document";
import { sourceQuery } from "../configuration/credential-sources";
import { readDocument } from "../configuration/documents";
import { useSources, useTransport } from "../transport/context";
import { groupPath } from "../configuration/settings-tabs";
import { result, type Schema } from "../transport/client";
import { appendGroupMember } from "../configuration/subscription-group";

export function GroupOnboarding({
  account,
  groups,
  onSaved,
  close,
}: {
  account: Schema<"SubscriptionAccount">;
  groups: Schema<"SubscriptionGroupResource">[];
  onSaved: (group: Schema<"SubscriptionGroupResource">) => void;
  close: () => void;
}) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const { client } = useTransport();
  const drafts = useContext(DraftContext);
  const sources = useSources(groups.length > 0);
  const [choice, setChoice] = useState<string>();
  const selected =
    choice === undefined
      ? (groups.find((group) => group.id === `${account.provider}-default`) ??
        groups[0])
      : groups.find((group) => group.id === choice);
  const target = sources.data?.sources.find(
    (item) =>
      item.resource_kind === "subscription_group" &&
      selected &&
      item.resource_ids.includes(selected.id),
  );
  const path = target?.relative_path;
  const draftBlocked = () =>
    !!path &&
    (isDraftDirty(drafts.get(path)) ||
      getSourcePublishState(drafts, path)?.pending);
  const add = useMutation({
    mutationFn: async () => {
      if (!path || !selected) return;
      // A retry must merge just this member into the latest saved revision.
      const saved = await queries.fetchQuery({
        ...sourceQuery(client, path),
        staleTime: 0,
      });
      const doc = readDocument(saved.content ?? "");
      if (
        !saved.writable ||
        !saved.source_digest ||
        !doc ||
        draftBlocked() ||
        doc.get("kind") !== "subscription_group" ||
        doc.get("id") !== selected.id ||
        doc.get("provider") !== account.provider
      )
        throw new Error(
          t("Check the group configuration before adding this account."),
        );
      const content = appendGroupMember(doc, account.id);
      if (content !== null) {
        await result(
          client.PUT("/api/configuration/sources/{relative_path}", {
            params: { path: { relative_path: path } },
            body: {
              content,
              expected_source_digest: saved.source_digest,
            },
          }),
        );
      }
      if (!draftBlocked()) drafts.delete(path);
      await Promise.all(
        [["source", path], ["sources"], ["subscriptions"]].map((queryKey) =>
          queries.invalidateQueries({ queryKey }),
        ),
      );
      return selected;
    },
    onSuccess: (group) => {
      if (group) onSaved(group);
    },
  });
  const conflict = isSourceConflictError(add.error);
  const writable =
    target?.writable && target.content_available && !draftBlocked();
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open && !add.isPending) close();
      }}
      title={t("Add {{name}} to a group", { name: account.name })}
      description={t("Adding this account updates the group for future runs.")}
      closeLabel={t("Close")}
      footer={
        <>
          <Button variant="ghost" disabled={add.isPending} onClick={close}>
            {t("Skip for now")}
          </Button>
          {groups.length > 0 && (
            <Button
              disabled={!writable}
              loading={add.isPending}
              onClick={() => add.mutate()}
            >
              {conflict ? t("Retry") : t("Add to group")}
            </Button>
          )}
        </>
      }
    >
      {groups.length > 0 && (
        <SettingsChoice
          layout="stacked"
          label={t("Account group")}
          value={selected?.id ?? ""}
          placeholder={t("Choose a group")}
          options={groups.map((group) => ({
            value: group.id,
            label: group.name,
          }))}
          disabled={add.isPending}
          onValueChange={(id) => {
            add.reset();
            setChoice(id);
          }}
        />
      )}
      <ErrorNotice error={sources.error} retry={() => void sources.refetch()} />
      <ErrorNotice
        error={add.error}
        message={
          conflict
            ? t(
                "The group changed. Retry to add this account to the latest version.",
              )
            : undefined
        }
      />
      {selected && (add.error || !writable) && sources.isSuccess && (
        <Link to={groupPath(selected.id)}>{t("Manage group")}</Link>
      )}
      {draftBlocked() && <p>{t("Unsaved changes")}</p>}
      {selected && sources.isSuccess && !target?.writable && (
        <p>
          {t(
            "This group is read-only here. Edit its configuration file instead.",
          )}
        </p>
      )}
      <fieldset disabled={add.isPending}>
        <NewResourceButton
          kind="subscription_group"
          variant="outline"
          label={t("Create new group")}
          initial={{
            provider: account.provider,
            accounts: [{ account: account.id, weight: 1 }],
          }}
        />
      </fieldset>
    </ModalFrame>
  );
}
