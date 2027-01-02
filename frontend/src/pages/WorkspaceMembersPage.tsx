import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Shield, Trash2, UserPlus, Users } from "lucide-react";
import {
  addWorkspaceMember,
  listWorkspaceAuditLogs,
  listWorkspaceMembers,
  removeWorkspaceMember,
  updateWorkspaceMember,
  type WorkspaceAuditLogItem,
  type WorkspaceMember,
  type WorkspaceRole,
} from "@/api/workspaces";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { EmptyState, ErrorState, LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const ASSIGNABLE_ROLES: WorkspaceRole[] = ["ADMIN", "ANALYST", "VIEWER"];

const ROLE_DESCRIPTIONS: Record<WorkspaceRole, string> = {
  OWNER: "Full workspace control, member governance, and workspace lifecycle.",
  ADMIN: "Manage members, data sources, dataset uploads, and dashboards.",
  ANALYST: "Query approved datasets, verify insights, and build dashboards.",
  VIEWER: "Read-only access to authorized dashboards, reports, and history.",
};

export function WorkspaceMembersPage() {
  const { notify } = useToast();
  const [members, setMembers] = useState<WorkspaceMember[]>([]);
  const [auditLogs, setAuditLogs] = useState<WorkspaceAuditLogItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [role, setRole] = useState<WorkspaceRole>("ANALYST");
  const [adding, setAdding] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [mList, aList] = await Promise.all([
        listWorkspaceMembers(),
        listWorkspaceAuditLogs(30),
      ]);
      setMembers(mList);
      setAuditLogs(aList);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load members.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleAddMember = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!email.trim()) return;
    setAdding(true);
    try {
      const created = await addWorkspaceMember(email.trim(), role);
      setMembers((prev) => [...prev.filter((m) => m.id !== created.id), created]);
      setEmail("");
      notify(`Added ${created.email} as ${created.role}.`, "success");
      const refreshedLogs = await listWorkspaceAuditLogs(30);
      setAuditLogs(refreshedLogs);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not add member.");
    } finally {
      setAdding(false);
    }
  };

  const handleRoleChange = async (member: WorkspaceMember, nextRole: WorkspaceRole) => {
    try {
      const updated = await updateWorkspaceMember(member.user_id, { role: nextRole });
      setMembers((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
      notify(`Updated ${member.email} to ${nextRole}.`, "success");
      setAuditLogs(await listWorkspaceAuditLogs(30));
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not update role.");
    }
  };

  const handleRemove = async (member: WorkspaceMember) => {
    try {
      await removeWorkspaceMember(member.user_id);
      setMembers((prev) => prev.filter((m) => m.id !== member.id));
      notify(`Removed ${member.email} from workspace.`, "success");
      setAuditLogs(await listWorkspaceAuditLogs(30));
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not remove member.");
    }
  };

  if (loading) {
    return (
      <PageContainer>
        <LoadingState label="Loading workspace members and permissions..." />
      </PageContainer>
    );
  }

  if (error) {
    return (
      <PageContainer>
        <ErrorState
          title="Unable to load workspace members"
          message={error}
          onRetry={() => void loadAll()}
        />
      </PageContainer>
    );
  }

  return (
    <PageContainer>
      <PageHeading
        title="Workspace Members"
        description="Role-based access control (RBAC) and security audit trail for your workspace."
      />

      {/* Role matrix summary */}
      <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {(["OWNER", "ADMIN", "ANALYST", "VIEWER"] as WorkspaceRole[]).map((r) => (
          <div key={r} className="rounded-lg border border-border bg-surface p-4">
            <div className="flex items-center justify-between">
              <Badge variant={r === "OWNER" ? "info" : "neutral"}>{r}</Badge>
              <span className="text-caption text-text-muted tabular-nums">
                {members.filter((m) => m.role === r && m.status === "active").length} active
              </span>
            </div>
            <p className="mt-2 text-caption text-text-muted">{ROLE_DESCRIPTIONS[r]}</p>
          </div>
        ))}
      </div>

      {/* Add Member Form */}
      <form
        onSubmit={(e) => void handleAddMember(e)}
        className="mb-6 rounded-lg border border-border bg-surface p-5 space-y-3"
      >
        <h2 className="flex items-center gap-2 text-h3 font-semibold text-text">
          <UserPlus className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>Add Team Member</span>
        </h2>
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[240px] flex-1">
            <label
              htmlFor="member-email"
              className="mb-1 block text-caption font-medium text-text-muted"
            >
              Registered User Email
            </label>
            <Input
              id="member-email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="colleague@company.com"
              required
            />
          </div>
          <div>
            <label
              htmlFor="member-role"
              className="mb-1 block text-caption font-medium text-text-muted"
            >
              Workspace Role
            </label>
            <select
              id="member-role"
              value={role}
              onChange={(e) => setRole(e.target.value as WorkspaceRole)}
              className="h-10 rounded-md border border-border bg-bg px-3 text-small text-text focus:outline-none focus:ring-2 focus:ring-ring"
            >
              {ASSIGNABLE_ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </div>
          <Button type="submit" disabled={adding}>
            {adding ? "Adding..." : "Add Member"}
          </Button>
        </div>
      </form>

      {/* Members Table */}
      <div className="mb-6 rounded-lg border border-border bg-surface p-5">
        <h2 className="mb-3 flex items-center gap-2 text-h3 font-semibold text-text">
          <Users className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>Active &amp; Managed Members ({members.length})</span>
        </h2>
        {members.length === 0 ? (
          <EmptyState
            title="No workspace members found"
            description="Sign in to view or manage team members for this workspace."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-small">
              <thead className="border-b border-border text-caption text-text-muted">
                <tr>
                  <th className="py-2 pr-4">Member</th>
                  <th className="py-2 pr-4">Email</th>
                  <th className="py-2 pr-4">Role</th>
                  <th className="py-2 pr-4">Status</th>
                  <th className="py-2 pr-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {members.map((m) => (
                  <tr key={m.id}>
                    <td className="py-2.5 pr-4 font-medium text-text">{m.full_name}</td>
                    <td className="py-2.5 pr-4 font-mono text-caption text-text-muted">
                      {m.email}
                    </td>
                    <td className="py-2.5 pr-4">
                      {m.role === "OWNER" ? (
                        <Badge variant="info">OWNER</Badge>
                      ) : (
                        <select
                          aria-label={`Role for ${m.email}`}
                          value={m.role}
                          onChange={(e) =>
                            void handleRoleChange(m, e.target.value as WorkspaceRole)
                          }
                          className="h-8 rounded border border-border bg-bg px-2 text-caption text-text"
                        >
                          {ASSIGNABLE_ROLES.map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </select>
                      )}
                    </td>
                    <td className="py-2.5 pr-4">
                      <Badge variant={m.status === "active" ? "success" : "warning"}>
                        {m.status}
                      </Badge>
                    </td>
                    <td className="py-2.5 pr-4 text-right">
                      {m.role !== "OWNER" ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={`Remove ${m.email}`}
                          onClick={() => void handleRemove(m)}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-danger" />
                        </Button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Audit Log Trail */}
      <div className="rounded-lg border border-border bg-surface p-5">
        <h2 className="mb-3 flex items-center gap-2 text-h3 font-semibold text-text">
          <Shield className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>Security &amp; Governance Audit Log</span>
        </h2>
        {auditLogs.length === 0 ? (
          <p className="text-caption text-text-muted">
            Audit events are visible to workspace owners and administrators.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-caption">
              <thead className="border-b border-border text-text-muted">
                <tr>
                  <th className="py-2 pr-4">Timestamp</th>
                  <th className="py-2 pr-4">Actor</th>
                  <th className="py-2 pr-4">Action</th>
                  <th className="py-2 pr-4">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {auditLogs.map((log) => (
                  <tr key={log.id}>
                    <td className="whitespace-nowrap py-2 pr-4 tabular-nums text-text-muted">
                      {new Date(log.created_at).toLocaleString()}
                    </td>
                    <td className="py-2 pr-4 font-mono text-text">{log.actor}</td>
                    <td className="py-2 pr-4">
                      <Badge variant="neutral">{log.action}</Badge>
                    </td>
                    <td className="py-2 pr-4 font-mono text-text-muted">
                      {JSON.stringify(log.detail)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </PageContainer>
  );
}
