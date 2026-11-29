/**
 * THE CONNECTIONS SURFACE.
 *
 * v2.2.158.
 *
 * The kernel reads its provider credentials from the ENVIRONMENT when
 * its process starts:
 *
 *   MINIMAX_API_KEY + MINIMAX_BASE_URL
 *   CUSTOM_API_KEY  + CUSTOM_BASE_URL
 *
 * Until now those came from the deployment's environment, so the only
 * way to change them was to edit a file outside the product and
 * recreate the stack. This panel is the editor: set a key, point a
 * connection somewhere else, switch one off, add an OpenAI-compatible
 * endpoint, remove one, and TEST it.
 *
 * Three things the panel is careful about:
 *
 *  * the KEY is write-only. It is typed into a password field, sent
 *    once, and dropped -- what the panel shows afterwards is the
 *    server's own hint, never the key;
 *  * a change applies on the NEXT company start, because the kernel
 *    reads its credentials when its process starts. The panel says so
 *    in words, because an operator who expects an edit to reach a
 *    running company is wrong;
 *  * a FAILED read is never drawn as an empty list. "The control
 *    plane did not answer" and "there are no connections" are
 *    different facts.
 *
 * The rules live in `lib/connections.ts`; this file only draws them
 * and sends the writes.
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { ConnectionKind } from "../lib/connections";
import {
  connectionFailure,
  connectionPatch,
  connectionTestVerdict,
  summarizeConnections,
  validateConnection,
} from "../lib/connections";
import type {
  ConnectionDraft,
  ConnectionView,
  ConnectionsFailure,
  ConnectionsView,
} from "../lib/connections";

/** How often the panel re-reads the connections surface. */
const POLL_MS = 5000;

/** The badge a connection is drawn with. */
const STATUS_PILL: Record<string, string> = {
  ready: "pill pill-success",
  "no-key": "pill pill-danger",
  disabled: "pill",
  incomplete: "pill pill-amber",
};

/** What a write said. Every write says something. */
interface Outcome {
  ok: boolean;
  text: string;
}

/** The editable fields of one connection. */
interface RowDraft {
  label: string;
  base_url: string;
  enabled: boolean;
  /** v2.2.355: the model this connection serves. */
  probe_model: string;
}

/** What a test of one connection said. */
interface TestOutcome {
  pending?: boolean;
  /** The transport worked: the provider accepted the request. */
  ok?: boolean;
  /** The provider actually said something. */
  answered?: boolean;
  status?: number | null;
  detail?: string;
  latency_ms?: number;
}

/** A new connection, before the server has seen it. */
interface NewConnection {
  provider: string;
  label: string;
  kind: ConnectionKind;
  base_url: string;
  key: string;
}

/** The empty form for a new connection. */
const EMPTY_NEW: NewConnection = {
  provider: "",
  label: "",
  kind: "openai_compatible",
  base_url: "",
  key: "",
};

/**
 * The server's own words, when it refused.
 *
 * The status travels with them: a 400 is a refusal of THIS request,
 * and the operator has to be able to tell it from a 500.
 */
function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    const detail = e.detail.trim();
    return detail ? `${e.status}: ${detail}` : e.message;
  }
  if (e instanceof Error) return e.message;
  return String(e);
}

export function ConnectionsPanel() {
  const [view, setView] = useState<ConnectionsView | null>(null);
  const [failure, setFailure] = useState<ConnectionsFailure | null>(null);
  const [loading, setLoading] = useState(true);
  /** The fields the operator is editing, per provider. */
  const [drafts, setDrafts] = useState<Record<string, RowDraft>>({});
  /**
   * Which drafts the operator has touched and not saved. A poll must
   * not throw that typing away, so the flag lives in a ref: it
   * decides whether a re-read overwrites a field, and it never draws
   * anything by itself.
   */
  const dirty = useRef<Record<string, boolean>>({});
  /** The key being typed, per provider. It is never stored anywhere else. */
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [outcomes, setOutcomes] = useState<Record<string, Outcome>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [tests, setTests] = useState<Record<string, TestOutcome>>({});
  const [adding, setAdding] = useState(false);
  const [newConn, setNewConn] = useState<NewConnection>(EMPTY_NEW);
  const [newErrors, setNewErrors] = useState<string[]>([]);
  const [newOutcome, setNewOutcome] = useState<Outcome | null>(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const r = await api.connections();
      if (!alive.current) return;
      const next = summarizeConnections(r);
      setView(next);
      setFailure(null);
      // The drafts follow the server, except where the operator has
      // typed something that has not been saved yet.
      setDrafts((prev) => {
        const out: Record<string, RowDraft> = { ...prev };
        for (const row of next.rows) {
          if (dirty.current[row.provider]) continue;
          out[row.provider] = {
            label: row.label,
            base_url: row.base_url,
            enabled: row.enabled,
            probe_model: row.probe_model,
          };
        }
        return out;
      });
    } catch (e: unknown) {
      if (!alive.current) return;
      const status = e instanceof ApiError ? e.status : null;
      const detail =
        e instanceof ApiError
          ? e.detail
          : e instanceof Error
            ? e.message
            : String(e);
      setFailure(connectionFailure(status, detail));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, []);

  // The connections surface is read like the other panels read theirs:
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
  const apply = view?.apply || "next company start";

  /** Say what a write did. */
  const mark = (provider: string, outcome: Outcome) =>
    setOutcomes((prev) => ({ ...prev, [provider]: outcome }));

  /** The operator typed something in one of the fields. */
  const edit = (provider: string, patch: Partial<RowDraft>) => {
    dirty.current[provider] = true;
    setDrafts((prev) => ({
      ...prev,
      [provider]: {
        label: prev[provider]?.label ?? "",
        base_url: prev[provider]?.base_url ?? "",
        enabled: prev[provider]?.enabled ?? true,
        probe_model: prev[provider]?.probe_model ?? "",
        ...patch,
      },
    }));
  };

  /** Save the label, the base url, the model and the enabled state. */
  const save = async (provider: string) => {
    const draft = drafts[provider];
    if (!draft) return;
    setBusy((prev) => ({ ...prev, [provider]: true }));
    try {
      await api.patchConnection(provider, connectionPatch(draft));
      dirty.current[provider] = false;
      mark(provider, { ok: true, text: `Saved. It applies on the ${apply}.` });
      await load();
    } catch (e: unknown) {
      mark(provider, { ok: false, text: describeError(e) });
    } finally {
      setBusy((prev) => ({ ...prev, [provider]: false }));
    }
  };

  /** Put a key in force. The key is write-only. */
  const saveKey = async (provider: string) => {
    const key = (keys[provider] || "").trim();
    if (!key) {
      mark(provider, { ok: false, text: "The key cannot be empty." });
      return;
    }
    setBusy((prev) => ({ ...prev, [provider]: true }));
    try {
      await api.setConnectionKey(provider, key);
      // The key is gone from the browser as soon as the server has it.
      // What the row shows from now on is the server's own hint.
      setKeys((prev) => {
        const next = { ...prev };
        delete next[provider];
        return next;
      });
      mark(provider, { ok: true, text: "Key saved. The server will not show it again." });
      await load();
    } catch (e: unknown) {
      mark(provider, { ok: false, text: describeError(e) });
    } finally {
      setBusy((prev) => ({ ...prev, [provider]: false }));
    }
  };

  /** Take the stored key away. */
  const clearKey = async (provider: string) => {
    if (
      !confirm(
        "Clear the stored key? The company falls back to the deployment's environment key, if there is one.",
      )
    )
      return;
    setBusy((prev) => ({ ...prev, [provider]: true }));
    try {
      await api.clearConnectionKey(provider);
      mark(provider, {
        ok: true,
        text: "Key cleared. The company falls back to the deployment's environment key, if there is one.",
      });
      await load();
    } catch (e: unknown) {
      mark(provider, { ok: false, text: describeError(e) });
    } finally {
      setBusy((prev) => ({ ...prev, [provider]: false }));
    }
  };

  /**
   * Ask the provider itself whether it answers.
   *
   * The answer the operator needs is the PROVIDER's own message -- a
   * 401 from the provider is not the same fact as a 401 from the
   * control plane, and the test button exists to tell them apart.
   */
  const test = async (provider: string) => {
    setTests((prev) => ({ ...prev, [provider]: { pending: true } }));
    try {
      const r = await api.testConnection(provider);
      setTests((prev) => ({
        ...prev,
        [provider]: {
          ok: r.ok,
          answered: r.answered,
          status: r.status,
          detail: r.detail,
          latency_ms: r.latency_ms,
        },
      }));
    } catch (e: unknown) {
      // The control plane did not answer the TEST itself. That is not
      // the provider's message, so it is said as what it is.
      setTests((prev) => ({
        ...prev,
        [provider]: {
          ok: false,
          answered: false,
          status: null,
          detail: describeError(e),
          latency_ms: 0,
        },
      }));
    }
  };

  /**
   * Remove a custom connection, or RESET a built-in one.
   *
   * A built-in is not removed: it is put back the way the product
   * ships it -- the key goes and the default base url comes back. The
   * button says which one it does.
   */
  const remove = async (row: ConnectionView) => {
    const ask = row.builtin
      ? `Reset ${row.provider} to its defaults? This clears the stored key and restores the default base url.`
      : `Remove the connection ${row.provider}?`;
    if (!confirm(ask)) return;
    setBusy((prev) => ({ ...prev, [row.provider]: true }));
    try {
      await api.deleteConnection(row.provider);
      dirty.current[row.provider] = false;
      setKeys((prev) => {
        const next = { ...prev };
        delete next[row.provider];
        return next;
      });
      mark(row.provider, {
        ok: true,
        text: row.builtin
          ? "Reset to defaults. The stored key is gone and the default base url is back."
          : "Removed.",
      });
      await load();
    } catch (e: unknown) {
      mark(row.provider, { ok: false, text: describeError(e) });
    } finally {
      setBusy((prev) => ({ ...prev, [row.provider]: false }));
    }
  };

  /** Add a connection. */
  const add = async () => {
    const draft: ConnectionDraft = {
      provider: newConn.provider.trim(),
      label: newConn.label.trim() || undefined,
      kind: newConn.kind,
      base_url: newConn.base_url.trim() || undefined,
      key: newConn.key.trim() || undefined,
      enabled: true,
    };
    const checked = validateConnection(draft);
    setNewErrors(checked.errors);
    if (!checked.ok) return;
    setBusy((prev) => ({ ...prev, __add__: true }));
    try {
      await api.createConnection(draft);
      setNewConn(EMPTY_NEW);
      setNewErrors([]);
      setNewOutcome({ ok: true, text: "Connection added. It applies on the next company start." });
      await load();
    } catch (e: unknown) {
      setNewOutcome({ ok: false, text: describeError(e) });
    } finally {
      setBusy((prev) => ({ ...prev, __add__: false }));
    }
  };

  return (
    <section className="mt-6 rounded-2xl border border-[var(--border)] bg-card p-5">
      <div className="flex items-center gap-2 mb-2">
        <span className="text-base">&#128279;</span>
        {/* v2.2.158: the dashboard ALREADY has a "Connections" page --
            the MCP servers and plugins a bot can call. This panel is the
            PROVIDER connections: the model endpoints and their keys. Two
            different things must not answer to one name, so this one
            says which it is. */}
        <div className="font-medium">Provider Connections</div>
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
        The kernel reads its provider credentials from the environment when it
        starts. Edit them here instead of editing a file outside the product
        and recreating the stack.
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

      {/* Nothing can run. This is the loud one. */}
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

      {/* When a change takes effect. An operator who expects an edit
          to reach a running company is wrong, so it is said plainly. */}
      {view && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2 mb-3 text-[11px] text-text-dim">
          {view.applyNote}
        </div>
      )}

      {loading && !view && !failure && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2 text-sm text-text-dim">
          Reading the connections surface...
        </div>
      )}

      {!loading && !view && !failure && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2">
          <div className="text-sm text-text-muted">
            The connections surface was not read
          </div>
          <div className="text-[11px] text-text-dim mt-1">
            The control plane answered without saying anything about its
            connections. That is unknown, not empty.
          </div>
        </div>
      )}

      {rows.length === 0 && view && !view.alarm && (
        <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2">
          <div className="text-sm text-text-muted">No provider connections published</div>
          <div className="text-[11px] text-text-dim mt-1">
            This control plane published no connections. That is not the same as
            every connection being ready.
          </div>
        </div>
      )}

      {rows.length > 0 && (
        <div className="space-y-2">
          {rows.map((row) => {
            const draft = drafts[row.provider] || {
              label: row.label,
              base_url: row.base_url,
              enabled: row.enabled,
              probe_model: row.probe_model,
            };
            const outcome = outcomes[row.provider];
            const testOutcome = tests[row.provider];
            const rowBusy = !!busy[row.provider];
            const noteClass =
              row.status === "no-key"
                ? "text-danger"
                : row.status === "incomplete"
                  ? "text-amber"
                  : "text-text-dim";
            return (
              <div
                key={row.provider}
                className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2"
              >
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-sm font-medium text-text">{row.label}</span>
                  <span className={STATUS_PILL[row.status] || "pill"}>{row.statusLabel}</span>
                  <span className="text-[11px] font-mono text-text-dim">{row.provider}</span>
                  <span className="text-[11px] text-text-dim">{row.kindLabel}</span>
                  {row.builtin && <span className="pill">built-in</span>}
                </div>

                <div className="text-[11px] text-text-dim mt-1 break-words">
                  {row.keyLabel}
                  {row.env_key ? ` · env ${row.env_key}` : ""}
                  {row.env_base_url ? ` · env ${row.env_base_url}` : ""}
                </div>

                {/* The label, the base url and the on/off switch. */}
                <div className="mt-2 space-y-1.5">
                  <label className="block text-[11px] text-text-muted">
                    Label
                    <input
                      value={draft.label}
                      onChange={(e) => edit(row.provider, { label: e.target.value })}
                      className="mt-0.5"
                    />
                  </label>
                  <label className="block text-[11px] text-text-muted">
                    Base url
                    <input
                      value={draft.base_url}
                      onChange={(e) => edit(row.provider, { base_url: e.target.value })}
                      placeholder="https://api.example.com/v1"
                      className="mt-0.5 font-mono"
                    />
                  </label>
                  {/* v2.2.355: the model this connection serves. The
                      local wire is the chain's fallback, and the kernel
                      asks it for the model the operator named here. */}
                  <label className="block text-[11px] text-text-muted">
                    Model
                    <input
                      value={draft.probe_model}
                      onChange={(e) => edit(row.provider, { probe_model: e.target.value })}
                      placeholder="the model this connection serves"
                      className="mt-0.5 font-mono"
                    />
                  </label>
                  <label className="flex items-center gap-2 text-[11px] text-text-muted cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.enabled}
                      onChange={(e) => edit(row.provider, { enabled: e.target.checked })}
                      className="accent-accent w-auto"
                    />
                    Enabled
                  </label>
                </div>

                {/* The key is write-only: typed here, sent once, dropped. */}
                <div className="mt-2 rounded-lg border border-[var(--border)] bg-card px-2.5 py-2">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-[11px] text-text-muted">Key</span>
                    <input
                      type="password"
                      value={keys[row.provider] || ""}
                      onChange={(e) =>
                        setKeys((prev) => ({ ...prev, [row.provider]: e.target.value }))
                      }
                      placeholder={row.key_present ? "replace the key" : "paste the key"}
                      autoComplete="off"
                      className="flex-1 min-w-[180px] font-mono"
                    />
                    <button
                      onClick={() => saveKey(row.provider)}
                      disabled={rowBusy || !(keys[row.provider] || "").trim()}
                      className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50"
                    >
                      Save key
                    </button>
                    {row.key_present && (
                      <button
                        onClick={() => clearKey(row.provider)}
                        disabled={rowBusy}
                        className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted text-xs hover:text-text disabled:opacity-50"
                      >
                        Clear key
                      </button>
                    )}
                  </div>
                  <div className="text-[11px] text-text-dim mt-1">
                    The key is write-only: it is sent once and never shown again.
                    Clearing it falls back to the deployment&apos;s environment key, if
                    there is one.
                  </div>
                </div>

                <div className="mt-2 flex items-center gap-2 flex-wrap">
                  <button
                    onClick={() => save(row.provider)}
                    disabled={rowBusy}
                    className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50"
                  >
                    Save
                  </button>
                  <button
                    onClick={() => test(row.provider)}
                    disabled={rowBusy}
                    className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted text-xs hover:text-text disabled:opacity-50"
                  >
                    Test
                  </button>
                  <button
                    onClick={() => remove(row)}
                    disabled={rowBusy}
                    className="px-3 py-1.5 rounded-md border border-danger/40 text-danger text-xs hover:bg-danger/10 disabled:opacity-50"
                  >
                    {row.builtin ? "Reset to defaults" : "Remove"}
                  </button>
                </div>

                {row.builtin ? (
                  <div className="text-[11px] text-text-dim mt-1">
                    This one ships with the product. Resetting it clears the stored
                    key and restores the default base url -- it is not removed.
                  </div>
                ) : null}

                {/* Every write says what it did. */}
                {outcome && (
                  <div
                    className={`mt-2 text-[11px] break-words ${
                      outcome.ok ? "text-accent" : "text-danger"
                    }`}
                  >
                    {outcome.ok ? "✓ " : ""}
                    {outcome.text}
                  </div>
                )}

                {/* What the provider said about itself. */}
                {testOutcome && (() => {
                  const verdict = connectionTestVerdict(testOutcome);
                  const tone =
                    verdict.tone === "pending"
                      ? "border-[var(--border)] bg-bg-elev text-text-muted"
                      : verdict.tone === "refused"
                        ? "border-danger/40 bg-danger/10 text-danger"
                        : verdict.tone === "empty"
                          ? "border-amber/40 bg-amber/10 text-amber"
                          : "border-accent/30 bg-accent-soft text-accent";
                  return (
                    <div
                      className={`mt-2 rounded-lg border px-2.5 py-2 text-[11px] ${tone}`}
                    >
                      <div className="font-medium">
                        {verdict.title}
                        {testOutcome.status != null ? ` · ${testOutcome.status}` : ""}
                        {testOutcome.latency_ms ? ` · ${testOutcome.latency_ms} ms` : ""}
                      </div>
                      {testOutcome.detail ? (
                        <div className="mt-0.5 whitespace-pre-wrap break-words">
                          {testOutcome.detail}
                        </div>
                      ) : null}
                    </div>
                  );
                })()}

                {/* What this means for a job. */}
                <div className={`mt-1.5 text-[11px] break-words ${noteClass}`}>{row.note}</div>
              </div>
            );
          })}
        </div>
      )}

      {/* Add a connection. */}
      <div className="mt-4">
        {!adding ? (
          <button
            onClick={() => {
              setAdding(true);
              setNewErrors([]);
              setNewOutcome(null);
            }}
            className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted text-xs hover:text-text"
          >
            Add a connection
          </button>
        ) : (
          <div className="rounded-lg border border-[var(--border)] bg-bg-elev px-3 py-2.5">
            <div className="text-[10px] uppercase tracking-widest text-text-muted mb-2">
              Add a connection
            </div>
            <div className="space-y-1.5">
              <input
                value={newConn.provider}
                onChange={(e) => setNewConn({ ...newConn, provider: e.target.value })}
                placeholder="name (lowercase, e.g. acme)"
                className="font-mono"
              />
              <input
                value={newConn.label}
                onChange={(e) => setNewConn({ ...newConn, label: e.target.value })}
                placeholder="label (optional)"
              />
              <select
                value={newConn.kind}
                onChange={(e) =>
                  setNewConn({ ...newConn, kind: e.target.value as ConnectionKind })
                }
              >
                <option value="openai_compatible">OpenAI-compatible</option>
                <option value="minimax">MiniMax</option>
              </select>
              <input
                value={newConn.base_url}
                onChange={(e) => setNewConn({ ...newConn, base_url: e.target.value })}
                placeholder="base url (e.g. https://api.example.com/v1)"
                className="font-mono"
              />
              <input
                type="password"
                value={newConn.key}
                onChange={(e) => setNewConn({ ...newConn, key: e.target.value })}
                placeholder="key (optional)"
                autoComplete="off"
                className="font-mono"
              />
            </div>

            {newErrors.length > 0 && (
              <ul className="mt-2 text-[11px] text-danger list-disc pl-4">
                {newErrors.map((e, i) => (
                  <li key={i}>{e}</li>
                ))}
              </ul>
            )}

            {newOutcome && (
              <div
                className={`mt-2 text-[11px] break-words ${
                  newOutcome.ok ? "text-accent" : "text-danger"
                }`}
              >
                {newOutcome.ok ? "✓ " : ""}
                {newOutcome.text}
              </div>
            )}

            <div className="mt-2 flex items-center gap-2">
              <button
                onClick={add}
                disabled={!!busy.__add__}
                className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50"
              >
                {busy.__add__ ? "Adding…" : "Add connection"}
              </button>
              <button
                onClick={() => {
                  setAdding(false);
                  setNewConn(EMPTY_NEW);
                  setNewErrors([]);
                  setNewOutcome(null);
                }}
                className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted text-xs hover:text-text"
              >
                Cancel
              </button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
