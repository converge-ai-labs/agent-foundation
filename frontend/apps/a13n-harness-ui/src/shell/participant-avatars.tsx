import { useTranslation } from "../i18n";
import { Link } from "react-router";
import { Users } from "@phosphor-icons/react";
import {
  Button,
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
  ScrollArea,
} from "a13n-ui";
import { useState, type CSSProperties } from "react";
import type { Schema } from "../transport/client";
import { pageLink } from "./page-links";
import styles from "./participant-avatars.module.css";

type Participant = Schema<"ParticipantPresence">;

export function threadParticipants(
  presence: Schema<"PresenceFrame"> | null,
  threadId: string,
): Participant[] {
  if (presence?.closed) return [];
  return (presence?.participants ?? [])
    .filter((participant) => {
      const focus = participant.focus;
      return (
        participant.availability === "available" &&
        focus &&
        (focus.root_thread_id === threadId ||
          (focus.target.kind === "conversation" &&
            focus.target.thread_id === threadId))
      );
    })
    .sort(
      (a, b) =>
        Number(!!b.foreground) - Number(!!a.foreground) ||
        a.participant_id.localeCompare(b.participant_id),
    );
}

export function ParticipantAvatar({
  participant,
}: {
  participant: Participant;
}) {
  const { t } = useTranslation();
  const name = participant.display_name?.trim() || t("Anonymous");
  const words = name.split(/\s+/u);
  const initials = (
    Array.from(words[0])[0] +
    (words.length > 1 ? Array.from(words.at(-1)!)[0] : "")
  ).toUpperCase();
  return (
    <span
      className={styles.avatar}
      style={
        {
          "--participant-color": participant.color ?? "#64748b",
        } as CSSProperties
      }
      aria-hidden="true"
      data-away={!participant.foreground || undefined}
    >
      {initials}
    </span>
  );
}

export function ParticipantAvatars({
  participants,
  ownId,
  threadTitle,
}: {
  participants: Participant[];
  ownId?: string | null;
  threadTitle: string;
}) {
  const { t } = useTranslation();
  if (!participants.length) return null;
  const count = participants.length;
  return (
    <Popover>
      <PopoverTrigger
        openOnHover
        delay={150}
        render={<Button variant="ghost" size="sm" />}
        className={styles.trigger}
        aria-label={t(
          count === 1
            ? "{{count}} person online in {{title}}"
            : "{{count}} people online in {{title}}",
          { count, title: threadTitle },
        )}
      >
        <span className={styles.avatars}>
          {participants.slice(0, 3).map((participant) => (
            <ParticipantAvatar
              key={participant.participant_id}
              participant={participant}
            />
          ))}
          {count > 3 && (
            <span
              className={`${styles.avatar} ${styles.overflow}`}
              aria-hidden="true"
            >
              +{count - 3}
            </span>
          )}
        </span>
      </PopoverTrigger>
      <PopoverPopup side="right" align="start" className={styles.popup}>
        <PopoverTitle className={styles.title}>
          {t("People here")} <span>{count}</span>
        </PopoverTitle>
        <ScrollArea autoHeight scrollbarGutter className={styles.peopleScroll}>
          <ul className={styles.people}>
            {participants.map((participant) => (
              <li key={participant.participant_id}>
                <ParticipantAvatar participant={participant} />
                <div className={styles.identity}>
                  <span className={styles.name}>
                    {participant.display_name?.trim() || t("Anonymous")}
                    {participant.participant_id === ownId && (
                      <span className={styles.you}> {t("(you)")}</span>
                    )}
                  </span>
                  <small>
                    <span
                      className={styles.statusDot}
                      data-away={!participant.foreground || undefined}
                    />
                    {t(participant.foreground ? "Active" : "Away")} -{" "}
                    {t(
                      participant.focus?.target.kind === "conversation"
                        ? "Chat"
                        : participant.focus?.target.kind === "changes"
                          ? "Changes"
                          : participant.focus?.target.kind === "terminal"
                            ? "Terminal"
                            : participant.focus?.target.kind === "file"
                              ? "Files"
                              : participant.focus?.target.kind === "project"
                                ? "Project"
                                : "Workspace",
                    )}
                  </small>
                </div>
              </li>
            ))}
          </ul>
        </ScrollArea>
      </PopoverPopup>
    </Popover>
  );
}

export function WorkspacePeopleMenu({
  presence,
  presenceState,
  sources,
}: {
  presence: Schema<"PresenceFrame"> | null;
  presenceState: string;
  sources?: Schema<"ConfigurationSourceInfo">[];
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const participants = presence?.closed ? [] : (presence?.participants ?? []);
  const ownId = presence?.participant_id;
  const samePageIds = new Set(presence?.same_page_participant_ids ?? []);
  const othersHere = participants.filter(
    (participant) =>
      participant.participant_id !== ownId &&
      samePageIds.has(participant.participant_id),
  );
  const here = participants.filter(
    (participant) =>
      participant.participant_id === ownId ||
      samePageIds.has(participant.participant_id),
  );
  const elsewhere = participants.filter(
    (participant) =>
      participant.participant_id !== ownId &&
      !samePageIds.has(participant.participant_id),
  );
  const renderPerson = (participant: Participant, isHere: boolean) => {
    const own = participant.participant_id === ownId;
    const href =
      participant.focus && participant.availability === "available"
        ? pageLink(participant.focus, sources)
        : undefined;
    return (
      <li key={participant.participant_id} className={styles.personItem}>
        <ParticipantAvatar participant={participant} />
        <div className={styles.identity}>
          <span className={styles.name}>
            {participant.display_name?.trim() || t("Anonymous")}
            {own && <span className={styles.you}> {t("(you)")}</span>}
          </span>
          <small>
            <span
              className={styles.statusDot}
              data-away={!participant.foreground || undefined}
            />
            {t(participant.foreground ? "Active" : "Away")}
            {participant.unavailable_reason
              ? ` - ${participant.unavailable_reason}`
              : ""}
          </small>
        </div>
        {href && !own && !isHere && (
          <Button
            variant="ghost"
            size="sm"
            aria-label={t("Open page")}
            render={<Link to={href} onClick={() => setOpen(false)} />}
          >
            {t("Open")}
          </Button>
        )}
      </li>
    );
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        render={<Button variant="ghost" size="sm" />}
        className={styles.trigger}
        aria-label={
          othersHere.length
            ? t(
                othersHere.length === 1
                  ? "{{count}} person online in {{title}}"
                  : "{{count}} people online in {{title}}",
                { count: othersHere.length, title: t("this page") },
              )
            : t("People")
        }
      >
        {othersHere.length ? (
          <span className={styles.avatars}>
            {othersHere.slice(0, 3).map((participant) => (
              <ParticipantAvatar
                key={participant.participant_id}
                participant={participant}
              />
            ))}
            {othersHere.length > 3 && (
              <span
                className={`${styles.avatar} ${styles.overflow}`}
                aria-hidden="true"
              >
                +{othersHere.length - 3}
              </span>
            )}
          </span>
        ) : (
          <Users size={16} aria-hidden="true" />
        )}
      </PopoverTrigger>
      <PopoverPopup side="bottom" align="end" className={styles.popup}>
        <div className={styles.headerRow}>
          <PopoverTitle className={styles.title}>
            {t("People")} <span>{t(presenceState)}</span>
          </PopoverTitle>
          <Link
            className={styles.profileLink}
            to="/settings#profile"
            onClick={() => setOpen(false)}
          >
            {t("Edit profile")}
          </Link>
        </div>
        <ScrollArea autoHeight scrollbarGutter className={styles.peopleScroll}>
          {participants.length ? (
            <div className={styles.groups}>
              {!!here.length && (
                <div className={styles.group}>
                  <p className={styles.groupLabel}>{t("Here")}</p>
                  <ul className={styles.people}>
                    {here.map((participant) => renderPerson(participant, true))}
                  </ul>
                </div>
              )}
              {!!elsewhere.length && (
                <div className={styles.group}>
                  <p className={styles.groupLabel}>{t("Elsewhere")}</p>
                  <ul className={styles.people}>
                    {elsewhere.map((participant) =>
                      renderPerson(participant, false),
                    )}
                  </ul>
                </div>
              )}
            </div>
          ) : (
            <p className={styles.empty}>{t("No active participants.")}</p>
          )}
        </ScrollArea>
      </PopoverPopup>
    </Popover>
  );
}
