import { ApiError } from "../transport/client";

export function configurationErrorKind(error: unknown) {
  if (!error) return undefined;
  if (error instanceof ApiError) {
    if (error.status === 409 && error.code === "thread_configuration_conflict")
      return "conflict";
    if (error.status >= 400 && error.status < 500 && error.status !== 408)
      return "validation";
  }
  return "uncertain";
}
