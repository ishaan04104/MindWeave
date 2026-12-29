/** Client-side mirror of mindweave/security/access.py ROLE_PERMISSIONS.
 *
 * The backend always enforces authorization live on every request; these helpers
 * keep the Studio UI honest by hiding or disabling actions the active role
 * cannot perform instead of letting users hit avoidable 403 errors.
 */

export type WorkspaceRole = "owner" | "admin" | "member" | "viewer";

export function normalizeRole(role?: string | null): WorkspaceRole {
  if (role === "owner" || role === "admin" || role === "member" || role === "viewer") {
    return role;
  }
  return "viewer";
}

export function canWrite(role?: string | null): boolean {
  const r = normalizeRole(role);
  return r === "owner" || r === "admin" || r === "member";
}

export function canDelete(role?: string | null): boolean {
  const r = normalizeRole(role);
  return r === "owner" || r === "admin";
}

export function canManageMembers(role?: string | null): boolean {
  const r = normalizeRole(role);
  return r === "owner" || r === "admin";
}

export function canReview(role?: string | null): boolean {
  const r = normalizeRole(role);
  return r === "owner" || r === "admin";
}

export function canReadAudit(role?: string | null): boolean {
  const r = normalizeRole(role);
  return r === "owner" || r === "admin";
}

export function canDeleteWorkspace(role?: string | null): boolean {
  return normalizeRole(role) === "owner";
}

export function canModifyMember(
  actorRole: string | null | undefined,
  actorUserId: string | null | undefined,
  targetRole: string,
  targetUserId: string,
): boolean {
  const actor = normalizeRole(actorRole);
  if (actor !== "owner" && actor !== "admin") return false;
  if (targetRole === "owner") return false;
  if (actorUserId && targetUserId === actorUserId) return false;
  if (targetRole === "admin" && actor !== "owner") return false;
  return true;
}

export const ROLE_SUMMARY: Record<WorkspaceRole, string> = {
  owner: "Full control, including deleting the workspace and managing admins.",
  admin: "Manage members (viewer/member), approve joins & versions, delete datasets, view audit logs.",
  member: "Upload datasets, build RAG indexes, deploy agents, run workflows & evaluations.",
  viewer: "Read-only access: chat, search knowledge, run analytics & view approved results.",
};
