import { components } from "../../../../../../proto/a13n-service/openapi.json";
import addFormats from "ajv-formats";
import Ajv, { type ValidateFunction } from "ajv/dist/2020";
import type { Schema } from "../api";

/** Read constraints without dispatching another invalid event while revealing a field. */
export function firstInvalidInput(container: ParentNode | null) {
  return Array.from(container?.querySelectorAll("input") ?? []).find(
    (input) => input.willValidate && !input.validity.valid,
  );
}

let settingsAjvInstance: Ajv | undefined;
function getSettingsAjv(): Ajv {
  if (!settingsAjvInstance) {
    settingsAjvInstance = new Ajv({ strict: false, allErrors: true });
    addFormats(settingsAjvInstance);
    settingsAjvInstance.addFormat("password", true);
    settingsAjvInstance.addFormat("binary", true);
  }
  return settingsAjvInstance;
}

let ajvInstance: Ajv | undefined;
function getAjv(): Ajv {
  if (!ajvInstance) {
    ajvInstance = new Ajv({ strict: false, allErrors: true });
    addFormats(ajvInstance);
    ajvInstance.addFormat("password", true);
    ajvInstance.addFormat("binary", true);
    ajvInstance.addSchema({ components }, "service");
  }
  return ajvInstance;
}

let agentConfigValidator:
  ValidateFunction<Schema["AgentConfig-Input"]> | undefined;
function getAgentConfigValidator() {
  return (agentConfigValidator ??= getAjv().compile<
    Schema["AgentConfig-Input"]
  >({
    $ref: "service#/components/schemas/AgentConfig-Input",
  }));
}

let runOverrideValidator:
  ValidateFunction<Schema["AgentOverride-Input"]> | undefined;
function getRunOverrideValidator() {
  return (runOverrideValidator ??= getAjv().compile<
    Schema["AgentOverride-Input"]
  >({
    $ref: "service#/components/schemas/AgentOverride-Input",
  }));
}

let sessionConfigurationValidator:
  ValidateFunction<Schema["SessionConfiguration"]> | undefined;
function getSessionConfigurationValidator() {
  return (sessionConfigurationValidator ??= getAjv().compile<
    Schema["SessionConfiguration"]
  >({
    $ref: "service#/components/schemas/SessionConfiguration",
  }));
}

let jsonObjectValidator:
  ValidateFunction<Record<string, Schema["JsonValue"]>> | undefined;
function getJsonObjectValidator() {
  return (jsonObjectValidator ??= getAjv().compile<
    Record<string, Schema["JsonValue"]>
  >({
    type: "object",
    additionalProperties: { $ref: "service#/components/schemas/JsonValue" },
  }));
}

let jsonValidator: ValidateFunction<Schema["JsonValue"]> | undefined;
function getJsonValidator() {
  return (jsonValidator ??= getAjv().compile<Schema["JsonValue"]>({
    $ref: "service#/components/schemas/JsonValue",
  }));
}

let scheduleInvocationValidator:
  ValidateFunction<Schema["ScheduleInvocation-Input"]> | undefined;
function getScheduleInvocationValidator() {
  return (scheduleInvocationValidator ??= getAjv().compile<
    Schema["ScheduleInvocation-Input"]
  >({
    $ref: "service#/components/schemas/ScheduleInvocation-Input",
  }));
}

export function validateAgentConfig(
  value: unknown,
): value is Schema["AgentConfig-Input"] {
  return getAgentConfigValidator()(value);
}

export function validateRunOverride(
  value: unknown,
): value is Schema["AgentOverride-Input"] {
  return getRunOverrideValidator()(value);
}

export function sessionConfiguration(
  text: string,
): Schema["SessionConfiguration"] {
  const value: unknown = JSON.parse(text);
  const validate = getSessionConfigurationValidator();
  if (!validate(value))
    throw new Error(
      getAjv().errorsText(validate.errors, {
        separator: "\n",
        dataVar: "configuration",
      }),
    );
  return value;
}

export function runOverride(value: unknown): Schema["AgentOverride-Input"] {
  const validate = getRunOverrideValidator();
  if (!validate(value))
    throw new Error(
      getAjv().errorsText(validate.errors, {
        separator: "\n",
        dataVar: "configuration",
      }),
    );
  return value;
}

export function validateJsonObject(
  value: unknown,
): value is Record<string, Schema["JsonValue"]> {
  return getJsonObjectValidator()(value);
}

export function validateJson(value: unknown): value is Schema["JsonValue"] {
  return getJsonValidator()(value);
}

export function scheduleInvocation(
  text: string,
): Schema["ScheduleInvocation-Input"] {
  const value: unknown = JSON.parse(text);
  const validate = getScheduleInvocationValidator();
  if (!validate(value))
    throw new Error(
      getAjv().errorsText(validate.errors, {
        separator: "\n",
        dataVar: "invocation",
      }),
    );
  return value;
}

export function jsonObject(text: string): Record<string, Schema["JsonValue"]> {
  const value: unknown = JSON.parse(text);
  if (!validateJsonObject(value)) throw new Error("Enter a JSON object.");
  return value;
}

export function jsonValue(text: string): Schema["JsonValue"] {
  const value: unknown = JSON.parse(text);
  if (!validateJson(value)) throw new Error("Enter a valid JSON value.");
  return value;
}

export function schemaErrors() {
  return getAjv().errorsText(agentConfigValidator?.errors, {
    separator: "\n",
    dataVar: "config",
  });
}

export function validateSettings(
  schema: Record<string, unknown>,
  value: Record<string, unknown>,
): void {
  const ajv = getSettingsAjv();
  const validate = ajv.compile(schema);
  if (!validate(value))
    throw new Error(
      ajv.errorsText(validate.errors, { separator: "\n", dataVar: "settings" }),
    );
}

export function stringValues(
  value: Record<string, unknown>,
): Record<string, string> {
  const result: Record<string, string> = {};
  for (const [key, item] of Object.entries(value)) {
    if (typeof item !== "string")
      throw new Error("Credential values must be strings.");
    result[key] = item;
  }
  return result;
}
