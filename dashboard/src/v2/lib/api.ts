// API client for the v2 Bot-first surface (v2.0).
// Endpoints mounted by the control plane under /api/v2/.

// TYPE ONLY, and deliberately so: this import is erased at compile
// time, so the api client stays a module with no runtime dependency of
// its own. (A value import would leave Node unable to resolve it when
// this file is loaded directly.)
import type { DeliverableSpec } from "./contract";

export type ThinkingMode = "auto" | "always" | "off";
// v2.2.396. WHAT THE SERVER ACTUALLY SENDS. The declared union used to
// be `chief_of_staff | worker` and `starting | running | paused | error |
// superseded`; the deployed product sends `kind: "builder"` and
// `status: "active"` / `"deleted"` as well (captured 2026-12-30). A
// union that omits a value the server sends makes the comparison
// `bot.status === "active"` a compile error, so the lie blocks the very
// code that would handle the real payload.
export type BotKind = "chief_of_staff" | "worker" | "builder";
export type BotStatus = "starting" | "running" | "paused" | "error" | "superseded" | "active" | "deleted";
export type ThreadKind = "user_prompt" | "routine_run" | "webhook";
// "parked" is NOT "awaiting_user": the provider is out of plan quota
// and the kernel resumes the job by itself when the window resets.
// The customer has nothing to answer, so the dashboard never offers
// them a Release button for it.
export type ThreadState = "open" | "awaiting_user" | "awaiting_bot" | "parked" | "done" | "abandoned";
export type RoutineSchedule = "cron" | "interval";
export type PluginKind = "internal" | "mcp";
export type Capability = "reasoning" | "image" | "video" | "tts" | "asr" | "music" | "voice" | "tool";

// v2.2.371. THE COMPANY. A job is done BY a company, and the customer
// chooses which one -- so the dashboard has to know them by name.
export interface Company {
  id: string;
  name: string;
  tagline: string;
  type: string;
  status: string;
  never_decline?: boolean;
  created_at: number;
  updated_at: number;
  container_port: number;
  base_url?: string;
}

export interface Bot {
  id: string;
  owner_user_id: string;
  kind: BotKind;
  name: string;
  tagline: string;
  sector: string;
  status: BotStatus;
  enabled: boolean;
  activated_at: number | null;
  base_url: string;
  container_id: string | null;
  container_port: number;
  last_heartbeat_at: number | null;
  system_prompt: string | null;
  model_chain: { model_id: string; prefer?: ThinkingMode; max_thinking_tokens?: number }[];
  thinking_mode_override: ThinkingMode;
  capabilities: string[];
  /**
   * A LIST on eleven of the twelve Bots the deployed product sends, and
   * a STRING on the twelfth ("Never fabricate a claim."). Read it with
   * one reader; calling `.join()` or `.map()` on it directly throws for
   * the Bot that sends a string.
   */
  guardrails: string[] | string;
  persona: string;
  max_cost_usd_per_run: number | null;
  credit?: { starting_balance: number; current_balance: number; total_spent: number; thinking_tokens_used: number };
  created_at: number;
  updated_at: number;
}

/**
 * One row of `GET /api/v2/bots/active` -- what the control plane sends,
 * which is NOT a Bot record. Read the note on `activeBots` below.
 */
export interface BotActivity {
  id: string;
  name: string;
  kind: BotKind;
  enabled: boolean;
  status: BotStatus;
  /** An event within the window the server was asked about. */
  active: boolean;
  last_event: string | null;
  last_event_at: number;
  last_heartbeat_at: number | null;
}

export interface Thread {
  id: string;
  owner_user_id: string;
  parent_thread_id: string | null;
  title: string;
  brief: string;
  kind: ThreadKind;
  routine_id: string | null;
  skill_id: string | null;
  assigned_bots: string[];
  state: ThreadState;
  workspace_path: string;
  thinking_mode_override: ThinkingMode | "inherit_from_bot";
  // v2.2.276. The QUALITY BAR: the score the work has to reach.
  //
  // `quality_bar` is the bar AS THE CUSTOMER CHOSE it -- null when
  // they chose none, because "no bar" and "a bar of 0.90" are not
  // the same fact -- and `effective_quality_bar` is the bar IN
  // FORCE: the one they set, or 0.90 when they set none.
  //
  // The SCORE response carries the bar in force as `quality_bar`,
  // and that is what the score panel reads.
  quality_bar?: number | null;
  effective_quality_bar?: number;
  created_at: number;
  updated_at: number;
  // Pinned jobs stay at the top of the job list however old they are.
  pinned?: boolean;
  // Live status (when fetched via /live)
  live?: {
    legacy_job_id?: string | null;
    state?: string;
    latest_message?: any;
    events?: any[];
  };
}

/** One agent on a job, as reported by the legacy runtime. */
export interface ActivityAgent {
  role: string;
  base_role: string;
  /** idle | working | active | done | blocked */
  state: string;
  last_at: number;
  subtask_state: string;
  subtask_id: string;
  final: boolean;
  revision_count: number;
  output_path: string;
}

/** One message in the inter-agent conversation. */
export interface ActivityMessage {
  id: string;
  at: number;
  from: string;
  to: string;
  kind: string;
  summary: string;
  /**
   * v2.2.168. The WHOLE of what was said.
   *
   * `summary` is the first line, cut at 160 characters -- right for a
   * one-line feed, useless for a conversation a person has to read.
   * The full text comes with it, and `text_truncated` says when even
   * that was too long.
   */
  text?: string;
  text_truncated?: boolean;
}

/**
 * v2.2.168. One row of the DETAILED LOG: every message on the bus,
 * including the telemetry the conversation leaves out.
 */
export interface ActivityLogRow {
  id: string;
  at: number;
  from: string;
  to: string;
  kind: string;
  summary: string;
  tool?: string;
  action?: string;
  args?: string;
}

export interface ThreadActivity {
  thread_id: string;
  title: string;
  legacy_company_id: string;
  legacy_task_id: string;
  task_state: string | null;
  thread_state: string;
  agents: ActivityAgent[];
  messages: ActivityMessage[];
  /** v2.2.168. The DETAILED LOG. */
  log?: ActivityLogRow[];
  subtasks: any[];
  scanned: number;
  matched: number;
  truncated: boolean;
  /** v2.2.168. True when the conversation was cut at its limit. */
  conversation_truncated?: boolean;
  conversation_limit?: number;
  log_limit?: number;
  /**
   * v2.2.275. False when the conversation could not be read IN FULL.
   *
   * The company's message log is rotated, so an old job's
   * conversation is gone -- the conversation WAS there, the product
   * just cannot show it any more.
   */
  conversation_available?: boolean;
  /**
   * v2.2.275. The server's own words about what is missing.
   *
   * e.g. "This job's conversation is older than the message log the
   * product keeps. The work is still here." When this is present the
   * panel says THIS instead of claiming nothing was ever said.
   */
  note?: string;
  /** The text an agent is writing right now, and who is writing it. */
  stream?: ActivityStream | null;
}

/** The text an agent is writing right now. */
export interface ActivityStream {
  role: string;
  text: string;
  model: string;
  at: number;
  /** True while the answer is still being written. */
  partial: boolean;
}

/** One traced call: a model call, or a tool call. */
export interface TraceSpan {
  id: string;
  /** "model_call" | "tool_call" | "turn" */
  kind: string;
  role: string;
  task_id: string;
  company_id: string;
  model: string;
  /** The tool's name, for a tool call. */
  name: string;
  input_tokens: number;
  output_tokens: number;
  started_at: number;
  duration_ms: number;
  failed: boolean;
  error: string;
  attributes?: Record<string, any>;
}

export interface ThreadTrace {
  thread_id: string;
  legacy_company_id: string;
  legacy_task_id: string;
  /** Oldest first. */
  spans: TraceSpan[];
  /** The spans whose job is not known yet. */
  unattributed_spans?: TraceSpan[];
}

export interface ThreadPage {
  threads: Thread[];
  total: number;
  limit: number;
  offset: number;
}

// v2.2.78: the CHANGES area of a finished job.
export interface ChangeRequest {
  id: string;
  task_id: string;
  kind: "change" | "question";
  text: string;
  requested_by: string;
  created_at: number;
  status: "open" | "working" | "done" | "declined";
  version: number;
  subtask_id?: string;
  answer?: string;
  notes?: string;
  target?: string;
}

export interface DeliverableVersion {
  version: number;
  snapshot: string;
  live: boolean;
  /** v2.2.88: `workspace_path` is the path the deliverable endpoint
   *  serves. The dashboard uses it instead of knowing the on-disk
   *  layout -- a layout is not a contract. */
  files: { path: string; bytes: number; workspace_path?: string }[];
}

/** The CHANGES area of one job: the requests and the versions. */
export interface ThreadChanges {
  changes: ChangeRequest[];
  versions: DeliverableVersion[];
  /** Set by the control plane when this thread has no job to change. */
  note?: string;
  /** The job the versions belong to (the kernel's task id). */
  task_id?: string;
}

// The quality score of a job.
export interface ScoreCriterion {
  name: string;
  score: number;
  max: number;
}

export interface ThreadScore {
  /** null when the job has not been scored. */
  score: number | null;
  max_score: number;
  band: string;
  criteria: ScoreCriterion[];
  /**
   * false means "not scored yet". It NEVER means a score of zero: a
   * job nobody has looked at is not a bad job, it is an unscored one.
   */
  scored: boolean;
  /**
   * v2.2.276. The QUALITY BAR: the score the work has to reach.
   *
   * The bar the customer set when the job was opened, or 0.90 when
   * they set none. It is the number the score is READ AGAINST, so a
   * finished job reads "0.60 / 0.90" and not "0.60 / 1.00".
   */
  quality_bar?: number;
  /**
   * v2.2.276. Whether the work met the bar.
   *
   * null when the job has not been scored yet -- an unscored job has
   * not met the bar and has not missed it either.
   */
  meets_bar?: boolean | null;
}

// The REVIEWER'S VERDICTS on each file of a job, and the notes that
// explain them.
//
// The customer asked: "do rejections come with explanations so they can
// be fixed?" These types are that answer, on the job.
export interface ReviewFile {
  /** The file the verdict is about. */
  file: string;
  /**
   * passed | rejected | under review | being written | replaced.
   *
   * These are the customer's words, not the kernel's states.
   */
  verdict: string;
  /** The kernel's own state for the piece that owns the file. */
  state: string;
  /** The agent that wrote it. */
  role: string;
  /** How many times the file was sent back for rework. */
  revisions: number;
  /**
   * The reviewer's notes, in the reviewer's own words.
   *
   * Empty when the reviewer left none -- and `has_notes` then says so,
   * because "no notes" and "no verdict" are different facts.
   */
  notes: string;
  /** False when the file was rejected without any notes. */
  has_notes: boolean;
  /** When the verdict was written, as a unix timestamp. */
  updated_at: number;
}

export interface ThreadReviews {
  thread_id: string;
  /** The kernel's task id for this job, when there is one. */
  legacy_job_id: string;
  files: ReviewFile[];
  /** How many files the reviewer accepted. */
  passed: number;
  /** How many files the reviewer rejected. */
  rejected: number;
  /** How many files are still open. */
  open: number;
  /** Why there is nothing to show, when there is nothing to show. */
  note?: string;
}

/** Whether the control plane's API is behind a key. */
export interface AuthKeyStatus {
  /** The configured key, or "" when the API is open. */
  key: string;
  auth_required: boolean;
}

// The PROVIDER SURFACE of a control plane.
//
// agent-corp routes a job to a provider by model id, and every
// provider needs its own key. A provider with no key produces a job
// that fails in a way that looks like a broken agent, so the operator
// has to be able to see which providers are live, which models are in
// use, and which companies hold a key for what.
export interface ProviderModel {
  model_id: string;
  capability?: string;
  enabled?: boolean;
}

export interface ProviderSurface {
  /** The provider's name: minimax, openai, anthropic, google, … */
  provider: string;
  /** The platform-level key for this provider is present. */
  platform_key: boolean;
  /** How many companies route to this provider. */
  companies: number;
  /** The models that route to this provider. */
  models: ProviderModel[];
  /** The companies that hold a key for this provider. */
  companies_with_key: string[];
}

export interface ProvidersPayload {
  providers: ProviderSurface[];
  /**
   * False when NO provider can run a job. That is the state the
   * operator has to see loudly: a job dispatched now cannot start.
   */
  any_provider_ready: boolean;
}

// The CONNECTIONS SURFACE of a control plane (v2.2.158).
//
// The kernel reads its provider credentials from the ENVIRONMENT when
// its process starts. The control plane publishes those credentials as
// connections, so the operator can edit them from the dashboard
// instead of editing a file outside the product and recreating the
// stack.
//
// A change applies on the NEXT company start: a company that is
// already running keeps the connection it started with.
export interface Connection {
  /** The provider id: "minimax", "custom", or a name of the operator's. */
  provider: string;
  /** The name the operator sees. */
  label: string;
  /** Which provider shape this connection speaks. */
  kind: "minimax" | "openai_compatible";
  /** Where the requests go. */
  base_url: string;
  /** The operator switched it on or off. */
  enabled: boolean;
  /** A key is in force: stored, or taken from the environment. */
  key_present: boolean;
  /** Where that key comes from. */
  key_source: "stored" | "environment" | "none";
  /** The first 4 and the last 4 of the STORED key, or "" when there is none. */
  key_hint: string;
  /** The environment variable the kernel reads this connection's key from. */
  env_key: string;
  /** The environment variable the kernel reads this connection's base url from. */
  env_base_url: string;
  /** The model a test asks for. */
  probe_model: string;
  /** The connection is one of the two the product ships with. */
  builtin: boolean;
  /** When the control plane last changed this connection. */
  updated_at: number;
}

export interface ConnectionsPayload {
  connections: Connection[];
  /** The control plane's own words about WHEN a change takes effect. */
  apply: string;
}

/** The body of a NEW connection. */
export interface ConnectionCreate {
  provider: string;
  label?: string;
  kind?: "minimax" | "openai_compatible";
  base_url?: string;
  key?: string;
  enabled?: boolean;
  probe_model?: string;
}

/**
 * The body of a change to a connection.
 *
 * The key is NOT here: it has its own endpoint, because it is
 * write-only.
 */
export interface ConnectionPatch {
  label?: string;
  base_url?: string;
  enabled?: boolean;
  probe_model?: string;
}

/** What a test of one connection said. */
export interface ConnectionTest {
  /** The TRANSPORT: the provider accepted the request. */
  ok: boolean;
  /**
   * The OTHER fact: the provider actually said something.
   *
   * A provider can accept a request and return NOTHING -- the model
   * spent the whole output budget thinking and the answer was cut off
   * before it started. The key works and the provider did not answer,
   * and an operator has to be told which of the two happened.
   */
  answered?: boolean;
  /** The HTTP status the provider answered with, or null when it did not answer. */
  status: number | null;
  /** The provider's own words. */
  detail: string;
  latency_ms: number;
}

export interface Routine {
  id: string;
  owner_user_id: string;
  title: string;
  brief: string;
  schedule: { kind: RoutineSchedule; expr?: string; every_seconds?: number; at?: number };
  instruction?: string;
  assigned_bots: string[];
  enabled: boolean;
  last_run_at: number | null;
  last_run_thread_id: string | null;
  last_n_runs: { ts: number; thread_id?: string; ok: boolean; error?: string; duration_ms?: number; note?: string }[];
  next_run_at: number | null;
  created_at: number;
  updated_at: number;
}

export interface Plugin {
  id: string;
  kind: PluginKind;
  name: string;
  version: string;
  manifest: any;
  required_env: string[];
  env_enc: Record<string, never>; // never returned raw
  enabled_by_bot: Record<string, boolean>;
  installed_at: number;
  enabled: boolean;
  // live runtime state (mirrored from plugin_manager)
  command?: string;
  args?: string[];
  cached_tools?: any[];
  status?: "running" | "unhealthy" | "crashed" | "starting" | "disabled";
  alive?: boolean;
  initialized?: boolean;
  tools_count?: number;
  tools?: any[];
  last_error?: string;
  last_ping_at?: number;
  call_count?: number;
  avg_latency_ms?: number;
}

export interface PluginPreset {
  id: string;
  name: string;
  icon: string;
  category: string;
  summary: string;
  install_hint: string;
  docs_url?: string;
  command: string;
  args: string[];
  env: Array<{ key: string; label: string; help: string }>;
  tags?: string[];
}

export interface PluginLibraryEntry {
  id: string;
  kind: string;
  name: string;
  version: string;
  description: string;
  icon: string;
  category: string;
  tools: any[];
  required_env: string[];
}

export interface Skill {
  id: string;
  name: string;
  description: string;
  outcome: string;
  steps: string[];
  verifications: string[];
  allowed_tools: string[];
  requires_approval_for: string[];
  assigned_bots: string[];
  tags: string[];
  created_at: number;
  updated_at: number;
}

export interface Approval {
  id: string;
  thread_id: string | null;
  bot_id: string | null;
  action: string;
  summary: string;
  payload: Record<string, any>;
  risk: "low" | "medium" | "high";
  status: "pending" | "approved" | "denied" | "expired";
  decided_at: number | null;
  decided_by: string | null;
  expires_at: number | null;
  created_at: number;
}

export interface UserAccount {
  id: string;
  display_name: string;
  thinking_tokens_budget_per_hour: number | null;
  force_thinking_everywhere: boolean;
  master_api_key_set: boolean;
  accent_color: "cyan" | "violet" | "amber" | "rose";
  created_at: number;
  updated_at: number;
}

export interface BotEvent {
  id: number;
  bot_id: string;
  event: "thinking" | "calling_tool" | "talking" | "idle" | "error";
  task_id: string | null;
  note: string;
  created_at: number;
}

export interface CatalogModel {
  id?: string;
  provider: string;
  model_id: string;
  capability: Capability;
  display: string;
  input_per_1m?: number;
  output_per_1m?: number;
  pricing_in_per_1k?: number;
  pricing_out_per_1k?: number;
  cache_read_per_1m?: number;
  per_image?: number;
  per_second?: number;
  per_1m_chars?: number;
  per_hour?: number;
  per_request?: number;
  reasoning_supported?: boolean;
  reasoning_default?: boolean;
  default?: boolean;
  deprecated?: boolean;
  notes?: string;
  context_window?: number;
  service_tier?: "priority" | "standard";
  resolution?: string;
}

// API base URL. We resolve relative paths against this. Default is the
// origin the page was loaded from â€” that way the request always lands on
// the same host the user opened the dashboard in. To override at build
// time, set VITE_API_BASE (e.g. "http://localhost:8080").
const API_BASE: string =
  (import.meta as any).env?.VITE_API_BASE ||
  (typeof window !== "undefined" && window.location && window.location.origin) ||
  "";

function url(path: string): string {
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  if (!API_BASE) return path; // same-origin
  return API_BASE + path;
}

// ---- API key (v2.2.65) ----------------------------------------------------
//
// The control plane's API is behind a key when one is configured
// (AGENT_CORP_API_KEY in the ONE secrets file).
//
// The DASHBOARD'S OWN SERVER sends that key. Its nginx reads it out of
// the secrets file when the container starts and SETS it in the
// X-API-Key header of every /api call, so the browser never has to
// carry the key: there is nothing to paste, nothing to re-paste, and
// no 401 banner because a tab lost it.
//
// What is left in the browser is an OVERRIDE, and only for a dashboard
// pointed at a REMOTE control plane -- one this nginx is not proxying.
// The server's key always wins: nginx replaces the header rather than
// adding to it, so a stale key in a tab cannot break the dashboard.
//
// The override is kept in sessionStorage, NOT localStorage: it lives as
// long as the tab does, and it does not outlive the session on disk.
const API_KEY_STORAGE = "agent-corp.api-key";

export function getApiKey(): string {
  try {
    return window.sessionStorage.getItem(API_KEY_STORAGE) || "";
  } catch {
    return "";
  }
}

export function setApiKey(key: string): void {
  try {
    if (key) window.sessionStorage.setItem(API_KEY_STORAGE, key);
    else window.sessionStorage.removeItem(API_KEY_STORAGE);
  } catch {
    /* a browser with storage disabled simply has no key */
  }
}

/**
 * An error from the control plane, with the status code kept.
 *
 * The kernel's REFUSALS are answers, not accidents: a 400 means the
 * request was empty, a 409 means the job is still running (or has
 * nothing to change). The dashboard has to be able to tell those
 * apart, so the status code travels with the message.
 */
export class ApiError extends Error {
  readonly status: number;
  /** The server's own words, with the JSON wrapper peeled off. */
  readonly detail: string;

  constructor(status: number, statusText: string, detail: string) {
    const head = statusText ? `${status} ${statusText}` : String(status);
    super(detail ? `${head}: ${detail}` : head);
    this.status = status;
    this.detail = detail;
  }
}

/**
 * The human-readable part of an error body.
 *
 * FastAPI answers an error with {"detail": "..."}. The control plane
 * forwards the company runtime's answer verbatim, so the detail can be
 * a JSON body wrapped in a JSON string. Unwrap both, and fall back to
 * the raw text when it is not JSON at all.
 */
export function errorDetail(body: string): string {
  const text = (body || "").trim();
  if (!text) return "";
  try {
    return detailFrom(JSON.parse(text)) || text;
  } catch {
    return text;
  }
}

function detailFrom(value: unknown): string {
  if (typeof value === "string") {
    const inner = value.trim();
    if (!inner) return "";
    if (inner.startsWith("{") || inner.startsWith("[")) {
      try {
        return detailFrom(JSON.parse(inner)) || inner;
      } catch {
        return inner;
      }
    }
    return inner;
  }
  if (value && typeof value === "object") {
    const obj = value as Record<string, unknown>;
    for (const key of ["detail", "message", "error"]) {
      const v = obj[key];
      if (typeof v === "string" && v.trim()) return detailFrom(v);
    }
  }
  return "";
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((init?.headers as Record<string, string>) || {}),
  };
  // The key is optional HERE: the dashboard's own server sends the
  // control plane's key with every call, so the browser sends nothing
  // unless an override for a remote control plane was typed in.
  const key = getApiKey();
  if (key) headers["X-API-Key"] = key;
  const r = await fetch(url(path), { ...init, headers });
  if (!r.ok) {
    const text = await r.text();
    if (r.status === 401) {
      // The key is missing or wrong. Drop the browser's override so the
      // next attempt starts from a clean state, and say so plainly.
      setApiKey("");
      throw new ApiError(
        401,
        r.statusText,
        "this API needs an API key. The dashboard's own key comes from the secrets file on the server -- if the control plane still refuses, that key is missing or wrong."
      );
    }
    throw new ApiError(r.status, r.statusText, errorDetail(text));
  }
  return r.json() as Promise<T>;
}

/**
 * Fetch a deliverable's bytes WITH the API key.
 *
 * v2.2.88. A browser's `<a href>` cannot send a header, so when the API
 * is protected every plain download link 401s -- the customer sees a
 * broken download instead of their file. So the bytes are fetched with
 * the key and handed to the browser as a blob.
 *
 * The key here is the browser's OVERRIDE, if there is one. The
 * dashboard's own server sends the control plane's key either way, so
 * a download works with nothing stored in the browser.
 */
export async function deliverableBytes(
  companyId: string,
  filePath: string,
): Promise<Blob> {
  const headers: Record<string, string> = {};
  const key = getApiKey();
  if (key) headers["X-API-Key"] = key;
  const r = await fetch(
    url(
      `/api/companies/${companyId}/deliverables/raw?path=${encodeURIComponent(
        filePath,
      )}`,
    ),
    { headers },
  );
  if (!r.ok) {
    const text = await r.text();
    if (r.status === 401) setApiKey("");
    throw new ApiError(r.status, r.statusText, errorDetail(text));
  }
  return r.blob();
}

/**
 * Download a deliverable file, with the API key.
 *
 * The blob is handed to the browser through a temporary link with the
 * `download` attribute, so the file keeps its name and the browser
 * saves it rather than opening it.
 */
export async function downloadDeliverable(
  companyId: string,
  filePath: string,
  filename?: string,
): Promise<void> {
  const blob = await deliverableBytes(companyId, filePath);
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = filename || filePath.split("/").pop() || "deliverable";
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Give the browser a moment to start the download before the blob is
  // released.
  setTimeout(() => URL.revokeObjectURL(href), 10000);
}

/**
 * Open a deliverable in a new tab, with the API key.
 *
 * The tab is opened SYNCHRONOUSLY, before the fetch, because a tab
 * opened after an await is a popup and the browser blocks it. The
 * blank tab is then pointed at the bytes once they arrive.
 */
export async function previewDeliverable(
  companyId: string,
  filePath: string,
): Promise<void> {
  const win = window.open("", "_blank");
  try {
    const blob = await deliverableBytes(companyId, filePath);
    const href = URL.createObjectURL(blob);
    if (win) {
      win.location.href = href;
    } else {
      // No tab (the browser blocked it): fall back to a download.
      const a = document.createElement("a");
      a.href = href;
      a.download = filePath.split("/").pop() || "deliverable";
      document.body.appendChild(a);
      a.click();
      a.remove();
    }
    setTimeout(() => URL.revokeObjectURL(href), 60000);
  } catch (err) {
    if (win) win.close();
    throw err;
  }
}

export const api = {
  // user
  me: () => http<UserAccount>("/api/v2/users/me"),
  patchMe: (patch: Partial<UserAccount> & { master_api_key?: string | null }) =>
    http<UserAccount>("/api/v2/users/me", { method: "PATCH", body: JSON.stringify(patch) }),

  // v2.2.371. The companies a job can be sent to.
  listCompanies: () => http<{ companies: Company[] }>("/api/companies"),

  // bots
  listBots: () => http<{ bots: Bot[] }>("/api/v2/bots"),
  // v2.2.396. THE TYPE WAS WRONG. `/bots/active` does NOT return Bot
  // records: it returns one small row per Bot -- id, name, kind,
  // enabled, status, active, last_event, last_event_at,
  // last_heartbeat_at. A caller that read `model_chain` or
  // `system_prompt` off this was reading `undefined` and would have
  // rendered it. The shape below is the one the server actually sends.
  activeBots: () => http<{ bots: BotActivity[] }>("/api/v2/bots/active"),
  getBot: (id: string) => http<Bot>(`/api/v2/bots/${id}`),
  createBot: (body: Partial<Bot>) => http<Bot>("/api/v2/bots", { method: "POST", body: JSON.stringify(body) }),
  patchBot: (id: string, patch: Partial<Bot>) =>
    http<Bot>(`/api/v2/bots/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteBot: (id: string) => http<{ deleted: string }>(`/api/v2/bots/${id}`, { method: "DELETE" }),
  toggleBot: (id: string) => http<Bot>(`/api/v2/bots/${id}/toggle`, { method: "POST" }),

  // avatars (custom portrait images)
  listAvatars: () => http<{ avatars: Record<string, string> }>("/api/v2/avatars"),
  uploadAvatar: (key: string, file: File) =>
    http<{ key: string; url: string; content_type: string }>(
      `/api/v2/avatars/${encodeURIComponent(key)}`,
      {
        method: "POST",
        body: file,
        // The server decides the format from the file's magic bytes, so
        // this header is only a hint. It must NOT be application/json:
        // the body is the image itself.
        headers: { "Content-Type": file.type || "application/octet-stream" },
      },
    ),
  removeAvatar: (key: string) =>
    http<{ key: string; removed: boolean }>(
      `/api/v2/avatars/${encodeURIComponent(key)}`,
      { method: "DELETE" },
    ),

  // threads
  //
  // v2.2.166. `limit=0` means EVERYTHING, and it is what the Threads
  // view asks for: the customer asked for every job to be listed, not
  // a page of twenty. `order` is "newest" (by CREATION) or "oldest",
  // and the API sorts the PAGE on that order -- so the page the
  // dashboard fetches is the page it renders. `q` searches the title
  // and the brief.
  listThreads: (opts?: {
    limit?: number;
    offset?: number;
    order?: "newest" | "oldest";
    q?: string;
  }) => {
    const p = new URLSearchParams();
    // v2.2.166. `limit` is sent even when it is ZERO, because zero means
    // "everything" and a client that leaves the parameter out is a
    // client that hopes the server's default is the one it wants.
    if (opts?.limit !== undefined) p.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) p.set("offset", String(opts.offset));
    if (opts?.order) p.set("order", opts.order);
    if (opts?.q) p.set("q", opts.q);
    const qs = p.toString();
    return http<ThreadPage>(`/api/v2/threads${qs ? `?${qs}` : ""}`);
  },
  getThread: (id: string) => http<Thread>(`/api/v2/threads/${id}`),
  patchThread: (id: string, patch: Partial<Thread>) =>
    http<Thread>(`/api/v2/threads/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  // v2.2.276. `quality_bar` is the score the work has to reach: the
  // customer sets it when the job is opened, and the finished job is
  // judged against it. The bar is only meaningful BEFORE the job is
  // submitted, so it is not here after creation.
  /**
   * v2.2.178. Upload ONE file the customer attached to a job.
   *
   * The bytes go up RAW, the way an avatar does -- the server decides
   * what the file is from its bytes, not from what the browser claims.
   * The product stages it where the crew's tools can reach it, so the
   * crew can READ it: a document with read_file, a picture with the
   * model's eyes.
   *
   * This is the upload half of "the brief accepts files". The other
   * half -- a text file's CONTENTS travelling in the brief, so the
   * crew can read them even before this endpoint exists -- is in the
   * dashboard's own brief builder.
   */
  uploadAttachment: (body: { filename: string; contentType: string; bytes: Uint8Array }) =>
    http<{ id: string; name: string; size: number }>("/api/v2/attachments", {
      method: "POST",
      headers: {
        "Content-Type": body.contentType || "application/octet-stream",
        "X-Filename": encodeURIComponent(body.filename),
      },
      body: body.bytes as unknown as BodyInit,
    }),
  openThread: (body: { title: string; brief?: string; assigned_bots?: string[]; thinking_mode?: ThinkingMode | "inherit_from_bot"; quality_bar?: number; deliverable_filename?: string; deliverable_spec?: DeliverableSpec }) =>
    http<{ id: string; title: string; brief: string; assigned_bots: string[] }>("/api/v2/threads", { method: "POST", body: JSON.stringify(body) }),
  // v2.2.207. THE BRIEF, WRITTEN FROM THE CUSTOMER'S OWN FILES.
  //
  // The customer asked for "an auto-write feature, maybe as a toggle,
  // that can write the brief from the actual files I send as attachments
  // and self updates when more are added". The files travel as BYTES,
  // because a PDF is not text: the product reads it.
  autoWriteBrief: (body: { instruction: string; current_brief: string; sources: { name: string; text?: string; content_base64?: string }[] }) =>
    http<{ brief: string; error: string; model?: string; sources?: { name: string; chars: number; readable: boolean }[] }>("/api/v2/brief/auto-write", { method: "POST", body: JSON.stringify(body) }),
  // v2.2.396. THE OFFICE CONVERSATION. One turn with a named Bot, on
  // that Bot's OWN system prompt and model chain -- not a job, not a
  // thread, not a deliverable. Stateless: the caller sends the history
  // it wants remembered, so nothing can strand a conversation.
  //
  // A refusal is a SENTENCE in `error`, not a thrown ApiError: the
  // provider's own words are what the operator needs to read.
  botChat: (
    botId: string,
    body: { message: string; history?: { role: "user" | "assistant"; content: string }[] },
  ) =>
    http<{
      reply: string;
      error: string;
      model: string;
      provider: string;
      attempts?: { model: string; provider: string; error: string }[];
    }>(`/api/v2/bots/${botId}/chat`, { method: "POST", body: JSON.stringify(body) }),
  // v2.2.396. THE OPERATOR'S VOICE, as text. The audio travels as BYTES
  // with an X-Filename header: the control-plane image has no
  // python-multipart, so a multipart upload would fail in the framework
  // before it reached any of our code.
  transcribeVoice: (body: { filename: string; contentType: string; bytes: Uint8Array }) =>
    http<{ text: string; error: string; duration: number }>("/api/v2/asr", {
      method: "POST",
      headers: {
        "Content-Type": body.contentType || "application/octet-stream",
        "X-Filename": encodeURIComponent(body.filename),
      },
      body: body.bytes as unknown as BodyInit,
    }),
  dispatchThread: (id: string) => http<{ legacy_job_id: string; thread_id: string }>(`/api/v2/threads/${id}/dispatch`, { method: "POST" }),
  threadLive: (id: string) => http<any>(`/api/v2/threads/${id}/live`),
  threadActivity: (id: string) => http<ThreadActivity>(`/api/v2/threads/${id}/activity`),
  // The trace of a job: one span per model call, one per tool call.
  threadTrace: (id: string) => http<ThreadTrace>(`/api/v2/threads/${id}/trace`),
  // v2.2.210. "Carry on" with a job that stopped. The brief, the
  // contract, the files already written and the reviewer's notes all
  // stay where they are -- this is not a re-submit.
  resumeThread: (id: string) =>
    http<{ thread_id: string; task_id: string; resumed: boolean }>(
      `/api/v2/threads/${id}/resume`,
      { method: "POST" },
    ),
  // v2.2.390. `releaseThread` IS GONE.
  //
  // It called POST /api/v2/threads/{id}/release -- the operator's
  // override that shipped a job by hand. Zero human in the loop ever
  // (v2.2.244): the CEO is the decider, so there is nothing for a person
  // to release, and the endpoint is gone with the button.

  // v2.2.78: the CHANGES area of a finished job. A change request
  // re-opens the job and produces the next version of the deliverable;
  // the version the customer already has stays downloadable.
  threadChanges: (id: string) => http<ThreadChanges>(`/api/v2/threads/${id}/changes`),
  createThreadChange: (
    id: string,
    body: { text: string; kind?: "change" | "question"; target?: string },
  ) =>
    http<{ change_request: ChangeRequest; version: number; action?: string }>(
      `/api/v2/threads/${id}/changes`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  // The quality score of a job: the product's own measure of the work,
  // with the criteria it was judged on.
  threadScore: (id: string) => http<ThreadScore>(`/api/v2/threads/${id}/score`),

  // The reviewer's verdicts on each file of a job, and the notes that
  // explain a rejection -- so a rejection can be fixed.
  threadReviews: (id: string) => http<ThreadReviews>(`/api/v2/threads/${id}/reviews`),

  // Operator only: whether this control plane's API is behind a key,
  // and the key itself so the operator can copy it.
  authKey: () => http<AuthKeyStatus>("/api/v2/auth/key"),

  // Operator only: the provider surface. Which providers this
  // deployment can route to, whether a key is present for each, and
  // which companies hold a key for what.
  providers: () => http<ProvidersPayload>("/api/v2/providers"),

  // Operator only: the connections surface. Which provider
  // connections this deployment has, what each one points at, and
  // whether a key is in force for it. The kernel reads its credentials
  // from the environment at process start, so a change here applies on
  // the NEXT company start.
  connections: () => http<ConnectionsPayload>("/api/v2/connections"),
  createConnection: (body: ConnectionCreate) =>
    http<Connection>("/api/v2/connections", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  patchConnection: (provider: string, body: ConnectionPatch) =>
    http<Connection>(`/api/v2/connections/${encodeURIComponent(provider)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  // The key is write-only. The server never sends it back, and the
  // dashboard never keeps it anywhere but the field it was typed in.
  setConnectionKey: (provider: string, key: string) =>
    http<Connection>(`/api/v2/connections/${encodeURIComponent(provider)}/key`, {
      method: "PUT",
      body: JSON.stringify({ key }),
    }),
  clearConnectionKey: (provider: string) =>
    http<Connection>(`/api/v2/connections/${encodeURIComponent(provider)}/key`, {
      method: "DELETE",
    }),
  // Deleting a BUILT-IN resets it: the key goes and the default base
  // url comes back. Deleting a custom connection removes it.
  deleteConnection: (provider: string) =>
    http<{ deleted: string }>(`/api/v2/connections/${encodeURIComponent(provider)}`, {
      method: "DELETE",
    }),
  // A test asks the provider itself. Its answer -- including its own
  // error -- is what the operator needs to see.
  testConnection: (provider: string) =>
    http<ConnectionTest>(`/api/v2/connections/${encodeURIComponent(provider)}/test`, {
      method: "POST",
    }),

  // routines
  listRoutines: () => http<{ routines: Routine[] }>("/api/v2/routines"),
  createRoutine: (body: Partial<Routine>) => http<Routine>("/api/v2/routines", { method: "POST", body: JSON.stringify(body) }),
  patchRoutine: (id: string, patch: Partial<Routine>) =>
    http<Routine>(`/api/v2/routines/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteRoutine: (id: string) => http<{ deleted: string }>(`/api/v2/routines/${id}`, { method: "DELETE" }),
  runRoutineNow: (id: string) => http<{ routine_id: string; thread_id: string }>(`/api/v2/routines/${id}/run-now`, { method: "POST" }),

  // plugins / connections
  // skills â€” reusable multi-step workflows
  listSkills: (botId?: string) =>
    http<{ skills: Skill[] }>(`/api/v2/skills${botId ? `?bot_id=${encodeURIComponent(botId)}` : ""}`),
  getSkill: (id: string) => http<Skill>(`/api/v2/skills/${id}`),
  createSkill: (body: Partial<Skill>) => http<{ id: string; name: string }>("/api/v2/skills", { method: "POST", body: JSON.stringify(body) }),
  patchSkill: (id: string, patch: Partial<Skill>) =>
    http<{ ok: true }>(`/api/v2/skills/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteSkill: (id: string) => http<{ deleted: string }>(`/api/v2/skills/${id}`, { method: "DELETE" }),
  runSkill: (id: string, body?: { title?: string; assigned_bots?: string[] }) =>
    http<{ thread_id: string; skill_id: string }>(`/api/v2/skills/${id}/run`, { method: "POST", body: JSON.stringify(body || {}) }),

  // approvals â€” user gates destructive actions
  listApprovals: (status: "pending" | "approved" | "denied" | "expired" = "pending") =>
    http<{ approvals: Approval[] }>(`/api/v2/approvals?status=${status}`),
  approveRequest: (id: string) => http<Approval>(`/api/v2/approvals/${id}/approve`, { method: "POST" }),
  denyRequest: (id: string) => http<Approval>(`/api/v2/approvals/${id}/deny`, { method: "POST" }),

  listPlugins: () => http<{ plugins: Plugin[] }>("/api/v2/plugins"),
  pluginPresets: () => http<{ presets: PluginPreset[] }>("/api/v2/plugins/presets"),
  pluginLibrary: () => http<{ library: PluginLibraryEntry[] }>("/api/v2/plugins/library"),
  installFromPreset: (body: { preset_id: string; env: Record<string, string> }) =>
    http<{ id: string; name: string; kind: string }>("/api/v2/plugins/install-preset", { method: "POST", body: JSON.stringify(body) }),
  installFromLibrary: (body: { library_id: string }) =>
    http<{ id: string; name: string; kind: string }>("/api/v2/plugins/install-library", { method: "POST", body: JSON.stringify(body) }),
  installCustom: (body: { name: string; command: string; args: string[]; env?: Record<string, string>; cwd?: string; description?: string; icon?: string }) =>
    http<{ id: string; name: string; kind: string }>("/api/v2/plugins/install-custom", { method: "POST", body: JSON.stringify(body) }),
  patchPlugin: (id: string, patch: { env?: Record<string, string | null>; enabled?: boolean; enabled_by_bot?: Record<string, boolean> }) =>
    http<{ ok: true }>(`/api/v2/plugins/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  enablePlugin: (id: string) => http<any>(`/api/v2/plugins/${id}/enable`, { method: "POST" }),
  disablePlugin: (id: string) => http<any>(`/api/v2/plugins/${id}/disable`, { method: "POST" }),
  testPlugin: (id: string) => http<any>(`/api/v2/plugins/${id}/test`, { method: "POST" }),
  pluginTools: (id: string) => http<{ tools: any[] }>(`/api/v2/plugins/${id}/tools`),
  callPluginTool: (id: string, body: { tool: string; arguments?: any }) =>
    http<any>(`/api/v2/plugins/${id}/call`, { method: "POST", body: JSON.stringify(body) }),
  pluginLogs: (id: string) => http<{ calls: any[]; last_error: string; status: string }>(`/api/v2/plugins/${id}/logs`),
  deletePlugin: (id: string) => http<{ deleted: string }>(`/api/v2/plugins/${id}`, { method: "DELETE" }),

  // events (telemetry)
  postEvent: (e: { bot_id: string; event: BotEvent["event"]; task_id?: string; note?: string }) =>
    http<{ ok: true }>("/api/v2/events", { method: "POST", body: JSON.stringify(e) }),

  // catalog (reuse the v0 surface; reasoning/notes are new in v2)
  catalog: () => http<{ models: CatalogModel[] }>("/api/catalog"),
  catalogByCapability: (cap: string) => http<{ models: CatalogModel[] }>(`/api/catalog?capability=${cap}`),

  // A deliverable's raw bytes. The path is workspace-relative
  // ("jobs/<task>/<file>") and must be passed through untouched.
  deliverableUrl: (id: string, filePath: string) =>
    `/api/companies/${id}/deliverables/raw?path=${encodeURIComponent(filePath)}`,

  // v2.2.88: downloads and previews that carry the API key. A plain
  // href cannot send a header, so a protected API would 401 every
  // download.
  downloadDeliverable,
  previewDeliverable,

  // The headers that carry the API key, for callers that fetch bytes
  // themselves (an <img> preview, for instance).
  authHeaders: (): Record<string, string> => {
    const headers: Record<string, string> = {};
    const key = getApiKey();
    if (key) headers["X-API-Key"] = key;
    return headers;
  },
};

export function streamUrl(): string {
  // Server-Sent Events for active Bot indicators (future).
  const proto = location.protocol === "https:" ? "https" : "http";
  return `${proto}://${location.host}/api/v2/stream`;
}

/**
 * The workspace-relative path of a file that belongs to a version of a
 * job's deliverable.
 *
 * The kernel keeps every superseded version under
 * ``jobs/<task>/.versions/v<n>/`` and the live one directly in
 * ``jobs/<task>/``, so an old version stays downloadable through the
 * ordinary deliverable endpoint -- the customer never loses what they
 * already received.
 */
export function versionFilePath(
  taskId: string,
  version: DeliverableVersion,
  filePath: string,
): string {
  const rel = filePath.split("/").filter(Boolean).join("/");
  const base = version.live
    ? `jobs/${taskId}`
    : `jobs/${taskId}/.versions/v${version.version}`;
  return `${base}/${rel}`;
}

/**
 * The path the deliverable endpoint serves for one file of a version.
 *
 * v2.2.88. The CONTRACT carries ``workspace_path`` -- the path the
 * endpoint serves -- so the dashboard does not have to know the on-disk
 * layout. The derived path stays as the fallback for a server that does
 * not send it yet.
 *
 * A layout is not a contract, and layouts change.
 */
export function servedVersionPath(
  taskId: string,
  version: DeliverableVersion,
  file: { path: string; workspace_path?: string },
): string {
  if (file.workspace_path) return file.workspace_path;
  return versionFilePath(taskId, version, file.path);
}