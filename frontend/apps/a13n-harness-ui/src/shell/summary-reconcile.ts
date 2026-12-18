import { canConnect, pageLifecycle } from "../page-lifecycle";
import type { Schema } from "../transport/client";

type Invalidation = Schema<"SummaryInvalidation">;
const maxScopes = 100;

// Notices and cursor delivery stay ordered in the stream owner. This queue
// holds only HTTP observation hints, keyed by their affected scope.
export class SummaryReconcile {
  private readonly scopes = new Map<string, Invalidation>();
  private all = false;
  private timer?: ReturnType<typeof setTimeout>;
  private readonly unobserve = pageLifecycle.subscribe(() => this.flush());

  constructor(
    private readonly reconcile: (events?: readonly Invalidation[]) => void,
  ) {}

  private flush() {
    clearTimeout(this.timer);
    this.timer = undefined;
    if (!canConnect() || (!this.all && !this.scopes.size)) return;
    const events = this.all ? undefined : [...this.scopes.values()];
    this.all = false;
    this.scopes.clear();
    this.reconcile(events);
  }

  receive(event?: Invalidation) {
    if (!event) {
      this.all = true;
      this.scopes.clear();
      // A fresh open reconciles observations present at the cutover rather
      // than invalidating queries just mounted after it.
      this.flush();
      return;
    } else if (!this.all) {
      const key = JSON.stringify([
        event.kind,
        event.kind === "tool_execution"
          ? event.thread_id
          : (event.root_thread_id ?? event.thread_id),
        event.kind === "child_execution" ? event.execution_id : event.draft_id,
      ]);
      this.scopes.set(key, event);
    }
    if (canConnect()) this.timer ??= setTimeout(() => this.flush(), 16);
    else if (this.scopes.size > maxScopes) this.receive();
  }

  close() {
    clearTimeout(this.timer);
    this.unobserve();
    this.scopes.clear();
  }
}
