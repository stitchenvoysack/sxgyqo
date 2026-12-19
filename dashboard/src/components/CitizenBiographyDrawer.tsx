// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { workspaceApi } from "../app/api";
import { useModalFocus } from "./useModalFocus";
import { HouseholdFinances } from "../workspaces/HouseholdFinances";

type CitizenBioResponse = {
  profile: {
    id: number;
    name: string;
    occupation: string;
    role: string;
    age: number;
    health: string;
    alive: boolean;
    retired: boolean;
    city_name: string;
    model_tier: string;
    is_external: boolean;
    arrived_tick: number;
    died_tick: number | null;
    current_place_name?: string | null;
  };
  finances?: {
    cash_cents: number;
    savings_cents: number;
    stock_value_cents: number;
    net_worth_cents: number;
  };
  portfolio?: Array<{ firm_id: number; firm_name: string; qty: number; value_cents: number | null; priced?: boolean }>;
  employment: { firm_id: number; firm_name: string; sector: string; wage_cents?: number } | null;
  founded_firms: Array<{ id: number; name: string; sector: string; status: string }>;
  education: {
    degrees: Array<{ curriculum_key: string; awarded_tick: number; school_key: string }>;
    enrollments: Array<{ curriculum_key: string; status: string; completed_minutes: number; required_minutes: number }>;
  };
  household: Array<{ agent_id: number; name: string; age: number; role: string }>;
  life_plan?: {
    career_goal: string;
    education_target_major: string | null;
    civic_priority: string;
    savings_target_bps: number;
    invest_risk_tolerance: number;
    shopping_budget_cents: number;
    autopilot_enabled: boolean;
    review_interval_ticks: number;
    updated_tick: number;
    plan?: { notes?: string };
  } | null;
  court_matters: Array<{ id: number; claim_type: string; status: string; outcome: string | null; rationale_summary?: string | null }>;
  legislator: { chamber: string; seat_number: number; party_name: string } | null;
  promises: Array<{ id: number; target_rule: string; direction: string; summary: string; status: string; promised_tick: number }>;
  recent_events: Array<{ id: number; tick: number; phase: string; kind: string }>;
  recent_conversations?: Array<{
    id: string;
    source: "conversation" | "direct_message";
    tick: number;
    topic: string;
    speaker_id: number;
    speaker_name: string;
    partner_id: number | null;
    partner_name: string | null;
    text: string;
  }>;
  news_mentions: Array<{ id: number; tick: number; outlet_name: string; headline: string }>;
};

function fmtMoney(cents: number | null | undefined): string {
  if (cents == null || !Number.isFinite(cents)) return "—";
  return `$${(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function CitizenBiographyDrawer({
  agentId,
  onClose,
  onLocateCitizen,
  onSelectCitizen,
  routedModels,
  runId,
  asOfTick,
  fork,
}: {
  agentId: number | null;
  onClose: () => void;
  onLocateCitizen?: (agentId: number) => void;
  onSelectCitizen?: (agentId: number) => void;
  routedModels?: Record<string, string>;
  runId?: string;
  asOfTick?: number;
  fork?: string | null;
}) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  const dialogRef = useModalFocus({
    active: agentId !== null,
    initialFocusRef: headingRef,
    onEscape: onClose,
  });

  useEffect(() => {
    if (agentId !== null && headingRef.current) {
      headingRef.current.focus();
    }
  }, [agentId]);

  const query = useQuery({
    queryKey: ["living-civ", "citizen-bio", agentId],
    queryFn: ({ signal }) => workspaceApi<CitizenBioResponse>(`/api/v2/civilization/citizen/${agentId}`, { signal }),
    enabled: agentId !== null,
    retry: false,
  });

  if (agentId === null) return null;

  const bio = query.data;
  const profile = bio?.profile;

  return (
    <div
      className="lc-drawer-backdrop"
      onMouseDown={e => {
        if (e.currentTarget === e.target) onClose();
      }}
    >
      <aside ref={dialogRef} className="lc-drawer" role="dialog" aria-modal="true" aria-labelledby="lc-bio-heading">
        <header className="lc-drawer-head">
          <div>
            <p className="lc-kicker">Citizen Life Biography · #{agentId}</p>
            <h2 id="lc-bio-heading" ref={headingRef} tabIndex={-1} className="lc-title" style={{ fontSize: "18px", marginTop: 4 }}>
              {profile ? profile.name : "Loading citizen…"}
            </h2>
            {profile && (
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
                <span className="lc-pill">{profile.occupation}</span>
                <span className="lc-pill lc-pill--accent">{routedModels?.[profile.model_tier] || `${profile.model_tier} AI`}</span>
                <span className={`lc-pill ${profile.health === "healthy" ? "lc-pill--pos" : "lc-pill--neg"}`}>
                  {profile.health}
                </span>
                <span className="lc-pill">Age {profile.age} · {profile.city_name || "Foundersburg"}</span>
                {profile.current_place_name && <span className="lc-pill">{profile.current_place_name}</span>}
                {profile.is_external && <span className="lc-pill lc-pill--accent">External Agent</span>}
                {bio?.legislator && (
                  <span className="lc-pill lc-pill--caution">
                    {bio.legislator.chamber.toUpperCase()} Seat #{bio.legislator.seat_number}
                  </span>
                )}
              </div>
            )}
          </div>
          <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
            {profile && onLocateCitizen && (
              <button
                type="button"
                className="lc-btn lc-btn--primary"
                onClick={() => {
                  onLocateCitizen(profile.id);
                  onClose();
                }}
              >
                Locate
              </button>
            )}
            <button type="button" className="lc-btn" onClick={onClose} aria-label="Close biography drawer">
              Close · Esc
            </button>
          </div>
        </header>

        <div className="lc-drawer-body">
          {query.isLoading && <p className="lc-empty" role="status">Loading citizen records…</p>}
          {query.isError && <p className="lc-empty" role="alert">Could not load citizen biography.</p>}
          {bio && (
            <>
              {/* Balance Sheet (omitted in privacy-filtered hosted responses) */}
              {bio.finances && (
                <div>
                  <h3 className="lc-section-title">Balance Sheet</h3>
                  <div className="lc-bio-grid">
                    <div className="lc-kpi">
                      <span className="lc-kpi-label">Net Worth</span>
                      <span className="lc-kpi-value" style={{ fontSize: "17px" }}>{fmtMoney(bio.finances.net_worth_cents)}</span>
                    </div>
                    <div className="lc-kpi">
                      <span className="lc-kpi-label">Checking Cash</span>
                      <span className="lc-kpi-value" style={{ fontSize: "17px" }}>{fmtMoney(bio.finances.cash_cents)}</span>
                    </div>
                    <div className="lc-kpi">
                      <span className="lc-kpi-label">Savings</span>
                      <span className="lc-kpi-value" style={{ fontSize: "17px" }}>{fmtMoney(bio.finances.savings_cents)}</span>
                    </div>
                    <div className="lc-kpi">
                      <span className="lc-kpi-label">Stock Holdings</span>
                      <span className="lc-kpi-value" style={{ fontSize: "17px" }}>{fmtMoney(bio.finances.stock_value_cents)}</span>
                    </div>
                  </div>
                </div>
              )}

              {/* Household Finances (local operator projection) */}
              {runId && asOfTick !== undefined && (
                <HouseholdFinances
                  key={agentId}
                  runId={runId}
                  fork={fork ?? null}
                  agentId={agentId}
                  asOfTick={asOfTick}
                />
              )}

              {/* Persistent LifePlan (LOD Mind; omitted in privacy-filtered hosted responses) */}
              {bio.life_plan !== undefined && (
                <div>
                  <h3 className="lc-section-title">
                    <span>Life Plan</span>
                    {bio.life_plan && (
                      <span className={`lc-pill ${bio.life_plan.autopilot_enabled ? "lc-pill--pos" : ""}`}>
                        {bio.life_plan.autopilot_enabled ? "Autopilot On" : "Manual"}
                      </span>
                    )}
                  </h3>
                  {bio.life_plan ? (
                    <div className="lc-card">
                      <div className="lc-card-meta">
                        <span>Career: <strong>{bio.life_plan.career_goal.replace(/_/g, " ")}</strong></span>
                        <span>Priority: <strong>{bio.life_plan.civic_priority.replace(/_/g, " ")}</strong></span>
                        {bio.life_plan.education_target_major && (
                          <span>Target Major: <strong>{bio.life_plan.education_target_major.replace(/_/g, " ")}</strong></span>
                        )}
                        <span>Review: every {bio.life_plan.review_interval_ticks}d</span>
                      </div>
                      {bio.life_plan.plan?.notes && bio.life_plan.plan.notes !== "baseline_strategic_review" && (
                        <p className="lc-card-body">{bio.life_plan.plan.notes.replace(/_/g, " ")}</p>
                      )}
                    </div>
                  ) : (
                    <p className="lc-empty">No persisted LifePlan yet (pending first strategic review).</p>
                  )}
                </div>
              )}

              {/* Work, Firms & Education */}
              <div>
                <h3 className="lc-section-title">Career, Companies & Education</h3>
                <div className="lc-card">
                  <p className="lc-card-body">
                    <strong>Employment:</strong>{" "}
                    {bio.employment
                      ? `${bio.employment.firm_name} (${bio.employment.sector})${bio.employment.wage_cents != null ? ` · ${fmtMoney(bio.employment.wage_cents)}/pay` : ""}`
                      : "Unemployed / Independent"}
                  </p>
                  {bio.founded_firms.length > 0 && (
                    <p className="lc-card-body">
                      <strong>Founded:</strong> {bio.founded_firms.map(f => `${f.name} (${f.status})`).join(", ")}
                    </p>
                  )}
                  <p className="lc-card-body">
                    <strong>Degrees:</strong>{" "}
                    {bio.education.degrees.length > 0
                      ? bio.education.degrees.map(d => d.curriculum_key.replace(/^major_/, "")).join(", ")
                      : "None earned yet"}
                  </p>
                  {(bio.portfolio?.length ?? 0) > 0 && (
                    <p className="lc-card-body">
                      <strong>Stocks:</strong>{" "}
                      {(bio.portfolio || []).map(p => `${p.firm_name} (${p.qty} sh · ${p.value_cents !== null ? fmtMoney(p.value_cents) : "Unpriced"})`).join(", ")}
                    </p>
                  )}
                </div>
              </div>

              {/* Political Promises & Court History */}
              {(bio.promises.length > 0 || bio.court_matters.length > 0) && (
                <div>
                  <h3 className="lc-section-title">Civic & Court Record</h3>
                  {bio.promises.map(pr => (
                    <div key={pr.id} className="lc-card" style={{ marginBottom: 8 }}>
                      <div className="lc-card-head">
                        <strong style={{ color: "var(--ae-text-hi)" }}>{pr.target_rule} ({pr.direction})</strong>
                        <span className={`lc-pill ${pr.status === "kept" ? "lc-pill--pos" : pr.status === "broken" ? "lc-pill--neg" : "lc-pill--caution"}`}>
                          {pr.status}
                        </span>
                      </div>
                      <p className="lc-card-body">{pr.summary}</p>
                    </div>
                  ))}
                  {bio.court_matters.map(m => (
                    <div key={m.id} className="lc-card" style={{ marginBottom: 8 }}>
                      <div className="lc-card-head">
                        <strong style={{ color: "var(--ae-text-hi)" }}>Matter #{m.id} · {m.claim_type}</strong>
                        <span className="lc-pill">{m.outcome || m.status}</span>
                      </div>
                      {m.rationale_summary && <p className="lc-card-body">{m.rationale_summary}</p>}
                    </div>
                  ))}
                </div>
              )}

              {/* Recent Conversations & Messages */}
              {(bio.recent_conversations?.length || 0) > 0 && (
                <div>
                  <h3 className="lc-section-title">
                    <span>Recent Conversations</span>
                    <span>{bio.recent_conversations!.length}</span>
                  </h3>
                  {bio.recent_conversations!.slice(0, 6).map(rc => {
                    const otherId = rc.partner_id && rc.partner_id !== rc.speaker_id ? rc.partner_id : (rc.speaker_id !== profile?.id ? rc.speaker_id : null);
                    const otherName = otherId === rc.partner_id ? rc.partner_name : (otherId === rc.speaker_id ? rc.speaker_name : null);
                    return (
                    <div key={rc.id} className="lc-card" style={{ marginBottom: 8 }}>
                      <div className="lc-card-head">
                        <strong style={{ color: "var(--ae-text-hi)", fontSize: "12px" }}>{rc.topic.replace(/\bTick\s+(\d+)\b/g, "Day $1")}</strong>
                        <span className={`lc-pill ${rc.source === "direct_message" ? "lc-pill--accent" : "lc-pill--pos"}`}>
                          {rc.source === "direct_message" ? "DM" : "Talk"} · D{rc.tick}
                        </span>
                      </div>
                      <p className="lc-card-body">“{rc.text}”</p>
                      <div className="lc-card-meta">
                        <span>By {rc.speaker_name}</span>
                        {otherId && otherName && onSelectCitizen && (
                          <button
                            type="button"
                            className="lc-link-btn"
                            onClick={() => onSelectCitizen(otherId)}
                          >
                            <span>View {otherName}</span>
                            <span className="lc-arrow" aria-hidden="true">→</span>
                          </button>
                        )}
                      </div>
                    </div>
                  );})}
                </div>
              )}

              {/* Recent Life Events */}
              <div>
                <h3 className="lc-section-title">Recent Life Timeline</h3>
                {bio.recent_events.length === 0 ? (
                  <p className="lc-empty">No recent events logged for this citizen.</p>
                ) : (
                  <div className="lc-card">
                    {bio.recent_events.slice(0, 8).map(ev => (
                      <div key={ev.id} style={{ display: "flex", justifyContent: "space-between", fontSize: "12px", borderBottom: "1px solid var(--ae-divider)", padding: "4px 0" }}>
                        <span style={{ color: "var(--ae-text-hi)", fontFamily: "var(--ae-font-mono)" }}>{ev.kind}</span>
                        <span style={{ color: "var(--ae-text-3)" }}>Day {ev.tick} · {ev.phase}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Newspaper Mentions */}
              {bio.news_mentions.length > 0 && (
                <div>
                  <h3 className="lc-section-title">In the News</h3>
                  {bio.news_mentions.map(n => (
                    <div key={n.id} className="lc-card" style={{ marginBottom: 6 }}>
                      <strong style={{ color: "var(--ae-text-hi)" }}>{n.headline}</strong>
                      <span className="lc-card-meta">{n.outlet_name} · Day {n.tick}</span>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
