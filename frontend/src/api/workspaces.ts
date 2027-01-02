import { authHeaders, isMockModeEnabled, resolveWorkspaceId } from "@/api/ask";

export type WorkspaceRole = "OWNER" | "ADMIN" | "ANALYST" | "VIEWER";
export type MembershipStatus = "active" | "revoked";

export interface WorkspaceMember {
  id: string;
  workspace_id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: WorkspaceRole;
  status: MembershipStatus;
  created_at: string;
}

export interface WorkspaceAuditLogItem {
  id: string;
  workspace_id: string | null;
  actor: string;
  action: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export async function listWorkspaceMembers(): Promise<WorkspaceMember[]> {
  if (isMockModeEnabled()) {
    return [
      {
        id: "m_1",
        workspace_id: "mock_ws",
        user_id: "u_1",
        email: "owner@demo.local",
        full_name: "Workspace Owner",
        role: "OWNER",
        status: "active",
        created_at: new Date().toISOString(),
      },
    ];
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) return [];
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members`,
    { headers: authHeaders() }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to load members (${res.status}).`);
  }
  return (await res.json()) as WorkspaceMember[];
}

export async function addWorkspaceMember(
  email: string,
  role: WorkspaceRole
): Promise<WorkspaceMember> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ email, role }),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to add member (${res.status}).`);
  }
  return (await res.json()) as WorkspaceMember;
}

export async function updateWorkspaceMember(
  memberUserId: string,
  updates: { role?: WorkspaceRole; status?: MembershipStatus }
): Promise<WorkspaceMember> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(memberUserId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(updates),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to update member (${res.status}).`);
  }
  return (await res.json()) as WorkspaceMember;
}

export async function removeWorkspaceMember(memberUserId: string): Promise<void> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) throw new Error("No active workspace found.");
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(memberUserId)}`,
    {
      method: "DELETE",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    const err = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(err.message || `Failed to remove member (${res.status}).`);
  }
}

export async function listWorkspaceAuditLogs(
  limit = 50
): Promise<WorkspaceAuditLogItem[]> {
  if (isMockModeEnabled()) return [];
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) return [];
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/audit-logs?limit=${limit}`,
    { headers: authHeaders() }
  );
  if (!res.ok) {
    return [];
  }
  return (await res.json()) as WorkspaceAuditLogItem[];
}
