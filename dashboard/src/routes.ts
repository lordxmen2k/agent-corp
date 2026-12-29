/**
 * THE ROUTES, AS DATA.
 *
 * One application, one path per view. Everything that used to exist
 * still resolves: the old /v2 prefix, the five alias pairs, and the two
 * company paths (one of which no route ever matched).
 */

export const ROUTE_PATHS = {
  work: "/work",
  new: "/new",
  team: "/team",
  schedules: "/schedules",
  connections: "/connections",
  company: "/company",
  operator: "/operator",
  settings: "/settings",
  onboarding: "/onboarding",
} as const;

/** The landing page: the work queue. */
export const HOME_PATH = "/";

export const LEGACY_PATHS: Record<string, string> = {
  "/v2": HOME_PATH,
  "/v2/home": ROUTE_PATHS.new,
  "/v2/threads": ROUTE_PATHS.work,
  "/v2/bots": ROUTE_PATHS.team,
  "/v2/routines": ROUTE_PATHS.schedules,
  "/v2/plugins": ROUTE_PATHS.connections,
  "/home": ROUTE_PATHS.new,
  "/threads": ROUTE_PATHS.work,
  "/bots": ROUTE_PATHS.team,
  "/routines": ROUTE_PATHS.schedules,
  "/plugins": ROUTE_PATHS.connections,
};

/**
 * Where a path that used to exist now lives, or null when the path is
 * not a legacy one. A trailing slash is ignored.
 */
export function legacyPathToCanonical(pathname: string): string | null {
  const clean = pathname.replace(/\/+$/, "") || "/";
  const direct = LEGACY_PATHS[clean];
  if (direct) return direct;
  if (clean.startsWith("/v2/")) {
    const rest = clean.slice(3);
    return LEGACY_PATHS[rest] ?? rest;
  }
  if (clean.startsWith("/c/") || clean.startsWith("/companies/")) {
    return ROUTE_PATHS.company;
  }
  return null;
}
