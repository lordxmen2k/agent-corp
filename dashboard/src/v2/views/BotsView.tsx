import React, { useEffect, useMemo, useState } from "react";
import { api, Bot, BotKind, ThinkingMode, CatalogModel, Thread } from "../lib/api";
import { BotPortrait } from "../BotPortrait";
import { PortraitGrid, AvatarUploadButton } from "../components/PortraitGrid";
import { PORTRAIT_KEYS, resolveRole } from "../roles";

/**
 * THE FIELDS A BOT IS MADE OF.
 *
 * The customer asked: "why cant I edit bots and create new ones like I
 * was before". The control plane has answered BOTH since v2.0 --
 * `POST /api/v2/bots` and `PATCH /api/v2/bots/{id}` -- and the
 * dashboard only ever offered ONE field (the system prompt). The
 * client method `api.createBot` had never been called by a single
 * component: the capability was in the API and in the client, and
 * nowhere the customer could reach.
 *
 * So this is the whole set of fields the API accepts, in ONE form, used
 * for both creating a Bot and editing one: they are the same shape, and
 * the customer should not have to learn two different dialogs.
 *
 * `capabilities` and `guardrails` are lists in the API and one-per-line
 * in the form, because that is how a person thinks about them.
 */
type BotDraft = {
  name: string;
  tagline: string;
  sector: string;
  kind: BotKind;
  persona: string;
  capabilities: string;
  guardrails: string;
  system_prompt: string;
  thinking_mode_override: ThinkingMode;
  model_chain: string;
  max_cost_usd_per_run: string;
};

function linesToList(text: string): string[] {
  return (text || "")
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
}

function listToLines(list: string[] | undefined): string {
  return (list || []).join("\n");
}

/**
 * THE GUARDRAILS, AS A LIST.
 *
 * The deployed product sends `guardrails` as a LIST on eleven of its
 * twelve Bots and as a STRING on the twelfth ("Never fabricate a
 * claim."). The card called `.join()` and `.map()` on the field itself,
 * and a string has neither: opening that Bot threw and took the list
 * with it. One reader, used everywhere, is what keeps the next call
 * site from making the same assumption.
 *
 * A string is one guardrail per line. Anything that is neither a list
 * nor a string is not a guardrail: reading a mapping's keys as rules
 * would be inventing rules nobody wrote.
 */
export function guardrailList(bot: { guardrails?: string[] | string | null }): string[] {
  const raw = bot?.guardrails;
  const items: unknown[] = typeof raw === "string"
    ? raw.split("\n")
    : Array.isArray(raw) ? raw : [];
  const out: string[] = [];
  for (const item of items) {
    const text = String(item ?? "").trim();
    if (text) out.push(text);
  }
  return out;
}

/** The model chain as one-per-line text: "model-id" or "model-id always". */
function chainToLines(chain: Bot["model_chain"] | undefined): string {
  return (chain || [])
    .map((m) => (m.prefer && m.prefer !== "auto" ? `${m.model_id} ${m.prefer}` : m.model_id))
    .join("\n");
}

function linesToChain(text: string): Bot["model_chain"] {
  return linesToList(text).map((line) => {
    const parts = line.split(/\s+/);
    const model_id = parts[0];
    const prefer = parts[1] as ThinkingMode | undefined;
    return prefer && prefer !== "auto"
      ? { model_id, prefer }
      : { model_id };
  });
}

function botToDraft(bot: Bot): BotDraft {
  return {
    name: bot.name || "",
    tagline: bot.tagline || "",
    sector: bot.sector || "",
    kind: bot.kind || "worker",
    persona: bot.persona || "",
    capabilities: listToLines(bot.capabilities),
    guardrails: listToLines(guardrailList(bot)),
    system_prompt: bot.system_prompt || "",
    thinking_mode_override: bot.thinking_mode_override || "auto",
    model_chain: chainToLines(bot.model_chain),
    max_cost_usd_per_run:
      bot.max_cost_usd_per_run === null || bot.max_cost_usd_per_run === undefined
        ? ""
        : String(bot.max_cost_usd_per_run),
  };
}

function draftToPatch(draft: BotDraft): Partial<Bot> {
  const cap = draft.max_cost_usd_per_run.trim();
  return {
    name: draft.name.trim(),
    tagline: draft.tagline,
    sector: draft.sector.trim(),
    kind: draft.kind,
    persona: draft.persona,
    capabilities: linesToList(draft.capabilities),
    guardrails: linesToList(draft.guardrails),
    system_prompt: draft.system_prompt,
    thinking_mode_override: draft.thinking_mode_override,
    model_chain: linesToChain(draft.model_chain),
    max_cost_usd_per_run: cap === "" ? null : Number(cap),
  } as Partial<Bot>;
}

/**
 * THE FIELDS THE EDIT COVERS.
 *
 * Exported so the test can hold this to the control plane's own list:
 * `PATCH /api/v2/bots/{id}` accepts these fields, and the edit form has
 * to cover them -- a field the API accepts and the form does not show is
 * a field the customer cannot change.
 */
export const BOT_EDITABLE_FIELDS = [
  "name",
  "tagline",
  "sector",
  "kind",
  "persona",
  "capabilities",
  "guardrails",
  "system_prompt",
  "thinking_mode_override",
  "model_chain",
  "max_cost_usd_per_run",
] as const;

export { botToDraft, draftToPatch };

const FIELD_LABEL = "text-[10px] uppercase tracking-widest text-text-muted";

/** The form. One set of fields, used to create a Bot and to edit one. */
function BotFields({
  draft,
  setDraft,
  catalog,
}: {
  draft: BotDraft;
  setDraft: (d: BotDraft) => void;
  catalog: CatalogModel[];
}) {
  const set = (patch: Partial<BotDraft>) => setDraft({ ...draft, ...patch });
  const input =
    "rounded-md px-3 py-2 text-sm focus:outline-none w-full bg-bg-elev border border-[var(--border)]";
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-3">
        <label className="block">
          <div className={`${FIELD_LABEL} mb-1`}>Name</div>
          <input
            className={input}
            value={draft.name}
            onChange={(e) => set({ name: e.target.value })}
            placeholder="The Specialist"
          />
        </label>
        <label className="block">
          <div className={`${FIELD_LABEL} mb-1`}>Kind</div>
          <select
            className={input}
            value={draft.kind}
            onChange={(e) => set({ kind: e.target.value as BotKind })}
          >
            <option value="worker">Worker</option>
            <option value="chief_of_staff">Orchestrator</option>
          </select>
        </label>
      </div>
      <label className="block">
        <div className={`${FIELD_LABEL} mb-1`}>What I do (one per line)</div>
        <input
          className={input}
          value={draft.tagline}
          onChange={(e) => set({ tagline: e.target.value })}
          placeholder="One line the customer reads on the team page."
        />
      </label>
      <label className="block">
        <div className={`${FIELD_LABEL} mb-1`}>Sector</div>
        <input
          className={input}
          value={draft.sector}
          onChange={(e) => set({ sector: e.target.value })}
          placeholder="engineering"
        />
      </label>
      <label className="block">
        <div className={`${FIELD_LABEL} mb-1`}>Persona</div>
        <textarea
          className={`${input} font-mono leading-relaxed`}
          rows={3}
          value={draft.persona}
          onChange={(e) => set({ persona: e.target.value })}
          placeholder="Who this Bot is, in its own words."
        />
      </label>
      <label className="block">
        <div className={`${FIELD_LABEL} mb-1`}>Capabilities (one per line)</div>
        <input
          className={input}
          value={draft.capabilities}
          onChange={(e) => set({ capabilities: e.target.value })}
          placeholder={"reasoning\ntool"}
        />
      </label>
      <label className="block">
        <div className={`${FIELD_LABEL} mb-1`}>Guardrails (one per line)</div>
        <textarea
          className={`${input} font-mono leading-relaxed`}
          rows={3}
          value={draft.guardrails}
          onChange={(e) => set({ guardrails: e.target.value })}
          placeholder={"never fabricate a file path\nnever ship a file the reviewer rejected"}
        />
      </label>
      <label className="block">
        <div className={`${FIELD_LABEL} mb-1`}>System prompt</div>
        <textarea
          className={`${input} font-mono leading-relaxed`}
          rows={8}
          value={draft.system_prompt}
          onChange={(e) => set({ system_prompt: e.target.value })}
        />
      </label>
      <label className="block">
        <div className={`${FIELD_LABEL} mb-1`}>
          Models (one per line, first tried first)
        </div>
        <textarea
          className={`${input} font-mono leading-relaxed`}
          rows={3}
          value={draft.model_chain}
          onChange={(e) => set({ model_chain: e.target.value })}
          placeholder={"MiniMax-M3.1-Flash\nminimax-M3 always"}
        />
      </label>
      <label className="block">
        <div className={`${FIELD_LABEL} mb-1`}>
          Cost cap per run (US dollars, blank for no cap)
        </div>
        <input
          className={input}
          value={draft.max_cost_usd_per_run}
          onChange={(e) => set({ max_cost_usd_per_run: e.target.value })}
          placeholder="2.50"
        />
      </label>
      {catalog.length > 0 && (
        <div>
          <div className={`${FIELD_LABEL} mb-1`}>Models this plan can use</div>
          <div className="text-xs text-text-muted">
            {catalog
              .slice(0, 6)
              .map((m) => m.model_id)
              .join(" · ")}
          </div>
        </div>
      )}
    </div>
  );
}


function timeAgo(t: number | null | undefined): string {
  if (!t) return "—";
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function statusColor(s: Bot["status"]): string {
  if (s === "running") return "bg-accent";
  if (s === "paused") return "bg-amber";
  if (s === "error") return "bg-danger";
  if (s === "superseded") return "bg-text-dim";
  return "bg-cyan";
}

function statusLabel(s: Bot["status"]): { label: string; tone: string } {
  if (s === "running") return { label: "Available", tone: "text-accent" };
  if (s === "paused") return { label: "Paused", tone: "text-amber" };
  if (s === "error") return { label: "Error", tone: "text-danger" };
  if (s === "superseded") return { label: "Retired", tone: "text-text-dim" };
  if (s === "starting") return { label: "Warming up", tone: "text-cyan" };
  return { label: s, tone: "text-text-muted" };
}

const THINKING_LABEL: Record<ThinkingMode | "auto", string> = {
  auto: "Balanced",
  always: "Thorough",
  off: "Quick",
};

export function BotsView() {
  const [bots, setBots] = useState<Bot[]>([]);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [catalog, setCatalog] = useState<CatalogModel[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);
  // v2.2.206. CREATING A BOT.
  //
  // The control plane has answered POST /api/v2/bots since v2.0 and the
  // client has had `createBot` since then too -- but no component ever
  // called it, so a customer could not create a Bot at all. The
  // customer's words: "why cant I edit bots and create new ones like I
  // was before". This is the "create" half of that answer; the "edit"
  // half is in BotDetail.
  const [creating, setCreating] = useState(false);
  const [creatingBusy, setCreatingBusy] = useState(false);
  const [draft, setDraft] = useState<BotDraft>({
    name: "",
    tagline: "",
    sector: "",
    kind: "worker",
    persona: "",
    capabilities: "",
    guardrails: "",
    system_prompt: "",
    thinking_mode_override: "auto",
    model_chain: "",
    max_cost_usd_per_run: "",
  });

  const createBot = async () => {
    if (!draft.name.trim()) {
      setErr("a Bot needs a name");
      return;
    }
    setCreatingBusy(true);
    setErr(null);
    try {
      const made = await api.createBot(draftToPatch(draft) as any);
      setCreating(false);
      await refresh();
      if (made && made.id) setSelected(made.id);
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setCreatingBusy(false);
    }
  };

  const refresh = async () => {
    try {
      const [b, t] = await Promise.all([api.listBots(), api.listThreads()]);
      setBots(b.bots);
      setThreads(t.threads);
      if (!selected && b.bots.length) setSelected(b.bots[0].id);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    api.catalog().then((r) => setCatalog(r.models)).catch(() => {});
    const t = setInterval(refresh, 4000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const filtered = useMemo(() => {
    if (!search) return bots;
    const q = search.toLowerCase();
    return bots.filter((b) =>
      (b.name + " " + b.tagline + " " + (b.sector || "") + " " + (b.system_prompt || ""))
        .toLowerCase()
        .includes(q),
    );
  }, [bots, search]);

  const selectedBot = bots.find((b) => b.id === selected) || null;
  const recentForBot = useMemo(() => {
    if (!selectedBot) return [];
    return threads
      .filter((t) => t.assigned_bots.includes(selectedBot.id))
      .sort((a, b) => b.updated_at - a.updated_at)
      .slice(0, 6);
  }, [threads, selectedBot]);

  return (
    <div className="h-full overflow-y-auto">
      <div className="max-w-6xl mx-auto px-6 py-10">
        {/* Header */}
        <div className="flex items-end justify-between mb-6">
          <div>
            <div className="mb-1 text-text-muted text-xs uppercase tracking-widest">Team</div>
            <h1 className="text-3xl font-semibold tracking-tight">Your Bots</h1>
            <p className="text-sm text-text-muted mt-1 max-w-xl">
              Each Bot is a self-contained specialist with its own model, prompt, and tools. Pick one to see what it does and tune its behavior.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => {
                setCreating(true);
                setDraft({
                  name: "",
                  tagline: "",
                  sector: "",
                  kind: "worker",
                  persona: "",
                  capabilities: "",
                  guardrails: "",
                  system_prompt: "",
                  thinking_mode_override: "auto",
                  model_chain: "",
                  max_cost_usd_per_run: "",
                });
              }}
              className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium"
            >
              New bot
            </button>
            <input
              type="text"
              placeholder="Filter team…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="rounded-md px-3 py-1.5 text-sm focus:outline-none w-48"
            />
            <button
              onClick={() => setShowAdvanced(!showAdvanced)}
              className={[
                "text-xs px-3 py-1.5 rounded-md border transition-colors",
                showAdvanced
                  ? "border-accent/50 bg-accent-soft text-accent"
                  : "border-[var(--border)] text-text-muted hover:text-text",
              ].join(" ")}
            >
              {showAdvanced ? "Hide advanced" : "Advanced"}
            </button>
          </div>
        </div>

        {err && <div className="mb-4 text-danger text-sm">{err}</div>}

        {/* Two-column layout */}
        <div className="grid grid-cols-12 gap-5">
          {/* Left: roster */}
          <div className="col-span-12 lg:col-span-5">
            <div className="grid grid-cols-1 gap-2.5">
              {filtered.map((b) => {
                const sl = statusLabel(b.status);
                return (
                  <button
                    key={b.id}
                    onClick={() => setSelected(b.id)}
                    className={[
                      "text-left rounded-xl border p-3 transition-colors",
                      selected === b.id
                        ? "border-accent/50 bg-accent-soft"
                        : "border-[var(--border)] bg-card hover:border-accent/30 hover:bg-card-hover",
                    ].join(" ")}
                  >
                    <div className="flex items-start gap-3">
                      <BotPortrait role={b.name} size={44} />
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <span className={`w-1.5 h-1.5 rounded-full ${statusColor(b.status)} ${b.status === "running" ? "animate-pulse" : ""}`} />
                          <span className={`text-[10px] uppercase tracking-widest ${sl.tone}`}>{sl.label}</span>
                          <span className="text-[10px] text-text-dim">
                            {b.kind === "chief_of_staff" ? "Orchestrator" : b.sector}
                          </span>
                        </div>
                        <div className="font-medium mt-0.5">{b.name}</div>
                        <div className="text-xs text-text-muted mt-0.5 line-clamp-2">{b.tagline}</div>
                      </div>
                    </div>
                  </button>
                );
              })}
              {filtered.length === 0 && (
                <div className="rounded-xl border border-dashed border-[var(--border)] p-6 text-center text-sm text-text-muted">
                  {bots.length === 0
                    ? "No bots yet. (The control plane may still be loading.)"
                    : <>No bots match &ldquo;{search}&rdquo;.</>}
                </div>
              )}
            </div>
          </div>

          {/* Right: detail panel */}
          <div className="col-span-12 lg:col-span-7">
            {creating ? (
              <div className="rounded-xl border border-[var(--border)] p-6 space-y-4">
                <div>
                  <div className="text-lg font-semibold tracking-tight">
                    New bot
                  </div>
                  <p className="text-sm text-text-muted mt-1">
                    A Bot is a member of the team: a name, what it does, and
                    the rules it works under. It can be given work from the
                    jobs page.
                  </p>
                </div>
                <BotFields
                  draft={draft}
                  setDraft={setDraft}
                  catalog={catalog}
                />
                <div className="flex items-center gap-2 pt-1">
                  <button
                    onClick={createBot}
                    disabled={creatingBusy}
                    className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium disabled:opacity-60"
                  >
                    {creatingBusy ? "Creating…" : "Create bot"}
                  </button>
                  <button
                    onClick={() => setCreating(false)}
                    className="px-3 py-1.5 rounded-md border border-[var(--border)] text-xs text-text-muted hover:text-text"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            ) : selectedBot ? (
              <BotDetail
                bot={selectedBot}
                recentThreads={recentForBot}
                catalog={catalog}
                showAdvanced={showAdvanced}
                setShowAdvanced={setShowAdvanced}
                refresh={refresh}
                setErr={setErr}
              />
            ) : (
              <div className="rounded-xl border border-dashed border-[var(--border)] p-8 text-center text-text-muted">
                Pick a Bot from the roster.
              </div>
            )}
          </div>
        </div>

        {/* Portraits: every role the product draws, and every Bot. */}
        <div className="mt-6">
          <PortraitGrid
            keys={Array.from(
              new Set([
                ...PORTRAIT_KEYS,
                ...bots.map((b) => resolveRole(b.name)),
              ]),
            )}
          />
        </div>
      </div>
    </div>
  );
}


function BotDetail({ bot, recentThreads, catalog, showAdvanced, setShowAdvanced, refresh, setErr }: {
  bot: Bot;
  recentThreads: Thread[];
  catalog: CatalogModel[];
  showAdvanced: boolean;
  setShowAdvanced: (b: boolean) => void;
  refresh: () => Promise<void>;
  setErr: (s: string | null) => void;
}) {
  const [editing, setEditing] = useState(false);
  // v2.2.206. THE WHOLE BOT, NOT JUST ITS PROMPT.
  //
  // The customer asked why they could not edit their Bots. The answer
  // was that the dashboard only ever offered ONE field -- the system
  // prompt -- while the control plane's PATCH /api/v2/bots/{id} has
  // always accepted the name, the tagline, the sector, the kind, the
  // persona, the capabilities, the guardrails and the prompt. The edit
  // is now the same form as the create, so the two cannot drift.
  const [draft, setDraft] = useState<BotDraft>(botToDraft(bot));
  const [thinking, setThinking] = useState<ThinkingMode | "auto">(bot.thinking_mode_override || "auto");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setDraft(botToDraft(bot));
    setThinking(bot.thinking_mode_override || "auto");
  }, [bot.id, bot.name, bot.tagline, bot.sector, bot.kind, bot.persona,
      bot.capabilities, bot.guardrails, bot.system_prompt,
      bot.thinking_mode_override]);

  const sl = statusLabel(bot.status);
  const capabilities = bot.capabilities || [];
  const guardrails = guardrailList(bot);

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.patchBot(bot.id, draftToPatch(draft) as any);
      setEditing(false);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const toggle = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.toggleBot(bot.id);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!confirm(`Remove "${bot.name}" permanently?`)) return;
    setBusy(true);
    setErr(null);
    try {
      await api.deleteBot(bot.id);
      await refresh();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-2xl border border-[var(--border)] bg-card overflow-hidden">
      {/* Header */}
      <div className="p-5 border-b border-[var(--border)] flex items-start gap-4">
        <AvatarUploadButton
          name={bot.name}
          size={64}
          className="shrink-0"
        />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className={`w-1.5 h-1.5 rounded-full ${statusColor(bot.status)} ${bot.status === "running" ? "animate-pulse" : ""}`} />
            <span className={`text-[10px] uppercase tracking-widest ${sl.tone}`}>{sl.label}</span>
            <span className="text-[10px] text-text-dim">
              {bot.kind === "chief_of_staff" ? "Orchestrator" : (bot.sector || "Specialist")}
            </span>
          </div>
          <div className="text-xl font-semibold mt-1">{bot.name}</div>
          <div className="text-sm text-text-muted mt-0.5">{bot.tagline}</div>
        </div>
        <div className="flex gap-1.5 shrink-0">
          <button
            onClick={toggle}
            disabled={busy}
            className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-xs disabled:opacity-50"
          >
            {bot.enabled ? "Pause" : "Enable"}
          </button>
          <button
            onClick={remove}
            disabled={busy}
            className="px-3 py-1.5 rounded-md border border-danger/40 text-danger hover:bg-danger/10 text-xs disabled:opacity-50"
          >
            Remove
          </button>
        </div>
      </div>

      {/* Friendly default */}
      <div className="p-5 space-y-5">
        <div>
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">What I do</div>
          {capabilities.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {capabilities.map((c) => (
                <span key={c} className="text-xs px-2 py-1 rounded-md bg-accent-soft text-accent border border-accent/20">
                  {c.replace(/_/g, " ")}
                </span>
              ))}
            </div>
          ) : (
            <div className="text-sm text-text-muted italic">No capabilities declared.</div>
          )}
        </div>

        {guardrails.length > 0 && (
          <div>
            <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">What I won't do</div>
            <ul className="space-y-1">
              {guardrails.map((g, i) => (
                <li key={i} className="text-sm text-text-muted flex gap-2">
                  <span className="text-amber shrink-0">⚠</span>
                  <span>{g}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div>
          <div className="flex items-center justify-between mb-1.5">
            <div className="text-[10px] uppercase tracking-widest text-text-muted">
              {editing ? "Edit this bot" : "System prompt"}
            </div>
            {!editing && (
              <button onClick={() => setEditing(true)} className="text-[11px] text-text-dim hover:text-text-muted">
                Edit
              </button>
            )}
          </div>
          {editing ? (
            <BotFields
              draft={draft}
              setDraft={setDraft}
              catalog={catalog}
            />
          ) : (
            <div className="rounded-md border border-[var(--border)] bg-bg-elev p-3 text-sm text-text-muted whitespace-pre-wrap">
              {bot.system_prompt || "(no system prompt set)"}
            </div>
          )}
          {editing && (
            <div className="mt-2 flex items-center justify-end gap-2">
              <button onClick={() => { setEditing(false); setDraft(botToDraft(bot)); }} className="px-3 py-1.5 rounded-md text-text-muted text-xs hover:text-text">
                Cancel
              </button>
              <button onClick={save} disabled={busy} className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium disabled:opacity-50">
                {busy ? "Saving…" : "Save"}
              </button>
            </div>
          )}
        </div>

        {/* Thinking mode — always visible, friendly label */}
        <div>
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">How thorough</div>
          <div className="flex gap-1.5">
            {(["auto", "always", "off"] as const).map((m) => (
              <button
                key={m}
                onClick={async () => {
                  setThinking(m);
                  try {
                    await api.patchBot(bot.id, { thinking_mode_override: m } as any);
                    await refresh();
                  } catch (e) { setErr(String(e)); }
                }}
                className={[
                  "px-3 py-1.5 rounded-md text-xs border transition-colors",
                  thinking === m
                    ? "border-accent/50 bg-accent-soft text-accent"
                    : "border-[var(--border)] text-text-muted hover:text-text",
                ].join(" ")}
              >
                {THINKING_LABEL[m]}
              </button>
            ))}
          </div>
        </div>

        {/* Recent work */}
        <div>
          <div className="text-[10px] uppercase tracking-widest text-text-muted mb-1.5">Recent work</div>
          {recentThreads.length === 0 ? (
            <div className="text-sm text-text-muted italic">Nothing yet. Submit something from Home and this Bot may get picked.</div>
          ) : (
            <div className="space-y-1.5">
              {recentThreads.map((t) => (
                <a
                  key={t.id}
                  href={`/work?thread=${t.id}`}
                  className="block rounded-md border border-[var(--border)] bg-bg-elev p-2.5 hover:border-accent/40 transition-colors"
                >
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium truncate flex-1">{t.title}</span>
                    <span className="text-[10px] text-text-dim">{timeAgo(t.updated_at)}</span>
                  </div>
                  <div className="text-xs text-text-muted truncate mt-0.5">
                    {t.brief || "(no brief)"}
                  </div>
                </a>
              ))}
            </div>
          )}
        </div>

        {/* Advanced: model chain, cost cap, ports, etc. */}
        {showAdvanced && (
          <div className="rounded-lg border border-amber/30 bg-amber/5 p-3 space-y-3">
            <div className="text-[10px] uppercase tracking-widest text-amber">Advanced</div>

            <div>
              <div className="text-xs text-text-muted mb-1">Model chain (in order — first one tried first)</div>
              <div className="space-y-1">
                {(bot.model_chain || []).map((m, i) => {
                  const modelInfo = catalog.find((c) => c.id === m.model_id);
                  return (
                    <div key={i} className="flex items-center gap-2 text-xs">
                      <span className="text-text-dim">{i + 1}.</span>
                      <span className="font-mono text-text">{m.model_id}</span>
                      <span className="text-text-muted">· prefer {m.prefer}</span>
                      {m.max_thinking_tokens != null && (
                        <span className="text-text-muted">· max think {m.max_thinking_tokens}</span>
                      )}
                      {modelInfo?.pricing_in_per_1k != null && (
                        <span className="text-text-dim ml-auto">${(modelInfo.pricing_in_per_1k).toFixed(4)}/1k in</span>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <div>
                <div className="text-text-muted">Status</div>
                <div className="font-mono">{bot.status}</div>
              </div>
              <div>
                <div className="text-text-muted">Last heartbeat</div>
                <div className="font-mono">{timeAgo(bot.last_heartbeat_at)}</div>
              </div>
              <div>
                <div className="text-text-muted">Container port</div>
                <div className="font-mono">{bot.container_port || "—"}</div>
              </div>
              <div>
                <div className="text-text-muted">Base URL</div>
                <div className="font-mono truncate">{bot.base_url || "—"}</div>
              </div>
              <div className="col-span-2">
                <div className="text-text-muted">ID</div>
                <div className="font-mono text-text-dim">{bot.id}</div>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}