export type Errors<K extends string> = Partial<Record<K, string>>;

export const isEmail = (v: string) => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v.trim());

export function emailError(v: string) {
  if (!v.trim()) return 'Enter an email address.';
  if (!isEmail(v)) return 'Enter a valid email address, like name@company.com.';
  return undefined;
}

export function passwordError(v: string) {
  if (!v) return 'Enter a password.';
  if (v.length < 8) return 'Use at least 8 characters.';
  return undefined;
}

export function phoneError(v: string) {
  if (!v.trim()) return 'Enter a phone number.';
  if (!/^\+?[\d\s().-]{6,20}$/.test(v.trim())) return 'Use digits only, optionally starting with +.';
  return undefined;
}

export function required(v: string, label: string) {
  return v.trim() ? undefined : `Enter ${label}.`;
}

export const NAMESPACE_PATTERN = /^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$/;

export function namespaceError(v: string) {
  if (!v) return 'Choose a workspace ID.';
  if (!NAMESPACE_PATTERN.test(v)) return 'Use 3–40 lowercase letters, numbers or hyphens. It can’t start or end with a hyphen.';
  return undefined;
}

export const hasErrors = (e: Record<string, string | undefined>) => Object.values(e).some(Boolean);
