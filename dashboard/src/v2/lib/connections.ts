/**
 * THE CONNECTIONS SURFACE, as the operator has to edit it.
 *
 * v2.2.158.
 *
 * The kernel speaks exactly TWO provider shapes, and it reads their
 * credentials from the ENVIRONMENT when its process starts:
 *
 *   MINIMAX_API_KEY + MINIMAX_BASE_URL
 *   CUSTOM_API_KEY  + CUSTOM_BASE_URL
 *
 * Before this version those came from the deployment's environment, so
 * the only way to change them was to edit a file outside the product
 * and recreate the stack. The control plane now publishes them as
 * CONNECTIONS, and the operator can edit them from the dashboard.
 *
 * Three facts are the rules here, and the panel must not hide any of
 * them:
 *
 *  * a change applies on the NEXT company start. The kernel reads its
 *    credentials at process start, so an edit does not reach a company
 *    that is already running;
 *  * an ENABLED connection with no key in force is the dangerous
 *    state: a job routed to it cannot start at all, and from the
 *    outside it looks exactly like a broken agent;
 *  * the absence of an answer is never drawn as the absence of
 *    connections. "The control plane did not answer" and "there are no
 *    connections" are different facts, and only one of them is an
 *    emergency.
 *
 * This file holds the rules only -- no React -- so they can be tested
 * on their own. The WORDS are part of the rules for the same reason
 * they are in `lib/providers.ts`: two of them are easy to confuse and
 * only one of them is a fact.
 *
 * The wire shape lives in `api.ts` as `Connection` and
 * `ConnectionsPayload` (GET /api/v2/connections). This module reads
 * that payload DEFENSIVELY: a control plane that is one version behind
 * sends fewer fields, and a panel that crashes on a missing field is
 * worse than a panel that says what it knows.
 */
import type { Connection, ConnectionPatch } from "./api";

/** The shape of a provider the kernel can talk to. */
export type ConnectionKind = "minimax" | "openai_compatible";

/**
 * Where a connection's key comes from.
 *
 * "stored" is a key the operator typed into this panel. "environment"
 * is the deployment's own key, which the kernel reads when it starts.
 * "none" means there is no key at all.
 *
 * "unknown" is this module's own answer: the control plane did not
 * say where the key came from, and the panel says so rather than
 * guessing.
 */
export type ConnectionKeySource = "stored" | "environment" | "none" | "unknown";

/** How a connection stands, as far as the job is concerned. */
export type ConnectionStatus =
  /** Enabled, and a key is in force: a job can use this. */
  | "ready"
  /** Enabled, but no key is in force: a job routed here cannot start. */
  | "no-key"
  /** The operator switched it off. Not an error. */
  | "disabled"
  /** Enabled and keyed, but there is no base url to point at. */
  | "incomplete";

/** The whole surface, as the panel draws it. */
export interface ConnectionsView {
  /** Every connection, in the order the control plane sent them. */
  rows: ConnectionView[];
  /** How many connections the control plane published. */
  total: number;
  /** How many of them hold a key in force. */
  withKey: number;
  /**
   * At least one ENABLED connection has a key in force. This is what
   * the alarm is about: the key, not the completeness.
   */
  anyKeyInForce: boolean;
  /** How many connections could actually serve a job right now. */
  runnable: number;
  /** The quiet line under the heading. */
  headline: string;
  /** The loud banner, or null. */
  alarm: ConnectionsAlarm | null;
  /** The control plane's own words about WHEN a change takes effect. */
  apply: string;
  /** The plain sentence the panel draws about that. */
  applyNote: string;
}

/** One connection, as the panel draws it. */
export interface ConnectionView extends Omit<Connection, "key_source"> {
  /** Where the key comes from, read defensively. */
  key_source: ConnectionKeySource;
  /** The status the operator reads at a glance. */
  status: ConnectionStatus;
  /** The badge next to the name. */
  statusLabel: string;
  /** The key, in words. Never the key itself. */
  keyLabel: string;
  /** The provider shape, in words. */
  kindLabel: string;
  /** The one line that says what this means for a job. */
  note: string;
}

/** The loud banner. It is null when nothing is wrong. */
export interface ConnectionsAlarm {
  title: string;
  message: string;
}

/** A failure the operator has to be able to read. */
export interface ConnectionsFailure {
  title: string;
  message: string;
}

/** What the operator is typing, before the server has seen it. */
export interface ConnectionDraft {
  provider: string;
  label?: string;
  kind?: ConnectionKind;
  base_url?: string;
  key?: string;
  enabled?: boolean;
  probe_model?: string;
}

/** What the client-side rules say about a draft. */
export interface ConnectionValidation {
  ok: boolean;
  errors: string[];
}

/** Read any value as a plain object. */
function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

/** A whole number, or 0 when the field is missing or nonsense. */
function countOf(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

/** Read the key's source, defensively. */
function readKeySource(value: unknown): ConnectionKeySource {
  if (value === "stored" || value === "environment" || value === "none") return value;
  return "unknown";
}

/**
 * The name a connection may carry.
 *
 * The server is the authority on this; the rule is here so a bad name
 * is caught before it costs a round trip.
 */
export const CONNECTION_NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;

/**
 * The status of one connection.
 *
 * The order matters. DISABLED comes first because an operator who
 * switched something off did not break it. Then the missing key,
 * because that is the state a job dies in. Then the missing base url,
 * because there is nowhere to send the request.
 */
export function connectionStatus(
  enabled: boolean,
  keyPresent: boolean,
  baseUrl: string,
): ConnectionStatus {
  if (!enabled) return "disabled";
  if (!keyPresent) return "no-key";
  if (!baseUrl.trim()) return "incomplete";
  return "ready";
}

/**
 * The badge a connection is drawn with.
 *
 * Takes the status itself or anything that carries one, so the panel
 * and the tests can both ask for the label.
 */
export function connectionStatusLabel(
  c: ConnectionStatus | { status?: ConnectionStatus },
): string {
  const status = typeof c === "string" ? c : c?.status;
  if (status === "ready") return "ready";
  if (status === "no-key") return "no key";
  if (status === "disabled") return "disabled";
  if (status === "incomplete") return "no base url";
  return "unknown";
}

/** The provider shape, in words. */
function kindLabel(kind: ConnectionKind): string {
  return kind === "minimax" ? "MiniMax" : "OpenAI-compatible";
}

/**
 * What a TEST of one connection says, and how loudly.
 *
 * The test has TWO facts, and they are different facts:
 *
 *  * `ok` is the TRANSPORT -- the provider accepted the request.
 *  * `answered` is the OTHER fact -- the provider actually said
 *    something.
 *
 * A provider can accept a request and return NOTHING: the model spent
 * the whole output budget thinking and the answer was cut off before
 * it started (v2.2.157). The key works and the provider did not
 * answer, so the panel says THAT -- in amber, because it is not a
 * refusal and it is not a success either.
 *
 * The words live here, not in the component, for the same reason the
 * other words live here: two of them are easy to confuse and only one
 * of them is a fact.
 */
export interface ConnectionTestVerdict {
  /** The line the operator reads. */
  title: string;
  /** How the panel draws it. */
  tone: "pending" | "refused" | "empty" | "ok";
}

export function connectionTestVerdict(t: {
  pending?: boolean;
  ok?: boolean;
  answered?: boolean;
}): ConnectionTestVerdict {
  if (t.pending) return { title: "Testing…", tone: "pending" };
  if (!t.ok) return { title: "The provider refused", tone: "refused" };
  if (t.answered === false) {
    return {
      title: "The provider accepted it and answered NOTHING",
      tone: "empty",
    };
  }
  return { title: "The provider answered", tone: "ok" };
}

/** The key, in words. Never the key itself. */
function keyLabelFor(
  source: ConnectionKeySource,
  keyPresent: boolean,
  keyHint: string,
  envKey: string,
): string {
  if (source === "stored") {
    return keyHint ? `stored key (${keyHint})` : "stored key";
  }
  if (source === "environment") {
    return envKey ? `environment key (${envKey})` : "environment key";
  }
  if (source === "none" || !keyPresent) return "no key";
  return "key present, source unknown";
}

/** One connection, read defensively. */
export function connectionRow(raw: unknown): ConnectionView {
  const c = asRecord(raw);
  const provider =
    typeof c.provider === "string" && c.provider.trim()
      ? c.provider.trim()
      : "unknown connection";
  const label = typeof c.label === "string" && c.label.trim() ? c.label.trim() : provider;
  // A kind this version does not know is treated as an
  // OpenAI-compatible endpoint: that shape needs a base url, so
  // assuming it is the careful way to be wrong.
  const kind: ConnectionKind = c.kind === "minimax" ? "minimax" : "openai_compatible";
  const baseUrl = typeof c.base_url === "string" ? c.base_url.trim() : "";
  // A connection published without a flag is in use. The flag exists
  // to say "this one is switched off", not to say "this one is on".
  const enabled = c.enabled !== false;
  const source = readKeySource(c.key_source);
  // The boolean is the authority when the control plane sent one.
  // Otherwise the source says it: a key that came from somewhere is a
  // key in force.
  const keyPresent =
    typeof c.key_present === "boolean"
      ? c.key_present
      : source === "stored" || source === "environment";
  const keyHint = typeof c.key_hint === "string" ? c.key_hint : "";
  const envKey = typeof c.env_key === "string" ? c.env_key : "";
  const envBaseUrl = typeof c.env_base_url === "string" ? c.env_base_url : "";
  const probeModel = typeof c.probe_model === "string" ? c.probe_model : "";
  const builtin = c.builtin === true;
  const updatedAt = countOf(c.updated_at);
  const status = connectionStatus(enabled, keyPresent, baseUrl);

  let note: string;
  if (status === "ready") {
    note = "A key is in force, so a job can use this connection.";
  } else if (status === "no-key") {
    note = "No key is in force -- a job routed here cannot start.";
  } else if (status === "incomplete") {
    note = "There is no base url, so there is nowhere to send the request.";
  } else {
    note = "Switched off. Jobs do not use it.";
  }

  return {
    provider,
    label,
    kind,
    base_url: baseUrl,
    enabled,
    key_present: keyPresent,
    key_source: source,
    key_hint: keyHint,
    env_key: envKey,
    env_base_url: envBaseUrl,
    probe_model: probeModel,
    builtin,
    updated_at: updatedAt,
    status,
    statusLabel: connectionStatusLabel(status),
    keyLabel: keyLabelFor(source, keyPresent, keyHint, envKey),
    kindLabel: kindLabel(kind),
    note,
  };
}

/**
 * The connections surface, as the panel draws it.
 *
 * The server's ORDER is kept: the two built-ins come first, and the
 * operator knows which of their connections the product ships with.
 *
 * The ALARM is about the KEY. When no enabled connection has a key in
 * force, nothing can run, and the panel says so in words rather than
 * leaving the operator to work it out from a list of pills.
 */
export function summarizeConnections(payload: unknown): ConnectionsView {
  const body = asRecord(payload);
  const list = Array.isArray(body.connections) ? body.connections : [];
  const rows = list.map(connectionRow);
  const withKey = rows.filter((r) => r.key_present).length;
  const anyKeyInForce = rows.some((r) => r.enabled && r.key_present);
  const runnable = rows.filter((r) => r.status === "ready").length;

  let alarm: ConnectionsAlarm | null = null;
  if (!anyKeyInForce) {
    // The banner must not say something the list contradicts.
    let message: string;
    if (rows.length === 0) {
      message =
        "The control plane published no connections, so a job cannot be routed to a model.";
    } else if (rows.some((r) => r.enabled)) {
      message =
        "No enabled connection has a key in force, so a job dispatched now cannot start.";
    } else {
      message = "Every connection is switched off, so a job dispatched now cannot start.";
    }
    alarm = { title: "No connection can run a job", message };
  }

  const headline =
    rows.length === 0
      ? "no connections published"
      : `${rows.length} connection${rows.length === 1 ? "" : "s"} · ${withKey} with a key`;

  // The control plane says WHEN a change takes effect. The kernel
  // reads its credentials from the environment when its process
  // starts, so an edit does not reach a company that is already
  // running -- and saying so is the honest thing to do.
  const apply =
    typeof body.apply === "string" && body.apply.trim() ? body.apply.trim() : "next company start";
  const applyNote = `A change here applies on the ${apply}. The kernel reads its provider credentials from the environment when its process starts, so a company that is already running keeps the connection it started with.`;

  return {
    rows,
    total: rows.length,
    withKey,
    anyKeyInForce,
    runnable,
    headline,
    alarm,
    apply,
    applyNote,
  };
}

/**
 * What a failed read of the connections surface says.
 *
 * `status` is the HTTP status, or null when the request never reached
 * the control plane. Every branch says plainly that the surface is
 * UNKNOWN -- an unreadable surface is not an empty one.
 */
export function connectionFailure(
  status: number | null,
  detail?: string,
): ConnectionsFailure {
  if (status === 404) {
    return {
      title: "This control plane does not publish the connections surface",
      message:
        "GET /api/v2/connections answered 404. This deployment has no connections endpoint yet, so the connections are unknown -- it is not a list of zero connections.",
    };
  }
  if (status === 401) {
    return {
      title: "This API needs an API key",
      message:
        "The connections surface is behind the API key. The dashboard's own server sends the key from the secrets file, so a 401 here means that file has no AGENT_CORP_API_KEY, or the control plane is holding a different one.",
    };
  }
  if (status === null) {
    return {
      title: "The control plane did not answer",
      message:
        "The request for the connections surface never reached the control plane. The connections are unknown -- it is not a list of zero connections.",
    };
  }
  return {
    title: `The control plane answered ${status}`,
    message: detail && detail.trim() ? detail.trim() : "The connections surface could not be read.",
  };
}

/**
 * The body of a change to one existing connection.
 *
 * v2.2.355: the MODEL is one of the editable fields.
 *
 * The local wire is the fallback the chain walks on to, and the kernel
 * asks it for the model the operator NAMED -- so the operator has to
 * be able to name it from this panel, without an API call and without
 * a hand-edited file. A local server that is switched on and asked
 * for a model it does not serve is a dead link, and a dead link is
 * not a fallback.
 */
export function connectionPatch(
  draft: Omit<ConnectionDraft, "provider">,
): ConnectionPatch {
  return {
    label: (draft.label || "").trim(),
    base_url: (draft.base_url || "").trim(),
    enabled: draft.enabled !== false,
    probe_model: (draft.probe_model || "").trim(),
  };
}

/**
 * The client-side rules, mirroring the server's.
 *
 * The server is the authority: this only saves a pointless round trip
 * and gives the operator the reason before the request goes out.
 */
export function validateConnection(draft: ConnectionDraft): ConnectionValidation {
  const errors: string[] = [];
  const provider = (draft?.provider || "").trim();
  if (!provider) {
    errors.push("The connection needs a name.");
  } else if (!CONNECTION_NAME.test(provider)) {
    errors.push(
      "The name must start with a letter or a digit, and may hold lowercase letters, digits, dashes and underscores (up to 64 characters).",
    );
  }

  // An enabled connection that points nowhere cannot serve a job. The
  // MiniMax connection is the exception: it has a default base url in
  // the environment, so it can be left blank.
  const enabled = draft?.enabled !== false;
  const kind: ConnectionKind = draft?.kind === "minimax" ? "minimax" : "openai_compatible";
  const baseUrl = (draft?.base_url || "").trim();
  if (enabled && kind !== "minimax" && !baseUrl) {
    errors.push("An enabled connection needs a base url -- there would be nowhere to send the request.");
  }

  // A key that was typed but is empty is a refusal, not an omission.
  if (draft?.key !== undefined && draft?.key !== null && !draft.key.trim()) {
    errors.push("The key cannot be empty.");
  }

  return { ok: errors.length === 0, errors };
}
