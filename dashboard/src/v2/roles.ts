/**
 * The role namespace: one alias table for two names for the same job.
 *
 * The v2 Bots ("Finance", "QA", "Ops") and the legacy crew ("CFO",
 * "QC", "COO") are the same people under two naming schemes, and the
 * product draws one portrait for each of them. That is why the alias
 * table lives in its own module: the portrait component and the avatar
 * store both need it, and a second copy of it would drift -- which is
 * exactly what happened to the worker roster in the kernel.
 */

/** A role or Bot name -> the portrait it wears. */
export const LEGACY_ALIAS: Record<string, string> = {
  CEO: "CEO",
  CFO: "Finance",
  COO: "Ops",
  Sales: "Sales",
  Copywriter: "Copywriter",
  QC: "QA",
  "Report Writer": "Report Writer",
  Programmer: "Programmer",
  Reconciler: "Reconciler",
  Categorizer: "Categorizer",
  Integrator: "Integrator",
  Marketer: "Marketer",
  Designer: "Designer",
  Researcher: "Researcher",
  Engineer: "Engineer",
  Writer: "Writer",
  "Chief of Staff": "Chief of Staff",
};

/** Pooled agents are "Copywriter-1", "Copywriter-2", ... */
const POOL_SUFFIX = /-\d+$/;

/** Map a runtime role onto the portrait that represents it. */
export function resolveRole(role: string): string {
  const base = (role || "").trim().replace(POOL_SUFFIX, "");
  return LEGACY_ALIAS[base] || base || role;
}

/** Every portrait the product draws, and therefore every avatar-able key. */
export const PORTRAIT_KEYS: string[] = Array.from(
  new Set(Object.values(LEGACY_ALIAS)),
);
