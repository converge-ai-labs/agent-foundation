import { afterEach, expect, it, vi } from "vitest";
import { mockPage } from "../../tests/page-events";
import { SummaryReconcile } from "./summary-reconcile";

const change = (id: string) => ({
  kind: "thread" as const,
  thread_id: id,
  epoch: "fixture",
  sequence: 1,
});

afterEach(() => vi.unstubAllGlobals());

it("deduplicates hidden summary scopes and waits for visible connectivity", () => {
  const page = mockPage();
  const receive = vi.fn();
  const queue = new SummaryReconcile(receive);
  try {
    page.hide();
    const one = change("one");
    const two = change("two");
    queue.receive(one);
    queue.receive(one);
    queue.receive(two);
    page.network(false);
    page.show();
    expect(receive).not.toHaveBeenCalled();
    page.network(true);
    page.pageshow();
    expect(receive.mock.calls).toEqual([[one], [two]]);
  } finally {
    queue.close();
  }
});

it("bounds hidden summary memory and replaces overflow with one broad reconcile", () => {
  const page = mockPage(true);
  const receive = vi.fn();
  const queue = new SummaryReconcile(receive);
  try {
    page.hide();
    for (let i = 0; i < 110; i++) queue.receive(change(String(i)));
    expect(receive).not.toHaveBeenCalled();
    page.show();
    expect(receive.mock.calls).toEqual([[]]);
  } finally {
    queue.close();
  }
});
