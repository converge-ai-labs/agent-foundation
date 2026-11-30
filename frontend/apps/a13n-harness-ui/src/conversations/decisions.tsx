import { pageLifecycle, pageVisible } from "../page-lifecycle";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import { useTransport } from "../transport/context";
import { ApiError, result, type Schema } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import { DebugId } from "../shell/debug";
import styles from "./conversation.module.css";

import {
  DecisionInput,
  type DecisionResponse as Response,
} from "./decision-inputs";
// The form belongs to the conversation, not a history page or Turn component.
// Move its portal host when history fills in the interaction's location, without
// remounting drafts, mutations, or the no-replay guard for uncertain submissions.
export function useDecisionPlacement(content: ReactNode) {
  const [host] = useState(() => document.createElement("div"));
  const place = useCallback(
    (element: HTMLDivElement | null) => {
      if (element) element.appendChild(host);
    },
    [host],
  );
  return { slot: <div ref={place} />, portal: createPortal(content, host) };
}

export function Decisions({
  threadId,
  continuation,
  reconcile,
}: {
  threadId: string;
  continuation?: string | null;
  reconcile: () => void;
}) {
  const { client } = useTransport();
  const batch = useQuery({
    queryKey: ["thread", threadId, "decisions", continuation],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/decisions", {
          params: {
            path: { thread_id: threadId },
            query: { expected_continuation_id: continuation ?? undefined },
          },
          signal,
        }),
      ),
  });
  return (
    <>
      <ErrorNotice error={batch.error} retry={() => void batch.refetch()} />
      {batch.data && (
        <DecisionForm
          key={batch.data.continuation_id}
          threadId={threadId}
          batch={batch.data}
          reconcile={reconcile}
        />
      )}
    </>
  );
}
export function DecisionForm({
  threadId,
  batch,
  reconcile,
}: {
  threadId: string;
  batch: Schema<"DecisionBatchView">;
  reconcile: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [responses, setResponses] = useState<Partial<Record<string, Response>>>(
    {},
  );
  const [unknown, setUnknown] = useState(false);
  const submitting = useRef(false);
  const singleApproval =
    batch.requests.length === 1 && batch.requests[0].kind === "approval";
  const remaining = useDecisionCountdown(batch.expires_at, batch.server_time);
  const expired = remaining === 0;
  useEffect(() => {
    // Expiry belongs to the App. Refetch only; never submit or retry from a timer.
    if (expired) reconcile();
  }, [expired, reconcile]);
  const send = useMutation({
    mutationFn: async (submitted: Response[]) => {
      return result(
        client.POST("/api/threads/{thread_id}/decisions", {
          params: { path: { thread_id: threadId } },
          body: {
            expected_continuation_id: batch.continuation_id,
            responses: submitted,
          },
        }),
      );
    },
    retry: false,
    onSuccess: reconcile,
    onError: (error) => {
      if (!(error instanceof ApiError) || error.status >= 500) setUnknown(true);
      submitting.current = false;
      reconcile();
    },
  });
  const stale = send.error instanceof ApiError && send.error.status === 409;
  function submit(values: Partial<Record<string, Response>>) {
    if (
      submitting.current ||
      unknown ||
      expired ||
      send.isPending ||
      send.isSuccess ||
      send.isError
    )
      return;
    const supplied = batch.requests
      .map((request) => values[request.request_id])
      .filter((response): response is Response => response !== undefined);
    submitting.current = true;
    send.mutate(supplied);
  }
  return (
    <section className={styles.decision} aria-label={t("Pending decisions")}>
      <h2>{t("Your response is needed")}</h2>
      <p>
        {t(
          "Answer below or send a message to continue. Unanswered requests are denied.",
        )}
      </p>
      {remaining !== null && (
        <p role="status" aria-live="off">
          {expired
            ? t("Time to respond has ended. Waiting for the result.")
            : t(
                "{{count, number}} seconds left. Work continues without unsubmitted answers or approvals when time expires, even if you leave.",
                { count: remaining },
              )}
        </p>
      )}
      <form
        className={styles.form}
        onSubmit={(event) => {
          event.preventDefault();
          if (!singleApproval) submit(responses);
        }}
      >
        <fieldset
          className={styles.responseInputs}
          disabled={
            send.isPending || unknown || stale || send.isSuccess || expired
          }
        >
          {batch.requests.map((request) => (
            <DecisionInput
              key={request.request_id}
              request={request}
              onSubmit={
                singleApproval
                  ? (response) => submit({ [request.request_id]: response })
                  : undefined
              }
              onChange={(value) => {
                if (
                  send.isPending ||
                  unknown ||
                  stale ||
                  send.isSuccess ||
                  expired
                )
                  return;
                if (!unknown && !send.isSuccess) send.reset();
                setResponses((previous) => ({
                  ...previous,
                  [request.request_id]: value,
                }));
              }}
            />
          ))}
        </fieldset>
        <ErrorNotice error={send.error} />
        {send.isSuccess && (
          <p role="status">
            {t("Response accepted; execution has not been confirmed.")}{" "}
            <DebugId label={t("Operation")} value={send.data.receipt_id} />
          </p>
        )}
        {unknown && (
          <p role="status">
            {t(
              "Couldn't confirm delivery. Refresh the request to check. Your response won't be resent automatically.",
            )}
          </p>
        )}
        <div className={styles.decisionActions}>
          {!singleApproval && (
            <Button
              type="submit"
              disabled={unknown || expired || send.isSuccess || send.isError}
              loading={send.isPending}
            >
              {t("Submit responses")}
            </Button>
          )}
          <Button type="button" variant="ghost" onClick={reconcile}>
            {t("Refresh request")}
          </Button>
        </div>
        <p className={styles.settingsHint}>
          {t("Another participant may respond first.")}
        </p>
      </form>
    </section>
  );
}
function useDecisionCountdown(
  expiresAt?: string | null,
  serverTime?: string | null,
) {
  const [remaining, setRemaining] = useState<number | null>(null);
  useEffect(() => {
    if (!expiresAt) {
      setRemaining(null);
      return;
    }
    // Anchor to server time so a participant's wall-clock skew does not change
    // the advertised window. Timers only repaint; the server enforces admission.
    const duration =
      Date.parse(expiresAt) -
      (serverTime ? Date.parse(serverTime) : Date.now());
    const started = performance.now();
    let timer: number | undefined;
    const stop = () => {
      window.clearInterval(timer);
      timer = undefined;
    };
    const update = () => {
      if (!pageVisible()) return stop();
      const seconds = Math.max(
        0,
        Math.ceil((duration - (performance.now() - started)) / 1000),
      );
      setRemaining(seconds);
      if (seconds > 0) timer ??= window.setInterval(update, 1000);
      else stop();
    };
    const unsubscribe = pageLifecycle.subscribe(update);
    update();
    return () => {
      unsubscribe();
      stop();
    };
  }, [expiresAt, serverTime]);
  return remaining;
}
