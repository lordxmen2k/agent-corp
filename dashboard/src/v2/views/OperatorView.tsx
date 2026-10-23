/**
 * OPERATOR PANEL.
 *
 * This is the control the person who RUNS this deployment needs: is the
 * control plane's API behind a key, and what is that key. A customer
 * never needs it; an operator cannot work without it.
 *
 * The key is handled carefully on purpose:
 *
 *  * it is copied to the clipboard, never printed to the console;
 *  * it never travels in a URL (a URL ends up in history, in logs and
 *    in the Referer header of the next request);
 *  * it is shown masked until the operator asks to see it.
 *
 * Whether the endpoint may be called at all is the control plane's
 * decision, not the dashboard's -- the dashboard has no role model.
 */
import React, { useEffect, useState } from "react";
import { api, AuthKeyStatus, getApiKey, setApiKey } from "../lib/api";
import { ProvidersPanel } from "../components/ProvidersPanel";

/** Show the tail of a key so the operator can tell it apart. */
function maskKey(key: string): string {
  if (!key) return "";
  if (key.length <= 4) return "•".repeat(key.length);
  return "•".repeat(8) + key.slice(-4);
}

export function OperatorView() {
  const [status, setStatus] = useState<AuthKeyStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [revealed, setRevealed] = useState(false);
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [draftKey, setDraftKey] = useState(getApiKey());
  const [keySaved, setKeySaved] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const r = await api.authKey();
      setStatus(r);
      setError(null);
    } catch (e: unknown) {
      setStatus(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /**
   * Copy the key to the clipboard. It is never logged and never put in
   * a URL -- the clipboard is the only place it goes.
   */
  const copyKey = async () => {
    if (!status?.key) return;
    setCopyError(null);
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("this browser has no clipboard for the page");
      }
      await navigator.clipboard.writeText(status.key);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopyError(
        "The browser would not let the dashboard write to the clipboard. Select the key above and copy it by hand."
      );
    }
  };

  const useKey = () => {
    setApiKey(draftKey.trim());
    setKeySaved(true);
    window.setTimeout(() => setKeySaved(false), 2000);
    load();
  };

  const clearKey = () => {
    setApiKey("");
    setDraftKey("");
    setKeySaved(false);
    load();
  };

  return (
    <div className="h-full overflow-y-auto">
      <div className="max-w-2xl mx-auto px-6 py-10">
        <div className="mb-1 text-text-muted text-xs uppercase tracking-widest">Operator</div>
        <h1 className="text-3xl font-semibold tracking-tight mb-1">API access</h1>
        <p className="text-sm text-text-muted mb-6">
          For whoever runs this deployment. The control plane decides who may
          call the endpoint; this panel only shows what it says.
        </p>

        {error && (
          <div className="mb-4 text-danger text-sm rounded-md border border-danger/40 bg-danger/10 p-3 break-words">
            {error}
          </div>
        )}

        {/* Is the API protected? */}
        <section className="rounded-2xl border border-[var(--border)] bg-card p-5">
          <div className="flex items-center gap-2 mb-2">
            <span className="text-base">🔐</span>
            <div className="font-medium">API protection</div>
            {loading ? (
              <span className="text-[10px] uppercase tracking-widest text-text-dim ml-auto">
                checking…
              </span>
            ) : status ? (
              status.auth_required ? (
                <span className="text-[10px] uppercase tracking-widest text-accent ml-auto">
                  ✓ protected
                </span>
              ) : (
                <span className="text-[10px] uppercase tracking-widest text-amber ml-auto">
                  not protected
                </span>
              )
            ) : null}
          </div>

          {!loading && status && !status.auth_required && (
            <>
              <p className="text-sm text-text mb-3">The API is not protected.</p>
              <div className="rounded-lg border border-amber/30 bg-amber/10 p-3 text-xs text-amber">
                Anyone who can reach this control plane can read every job, read
                the deliverable files and spend credits. Set{" "}
                <code className="font-mono">AGENT_CORP_API_KEY</code> (or point{" "}
                <code className="font-mono">AGENT_CORP_API_KEY_FILE</code> at a
                mounted secret) to turn it on.
              </div>
            </>
          )}

          {!loading && status && status.auth_required && (
            <>
              <p className="text-sm text-text-muted mb-3">
                The API is protected. Every request must carry this key as{" "}
                <code className="font-mono">X-API-Key</code> (or as a bearer
                token).
              </p>
              <div className="flex items-center gap-2">
                <div className="flex-1 min-w-0 rounded-md border border-[var(--border)] bg-bg-elev px-3 py-2 font-mono text-xs text-text break-all">
                  {revealed ? status.key : maskKey(status.key)}
                </div>
                <button
                  onClick={() => setRevealed((v) => !v)}
                  className="px-3 py-2 rounded-md border border-[var(--border)] text-text-muted text-xs hover:text-text shrink-0"
                  title={revealed ? "Hide the key" : "Show the key"}
                >
                  {revealed ? "Hide" : "Show"}
                </button>
                <button
                  onClick={copyKey}
                  disabled={!status.key}
                  className="px-3 py-2 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50 shrink-0"
                  title="Copy the key to the clipboard"
                >
                  {copied ? "✓ Copied" : "Copy key"}
                </button>
              </div>
              {copyError && (
                <div className="text-[11px] text-danger mt-2 break-words">{copyError}</div>
              )}
            </>
          )}

          {!loading && !status && error && (
            <p className="text-sm text-text-muted">
              The status of the API key could not be read. If the API is
              protected and this dashboard has no key yet, put the key in the
              panel below and try again.
            </p>
          )}
        </section>

        {/* The key THIS dashboard sends. */}
        <section className="mt-6 rounded-2xl border border-[var(--border)] bg-card p-5">
          <div className="flex items-center gap-2 mb-2">
            <span className="text-base">🗝️</span>
            <div className="font-medium">This dashboard's key</div>
            {keySaved && (
              <span className="text-[10px] uppercase tracking-widest text-accent ml-auto">
                ✓ saved
              </span>
            )}
          </div>
          <p className="text-sm text-text-muted mb-3">
            The key this tab sends as <code className="font-mono">X-API-Key</code>.
            It is kept in this tab&apos;s session storage and is gone when the
            tab closes.
          </p>
          <div className="flex items-center gap-2">
            <input
              type="password"
              value={draftKey}
              onChange={(e) => setDraftKey(e.target.value)}
              placeholder="the API key"
              className="flex-1 min-w-0 rounded-md px-3 py-2 text-sm font-mono focus:outline-none"
              autoComplete="off"
            />
            <button
              onClick={useKey}
              disabled={!draftKey.trim()}
              className="px-3 py-2 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50 shrink-0"
            >
              Use this key
            </button>
            <button
              onClick={clearKey}
              disabled={!draftKey.trim() && !getApiKey()}
              className="px-3 py-2 rounded-md border border-[var(--border)] text-text-muted text-xs hover:text-text disabled:opacity-50 shrink-0"
            >
              Clear
            </button>
          </div>
        </section>

        <button
          onClick={load}
          disabled={loading}
          className="mt-6 px-4 py-2 rounded-md border border-[var(--border)] text-text-muted text-sm hover:text-text disabled:opacity-50"
        >
          {loading ? "Checking…" : "Check again"}
        </button>

        {/* The provider surface. It lives here because it is the same
            question the key above answers: can this deployment run a
            job at all? A provider with no key produces a job that
            fails like a broken agent, so the operator has to see it
            before they dispatch one. */}
        <ProvidersPanel />
      </div>
    </div>
  );
}
