import { SecondaryActions } from "../../shared/ui/SecondaryActions";
/**
 * TeamsPage — teams, members, and invitations for the current organization.
 * Data: GET/PATCH/DELETE /api/orgs/{id}/members*, POST .../invitations,
 *       GET/POST/PATCH/DELETE /api/orgs/{id}/teams*
 */
import { useState, useEffect, useCallback, useRef } from "react";
import { useTranslation } from "react-i18next";
import { apiFetch, parseJSON } from "../../shared/utils/api";
import { useToast } from "../../contexts/toast";
import { useOrg } from "../../contexts/OrgContext";
import { S } from "../../styles/theme";
import { GoldButton, GlassCard } from "../../shared/ui/gold";
import { EmptyState } from "../../shared/ui/EmptyState";
import { useOrgPresence } from "../../shared/hooks/useOrgPresence";
import { TeamChatPanel } from "./components/TeamChatPanel";

type Role = "owner" | "admin" | "manager" | "developer" | "operator" | "viewer";

interface Member {
  user_id: string; email: string; name: string | null; role: Role; joined_at: string;
}

interface Team {
  id: string; organization_id: string; name: string; description: string | null;
  created_at: string; updated_at: string;
}

interface TeamMember { user_id: string; email: string; name: string | null; joined_at: string }

const ROLES: Role[] = ["owner", "admin", "manager", "developer", "operator", "viewer"];
// Solid color (badge text/border) + the matching pre-mixed "-dim" token
// (badge background) — every value here is an existing design token, no
// hardcoded hex, no new CSS.
const ROLE_COLOR: Record<Role, string> = {
  owner: "var(--yellow)", admin: "var(--red)", manager: "var(--accent)",
  developer: "var(--blue)", operator: "var(--green)", viewer: "var(--t4)",
};
const ROLE_BG: Record<Role, string> = {
  owner: "var(--yellow-dim)", admin: "var(--red-dim)", manager: "var(--accent-dim)",
  developer: "var(--blue-dim)", operator: "var(--green-dim)", viewer: "var(--bg-hover)",
};

export function TeamsPage() {
  const { currentOrgId } = useOrg();
  return <TeamsWorkspace key={currentOrgId ?? "no-org"} />;
}

function TeamsWorkspace() {
  const { t } = useTranslation("teams");
  const toast = useToast();
  const { currentOrgId, currentOrg, orgs } = useOrg();
  const { isOnline } = useOrgPresence(currentOrgId);
  const [members, setMembers] = useState<Member[]>([]);
  const [loading, setLoading] = useState(true);
  const [membersError, setMembersError] = useState(false);
  const [inviting, setInviting] = useState(false);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<Role>("viewer");
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  const [teams, setTeams] = useState<Team[]>([]);
  const [teamsLoading, setTeamsLoading] = useState(true);
  const [teamsError, setTeamsError] = useState(false);
  const [creatingTeam, setCreatingTeam] = useState(false);
  const [newTeamName, setNewTeamName] = useState("");
  const [newTeamDesc, setNewTeamDesc] = useState("");
  const [teamSaving, setTeamSaving] = useState(false);
  const [teamBusy, setTeamBusy] = useState<string | null>(null);
  const [expandedTeam, setExpandedTeam] = useState<string | null>(null);
  const [teamMembers, setTeamMembers] = useState<Record<string, TeamMember[]>>({});
  const [teamMembersLoading, setTeamMembersLoading] = useState<Record<string, boolean>>({});
  const [teamMembersError, setTeamMembersError] = useState<Record<string, boolean>>({});
  const teamMemberRequests = useRef<Record<string, number>>({});
  const [addMemberUserId, setAddMemberUserId] = useState("");
  const [showGeneralChat, setShowGeneralChat] = useState(false);
  const [chatTeam, setChatTeam] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!currentOrgId) { setMembers([]); setLoading(false); return; }
    setLoading(true);
    setMembersError(false);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/members`);
      if (!r.ok) throw new Error();
      const d = await parseJSON<{ members: Member[] }>(r, "/api/orgs/{id}/members");
      setMembers(d.members);
    } catch {
      setMembers([]);
      setMembersError(true);
    } finally { setLoading(false); }
  }, [currentOrgId]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => { if (active) void load(); });
    return () => { active = false; };
  }, [load]);

  const loadTeams = useCallback(async () => {
    if (!currentOrgId) { setTeams([]); setTeamsLoading(false); return; }
    setTeamsLoading(true);
    setTeamsError(false);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/teams`);
      if (!r.ok) throw new Error();
      const d = await parseJSON<{ teams: Team[] }>(r, "/api/orgs/{id}/teams");
      setTeams(d.teams);
    } catch {
      setTeams([]);
      setTeamsError(true);
    } finally { setTeamsLoading(false); }
  }, [currentOrgId]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => { if (active) void loadTeams(); });
    return () => { active = false; };
  }, [loadTeams]);
  const createTeam = async () => {
    if (!currentOrgId || !newTeamName.trim()) return;
    setTeamSaving(true);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/teams`, {
        method: "POST",
        body: JSON.stringify({ name: newTeamName.trim(), description: newTeamDesc.trim() || undefined }),
      });
      if (!r.ok) {
        const e = await parseJSON<{ detail?: string }>(r, "create team").catch(() => ({ detail: undefined }));
        throw new Error(e.detail || t("teamsList.createFailedDefault"));
      }
      const team = await parseJSON<Team>(r, "create team");
      setTeams(prev => [...prev, team]);
      toast(t("teamsList.createdToast", { name: team.name }), "ok");
      setNewTeamName(""); setNewTeamDesc(""); setCreatingTeam(false);
    } catch (e) {
      toast((e as Error).message || t("teamsList.createFailedDefault"), "err");
    } finally { setTeamSaving(false); }
  };

  const deleteTeam = async (teamId: string) => {
    if (!currentOrgId) return;
    if (!confirm(t("teamsList.confirmDelete"))) return;
    setTeamBusy(teamId);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/teams/${teamId}`, { method: "DELETE" });
      if (!r.ok) throw new Error();
      setTeams(prev => prev.filter(tm => tm.id !== teamId));
      if (expandedTeam === teamId) setExpandedTeam(null);
      if (chatTeam === teamId) setChatTeam(null);
      toast(t("teamsList.deletedToast"), "ok");
    } catch { toast(t("teamsList.deleteFailedToast"), "err"); }
    finally { setTeamBusy(null); }
  };

  const loadTeamMembers = useCallback(async (teamId: string) => {
    if (!currentOrgId) return;
    const request = (teamMemberRequests.current[teamId] ?? 0) + 1;
    teamMemberRequests.current[teamId] = request;
    setTeamMembersLoading(prev => ({ ...prev, [teamId]: true }));
    setTeamMembersError(prev => ({ ...prev, [teamId]: false }));
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/teams/${teamId}/members`);
      if (!r.ok) throw new Error("Team members unavailable");
      const d = await parseJSON<{ members: TeamMember[] }>(r, "team members");
      if (!Array.isArray(d.members)) throw new Error("Invalid team members response");
      if (teamMemberRequests.current[teamId] === request) {
        setTeamMembers(prev => ({ ...prev, [teamId]: d.members }));
      }
    } catch {
      if (teamMemberRequests.current[teamId] !== request) return;
      setTeamMembers(prev => { const next = { ...prev }; delete next[teamId]; return next; });
      setTeamMembersError(prev => ({ ...prev, [teamId]: true }));
    } finally {
      if (teamMemberRequests.current[teamId] === request) {
        setTeamMembersLoading(prev => ({ ...prev, [teamId]: false }));
      }
    }
  }, [currentOrgId]);

  const toggleTeam = (teamId: string) => {
    setAddMemberUserId("");
    if (expandedTeam === teamId) { setExpandedTeam(null); return; }
    setExpandedTeam(teamId);
    if (!teamMembers[teamId] && !teamMembersLoading[teamId]) void loadTeamMembers(teamId);
  };

  const addTeamMember = async (teamId: string) => {
    const userId = addMemberUserId;
    const loaded = teamMembers[teamId];
    if (!currentOrgId || !userId || !loaded || teamMembersError[teamId] ||
        !members.some(m => m.user_id === userId) || loaded.some(m => m.user_id === userId)) return;
    setTeamBusy(teamId);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/teams/${teamId}/members`, {
        method: "POST", body: JSON.stringify({ user_id: userId }),
      });
      if (!r.ok) {
        const e = await parseJSON<{ detail?: string }>(r, "add team member").catch(() => ({ detail: undefined }));
        throw new Error(e.detail || t("teamMembers.addFailedDefault"));
      }
      setAddMemberUserId("");
      toast(t("teamMembers.addedToast"), "ok");
      await loadTeamMembers(teamId);
    } catch (e) {
      toast((e as Error).message || t("teamMembers.addFailedDefault"), "err");
    } finally { setTeamBusy(null); }
  };

  const removeTeamMember = async (teamId: string, userId: string) => {
    if (!currentOrgId) return;
    setTeamBusy(`${teamId}:${userId}`);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/teams/${teamId}/members/${userId}`, { method: "DELETE" });
      if (!r.ok) throw new Error();
      setTeamMembers(prev => ({ ...prev, [teamId]: (prev[teamId] || []).filter(m => m.user_id !== userId) }));
      toast(t("teamMembers.removedToast"), "ok");
    } catch { toast(t("teamMembers.removeFailedToast"), "err"); }
    finally { setTeamBusy(null); }
  };

  const invite = async () => {
    if (!currentOrgId || !inviteEmail.trim()) return;
    setSaving(true);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/invitations`, {
        method: "POST", body: JSON.stringify({ email: inviteEmail.trim(), role: inviteRole }),
      });
      if (!r.ok) {
        const e = await parseJSON<{ detail?: string }>(r, "invite").catch(() => ({ detail: undefined }));
        throw new Error(e.detail || t("inviteForm.sendFailedDefault"));
      }
      toast(t("inviteForm.invitedToast", { email: inviteEmail.trim() }), "ok");
      setInviteEmail(""); setInviting(false);
    } catch (e) {
      toast((e as Error).message || t("inviteForm.sendFailedDefault"), "err");
    } finally { setSaving(false); }
  };

  const changeRole = async (userId: string, role: Role) => {
    if (!currentOrgId) return;
    setBusy(userId);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/members/${userId}`, {
        method: "PATCH", body: JSON.stringify({ role }),
      });
      if (!r.ok) throw new Error();
      setMembers(prev => prev.map(m => m.user_id === userId ? { ...m, role } : m));
      toast(t("membersList.roleUpdatedToast"), "ok");
    } catch { toast(t("membersList.roleUpdateFailedToast"), "err"); }
    finally { setBusy(null); }
  };

  const removeMember = async (userId: string) => {
    if (!currentOrgId) return;
    if (!confirm(t("membersList.confirmRemove"))) return;
    setBusy(userId);
    try {
      const r = await apiFetch(`/api/orgs/${currentOrgId}/members/${userId}`, { method: "DELETE" });
      if (!r.ok) throw new Error();
      setMembers(prev => prev.filter(m => m.user_id !== userId));
      toast(t("membersList.removedToast"), "ok");
    } catch { toast(t("membersList.removeFailedToast"), "err"); }
    finally { setBusy(null); }
  };

  if (!currentOrgId) {
    return (
      <EmptyState
        icon={<span style={{ fontSize: 40 }}>👥</span>}
        title={t("noOrg.title")}
        description={orgs.length === 0 ? t("noOrg.descriptionNoOrgs") : t("noOrg.descriptionHasOrgs")}
      />
    );
  }

  return (
    <>
      <header style={S.header}>
        <span style={S.headerTitle}>{t("header.title", { orgName: currentOrg?.name ?? "…" })}</span>
        <div style={{ display: "flex", gap: 8 }}>
          <SecondaryActions>
<GoldButton variant="ghost" onClick={() => setShowGeneralChat(v => !v)}>{t("header.generalChat")}</GoldButton>
<GoldButton variant="ghost" onClick={() => setCreatingTeam(v => !v)}>{t("header.newTeam")}</GoldButton>
</SecondaryActions>

          <GoldButton onClick={() => setInviting(v => !v)}>{t("header.inviteMember")}</GoldButton>
        </div>
      </header>

      <div style={{ flex: 1, overflowY: "auto", padding: 24 }}>
        {showGeneralChat && (
          <div style={{ marginBottom: 20 }}>
            <TeamChatPanel organizationId={currentOrgId} teamId={null} />
          </div>
        )}

        <div className="section-label" style={{ marginBottom: 8 }}>{t("sections.teams")}</div>
        {creatingTeam && (
          <GlassCard lift={false} style={{ marginBottom: 12 }}>
            <div style={{ fontSize: 14, fontWeight: 600, color: "var(--t1)", letterSpacing: "-0.1px", marginBottom: 12 }}>{t("newTeamForm.title")}</div>
            <div style={{ display: "flex", gap: 10 }}>
              <input
                value={newTeamName} onChange={e => setNewTeamName(e.target.value)}
                onKeyDown={e => e.key === "Enter" && void createTeam()}
                placeholder={t("newTeamForm.namePlaceholder")} className="g-input" style={{ flex: 1 }} autoFocus
              />
              <input
                value={newTeamDesc} onChange={e => setNewTeamDesc(e.target.value)}
                onKeyDown={e => e.key === "Enter" && void createTeam()}
                placeholder={t("newTeamForm.descPlaceholder")} className="g-input" style={{ flex: 2 }}
              />
              <GoldButton onClick={() => void createTeam()} disabled={teamSaving || !newTeamName.trim()}>
                {teamSaving ? t("newTeamForm.creating") : t("newTeamForm.create")}
              </GoldButton>
              <GoldButton variant="ghost" onClick={() => { setCreatingTeam(false); setNewTeamName(""); setNewTeamDesc(""); }}>{t("newTeamForm.cancel")}</GoldButton>
            </div>
          </GlassCard>
        )}

        {teamsLoading ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 20 }}>
            {[1, 2].map(i => <div key={i} className="skeleton" style={{ height: 48, borderRadius: 12 }} />)}
          </div>
        ) : teamsError ? (
          <div style={{ marginBottom: 20 }}>
            <EmptyState
              icon={<span style={{ fontSize: 40 }}>⚠️</span>}
              title={t("teamsList.loadErrorTitle")}
              description={t("teamsList.loadErrorDescription")}
              action={<GoldButton variant="ghost" onClick={() => void loadTeams()}>{t("teamsList.retry")}</GoldButton>}
            />
          </div>
        ) : teams.length === 0 ? (
          <GlassCard lift={false} style={{ marginBottom: 20, textAlign: "center", color: "var(--t4)", fontSize: 12, padding: 20 }}>
            {t("teamsList.empty")}
          </GlassCard>
        ) : (
          <GlassCard lift={false} style={{ marginBottom: 20 }}>
            {teams.map((team, i) => {
              const isOpen = expandedTeam === team.id;
              const tm = teamMembers[team.id] || [];
              const availableToAdd = members.filter(m => !tm.some(x => x.user_id === m.user_id));
              return (
                <div key={team.id} style={{ borderTop: i > 0 ? "1px solid var(--border)" : "none", padding: "12px 4px" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                    <div
                      role="button" tabIndex={0}
                      onClick={() => void toggleTeam(team.id)}
                      onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); void toggleTeam(team.id); } }}
                      style={{ flex: 1, minWidth: 0, cursor: "pointer" }}
                    >
                      <div style={{ fontSize: 13, fontWeight: 600, color: "var(--t1)" }}>{team.name}</div>
                      {team.description && <div style={{ fontSize: 11, color: "var(--t4)" }}>{team.description}</div>}
                    </div>
                    <GoldButton
                      variant="ghost" onClick={() => void toggleTeam(team.id)}
                      style={{ padding: "5px 12px", fontSize: 11 }}
                    >{isOpen ? t("teamsList.hideButton") : t("teamsList.membersButton")}</GoldButton>
                    <SecondaryActions>
<GoldButton
                      variant="ghost" onClick={() => setChatTeam(prev => prev === team.id ? null : team.id)}
                      style={{ padding: "5px 12px", fontSize: 11 }}
                    >{t("chat.chatButton")}</GoldButton>
<GoldButton
                      variant="danger" onClick={() => void deleteTeam(team.id)} disabled={teamBusy === team.id}
                      style={{ padding: "5px 12px", fontSize: 11 }}
                    >{t("teamsList.delete")}</GoldButton>
</SecondaryActions>

                  </div>

                  {chatTeam === team.id && (
                    <div style={{ marginTop: 10 }}>
                      <TeamChatPanel organizationId={currentOrgId} teamId={team.id} />
                    </div>
                  )}

                  {isOpen && (
                    <div style={{ marginTop: 10, marginInlineStart: 4, paddingInlineStart: 12, borderInlineStart: "2px solid var(--border)" }}>
                      {teamMembersLoading[team.id] || (!teamMembers[team.id] && !teamMembersError[team.id]) ? (
                        <div className="skeleton" style={{ height: 32, borderRadius: 8 }} />
                      ) : teamMembersError[team.id] ? (
                        <div role="alert" style={{ display: "flex", alignItems: "center", gap: 10, color: "var(--red)", fontSize: 12 }}>
                          <span>{t("teamMembers.loadFailedToast")}</span>
                          <GoldButton variant="ghost" onClick={() => void loadTeamMembers(team.id)}>{t("teamMembers.retry")}</GoldButton>
                        </div>
                      ) : (
                        <>
                          {tm.length === 0 && (
                            <div style={{ fontSize: 11, color: "var(--t4)", marginBottom: 8 }}>{t("teamMembers.empty")}</div>
                          )}
                          {tm.map(m => (
                            <div key={m.user_id} style={{ display: "flex", alignItems: "center", gap: 10, padding: "5px 0" }}>
                              <span style={{ fontSize: 12, color: "var(--t1)", flex: 1 }}>{m.name || m.email}</span>
                              <GoldButton
                                variant="danger" onClick={() => void removeTeamMember(team.id, m.user_id)}
                                disabled={teamBusy === `${team.id}:${m.user_id}`}
                                style={{ padding: "3px 10px", fontSize: 10 }}
                              >{t("teamMembers.remove")}</GoldButton>
                            </div>
                          ))}
                          {availableToAdd.length > 0 && (
                            <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
                              <select
                                value={addMemberUserId}
                                onChange={e => setAddMemberUserId(e.target.value)}
                                className="g-input" style={{ flex: 1, fontSize: 11, padding: "5px 10px" }}
                              >
                                <option value="">{t("teamMembers.addPlaceholder")}</option>
                                {availableToAdd.map(m => (
                                  <option key={m.user_id} value={m.user_id}>{m.name || m.email}</option>
                                ))}
                              </select>
                              <GoldButton
                                variant="ghost" onClick={() => void addTeamMember(team.id)}
                                disabled={!addMemberUserId || teamBusy === team.id}
                                style={{ padding: "5px 12px", fontSize: 11 }}
                              >{t("teamMembers.add")}</GoldButton>
                            </div>
                          )}
                        </>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </GlassCard>
        )}

        <div className="section-label" style={{ marginBottom: 8 }}>{t("sections.members")}</div>
        {inviting && (
          <GlassCard lift={false} style={{ marginBottom: 20 }}>
            <div style={{ fontSize: 14, fontWeight: 600, color: "var(--t1)", letterSpacing: "-0.1px", marginBottom: 12 }}>{t("inviteForm.title")}</div>
            <div style={{ display: "flex", gap: 10 }}>
              <input
                value={inviteEmail} onChange={e => setInviteEmail(e.target.value)}
                onKeyDown={e => e.key === "Enter" && void invite()}
                placeholder={t("inviteForm.emailPlaceholder")} type="email" className="g-input" style={{ flex: 1 }} autoFocus
              />
              <select value={inviteRole} onChange={e => setInviteRole(e.target.value as Role)} className="g-input" style={{ width: "auto" }}>
                {ROLES.filter(r => r !== "owner").map(r => <option key={r} value={r}>{t(`roles.${r}`)}</option>)}
              </select>
              <GoldButton onClick={() => void invite()} disabled={saving || !inviteEmail.trim()}>
                {saving ? t("inviteForm.sending") : t("inviteForm.sendInvite")}
              </GoldButton>
              <GoldButton variant="ghost" onClick={() => { setInviting(false); setInviteEmail(""); }}>{t("inviteForm.cancel")}</GoldButton>
            </div>
          </GlassCard>
        )}

        {loading ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {[1, 2, 3].map(i => <div key={i} className="skeleton" style={{ height: 56, borderRadius: 12 }} />)}
          </div>
        ) : membersError ? (
          <EmptyState
            icon={<span style={{ fontSize: 40 }}>⚠️</span>}
            title={t("membersList.loadFailedTitle")}
            description={t("membersList.loadFailedDescription")}
            action={<GoldButton variant="ghost" onClick={() => void load()}>{t("membersList.retry")}</GoldButton>}
          />
        ) : members.length === 0 ? (
          <EmptyState icon={<span style={{ fontSize: 40 }}>👥</span>} title={t("membersList.empty")} />
        ) : (
          <GlassCard lift={false}>
            {members.map((m, i) => (
              <div key={m.user_id} style={{
                padding: "12px 4px", borderTop: i > 0 ? "1px solid var(--border)" : "none",
                display: "flex", alignItems: "center", gap: 12,
              }}>
                <div style={{ position: "relative", flexShrink: 0 }}>
                  <div style={{
                    width: 34, height: 34, borderRadius: 9,
                    background: "var(--accent-dim)", border: "1px solid var(--accent-border)",
                    display: "flex", alignItems: "center", justifyContent: "center",
                    fontSize: 13, fontWeight: 700, color: "var(--accent)",
                  }}>
                    {(m.name || m.email)[0]?.toUpperCase()}
                  </div>
                  <span
                    title={isOnline(m.user_id) ? t("presence.online") : t("presence.offline")}
                    aria-label={isOnline(m.user_id) ? t("presence.online") : t("presence.offline")}
                    style={{
                      position: "absolute", insetInlineEnd: -2, bottom: -2,
                      width: 10, height: 10, borderRadius: "50%",
                      background: isOnline(m.user_id) ? "var(--green)" : "var(--t5)",
                      border: "2px solid var(--bg-card)",
                    }}
                  />
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 13, fontWeight: 600, color: "var(--t1)" }}>{m.name || m.email}</div>
                  <div style={{ fontSize: 11, color: "var(--t4)" }}>{m.email}</div>
                </div>
                <span style={{
                  fontSize: 11, fontWeight: 700, padding: "2px 10px", borderRadius: 99,
                  color: ROLE_COLOR[m.role], background: ROLE_BG[m.role],
                  border: `1px solid ${ROLE_BG[m.role]}`,
                }}>
                  {t(`roles.${m.role}`)}
                </span>
                {m.role !== "owner" && (
                  <>
                    <select
                      value={m.role} disabled={busy === m.user_id}
                      onChange={e => void changeRole(m.user_id, e.target.value as Role)}
                      className="g-input" style={{ width: "auto", fontSize: 11, padding: "5px 10px" }}
                    >
                      {ROLES.map(r => <option key={r} value={r}>{t(`roles.${r}`)}</option>)}
                    </select>
                    <GoldButton
                      variant="danger" onClick={() => void removeMember(m.user_id)} disabled={busy === m.user_id}
                      style={{ padding: "5px 12px", fontSize: 11 }}
                    >{t("teamMembers.remove")}</GoldButton>
                  </>
                )}
              </div>
            ))}
          </GlassCard>
        )}
      </div>
    </>
  );
}
