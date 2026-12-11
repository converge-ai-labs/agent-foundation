import {
  ChatsCircle,
  CheckCircle,
  GitMerge,
  GitPullRequest,
  LinkSimple,
  Record,
} from "@phosphor-icons/react";
import { Badge } from "a13n-ui";
import { useTranslation } from "../i18n";
import type { Schema } from "../transport/client";
import styles from "./thread-links.module.css";

export function urlHostname(url: string) {
  return new URL(url).hostname.replace(/^www\./, "");
}

export function compactUrlLabel(link: Schema<"UrlLinkView">) {
  const artifact = link.artifact;
  return artifact
    ? `${artifact.kind === "mr" ? "!" : "#"}${artifact.number}`
    : link.label || urlHostname(link.url);
}

const statusBadge = {
  open: ["Artifact open", "success"],
  draft: ["Draft", "secondary"],
  merged: ["Merged", "info"],
  closed: ["Closed", "secondary"],
  answered: ["Answered", "success"],
} as const;

export function UrlStatusBadge({
  artifact,
}: {
  artifact?: Schema<"LinkArtifactView"> | null;
}) {
  const { t } = useTranslation();
  const badge = artifact?.status && statusBadge[artifact.status];
  return badge ? (
    <Badge size="sm" variant={badge[1]}>
      {t(badge[0])}
    </Badge>
  ) : null;
}

export function UrlIcon({
  artifact,
  className,
}: {
  artifact?: Schema<"LinkArtifactView"> | null;
  className?: string;
}) {
  const tone =
    artifact?.status === "open" || artifact?.status === "answered"
      ? styles.toneSuccess
      : artifact?.status === "merged"
        ? styles.toneInfo
        : undefined;
  const classes = [className, tone].filter(Boolean).join(" ") || undefined;
  if (artifact?.kind === "pr" || artifact?.kind === "mr") {
    return artifact.status === "merged" ? (
      <GitMerge className={classes} aria-hidden />
    ) : (
      <GitPullRequest className={classes} aria-hidden />
    );
  }
  if (artifact?.kind === "issue" || artifact?.kind === "work_item") {
    return artifact.status === "closed" ? (
      <CheckCircle className={classes} aria-hidden />
    ) : (
      <Record className={classes} aria-hidden />
    );
  }
  if (artifact?.kind === "discussion") {
    return <ChatsCircle className={classes} aria-hidden />;
  }
  return <LinkSimple className={classes} aria-hidden />;
}
