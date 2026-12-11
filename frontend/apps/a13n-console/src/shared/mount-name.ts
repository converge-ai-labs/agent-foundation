// HTML pattern uses the v flag, so the hyphen must be escaped inside the class.
export const MOUNT_NAME_PATTERN = "[a-z0-9](?:[a-z0-9._\\-]{0,61}[a-z0-9])?";
const mountNamePattern = new RegExp(`^${MOUNT_NAME_PATTERN}$`);

export function validMountName(name: string) {
  return mountNamePattern.test(name);
}
