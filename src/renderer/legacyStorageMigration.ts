/**
 * One-time move of browser storage keys from the pre-rename "axon" names to
 * the "flow" names, so signed-in users stay signed in and keep their theme,
 * language, preferences and selected organization after the rename.
 *
 * index.html runs the same copy inline before first paint; this module covers
 * entry points that do not go through index.html. It must be imported before
 * anything that reads these keys. Safe to run repeatedly: a key that already
 * has a "flow" value is never overwritten.
 */
export const LEGACY_STORAGE_KEYS: ReadonlyArray<readonly [string, string]> = [
  ["axon_refresh_token", "flow_refresh_token"],
  ["axon_current_org_id", "flow_current_org_id"],
  ["axon-theme", "flow-theme"],
  ["axon-lang", "flow-lang"],
  ["axon-prefs", "flow-prefs"],
];

export function migrateLegacyStorage(storage: Storage | undefined = globalThis.localStorage): void {
  if (!storage) return;
  for (const [oldKey, newKey] of LEGACY_STORAGE_KEYS) {
    try {
      const oldValue = storage.getItem(oldKey);
      if (oldValue === null) continue;
      if (storage.getItem(newKey) === null) storage.setItem(newKey, oldValue);
      storage.removeItem(oldKey);
    } catch {
      /* storage unavailable (private mode, quota) — nothing to migrate */
    }
  }
}

migrateLegacyStorage();
