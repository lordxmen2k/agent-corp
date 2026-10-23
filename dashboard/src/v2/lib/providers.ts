/**
 * THE PROVIDER SURFACE, as the operator has to see it.
 *
 * agent-corp routes a job to a provider by model id -- MiniMax,
 * OpenAI, Anthropic, Google, or an OpenAI-compatible endpoint -- and
 * every provider needs its own key. A provider with no key is not a
 * slow agent: it is a job that cannot start at all, and from the
 * outside it looks exactly like a broken agent.
 *
 * So the operator has to see the whole surface at a glance: which
 * providers are live, which models are in use, and which companies
 * hold a key for what.
 *
 * This file holds the rules only -- no React -- so they can be tested
 * on their own. The WORDS are part of the rules, because two of them
 * are easy to confuse and only one of them is a fact:
 *
 *  * "no provider has a key"  -- a fact the control plane published;
 *  * "the control plane did not answer" -- the absence of a fact.
 *
 * The second must never be drawn as the first. A panel that shows
 * "0 providers" when the server was unreachable is lying about the
 * deployment, and an operator who trusts it will dispatch a job that
 * cannot run.
 *
 * The wire shape lives in `api.ts` as `ProvidersPayload`
 * (GET /api/v2/providers). This module reads the payload DEFENSIVELY:
 * a control plane that is one version behind sends fewer fields, and a
 * panel that crashes on a missing field is worse than a panel that
 * says what it knows.
 */

/** How a provider stands, as far as keys go. */
export type ProviderStatus =
  /** The platform key is present: every company can route to it. */
  | "ready"
  /** No platform key, but some companies hold one. */
  | "company-only"
  /** Nobody has a key. A job routed here cannot start. */
  | "no-key";

/** One model that routes to a provider. */
export interface ProviderModelView {
  model_id: string;
  capability: string;
  enabled: boolean;
}

/** One provider, as the panel draws it. */
export interface ProviderView {
  /** The provider's name, as the control plane spells it. */
  provider: string;
  /** The platform-level key exists for this provider. */
  platformKey: boolean;
  /** How many companies route to this provider. */
  companies: number;
  /** How many companies hold a key for this provider. */
  companiesWithKey: number;
  /** Which companies hold a key (the operator can inspect them). */
  companyIds: string[];
  /** The models that route to this provider. */
  models: ProviderModelView[];
  /** How many of those models are enabled. */
  enabledModels: number;
  /** A key exists somewhere: the platform's, or a company's. */
  hasKey: boolean;
  /** THE DANGEROUS STATE: nobody has a key for this provider. */
  blocked: boolean;
  status: ProviderStatus;
  /** The badge next to the name. */
  statusLabel: string;
  /** The platform key, in words. */
  keyLabel: string;
  /** The one line that says what this means for a job. */
  note: string;
}

/** The loud banner. It is null when nothing is wrong. */
export interface ProvidersAlarm {
  title: string;
  message: string;
}

/** The whole surface, as the panel draws it. */
export interface ProvidersView {
  /** At least one provider can serve a job. */
  anyReady: boolean;
  /** How many providers have a key somewhere. */
  withKey: number;
  /** How many providers the control plane published. */
  total: number;
  rows: ProviderView[];
  /** The quiet line under the heading. */
  headline: string;
  /** The loud banner, or null. */
  alarm: ProvidersAlarm | null;
  /**
   * The control plane's ready flag and its own provider list disagree.
   * That is worth saying out loud: one of the two is stale.
   */
  disagreement: boolean;
}

/** A failure the operator has to be able to read. */
export interface ProvidersFailure {
  title: string;
  message: string;
}

/** Read any value as a plain object. */
function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object"
    ? (value as Record<string, unknown>)
    : {};
}

/** A whole number, or 0 when the field is missing or nonsense. */
function countOf(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

/** The models of a provider, read defensively. */
export function providerModels(raw: unknown): ProviderModelView[] {
  if (!Array.isArray(raw)) return [];
  const out: ProviderModelView[] = [];
  for (const entry of raw) {
    const m = asRecord(entry);
    const id = typeof m.model_id === "string" ? m.model_id.trim() : "";
    if (!id) continue;
    out.push({
      model_id: id,
      capability: typeof m.capability === "string" ? m.capability : "",
      // A model that is published without a flag is in use. The flag
      // exists to say "this one is switched off", not to say "this one
      // is on".
      enabled: m.enabled !== false,
    });
  }
  return out;
}

/** One provider, read defensively. */
export function providerRow(raw: unknown): ProviderView {
  const p = asRecord(raw);
  const provider =
    typeof p.provider === "string" && p.provider.trim()
      ? p.provider.trim()
      : "unknown provider";
  const platformKey = p.platform_key === true;
  const companies = countOf(p.companies);
  const companyIds = Array.isArray(p.companies_with_key)
    ? p.companies_with_key
        .filter((c): c is string => typeof c === "string" && c.trim().length > 0)
        .map((c) => c.trim())
    : [];
  const companiesWithKey = companyIds.length;
  const models = providerModels(p.models);
  const enabledModels = models.filter((m) => m.enabled).length;
  const hasKey = platformKey || companiesWithKey > 0;
  const status: ProviderStatus = !hasKey
    ? "no-key"
    : platformKey
      ? "ready"
      : "company-only";

  const statusLabel =
    status === "ready" ? "ready" : status === "company-only" ? "company keys" : "no key";
  const keyLabel = platformKey ? "platform key present" : "no platform key";

  let note: string;
  if (status === "ready") {
    note = "The platform key is present, so every company can route to this provider.";
  } else if (status === "company-only") {
    const who =
      companiesWithKey === 1
        ? "1 company holds a key for it"
        : `${companiesWithKey} companies hold a key for it`;
    note = `No platform key, so only the ${who}. Every other company is blocked on this provider.`;
  } else {
    note = "No key anywhere -- a job routed to this provider cannot start.";
  }

  return {
    provider,
    platformKey,
    companies,
    companiesWithKey,
    companyIds,
    models,
    enabledModels,
    hasKey,
    blocked: status === "no-key",
    status,
    statusLabel,
    keyLabel,
    note,
  };
}

/**
 * The provider surface, as the panel draws it.
 *
 * The payload is read defensively: a missing `providers` list is an
 * empty list, a missing `companies` count is zero, and a missing
 * `platform_key` is NOT a key. The panel must never invent a provider
 * and must never hide a missing key.
 */
export function summarizeProviders(payload: unknown): ProvidersView {
  const body = asRecord(payload);
  const list = Array.isArray(body.providers) ? body.providers : [];
  const rows = list.map(providerRow);
  const withKey = rows.filter((r) => r.hasKey).length;
  const derivedReady = withKey > 0;

  // The control plane's own word wins when it sent one. When it did
  // not, the list is the only evidence there is.
  const serverFlag =
    typeof body.any_provider_ready === "boolean"
      ? (body.any_provider_ready as boolean)
      : null;
  const anyReady = serverFlag === null ? derivedReady : serverFlag;

  let alarm: ProvidersAlarm | null = null;
  if (!anyReady) {
    // The banner must not say something the list contradicts. If a
    // provider does hold a key and the control plane still says
    // nothing is ready, the banner says THAT.
    let message: string;
    if (rows.length === 0) {
      message =
        "The control plane published no providers, so a job cannot be routed to a model.";
    } else if (withKey === 0) {
      message =
        "The control plane reports that no provider is ready. Every provider is missing a key, so a job dispatched now cannot start.";
    } else {
      message = `The control plane reports that no provider is ready, even though ${withKey} of them hold a key. A job dispatched now cannot start.`;
    }
    alarm = { title: "No provider can run a job", message };
  }

  const headline =
    rows.length === 0
      ? "no providers published"
      : `${rows.length} provider${rows.length === 1 ? "" : "s"} · ${withKey} with a key`;

  return {
    anyReady,
    withKey,
    total: rows.length,
    rows,
    headline,
    alarm,
    disagreement: serverFlag !== null && serverFlag !== derivedReady,
  };
}

/**
 * What a failed read of the provider surface says.
 *
 * `status` is the HTTP status, or null when the request never reached
 * the control plane. Every branch says plainly that the surface is
 * UNKNOWN -- an unreadable surface is not an empty one.
 */
export function providersFailure(
  status: number | null,
  detail?: string,
): ProvidersFailure {
  if (status === 404) {
    return {
      title: "This control plane does not publish the provider surface",
      message:
        "GET /api/v2/providers answered 404. This deployment has no provider endpoint yet, so the provider list is unknown -- it is not a list of zero providers.",
    };
  }
  if (status === 401) {
    return {
      title: "This API needs an API key",
      message:
        "The provider surface is behind the API key. The dashboard's own server sends the key from the secrets file, so a 401 here means that file has no AGENT_CORP_API_KEY, or the control plane is holding a different one.",
    };
  }
  if (status === null) {
    return {
      title: "The control plane did not answer",
      message:
        "The request for the provider surface never reached the control plane. The provider list is unknown -- it is not a list of zero providers.",
    };
  }
  return {
    title: `The control plane answered ${status}`,
    message: detail && detail.trim() ? detail.trim() : "The provider surface could not be read.",
  };
}
