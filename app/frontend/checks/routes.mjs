/* Every address of the app, with one real item for each address that names one. */
import { get } from "./lib.mjs";

const STAFF = ["admin", "approver", "reviewer", "governance"];
export const FIXED = ["/", "/cases", "/desk", "/changes", "/recalls", "/ledger", "/regions", "/beliefs", "/contested", "/second-looks", "/inbox", "/my-feedback", "/board", "/friday", "/learning", "/health", "/quality", "/incidents", "/ops", "/audit", "/admin", "/nowhere"];
export async function routes() {
  const cases = (await get("/cases?limit=100")).body?.cases || [], desk = (await get("/desk")).body || {}, incidents = (await get("/incidents")).body || {};
  const one = (v) => cases.find((c) => c.cause === v)?.case_id;
  const ids = [...new Set([one("ai_wrong"), one("data_wrong"), one("belief_wrong"), one("org_disagrees"), one("unresolved"), cases.find((c) => c.state === "review")?.case_id].filter(Boolean))];
  const fix = (desk.waiting || desk.items || [])[0]?.fix_id, inc = (incidents.incidents || incidents.open || [])[0]?.incident_id;
  return [...FIXED, ...ids.map((i) => `/cases/${i}`), ...(fix ? [`/desk/${fix}`] : []), ...(inc ? [`/incidents/${inc}`] : [])];
}
export { STAFF };
