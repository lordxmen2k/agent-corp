import React, { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, Routine, Bot } from "../lib/api";
import { BotPortrait } from "../BotPortrait";

function fmtRel(t: number | null | undefined): string {
  if (!t) return "—";
  const s = t - Date.now() / 1000;
  if (s <= 0) return "any moment now";
  if (s < 60) return `in ${Math.floor(s)}s`;
  if (s < 3600) return `in ${Math.floor(s / 60)}m`;
  if (s < 86400) return `in ${Math.floor(s / 3600)}h`;
  return `in ${Math.floor(s / 86400)}d`;
}

function describeSchedule(s: Routine["schedule"]): string {
  if (s.kind === "cron") return `Cron: ${s.expr}`;
  if (s.kind === "interval") {
    const sec = s.every_seconds || 0;
    if (sec < 60) return `Every ${sec}s`;
    if (sec < 3600) return `Every ${Math.floor(sec / 60)}m`;
    if (sec < 86400) return `Every ${Math.floor(sec / 3600)}h`;
    return `Every ${Math.floor(sec / 86400)}d`;
  }
  return "Once";
}

function successRate(r: Routine): { rate: number | null; total: number; success: number } {
  const ring = (r.last_n_runs || []).filter((x: any) => x && typeof x === "object");
  if (ring.length === 0) return { rate: null, total: 0, success: 0 };
  const success = ring.filter((x: any) => x.ok).length;
  return { rate: success / ring.length, total: ring.length, success };
}

export function RoutinesView() {
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [bots, setBots] = useState<Bot[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [showNew, setShowNew] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const refresh = async () => {
    try {
      const [r, b] = await Promise.all([api.listRoutines(), api.listBots()]);
      setRoutines(r.routines);
      setBots(b.bots);
    } catch (e: any) {
      setErr(String(e));
    }
  };

  useEffect(() => {
    refresh();
    const it = setInterval(refresh, 6000);
    return () => clearInterval(it);
  }, []);

  return (
    <div className="h-full overflow-y-auto">
      <div className="max-w-4xl mx-auto px-6 py-10">
        <div className="flex items-end justify-between mb-6">
          <div>
            <div className="mb-1 text-text-muted text-xs uppercase tracking-widest">Schedules</div>
            <h1 className="text-3xl font-semibold tracking-tight">Recurring work</h1>
            <p className="text-sm text-text-muted mt-1 max-w-xl">
              Tell your Team to do something on a schedule. They'll create a new Thread each time and report back.
            </p>
          </div>
          <div className="flex items-center gap-2">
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
            <button
              onClick={() => setShowNew(true)}
              className="text-sm px-4 py-1.5 rounded-md bg-accent text-bg hover:bg-accent/90 font-medium"
            >
              + New schedule
            </button>
          </div>
        </div>

        {err && <div className="mb-4 text-danger text-sm">{err}</div>}

        {routines.length === 0 && !showNew && (
          <div className="rounded-2xl border border-dashed border-[var(--border)] p-10 text-center">
            <div className="text-4xl mb-2">↻</div>
            <div className="text-sm text-text-muted mb-3">No schedules yet.</div>
            <button
              onClick={() => setShowNew(true)}
              className="px-4 py-2 rounded-md bg-accent text-bg text-sm font-medium hover:bg-accent/90"
            >
              Set up your first one
            </button>
          </div>
        )}

        <div className="space-y-3">
          {routines.map((r) => (
            <RoutineCard
              key={r.id}
              routine={r}
              bots={bots}
              editing={editingId === r.id}
              startEdit={() => setEditingId(r.id)}
              stopEdit={() => setEditingId(null)}
              showAdvanced={showAdvanced}
              refresh={refresh}
              setErr={setErr}
            />
          ))}
        </div>

        {showNew && (
          <NewRoutineDialog
            bots={bots}
            onClose={() => setShowNew(false)}
            onCreated={() => {
              setShowNew(false);
              refresh();
            }}
            setErr={setErr}
          />
        )}
      </div>
    </div>
  );
}


function RoutineCard({ routine, bots, editing, startEdit, stopEdit, showAdvanced, refresh, setErr }: {
  routine: Routine;
  bots: Bot[];
  editing: boolean;
  startEdit: () => void;
  stopEdit: () => void;
  showAdvanced: boolean;
  refresh: () => Promise<void>;
  setErr: (s: string | null) => void;
}) {
  const sr = successRate(routine);
  const lastRun = routine.last_n_runs?.[0];
  const bot = bots.find((b) => routine.assigned_bots.includes(b.id));

  const runNow = async () => {
    setErr(null);
    try {
      await api.runRoutineNow(routine.id);
      await refresh();
    } catch (e: any) { setErr(String(e)); }
  };

  const toggleEnabled = async () => {
    setErr(null);
    try {
      await api.patchRoutine(routine.id, { enabled: !routine.enabled } as any);
      await refresh();
    } catch (e: any) { setErr(String(e)); }
  };

  const remove = async () => {
    if (!confirm(`Delete schedule "${routine.title}"?`)) return;
    setErr(null);
    try {
      await api.deleteRoutine(routine.id);
      await refresh();
    } catch (e: any) { setErr(String(e)); }
  };

  return (
    <div className="rounded-xl border border-[var(--border)] bg-card overflow-hidden">
      <div className="p-4 flex items-start gap-4">
        {bot && <BotPortrait role={bot.name} size={44} />}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <div className="font-medium">{routine.title}</div>
            {routine.enabled ? (
              <span className="text-[10px] uppercase tracking-widest text-accent">on</span>
            ) : (
              <span className="text-[10px] uppercase tracking-widest text-text-dim">paused</span>
            )}
          </div>
          {routine.brief && (
            <div className="text-sm text-text-muted mt-1 line-clamp-2">{routine.brief}</div>
          )}
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-text-dim">
            <span>📅 {describeSchedule(routine.schedule)}</span>
            <span>⏱ Next: {fmtRel(routine.next_run_at)}</span>
            {sr.rate !== null && (
              <span>
                ✓ {sr.success}/{sr.total} runs passed ({Math.round(sr.rate * 100)}%)
              </span>
            )}
            {lastRun && (
              <span>· last: {describeLastRun(lastRun)}</span>
            )}
          </div>
        </div>
        <div className="flex flex-col gap-1.5 shrink-0">
          <button
            onClick={runNow}
            disabled={!routine.enabled}
            className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium hover:bg-accent/90 disabled:opacity-50"
            title="Run this schedule now"
          >
            Run now
          </button>
          <button
            onClick={toggleEnabled}
            className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-xs"
          >
            {routine.enabled ? "Pause" : "Resume"}
          </button>
          {editing ? (
            <button
              onClick={stopEdit}
              className="px-3 py-1.5 rounded-md border border-accent/50 text-accent text-xs"
            >
              Close
            </button>
          ) : (
            <button
              onClick={startEdit}
              className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted hover:text-text text-xs"
            >
              Edit
            </button>
          )}
        </div>
      </div>

      {editing && (
        <EditRoutineForm
          routine={routine}
          bots={bots}
          onSaved={() => { stopEdit(); refresh(); }}
          setErr={setErr}
        />
      )}

      {showAdvanced && !editing && (
        <div className="border-t border-[var(--border)] bg-bg-elev p-3 space-y-2">
          <div className="text-[10px] uppercase tracking-widest text-amber">Advanced</div>
          <div className="grid grid-cols-2 gap-2 text-xs">
            <KV k="id" v={routine.id} />
            <KV k="kind" v={routine.schedule.kind} />
            <KV k="next_run" v={routine.next_run_at ? new Date(routine.next_run_at * 1000).toLocaleString() : "—"} />
            <KV k="cron" v={(routine.schedule as any).expr || "—"} />
          </div>
          {(routine.last_n_runs || []).length > 0 && (
            <details className="mt-2">
              <summary className="text-xs text-text-muted cursor-pointer">Last 20 runs</summary>
              <div className="mt-2 max-h-48 overflow-y-auto">
                <table className="w-full text-[11px]">
                  <thead className="text-text-dim">
                    <tr><th className="text-left">when</th><th className="text-left">ok</th><th className="text-left">duration</th><th className="text-left">error</th></tr>
                  </thead>
                  <tbody>
                    {routine.last_n_runs.map((rr: any, i: number) => (
                      <tr key={i} className="border-t border-[var(--border)]">
                        <td className="font-mono">{new Date(rr.ts * 1000).toLocaleString()}</td>
                        <td>{rr.ok ? "✓" : "✗"}</td>
                        <td>{rr.duration_ms ? `${Math.round(rr.duration_ms)}ms` : "—"}</td>
                        <td className="text-text-dim truncate max-w-xs">{rr.error || ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
          <div className="flex justify-end pt-1">
            <button onClick={remove} className="text-xs text-danger hover:text-danger/80">
              Delete schedule
            </button>
          </div>
        </div>
      )}
    </div>
  );
}


function describeLastRun(r: any): string {
  if (!r) return "";
  if (r.ok === false) return "failed";
  if (r.ok === true) return "succeeded";
  return "ran";
}


function NewRoutineDialog({ bots, onClose, onCreated, setErr }: {
  bots: Bot[];
  onClose: () => void;
  onCreated: () => void;
  setErr: (s: string | null) => void;
}) {
  const [title, setTitle] = useState("");
  const [brief, setBrief] = useState("");
  const [assigned, setAssigned] = useState<string[]>(bots.length ? [bots[0].id] : []);
  // Natural language schedule — start simple, expose cron in advanced
  const [cadence, setCadence] = useState<"hourly" | "daily" | "weekly" | "weekdays" | "monthly" | "custom">("daily");
  const [atHour, setAtHour] = useState(9);
  const [cron, setCron] = useState("0 9 * * *");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    if (!title.trim() || !brief.trim()) {
      setErr("Title and brief are required");
      return;
    }
    let schedule: any;
    if (cadence === "hourly") schedule = { kind: "interval", every_seconds: 3600 };
    else if (cadence === "daily") schedule = { kind: "cron", expr: `0 ${atHour} * * *` };
    else if (cadence === "weekdays") schedule = { kind: "cron", expr: `0 ${atHour} * * 1-5` };
    else if (cadence === "weekly") schedule = { kind: "cron", expr: `0 ${atHour} * * 1` };
    else if (cadence === "monthly") schedule = { kind: "cron", expr: `0 ${atHour} 1 * *` };
    else schedule = { kind: "cron", expr: cron };

    setBusy(true);
    setErr(null);
    try {
      await api.createRoutine({ title, brief, assigned_bots: assigned, schedule } as any);
      onCreated();
    } catch (e: any) { setErr(String(e)); }
    finally { setBusy(false); }
  };

  return (
    <Modal title="New schedule" onClose={onClose}>
      <div className="space-y-4">
        <Field label="What should happen">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Daily standup summary"
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-full"
            autoFocus
          />
        </Field>
        <Field label="Brief" hint="The full request your Bot will see each run">
          <textarea
            value={brief}
            onChange={(e) => setBrief(e.target.value)}
            rows={3}
            placeholder="Pull yesterday's commits and summarize. Keep it under 200 words."
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-full"
          />
        </Field>

        <Field label="Assigned bot">
          <select
            value={assigned[0] || ""}
            onChange={(e) => setAssigned([e.target.value])}
            className="rounded-md px-3 py-2 text-sm focus:outline-none w-full"
          >
            <option value="">Pick one…</option>
            {bots.map((b) => (
              <option key={b.id} value={b.id}>{b.name} — {b.tagline}</option>
            ))}
          </select>
        </Field>

        <Field label="How often">
          <div className="grid grid-cols-3 gap-1.5">
            {(["hourly", "daily", "weekdays", "weekly", "monthly", "custom"] as const).map((c) => (
              <button
                key={c}
                onClick={() => setCadence(c)}
                className={[
                  "px-3 py-1.5 rounded-md text-xs border transition-colors",
                  cadence === c
                    ? "border-accent/50 bg-accent-soft text-accent"
                    : "border-[var(--border)] text-text-muted hover:text-text",
                ].join(" ")}
              >
                {c}
              </button>
            ))}
          </div>
        </Field>

        {(cadence === "daily" || cadence === "weekdays" || cadence === "weekly" || cadence === "monthly") && (
          <Field label="At what time" hint="Hour in 24h format, control plane's timezone">
            <select
              value={atHour}
              onChange={(e) => setAtHour(parseInt(e.target.value))}
              className="rounded-md px-3 py-2 text-sm focus:outline-none w-32"
            >
              {Array.from({ length: 24 }, (_, h) => (
                <option key={h} value={h}>{h.toString().padStart(2, "0")}:00</option>
              ))}
            </select>
          </Field>
        )}

        {cadence === "custom" && (
          <Field label="Cron expression" hint="minute hour day-of-month month day-of-week">
            <input
              value={cron}
              onChange={(e) => setCron(e.target.value)}
              className="rounded-md px-3 py-2 text-sm focus:outline-none w-full font-mono"
            />
          </Field>
        )}

        <div className="flex items-center justify-end gap-2 pt-2">
          <button onClick={onClose} className="px-3 py-1.5 rounded-md text-text-muted text-sm hover:text-text">Cancel</button>
          <button
            onClick={submit}
            disabled={busy}
            className="px-4 py-2 rounded-md bg-accent text-bg text-sm font-medium hover:bg-accent/90 disabled:opacity-50"
          >
            {busy ? "Creating…" : "Create schedule"}
          </button>
        </div>
      </div>
    </Modal>
  );
}


function EditRoutineForm({ routine, bots, onSaved, setErr }: {
  routine: Routine;
  bots: Bot[];
  onSaved: () => void;
  setErr: (s: string | null) => void;
}) {
  const [brief, setBrief] = useState(routine.brief || "");
  const [title, setTitle] = useState(routine.title || "");
  const [cron, setCron] = useState((routine.schedule as any).expr || "");
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      const patch: any = { title, brief };
      if (routine.schedule.kind === "cron") patch.schedule = { kind: "cron", expr: cron };
      await api.patchRoutine(routine.id, patch);
      onSaved();
    } catch (e: any) { setErr(String(e)); }
    finally { setBusy(false); }
  };

  return (
    <div className="border-t border-[var(--border)] bg-bg-elev p-4 space-y-3">
      <Field label="Title">
        <input value={title} onChange={(e) => setTitle(e.target.value)} className="rounded-md px-3 py-1.5 text-sm focus:outline-none w-full" />
      </Field>
      <Field label="Brief">
        <textarea value={brief} onChange={(e) => setBrief(e.target.value)} rows={3} className="rounded-md px-3 py-1.5 text-sm focus:outline-none w-full" />
      </Field>
      {routine.schedule.kind === "cron" && (
        <Field label="Cron expression">
          <input value={cron} onChange={(e) => setCron(e.target.value)} className="rounded-md px-3 py-1.5 text-sm focus:outline-none w-full font-mono" />
        </Field>
      )}
      <div className="flex items-center justify-end gap-2">
        <button onClick={save} disabled={busy} className="px-3 py-1.5 rounded-md bg-accent text-bg text-xs font-medium disabled:opacity-50">
          {busy ? "Saving…" : "Save"}
        </button>
      </div>
    </div>
  );
}


function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="text-xs text-text-muted mb-1">{label}</div>
      {children}
      {hint && <div className="text-[11px] text-text-dim mt-1">{hint}</div>}
    </div>
  );
}


function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm grid place-items-center p-4" onClick={onClose}>
      <div
        className="w-full max-w-xl max-h-[85vh] overflow-y-auto rounded-2xl border border-[var(--border)] bg-bg p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-4">
          <div className="text-lg font-semibold">{title}</div>
          <button onClick={onClose} className="text-text-muted hover:text-text text-xl leading-none">×</button>
        </div>
        {children}
      </div>
    </div>
  );
}


function KV({ k, v }: { k: string; v: any }) {
  return (
    <div>
      <div className="text-text-dim text-[10px] uppercase tracking-widest">{k}</div>
      <div className="font-mono text-text truncate">{String(v)}</div>
    </div>
  );
}