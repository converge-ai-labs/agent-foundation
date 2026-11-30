import { canConnect, pageLifecycle } from "../page-lifecycle";
import type { Schema } from "../transport/client";

type Invalidation = Schema<"SummaryInvalidation">;
const maxScopes = 100;

// Notices and cursor delivery stay ordered in the stream owner. This queue
// holds only HTTP observation hints, keyed by their affected scope.
export class SummaryReconcile {
  private readonly scopes = new Map<string, Invalidation>();
  private all = false;
  private readonly unobserve = pageLifecycle.subscribe(() => {
    if (!canConnect()) return;
    const all = this.all;
    const scopes = [...this.scopes.values()];
    this.all = false;
    this.scopes.clear();
    if (all) this.reconcile();
    else for (const event of scopes) this.reconcile(event);
  });

  constructor(private readonly reconcile: (event?: Invalidation) => void) {}

  receive(event?: Invalidation) {
    if (canConnect()) this.reconcile(event);
    else if (!event) {
      this.all = true;
      this.scopes.clear();
    } else if (!this.all) {
      const key = JSON.stringify([
        event.kind,
        event.root_thread_id ?? event.thread_id,
        event.execution_id,
      ]);
      this.scopes.set(key, event);
      if (this.scopes.size > maxScopes) this.receive();
    }
  }

  close() {
    this.unobserve();
    this.scopes.clear();
  }
}
