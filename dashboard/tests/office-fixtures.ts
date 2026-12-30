/**
 * THE REAL AGENTS PAYLOAD.
 *
 * `GET /api/companies/{id}/agents` returns a record keyed by SLOT ID, and
 * the `role` field inside each value repeats across slots: `QC` and `QC-1`
 * both carry `role: "QC"`. Slot id is the only unique identity.
 *
 * Captured live from Northwind Labs (178ad5f5cb64) on 2026-12-30.
 */
export interface FixtureAgent {
  role: string;
  last_action: string;
  last_active_at: number;
  current_task_id: string | null;
}

const TASK = "9e4506f1-ba3d-4f81-9b21-ac2593c84a21";

export const REAL_AGENTS: Record<string, FixtureAgent> = {
  CEO: { role: "CEO", last_action: "idle", last_active_at: 1798557041.0148506, current_task_id: TASK },
  CFO: { role: "CFO", last_action: "waiting", last_active_at: 1798556952.5551212, current_task_id: TASK },
  COO: { role: "COO", last_action: "talking", last_active_at: 1798557042.1736665, current_task_id: null },
  QC: { role: "QC", last_action: "waiting", last_active_at: 1798557032.3244848, current_task_id: TASK },
  "QC-1": { role: "QC", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Sales: { role: "Sales", last_action: "waiting", last_active_at: 1798556951.1789794, current_task_id: TASK },
  Integrator: { role: "Integrator", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Integrator-1": { role: "Integrator", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Integrator-2": { role: "Integrator", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Copywriter: { role: "Copywriter", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Copywriter-1": { role: "Copywriter", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Copywriter-2": { role: "Copywriter", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Designer: { role: "Designer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Designer-1": { role: "Designer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Designer-2": { role: "Designer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Engineer: { role: "Engineer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Engineer-1": { role: "Engineer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Engineer-2": { role: "Engineer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Marketer: { role: "Marketer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Marketer-1": { role: "Marketer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Marketer-2": { role: "Marketer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Programmer: { role: "Programmer", last_action: "waiting", last_active_at: 1798557033.3817294, current_task_id: TASK },
  "Programmer-1": { role: "Programmer", last_action: "talking", last_active_at: 1798557014.6661444, current_task_id: null },
  "Programmer-2": { role: "Programmer", last_action: "talking", last_active_at: 1798557022.8174927, current_task_id: null },
  "Report Writer": { role: "Report Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Report Writer-1": { role: "Report Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Report Writer-2": { role: "Report Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Researcher: { role: "Researcher", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Researcher-1": { role: "Researcher", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Researcher-2": { role: "Researcher", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  Writer: { role: "Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Writer-1": { role: "Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
  "Writer-2": { role: "Writer", last_action: "idle", last_active_at: 0.0, current_task_id: null },
};

/** The exact walk order the roster must produce for REAL_AGENTS. */
export const EXPECTED_ORDER: string[] = [
  "CEO", "CFO", "COO",
  "Copywriter", "Copywriter-1", "Copywriter-2",
  "Designer", "Designer-1", "Designer-2",
  "Engineer", "Engineer-1", "Engineer-2",
  "Integrator", "Integrator-1", "Integrator-2",
  "Marketer", "Marketer-1", "Marketer-2",
  "Programmer", "Programmer-1", "Programmer-2",
  "QC", "QC-1",
  "Report Writer", "Report Writer-1", "Report Writer-2",
  "Researcher", "Researcher-1", "Researcher-2",
  "Sales",
  "Writer", "Writer-1", "Writer-2",
];
