import { useEffect, useState } from "react";

import { api } from "../lib/api";

/**
 * An image rendered through the API, with the API key.
 *
 * v2.2.88. A plain `<img src="/api/...">` cannot send a header, so when
 * the API is protected the image never loads -- the customer sees a
 * broken preview and concludes the deliverable is broken. So the bytes
 * are fetched with the key and rendered from a blob.
 */
export function AuthenticatedImage({
  companyId,
  filePath,
  alt,
  className,
}: {
  companyId: string;
  filePath: string;
  alt: string;
  className?: string;
}) {
  const [src, setSrc] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let objectUrl: string | null = null;
    let cancelled = false;

    // The bytes are fetched with the key and rendered from a blob, so
    // the object URL is released when the component goes away.
    fetch(`/api/companies/${companyId}/deliverables/raw?path=${encodeURIComponent(
      filePath,
    )}`, {
      headers: api.authHeaders(),
    })
      .then(async (r) => {
        if (!r.ok) {
          throw new Error(
            r.status === 401
              ? "this API needs an API key, and the dashboard's server did not send one -- the secrets file has no AGENT_CORP_API_KEY."
              : `could not load the image (${r.status})`,
          );
        }
        return r.blob();
      })
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setSrc(objectUrl);
      })
      .catch((e: any) => {
        if (!cancelled) setError(String(e?.message || e));
      });

    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [companyId, filePath]);

  if (error) {
    return (
      <div className="text-[10px] text-danger font-mono px-2 py-1">
        {error}
      </div>
    );
  }
  if (!src) {
    return (
      <div className="text-[10px] text-text-dim font-mono px-2 py-1">
        loading…
      </div>
    );
  }
  return <img src={src} alt={alt} className={className} />;
}
