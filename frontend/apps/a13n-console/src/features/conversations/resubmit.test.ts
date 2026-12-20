import { expect, it } from "vitest";
import { messagePayload, runResubmission } from "./resubmit";
import { fixtureRun, textInput } from "./transcript/fixture";

it("resubmits a stopped Run's message with its options and only a chosen pin", () => {
  const options = {
    labels: { purpose: "check" },
    max_usage: { requests: 4 },
    overrides: { instructions: "Answer briefly." },
  };
  expect(
    runResubmission(
      fixtureRun({
        status: "failed",
        revision_selection: "pinned",
        options,
      }),
    ),
  ).toEqual({
    input: { content: [{ type: "text", text: "Run the checks" }] },
    agent_revision_id: "rev_1",
    options,
  });
  // A Run on the default revision starts again on whatever is default then.
  expect(
    runResubmission(fixtureRun({ status: "failed" }))?.agent_revision_id,
  ).toBeNull();
});

it("resubmits snapshot input without inventing a revision or changing frozen options", () => {
  const options = {
    execution: { tools: { foreground_wait_seconds: 6 } },
    context: { headers: { "x-task": "research" } },
    overrides: null,
  };
  expect(
    runResubmission(
      fixtureRun({
        status: "failed",
        revision_selection: "snapshot",
        agent_revision_id: null,
        options,
      }),
    ),
  ).toEqual({
    input: textInput("Run the checks"),
    agent_revision_id: null,
    options,
  });
});

it("never resubmits what a message did not start", () => {
  expect(
    runResubmission(
      fixtureRun({ trigger: "resume", input: null, status: "failed" }),
    ),
  ).toBeNull();
  expect(
    runResubmission(
      fixtureRun({
        trigger: "child_result",
        input: { child_run_id: "run_child", status: "completed" },
      }),
    ),
  ).toBeNull();
});

it("reads every part of a stored message and nothing that is not one", () => {
  const input = {
    content: [
      { type: "text", text: "Compare" },
      { type: "asset", asset_id: "ast_0123456789abcdef0123" },
      { type: "url", url: "https://example.com/a.png" },
      { type: "json", value: { rows: 2 } },
    ],
  };
  expect(messagePayload(input)).toEqual(input);
  expect(messagePayload(textInput("Hello"))).toEqual(textInput("Hello"));
  expect(messagePayload({ content: [{ type: "binary" }] })).toBeNull();
  expect(messagePayload({ approvals: {}, calls: {} })).toBeNull();
});
