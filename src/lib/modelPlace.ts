import type { Health } from "./types";

/**
 * Where the model runs, as the API reports it (HealthOut.modelLocation), so no sentence claims a contract stays on a
 * machine it has left. Null while the API has not said: nothing is claimed then. Triage risk review, 2026-10-09: the
 * interface said "run on this machine; no contract is sent to a hosted model" whatever the deployment.
 */
export function modelPlace(health: Health | null): { hosted: boolean; place: string } | null {
  if (!health || !health.modelLocation) return null;
  return health.modelLocation === "hosted" ? { hosted: true, place: health.modelHost || "a hosted GPU" } : { hosted: false, place: "the Verity server" };
}

/**
 * Whether the API this page talks to is on this computer: a local build, where no edge service stands between the
 * browser and the server, so the landing names none. Review 5 (2026-12-06): a local build said "through Cloudflare".
 * `apiUrl` is the configured API base (lib/api API_URL); an empty one is this page's own origin.
 */
export function apiIsLocal(apiUrl: string, pageHost: string): boolean {
  let host = pageHost;
  if (apiUrl) {
    try {
      host = new URL(apiUrl).hostname;
    } catch {
      return false;
    }
  }
  return ["localhost", "127.0.0.1", "[::1]", "::1"].includes(host) || host.endsWith(".localhost");
}
