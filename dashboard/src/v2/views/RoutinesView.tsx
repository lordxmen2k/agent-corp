import React, { useEffect, useState } from "react";
import { api, Routine, RoutineSchedule, Bot } from "../lib/api";

function fmtRel(t: number | null | undefined) {
  if (!t) return "â€”";
  const s = t - Date.now() / 1000;
  if (s <= 0) return "overdue";
  if (s < 60) return `in ${Math.floor(s)}s`;
  if (s < 3600) return `in ${Math.floor(s / 60)}m`;
  if (s < 86400) return `in ${Math.floor(s / 3600)}h`;
  return `in ${Math.floor(s / 86400)}d`;
}

export function RoutinesView() {
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [bots, setBots] = useState<Bot[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [showNew, setShowNew] = useState(false);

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
    const it = setInterval(refresh, 8000);
    return () => clearInterval(it);
  }, []);

  return (
    <div className="p-6 max-w-4xl">
      <div className="flex items-center justify-between mb-5">
        <h2 className="text-lg font-semibold">Routines</h2>
        <button
          onClick={() => setShowNew(true)}
          className="text-xs px-3 py-1.5 rounded-md bg-accent text-bg hover:bg-accent/90"
        >
          + New routine
        </button>
      </div>
      {err && <div className="text-danger text-sm mb-3">{err}</div>}

      {showNew && (
        <NewRoutineDialog
          bots={bots}
          onClose={() => setShowNew(false)}
          onCreated={() => {
            setShowNew(false);
            refresh();
          }}
        />
      )}

      <div className="space-y-2">
        {routines.length === 0 && !showNew && (
          <div className="text-text-muted text-sm py-12 text-center">No routines yet.</div>
        )}
        {routines.map((r) => (
          <RoutineRow key={r.id} routine={r} onChange={refresh} />
        ))}
      </div>
    </div>
  );
}

function RoutineRow({ routine, onChange }: { routine: Routine; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const lastRuns = routine.last_n_runs || [];
  const lastOk = lastRuns.find((r) => r.at);

  return (
    <div className="rounded-lg border border-[var(--border)] bg-card p-4">
      <div className="flex items-start justify-between">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span
              className={[
                "inline-block w-1.5 h-1.5 rounded-full",
                routine.enabled ? "bg-accent" : "bg-text-dim",
              ].join(" ")}
            />
            <span className="font-medium">{routine.name}</span>
            <span className="text-[10px] font-mono text-text-dim px-1.5 py-0.5 rounded bg-bg-elev border border-[var(--border)]">
              {routine.schedule_kind}
            </span>
          </div>
          <div className="text-xs text-text-muted mt-1 font-mono">{routine.schedule_expr}</div>
          <div className="text-xs text-text-dim mt-1 line-clamp-1">{routine.instruction}</div>
        </div>
        <div className="flex items-center gap-2">
          <button
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await api.runRoutineNow(routine.id);
                onChange();
              } finally {
                setBusy(false);
              }
            }}
            className="text-xs px-2.5 py-1 rounded border border-[var(--border)] text-text-muted hover:text-text"
          >
            Run now
          </button>
          <button
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await api.patchRoutine(routine.id, { enabled: !routine.enabled });
                onChange();
              } finally {
                setBusy(false);
              }
            }}
            className="text-xs px-2.5 py-1 rounded border border-[var(--border)] text-text-muted hover:text-text"
          >
            {routine.enabled ? "Disable" : "Enable"}
          </button>
          <button
            disabled={busy}
            onClick={async () => {
              if (!confirm(`Delete routine "${routine.name}"?`)) return;
              setBusy(true);
              try {
                await api.deleteRoutine(routine.id);
                onChange();
              } finally {
                setBusy(false);
              }
            }}
            className="text-xs px-2 py-1 rounded text-text-dim hover:text-danger"
          >
            âœ•
          </button>
        </div>
      </div>
      <div className="mt-3 grid grid-cols-3 gap-3 text-[11px] font-mono text-text-dim">
        <div>
          <div className="text-text-dim text-[10px] uppercase">Next</div>
          <div>{fmtRel(routine.next_run_at)}</div>
        </div>
        <div>
          <div className="text-text-dim text-[10px] uppercase">Last run</div>
          <div>{lastOk ? new Date(lastOk.at * 1000).toLocaleString() : "â€”"}</div>
        </div>
        <div>
          <div className="text-text-dim text-[10px] uppercase">Assigned</div>
          <div>{routine.assigned_bots.length || "â€”"}</div>
        </div>
      </div>
    </div>
  );
}

function NewRoutineDialog({ bots, onClose, onCreated }: { bots: Bot[]; onClose: () => void; onCreated: () => void }) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<RoutineSchedule>("interval");
  const [expr, setExpr] = useState("every_5m");
  const [instruction, setInstruction] = useState("");
  const [assigned, setAssigned] = useState<string[]>(bots.length ? [bots[0].id] : []);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const create = async () => {
    if (!name.trim() || !instruction.trim()) {
      setErr("Name and instruction are required");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      await api.createRoutine({
        name: name.trim(),
        schedule_kind: kind,
        schedule_expr: expr,
        instruction: instruction.trim(),
        assigned_bots: assigned,
      });
      onCreated();
    } catch (e: any) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mb-5 p-5 rounded-lg border border-[var(--border)] bg-bg-elev">
      <h3 className="font-medium mb-3">New routine</h3>
      {err && <div className="text-danger text-sm mb-2">{err}</div>}
      <div className="grid grid-cols-2 gap-3 mb-3">
        <div>
          <label className="block text-[10px] uppercase tracking-widest text-text-muted mb-1">Name</label>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Daily standup summary"
            className="w-full bg-card border border-[var(--border)] rounded-md px-3 py-1.5 text-sm focus:outline-none focus:border-accent/40"
          />
        </div>
        <div>
          <label className="block text-[10px] uppercase tracking-widest text-text-muted mb-1">Schedule</label>
          <div className="flex gap-2">
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as RoutineSchedule)}
              className="bg-card border border-[var(--border)] rounded-md px-2 py-1.5 text-sm"
            >
              <option value="interval">interval</option>
              <option value="cron">cron</option>
            </select>
            <input
              value={expr}
              onChange={(e) => setExpr(e.target.value)}
              placeholder={kind === "interval" ? "every_5m" : "0 9 * * *"}
              className="flex-1 bg-card border border-[var(--border)] rounded-md px-3 py-1.5 text-sm font-mono focus:outline-none focus:border-accent/40"
            />
          </div>
        </div>
      </div>
      <label className="block text-[10px] uppercase tracking-widest text-text-muted mb-1">Instruction</label>
      <textarea
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
        rows={3}
        placeholder="Pull last 24h of messages, summarize, post to #general"
        className="w-full bg-card border border-[var(--border)] rounded-md p-2 text-sm mb-3 focus:outline-none focus:border-accent/40"
      />
      <label className="block text-[10px] uppercase tracking-widest text-text-muted mb-1">Assigned bots</label>
      <div className="space-y-1 mb-4">
        {bots.map((b) => (
          <label key={b.id} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={assigned.includes(b.id)}
              onChange={(e) =>
                setAssigned(e.target.checked ? [...assigned, b.id] : assigned.filter((x) => x !== b.id))
              }
              className="accent-accent"
            />
            {b.name}
          </label>
        ))}
      </div>
      <div className="flex gap-2">
        <button
          onClick={create}
          disabled={busy}
          className="px-4 py-1.5 rounded-md bg-accent text-bg font-medium text-sm hover:bg-accent/90 disabled:opacity-50"
        >
          {busy ? "Creatingâ€¦" : "Create"}
        </button>
        <button onClick={onClose} className="px-4 py-1.5 rounded-md border border-[var(--border)] text-text-muted text-sm">
          Cancel
        </button>
      </div>
    </div>
  );
}