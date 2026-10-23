/**
 * THE PROVIDER SURFACE.
 *
 * The operator's job is to know whether a job can run at all. It
 * cannot run without a provider, and a provider without a key is a job
 * that dies in a way that looks like a broken agent -- so the provider
 * surface has to be visible, at a glance, next to the API key.
 *
 * The panel shows what the control plane published and nothing else:
 *
 *  * which providers exist, and whether the PLATFORM key is present;
 *  * how many companies route to each one;
 *  * the models in use;
 *  * how many companies hold a key for it.
 *
 * The FAILURE is the point of the panel. A provider with no key at all
 * is the dangerous state and it is said plainly. So is
 * `any_provider_ready: false` -- no provider can run a job -- in a
 * banner an operator cannot miss.
 *
 * And the absence of an answer is never drawn as the absence of
 * providers. A 404 (the endpoint is not deployed yet), a 401 (this
 * tab has no key) and a network failure each get their own readable
 * message. The panel never shows an empty list to paper over a failed
 * read, because "the control plane did not answer" and "this
 * deployment has no providers" are different facts and only one of
 * them is an emergency.
 *
 * The rules live in `lib/providers.ts`; this file only draws them.
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import {
  providersFailure,
  ProvidersFailure,
  ProvidersView,
  summarizeProviders,
} from "../lib/providers";

/** How often the panel re-reads the provider surface. */
const POLL_MS = 5000;

/** The badge a provider is drawn with. */
const STATUS_PILL: Record<string, string> = {
  ready: "pill pill-success",
  "company-only": "pill pill-amber",
  "no-key": "pill pill-danger",
};

export function ProvidersPanel() {
  const [view, setView] = useState<ProvidersView | null>(null);
  const [failure, setFailure] = useState<ProvidersFailure | null>(null);
  const [loading, setLoading] = useState(true);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const r = await api.providers();
      if (!alive.current) return;
      setView(summarizeProviders(r));
      setFailure(null);
    } catch (e: unknown) {
      if (!alive.current) return;
      const status = e instanceof ApiError ? e.status : null;
      const detail =
        e instanceof ApiError
          ? e.detail
          : e instanceof Error
            ? e.message
            : String(e);
      setFailure(providersFailure(status, detail));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, []);

  // The provider surface is read like the other panels read theirs:
  // once, then again on a timer. A key that is set while the panel is
  // open shows up without a page reload.
  useEffect(() => {
    alive.current = true;
    let timer: number | undefined;
    const tick = async () => {
      await load();
      if (!alive.current) return;
      timer = window.setTimeout(tick, POLL_MS);
    };
    tick();
    return () => {
      alive.current = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [load]);

  const rows = view?.rows ?? [];

  return (
    <section className="mt-6 rounded-2xl border border-[var(--border)] bg-card p-5">
      <div className="flex items-center gap-2 mb-2">
        <span className="text-base">&#128760;</span>
        <div className="font-medium">Providers</div>
        {loading ? (
          <span className="text-[10px] uppercase tracking-widest text-text-dim ml-auto">
            reading...
          </span>
        ) : view ? (
          <span className="text-[10px] uppercase tracking-widest text-text-dim ml-auto">
            {view.headline}
          </span>
        ) : null}
      </div>

      <p className="text-sm text-text-muted mb-3">
        Every provider needs its own key. A provider with no key cannot
        start a job, and from the outside it looks like a broken agent
        rather than a missing key.
      </p>

      {/* The read failed. Say so, say why, and never let it look like
          an empty surface. */}
      {failure && (
        <div className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 mb-3">
          <div className="text-[10px] uppercase tracking-widest text-danger">
            {failure.title}
          </div>
          <div className="text-[12px] text-danger mt-0.5 whitespace-pre-wrap break-words">
            {failure.message}
          </div>
          {view && (
            <div className="text-[11px] text-text-dim mt-1">
              What follows is the last successful read. It may be out of date.
            </div>
          )}
        </div>
      )}

      {/* No provider can run a job. This is the loud one. */}
      {view?.alarm && (
        <div className="rounded-lg border border-danger/50 bg-danger/10 px-3 py-2.5 mb-3">
          <div className="text-[11px] uppercase tracking-widest text-danger">
            {view.alarm.title}
          </div>
          <div className="text-[12px] text-danger mt-0.5 whitespace-pre-wrap break-words">
            {view.alarm.message}
          </div>
        </div>
      )}

      {/* The control plane's ready flag and its own list disagree. One
          of the two is stale, and the operator should know which
          numbers to trust less. */}
      {view?.disagreement && (
        <div className="rounded-lg border border-amber/30 bg-amber/10 px-3 py-2 mb-3 text-[12px] text-amber">
          The control plane&apos;s ready flag and its provider list disagree.
          The list below is what it published.
        </div>
      )}

      {loading && !view && !failure && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2 text-sm text-text-dim">
          Reading the provider surface...
        </div>
      )}

      {!loading && !view && !failure && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2">
          <div className="text-sm text-text-muted">
            The provider surface was not read
          </div>
          <div className="text-[11px] text-text-dim mt-1">
            The control plane answered without saying anything about its
            providers. That is unknown, not empty.
          </div>
        </div>
      )}

      {rows.length === 0 && view && !view.alarm && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2">
          <div className="text-sm text-text-muted">No providers published</div>
          <div className="text-[11px] text-text-dim mt-1">
            This control plane published no providers. That is not the same
            as every provider being ready.
          </div>
        </div>
      )}

      {rows.length > 0 && (
        <div className="space-y-2">
          {rows.map((r, i) => (
            <div
              key={`${r.provider}-${i}`}
              className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2"
            >
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-sm font-medium text-text">{r.provider}</span>
                <span className={STATUS_PILL[r.status] || "pill"}>{r.statusLabel}</span>
                <span
                  className={
                    r.platformKey ? "text-[11px] text-accent" : "text-[11px] text-text-dim"
                  }
                >
                  {r.keyLabel}
                </span>
              </div>

              <div className="text-[11px] text-text-dim mt-1">
                {r.companies === 1
                  ? "1 company uses it"
                  : `${r.companies} companies use it`}
                {" · "}
                {r.companiesWithKey === 1
                  ? "1 holds a key for it"
                  : `${r.companiesWithKey} hold a key for it`}
                {r.companyIds.length > 0 && (
                  <span title={r.companyIds.join(", ")}>
                    {" "}
                    ({r.companyIds.length === 1 ? "id" : "ids"}:{" "}
                    {r.companyIds[0]}
                    {r.companyIds.length > 1 ? ", ..." : ""})
                  </span>
                )}
              </div>

              {r.models.length > 0 ? (
                <div className="flex flex-wrap gap-1.5 mt-1.5">
                  {r.models.map((m) => (
                    <span
                      key={m.model_id}
                      className={
                        m.enabled
                          ? "px-2 py-1 rounded text-[10px] font-mono bg-card text-text-muted border border-[var(--border)]"
                          : "px-2 py-1 rounded text-[10px] font-mono bg-card text-text-dim border border-[var(--border)]"
                      }
                      title={
                        m.enabled
                          ? `${m.model_id}${m.capability ? ` (${m.capability})` : ""} - enabled`
                          : `${m.model_id}${m.capability ? ` (${m.capability})` : ""} - disabled`
                      }
                    >
                      {m.model_id}
                      {m.capability ? (
                        <span className="text-text-dim"> · {m.capability}</span>
                      ) : null}
                      {!m.enabled && <span className="text-amber"> · off</span>}
                    </span>
                  ))}
                </div>
              ) : (
                <div className="text-[11px] text-text-dim mt-1">
                  No model routes to this provider.
                </div>
              )}

              {/* The dangerous state, in words. */}
              {r.blocked && (
                <div className="mt-1.5 text-[11px] text-danger break-words">
                  {r.note}
                </div>
              )}
              {!r.blocked && r.status === "company-only" && (
                <div className="mt-1.5 text-[11px] text-amber break-words">{r.note}</div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
