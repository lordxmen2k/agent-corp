import React, {
  createContext, useCallback, useContext, useEffect, useMemo, useState,
} from "react";
import { api } from "./api";
import { resolveRole } from "../roles";

/**
 * Custom portraits.
 *
 * The whole map is fetched ONCE and shared through context, because a
 * thread's conversation can show a dozen portraits and the crew strip
 * another handful. One request, and every surface picks the same image
 * up.
 *
 * The map is keyed by the PORTRAIT KEY -- the name the drawn portraits
 * are organised by ("Copywriter", "Finance", "CEO"). The legacy crew
 * (CEO, CFO, Copywriter, ...) has no row in the database; it is a
 * runtime role. A v2 Bot does have a row, but its NAME resolves to the
 * same key, so one store covers both without a second mechanism.
 */
interface AvatarContextValue {
  /** portrait key -> image URL */
  urls: Record<string, string>;
  /** Re-read the map from the server. */
  reload: () => Promise<void>;
  /** Store an image as the portrait for a key. */
  upload: (key: string, file: File) => Promise<void>;
  /** Drop the custom portrait, back to the drawn one. */
  remove: (key: string) => Promise<void>;
  /** The key currently being uploaded, if any. */
  busy: string | null;
  /** The last error, if any. */
  error: string | null;
}

const AvatarContext = createContext<AvatarContextValue>({
  urls: {},
  reload: async () => {},
  upload: async () => {},
  remove: async () => {},
  busy: null,
  error: null,
});

export function AvatarProvider({ children }: { children: React.ReactNode }) {
  const [urls, setUrls] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const r = await api.listAvatars();
      setUrls(r.avatars || {});
    } catch (e) {
      // A dashboard that cannot read the avatar map still works: every
      // portrait falls back to the drawn one.
      setUrls({});
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const upload = useCallback(
    async (key: string, file: File) => {
      setBusy(key);
      setError(null);
      try {
        await api.uploadAvatar(key, file);
        await reload();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        throw e;
      } finally {
        setBusy(null);
      }
    },
    [reload],
  );

  const remove = useCallback(
    async (key: string) => {
      setBusy(key);
      setError(null);
      try {
        await api.removeAvatar(key);
        await reload();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        throw e;
      } finally {
        setBusy(null);
      }
    },
    [reload],
  );

  const value = useMemo(
    () => ({ urls, reload, upload, remove, busy, error }),
    [urls, reload, upload, remove, busy, error],
  );
  return <AvatarContext.Provider value={value}>{children}</AvatarContext.Provider>;
}

export function useAvatars(): AvatarContextValue {
  return useContext(AvatarContext);
}

/**
 * The custom image for a name, or null when there is none.
 *
 * The name is resolved to a portrait key FIRST, so "CFO" and "Finance"
 * -- the same job under two names -- share one picture, exactly as the
 * drawn portraits do.
 */
export function useAvatarUrl(name: string | null | undefined): string | null {
  const { urls } = useAvatars();
  const key = portraitKey(name);
  return key ? urls[key] || null : null;
}

/**
 * The portrait key a name resolves to.
 *
 * Kept here (rather than in BotPortrait) so this module does not have
 * to import the portrait component, which imports this module. The
 * alias table itself lives in ../roles, so there is exactly one copy
 * of it.
 */
export function portraitKey(name: string | null | undefined): string {
  return resolveRole(String(name || ""));
}
