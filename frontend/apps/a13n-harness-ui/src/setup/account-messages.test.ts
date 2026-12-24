import { expect, it } from "vitest";
import { i18n } from "../i18n";
import type { Schema } from "../transport/client";
import { accountMessage, loginMessage } from "./account-messages";

const base: Schema<"LoginStatus"> = {
  session_id: "login-test",
  provider: "codex",
  method: "device",
  state: "failed",
  message: "provider diagnostic: synthetic detail",
};

it("preserves unknown login and account diagnostics verbatim", async () => {
  await i18n.loadLanguages("zh-CN");
  const t = i18n.getFixedT("zh-CN");
  expect(
    loginMessage({ ...base, error_code: "future_provider_error" }, t),
  ).toBe(base.message);
  expect(loginMessage({ ...base, state: "waiting" }, t)).toBe(base.message);
  expect(accountMessage(base.message!, t)).toBe(base.message);
});

it("explains how to recover a managed identity mismatch", () => {
  expect(
    loginMessage(
      { ...base, error_code: "account_identity_changed" },
      i18n.getFixedT("en"),
    ),
  ).toMatch(/same account.*Add account/);
});
