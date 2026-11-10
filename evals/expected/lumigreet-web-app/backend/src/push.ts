/**
 * LumiGreet — Web Push delivery.
 *
 * Owns exactly one thing: turning a daily prompt into a Web Push message and
 * handing it to the browser push services (FCM / Mozilla / Apple) through
 * `web-push`.
 *
 * Design rules that this module keeps:
 *   * Push is optional. When VAPID keys are missing the API still runs and the
 *     daily prompt is simply delivered in-app; `isPushConfigured()` is the
 *     single source of truth for that decision.
 *   * Exactly ONE push per circle per day. The de-duplication lives in the
 *     database (a unique key on the send log), not in this module. This module
 *     only knows how to deliver and how to report a dead subscription.
 *   * A subscription that the push service reports as 404/410 is dead: the
 *     caller is expected to delete the row so we never retry a tombstone.
 *   * Nothing user-identifying is logged: only the endpoint host and a status.
 *
 * The module is deliberately free of database and HTTP imports so it can be
 * unit-tested without a server and reused by both the worker and the API.
 */
import webpush from 'web-push';

/* -------------------------------------------------------------------------- */
/* Types                                                                       */
/* -------------------------------------------------------------------------- */

/** VAPID material. Structurally compatible with `AppConfig`. */
export interface PushConfig {
  vapidPublicKey: string;
  vapidPrivateKey: string;
  vapidSubject: string;
}

/** One row of the push subscription table (shape is a subset on purpose). */
export interface PushSubscription {
  /** Stable id of the subscription row (used for logging / de-duplication). */
  id?: string;
  /** Owning user, when known. */
  userId?: string;
  /** Push service endpoint (https://fcm.googleapis.com/...). */
  endpoint: string;
  /** Client public key (base64url). */
  p256dh: string;
  /** Client auth secret (base64url). */
  auth: string;
}

/** The message body of a push notification. */
export interface PushMessage {
  title: string;
  body: string;
  /** Deep link the notification opens. */
  url?: string;
  /** Notification tag — used to collapse duplicates on the device. */
  tag?: string;
}

/**
 * Result of a single delivery attempt.
 *   sent   — accepted by the push service
 *   gone   — the subscription is dead (404/410): delete it
 *   failed — transient error (429, 5xx, network): keep it, retry later
 *   skipped — push is not configured, nothing was attempted
 */
export type PushOutcome = 'sent' | 'gone' | 'failed' | 'skipped';

export interface DeliveryReport {
  sent: number;
  gone: number;
  failed: number;
  skipped: number;
}

/* -------------------------------------------------------------------------- */
/* Configuration                                                               */
/* -------------------------------------------------------------------------- */

let vapidAppliedFor: string | null = null;

/** True when VAPID keys are present and push can be delivered. */
export function isPushConfigured(config: Pick<PushConfig, 'vapidPublicKey' | 'vapidPrivateKey'>): boolean {
  return Boolean(config.vapidPublicKey && config.vapidPrivateKey && config.vapidPublicKey.trim() !== '' && config.vapidPrivateKey.trim() !== '');
}

/**
 * Registers the VAPID identity with `web-push`. Idempotent: the details are
 * only (re)applied when the key material actually changed.
 */
export function configurePush(config: PushConfig): void {
  if (!isPushConfigured(config)) {
    vapidAppliedFor = null;
    return;
  }
  const fingerprint = `${config.vapidPublicKey}:${config.vapidSubject}`;
  if (vapidAppliedFor !== fingerprint) {
    webpush.setVapidDetails(config.vapidSubject, config.vapidPublicKey, config.vapidPrivateKey);
    vapidAppliedFor = fingerprint;
  }
}

/** Test seam: forget the cached VAPID registration. */
export function resetPushConfiguration(): void {
  vapidAppliedFor = null;
}

/* -------------------------------------------------------------------------- */
/* Delivery                                                                    */
/* -------------------------------------------------------------------------- */

/** Serialises a message into the JSON payload browsers expect. */
export function encodePayload(message: PushMessage): string {
  const payload: Record<string, unknown> = {
    title: message.title,
    body: message.body,
  };
  if (message.url) payload.url = message.url;
  if (message.tag) payload.tag = message.tag;
  return JSON.stringify(payload);
}

/** Only the host of the endpoint — never the whole subscription URL. */
function endpointHost(endpoint: string): string {
  try {
    return new URL(endpoint).host;
  } catch {
    return 'unknown';
  }
}

/** True when the error reported by `web-push` means "subscription is dead". */
export function isGoneError(error: unknown): boolean {
  const status = (error as { statusCode?: number } | null)?.statusCode;
  return status === 404 || status === 410;
}

/**
 * Delivers one push to one subscription.
 * Never throws: transport failures are reported as an outcome.
 */
export async function deliver(
  config: PushConfig,
  subscription: PushSubscription,
  message: PushMessage,
): Promise<PushOutcome> {
  if (!isPushConfigured(config)) return 'skipped';

  configurePush(config);

  const payload = encodePayload(message);
  const target = {
    endpoint: subscription.endpoint,
    keys: {
      p256dh: subscription.p256dh,
      auth: subscription.auth,
    },
  };

  try {
    const result = await webpush.sendNotification(target, payload, {
      TTL: 60 * 60 * 12,
      urgency: 'normal',
    });
    const status = (result as { statusCode?: number }).statusCode;
    if (status && status >= 400) {
      if (status === 404 || status === 410) return 'gone';
      return 'failed';
    }
    return 'sent';
  } catch (error) {
    if (isGoneError(error)) return 'gone';
    const status = (error as { statusCode?: number } | null)?.statusCode;
    // 429 (too many requests) and 5xx are transient — the caller retries.
    if (status && status >= 500) return 'failed';
    if (status === 429) return 'failed';
    // Unknown failure: keep the subscription but report the failure.
    return 'failed';
  }
}

/**
 * Delivers a message to many subscriptions.
 * Returns the tally plus the endpoints that turned out to be dead so the
 * caller can delete them in one go.
 */
export async function deliverMany(
  config: PushConfig,
  subscriptions: readonly PushSubscription[],
  message: PushMessage,
): Promise<{ report: DeliveryReport; dead: PushSubscription[] }> {
  const report: DeliveryReport = { sent: 0, gone: 0, failed: 0, skipped: 0 };
  const dead: PushSubscription[] = [];

  if (!isPushConfigured(config)) {
    report.skipped = subscriptions.length;
    return { report, dead };
  }

  for (const subscription of subscriptions) {
    const outcome = await deliver(config, subscription, message);
    report[outcome] += 1;
    if (outcome === 'gone') dead.push(subscription);
  }

  return { report, dead };
}

/**
 * Builds the message of the single daily push.
 * The body never contains the content of a post — only the shared prompt.
 */
export function dailyMessage(params: { circleName: string; prompt: string; url?: string }): PushMessage {
  return {
    title: params.circleName,
    body: params.prompt,
    url: params.url,
    tag: 'lumigreet-daily',
  };
}

/**
 * Convenience wrapper used by the worker: delivers to one subscription and
 * reports the endpoint host on failure. Used by the unit tests.
 */
export async function deliverToSubscription(
  config: PushConfig,
  subscription: PushSubscription,
  message: PushMessage,
): Promise<{ outcome: PushOutcome; host: string }> {
  const outcome = await deliver(config, subscription, message);
  return { outcome, host: endpointHost(subscription.endpoint) };
}
