import { pageLifecycle, type PageState } from "../page-lifecycle";

const NOTICE_DELAY = 1500;
const PROBE_TIMEOUT = 5000;

export class SubmissionOfflineError extends Error {}

type Probe = (signal: AbortSignal) => Promise<() => void>;
type Snapshot = {
  phase: "checking" | "reachable" | "unreachable";
  notice: "hidden" | "offline" | "reconnecting" | "reconnected";
  recoveryEpoch: number;
  verification: number;
};

/** HTTP reachability for one access lifetime. Observation streams own their retries. */
export class ConnectivityStore {
  private snapshot: Snapshot = {
    phase: "checking",
    notice: "hidden",
    recoveryEpoch: 0,
    verification: 0,
  };
  private readonly listeners = new Set<() => void>();
  private readonly wakes = new Set<() => void>();
  private pendingErrors = new WeakMap<Error, number>();
  private probe?: Probe;
  private onFailure?: (error: unknown) => void;
  private attempt?: AbortController;
  private timer?: ReturnType<typeof setTimeout>;
  private noticeTimer?: ReturnType<typeof setTimeout>;
  private outageAt?: number;
  private failures = 0;
  private needsProbe = true;

  constructor(
    private readonly isFailure: (error: unknown) => boolean,
    private readonly retryRealtime: () => void,
    private readonly clock: Pick<
      typeof pageLifecycle,
      "subscribe" | "getSnapshot"
    > = pageLifecycle,
  ) {}

  getSnapshot = () => this.snapshot;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  onRecovery = (recover: () => void) => {
    let epoch = this.snapshot.recoveryEpoch;
    return this.subscribe(() => {
      const next = this.snapshot.recoveryEpoch;
      if (next === epoch) return;
      epoch = next;
      recover();
    });
  };
  onWake = (wake: () => void) => {
    this.wakes.add(wake);
    return () => {
      this.wakes.delete(wake);
    };
  };
  canSubmit = () =>
    this.snapshot.phase === "reachable" && this.clock.getSnapshot().online;
  assertCanSubmit = () => {
    if (this.probe && !this.canSubmit()) throw new SubmissionOfflineError();
  };
  owns = (error: unknown) =>
    error instanceof Error &&
    this.isFailure(error) &&
    (this.snapshot.phase !== "reachable" || this.pendingErrors.has(error));
  verified = (error: unknown) =>
    error instanceof Error &&
    (this.pendingErrors.get(error) ?? Infinity) <= this.snapshot.verification;
  release = (error: unknown) => {
    if (!(error instanceof Error)) return;
    if (this.pendingErrors.delete(error)) this.update({});
  };

  private update(patch: Partial<Snapshot>) {
    this.snapshot = { ...this.snapshot, ...patch };
    for (const listener of this.listeners) listener();
  }

  start(probe: Probe, onFailure: (error: unknown) => void) {
    this.probe = probe;
    this.onFailure = onFailure;
    const unsubscribe = this.clock.subscribe(this.pageChanged);
    this.pageChanged(this.clock.getSnapshot());
    return () => {
      unsubscribe();
      this.probe = undefined;
      this.onFailure = undefined;
      this.park();
    };
  }

  private park() {
    this.attempt?.abort();
    this.attempt = undefined;
    clearTimeout(this.timer);
    this.timer = undefined;
    clearTimeout(this.noticeTimer);
    this.noticeTimer = undefined;
  }

  private pageChanged = (page: PageState, previous?: PageState) => {
    if (page.phase === "quiesced") {
      this.park();
      return;
    }
    if (!page.online) {
      this.park();
      this.needsProbe = true;
      this.outageAt ??= Date.now();
      this.update({ phase: "unreachable", notice: "offline" });
      return;
    }
    if (page.phase !== "visible") return;
    if (this.outageAt !== undefined && this.snapshot.phase === "unreachable")
      this.showOutage();
    else if (
      this.snapshot.notice === "reconnected" &&
      previous?.phase === "quiesced"
    )
      this.update({ notice: "hidden" });
    if (this.needsProbe || previous?.online === false) this.retryProbe();
  };

  private showOutage() {
    clearTimeout(this.noticeTimer);
    const delay = NOTICE_DELAY - (Date.now() - this.outageAt!);
    if (delay <= 0 || this.snapshot.notice === "offline") {
      this.update({ notice: "reconnecting" });
      return;
    }
    this.noticeTimer = setTimeout(() => {
      if (
        this.outageAt !== undefined &&
        this.clock.getSnapshot().phase !== "quiesced"
      )
        this.update({ notice: "reconnecting" });
    }, delay);
  }

  suspect = (error?: Error) => {
    if (error) {
      if (this.pendingErrors.has(error)) return;
      this.pendingErrors.set(error, this.snapshot.verification + 1);
    }
    this.needsProbe = true;
    this.check();
  };

  realtimeReady = () => {
    if (this.snapshot.phase === "unreachable") this.retryProbe();
  };

  retryNow = () => {
    this.retryRealtime();
    for (const wake of this.wakes) wake();
    this.retryProbe();
  };

  private retryProbe() {
    clearTimeout(this.timer);
    this.timer = undefined;
    this.check();
  }

  private check() {
    const page = this.clock.getSnapshot();
    if (
      !this.probe ||
      !page.online ||
      page.phase !== "visible" ||
      this.attempt ||
      this.timer !== undefined
    )
      return;
    const attempt = new AbortController();
    this.attempt = attempt;
    const signal = attempt.signal;
    const deadline = new DOMException("Server probe timed out", "TimeoutError");
    const abort = new Promise<never>((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), {
        once: true,
      });
    });
    const timeout = setTimeout(() => attempt.abort(deadline), PROBE_TIMEOUT);
    const verify = this.probe;
    void (async () => {
      try {
        const publish = await Promise.race([verify(signal), abort]);
        if (this.attempt !== attempt) return;
        signal.throwIfAborted();
        this.attempt = undefined;
        this.needsProbe = false;
        this.failures = 0;
        const recovered = this.outageAt !== undefined;
        const visibleOutage =
          recovered && Date.now() - this.outageAt! >= NOTICE_DELAY;
        this.outageAt = undefined;
        clearTimeout(this.noticeTimer);
        publish();
        this.update({
          phase: "reachable",
          notice: visibleOutage ? "reconnected" : "hidden",
          verification: this.snapshot.verification + 1,
          recoveryEpoch: this.snapshot.recoveryEpoch + Number(recovered),
        });
        if (visibleOutage)
          this.noticeTimer = setTimeout(() => {
            if (this.snapshot.notice === "reconnected")
              this.update({ notice: "hidden" });
          }, NOTICE_DELAY);
      } catch (error) {
        if (this.attempt !== attempt) return;
        this.attempt = undefined;
        if (signal.reason === deadline || this.isFailure(error)) {
          this.outageAt ??= Date.now();
          this.update({
            phase: "unreachable",
            notice:
              this.snapshot.notice === "reconnected"
                ? "hidden"
                : this.snapshot.notice,
          });
          this.showOutage();
          this.timer = setTimeout(
            () => {
              this.timer = undefined;
              this.check();
            },
            Math.min(1000 * 2 ** this.failures++, 15000),
          );
        } else {
          this.needsProbe = false;
          this.pendingErrors = new WeakMap();
          clearTimeout(this.noticeTimer);
          // A scoped check can fail for credentials, compatibility or another
          // application reason. Its owner presents that failure; it is not proof
          // of reachability for this access lifetime.
          this.update({ phase: "checking", notice: "hidden" });
          this.onFailure?.(error);
        }
      } finally {
        clearTimeout(timeout);
      }
    })();
  }
}
