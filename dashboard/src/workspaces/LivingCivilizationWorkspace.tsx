import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { workspaceApi } from "../app/api";
import { useHostedSession } from "../app/hostedContext";
import { useTheme } from "../ui/useTheme";
import { useModalFocus } from "../components/useModalFocus";
import { useWorkspaceOutletContext } from "../components/FreshnessBadge";
import {
  CivilizationMap,
  type CivBuilding,
  type CivCitizen,
  type CivCity,
  type CivConversation,
  type CivCorridor,
} from "../components/CivilizationMap";
import { CitizenBiographyDrawer } from "../components/CitizenBiographyDrawer";
import "../city/city-workspace.css";
import "./living-civilization.css";

type ModelTierRow = {
  tier: "local" | "flash" | "premium";
  label: string;
  citizens_total: number;
  citizens_living: number;
  survival_rate: number;
  avg_cash_cents: number | null;
  avg_net_worth_cents: number | null;
  median_net_worth_cents: number | null;
  firms_founded: number;
  degrees_earned: number;
  court_wins: number;
  court_cases: number;
  court_win_rate: number;
  legislator_seats: number;
};

type StockRow = {
  id: number;
  name: string;
  sector: string;
  status: string;
  city_name: string;
  last_price_cents: number | null;
  market_cap_cents: number | null;
  priced?: boolean;
  employees: number;
};

type UniversityRow = {
  program_id: number;
  name: string;
  major: string;
  seats: number;
  enrolled: number;
  graduates: number;
  tuition_cents: number;
  scholarship_remaining_cents: number;
};

type RunPreset = {
  id: string;
  name: string;
  summary: string;
  models: string[];
  required_env: string | null;
  env_configured: boolean;
  cli_command: string;
};

type PauseReason = string | { reason?: string; detail?: string; [k: string]: unknown } | null;

type OverviewResponse = {
  meta: {
    run_id: string;
    tick: number;
    status: string;
    pause_reason?: PauseReason;
    semantics_version: number;
    living_citizens: number;
    cities_count: number;
    corridors_count: number;
    firms_count: number;
    hospitals_count: number;
    universities_count: number;
    open_court_cases: number;
    enacted_bills: number;
    total_conversations?: number;
    total_direct_messages?: number;
    total_spend_usd?: number;
    routed_models?: Record<string, string>;
    presets?: RunPreset[];
    ledger_conserved: boolean;
    grand_sum_cents: number;
  };
  cities: CivCity[];
  corridors: CivCorridor[];
  buildings: CivBuilding[];
  citizens: CivCitizen[];
  active_conversations?: CivConversation[];
  model_iq_leaderboard: ModelTierRow[];
  stock_market: StockRow[];
  universities: UniversityRow[];
};

type PulseResponse = {
  tick: number;
  articles: Array<{
    id: number;
    tick: number;
    outlet_name: string;
    headline: string;
    body: string;
    beat: string;
    distortion_score: number;
    source_event_ids: number[];
  }>;
  trials: Array<{
    id: number;
    claim_type: string;
    status: string;
    outcome: string | null;
    rationale_summary: string | null;
    transcript: Array<{
      turn_index: number;
      role: string;
      speaker_name: string;
      argument_text: string;
    }>;
  }>;
  precedents: Array<{
    id: number;
    matter_id: number;
    claim_type: string;
    outcome: string;
    remedy_type: string;
    holding_summary: string;
    judge_name: string | null;
    decided_tick: number;
  }>;
  legislators: Array<{
    id: number;
    agent_id: number;
    name: string;
    kind: string;
    chamber: string;
    seat_number: number;
    party_name: string;
  }>;
  bills: Array<{
    id: number;
    title: string;
    status: string;
    policy_changes: Record<string, unknown>;
  }>;
  promises: Array<{
    id: number;
    agent_id: number;
    agent_name: string;
    target_rule: string;
    direction: string;
    summary: string;
    status: string;
    promised_tick: number;
  }>;
  communications?: CivConversation[];
};

type RunStatusResponse = {
  run_id?: string;
  tick: number;
  status: string;
  running: boolean;
  pause_reason?: PauseReason;
};

const TERMINAL_STATUSES = new Set(["completed", "failed", "finished", "halted", "stopped"]);
const TAB_ORDER = ["comms", "pulse", "economy", "citizens"] as const;
type TabKey = (typeof TAB_ORDER)[number];

function fmtUsd(cents: number | null | undefined): string {
  if (cents == null || !Number.isFinite(cents)) return "—";
  return `$${(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 0 })}`;
}

function fmtPauseReason(reason: PauseReason | undefined): string | null {
  if (!reason) return null;
  if (typeof reason === "string") return reason;
  const parts = [reason.reason, reason.detail].filter(Boolean).map(String);
  return parts.length ? parts.join(" — ") : JSON.stringify(reason);
}

function tierColorDot(tier: string): string {
  if (tier === "premium") return "var(--ae-pos)";
  if (tier === "flash") return "var(--ae-caution)";
  return "var(--ae-accent)";
}

function normalizeTickCopy(text: string): string {
  return text.replace(/\bTick\s+(\d+)\b/g, "Day $1");
}

function CityDetailPanel({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const ref = useModalFocus({ onEscape: onClose });
  return (
    <div className="city-panel-backdrop" onMouseDown={e => { if (e.currentTarget === e.target) onClose(); }}>
      <section className="city-detail-panel" role="dialog" aria-modal="true" aria-label={title + " in City"} ref={ref} tabIndex={-1}>
        <header className="city-panel-heading">
          <div><p className="world-os-kicker">City details</p><h2>{title}</h2></div>
          <button type="button" onClick={onClose}>Back to City · Esc</button>
        </header>
        {children}
      </section>
    </div>
  );
}

export function LivingCivilizationWorkspace({
  panel,
  children,
}: {
  panel?: string;
  children?: ReactNode;
} = {}) {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const hosted = Boolean(useHostedSession());
  const { forkId } = useWorkspaceOutletContext();
  const { theme, toggleTheme } = useTheme();
  const queryClient = useQueryClient();

  const [selectedCityId, setSelectedCityId] = useState<number>(1);
  const [selectedCitizenId, setSelectedCitizenId] = useState<number | null>(() => {
    const raw = searchParams.get("agent");
    if (!raw) return null;
    const parsed = Number(raw);
    return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
  });

  const prevUrlAgentRef = useRef<number | null>(selectedCitizenId);
  useEffect(() => {
    const raw = searchParams.get("agent");
    const parsed = raw ? Number(raw) : NaN;
    const valid = Number.isInteger(parsed) && parsed > 0 ? parsed : null;
    if (valid !== null) {
      setSelectedCitizenId(valid);
    } else if (prevUrlAgentRef.current !== null) {
      setSelectedCitizenId(null);
    }
    prevUrlAgentRef.current = valid;
  }, [searchParams]);

  const closeCitizenDrawer = () => {
    setSelectedCitizenId(null);
    if (searchParams.has("agent")) {
      const next = new URLSearchParams(searchParams);
      next.delete("agent");
      setSearchParams(next, { replace: true });
    }
  };
  const [activeTab, setActiveTab] = useState<TabKey>("comms");
  const [pulseFilter, setPulseFilter] = useState<"all" | "news" | "courts" | "laws">("all");
  const [commFilter, setCommFilter] = useState<"all" | "conversation" | "direct_message">("all");
  const [commQuery, setCommQuery] = useState("");
  const [spotlightConvId, setSpotlightConvId] = useState<string | null>(null);
  const [locateCitizenId, setLocateCitizenId] = useState<number | null>(null);
  const [locateCitizenNonce, setLocateCitizenNonce] = useState(0);
  const [locateConvNonce, setLocateConvNonce] = useState(0);
  const [scrollToConvNonce, setScrollToConvNonce] = useState(0);

  const [citizenQuery, setCitizenQuery] = useState("");
  const [tierFilter, setTierFilter] = useState<"all" | "local" | "flash" | "premium">("all");
  const [activityFilter, setActivityFilter] = useState<string>("all");
  const [showAllCitizens, setShowAllCitizens] = useState(false);

  const [forkModalOpen, setForkModalOpen] = useState(false);
  const [modelsModalOpen, setModelsModalOpen] = useState(false);
  const [forkLabel, setForkLabel] = useState("");
  const [forkNotice, setForkNotice] = useState<string | null>(null);
  const [retryNotice, setRetryNotice] = useState<string | null>(null);
  const [copiedPreset, setCopiedPreset] = useState<string | null>(null);
  const [copyErrorPreset, setCopyErrorPreset] = useState<string | null>(null);

  const tabRefs = useRef<Record<TabKey, HTMLButtonElement | null>>({
    comms: null,
    pulse: null,
    economy: null,
    citizens: null,
  });
  const commCardRefs = useRef(new Map<string, HTMLElement>());

  const forkModalRef = useModalFocus({
    active: forkModalOpen,
    onEscape: () => setForkModalOpen(false),
  });
  const modelsModalRef = useModalFocus({
    active: modelsModalOpen,
    onEscape: () => setModelsModalOpen(false),
  });

  // Auto-scroll Comms list to the spotlighted conversation when clicked from the map dock
  useEffect(() => {
    if (!scrollToConvNonce || !spotlightConvId || activeTab !== "comms") return;
    const id = window.setTimeout(() => {
      commCardRefs.current.get(spotlightConvId)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }, 40);
    return () => window.clearTimeout(id);
  }, [scrollToConvNonce, spotlightConvId, activeTab]);

  const runStatus = useQuery({
    queryKey: ["living-civ", "run-status", runId],
    queryFn: ({ signal }) => workspaceApi<RunStatusResponse>("/api/run/status", { signal }),
    refetchInterval: 2000,
    retry: false,
  });

  const overview = useQuery({
    queryKey: ["living-civ", "overview", runId],
    queryFn: ({ signal }) => workspaceApi<OverviewResponse>("/api/v2/civilization/overview", { signal }),
    refetchInterval: query => (
      TERMINAL_STATUSES.has(String(query.state.data?.meta.status || "").toLowerCase()) ? false : 4000
    ),
    retry: false,
  });

  const isTerminal = TERMINAL_STATUSES.has(String(overview.data?.meta.status || "").toLowerCase());

  const pulse = useQuery({
    queryKey: ["living-civ", "pulse", runId],
    queryFn: ({ signal }) => workspaceApi<PulseResponse>("/api/v2/civilization/pulse", { signal }),
    refetchInterval: isTerminal ? false : 4000,
    retry: false,
  });

  const activePauseText = fmtPauseReason(runStatus.data?.pause_reason ?? overview.data?.meta.pause_reason);

  const operatorSession = useQuery({
    queryKey: ["living-civ", "operator-session"],
    queryFn: ({ signal }) => workspaceApi<{ csrf_token: string }>("/api/v2/operator/session", { signal }),
    enabled: !hosted && (forkModalOpen || Boolean(activePauseText)),
    retry: false,
  });

  const retryMutation = useMutation({
    mutationFn: async () => {
      let token = operatorSession.data?.csrf_token;
      if (!token) {
        const session = await workspaceApi<{ csrf_token?: string }>("/api/v2/operator/session");
        token = session?.csrf_token;
      }
      if (!token) throw new Error("Operator session token unavailable.");
      return workspaceApi<{ status: string; cleared_failed_calls?: number }>("/api/run/retry-failed", {
        method: "POST",
        headers: { "X-CSRF-Token": token },
      });
    },
    onSuccess: res => {
      const n = res.cleared_failed_calls ?? 0;
      if (res.status === "limit_reached") {
        setRetryNotice("Simulation already reached its served tick limit; no calls were cleared.");
      } else if (res.status === "already_running") {
        setRetryNotice("Simulation is already running.");
      } else {
        setRetryNotice(`Invalidated ${n} failed call${n === 1 ? "" : "s"} for retry and resumed simulation.`);
      }
      queryClient.invalidateQueries({ queryKey: ["living-civ"] });
    },
    onError: err => {
      setRetryNotice(err instanceof Error ? err.message : "Could not retry failed calls.");
    },
  });

  const targetRunId = runId || overview.data?.meta.run_id || "";
  const servedRunMatches = Boolean(targetRunId) && runStatus.data?.run_id === targetRunId;

  const forkMutation = useMutation({
    mutationFn: async () => {
      if (!runStatus.data?.run_id) {
        throw new Error("Current served run status is still loading.");
      }
      if (!targetRunId || runStatus.data.run_id !== targetRunId) {
        throw new Error("Forking is only available for the currently served run.");
      }
      const token = operatorSession.data?.csrf_token;
      if (!token) throw new Error("Operator session token unavailable.");
      const tickNow = Math.max(runStatus.data?.tick ?? -1, overview.data?.meta.tick ?? -1, 0);
      return workspaceApi<{ branch?: { run_id?: string } }>(
        "/api/v2/operator/branches/fork",
        {
          method: "POST",
          headers: { "X-CSRF-Token": token },
          body: JSON.stringify({
            source_run_id: targetRunId,
            fork_tick: tickNow,
            label: forkLabel.trim() || `Timeline Fork @ Day ${tickNow}`,
            advance_ticks: 3,
            create_control: true,
          }),
        },
      );
    },
    onSuccess: data => {
      const branchId = data?.branch?.run_id || "branch";
      setForkNotice(`Forked timeline ${branchId} with paired control. Open Multiverse Diff to compare.`);
      setForkLabel("");
      queryClient.invalidateQueries({ queryKey: ["world-os"] });
    },
    onError: err => {
      setForkNotice(err instanceof Error ? err.message : "Could not fork timeline (pause live run first).");
    },
  });

  const data = overview.data;
  const pulseData = pulse.data;
  const syncedTick = Math.max(runStatus.data?.tick ?? -1, data?.meta.tick ?? -1, 0);
  const routedModels = data?.meta.routed_models || { local: "local", flash: "flash", premium: "premium" };
  const duplicateTierModels = new Set([routedModels.local, routedModels.flash, routedModels.premium]).size < 3;
  const tierDisplayName = (tier: string, fallback?: string) => {
    const model = routedModels[tier] || fallback || tier;
    if (!duplicateTierModels) return model;
    const cap = tier.charAt(0).toUpperCase() + tier.slice(1);
    return `${cap} · ${model}`;
  };

  const effectiveCityId = useMemo(() => {
    if (!data?.cities.length) return 1;
    return data.cities.some(c => c.id === selectedCityId) ? selectedCityId : data.cities[0].id;
  }, [data?.cities, selectedCityId]);

  const allComms = useMemo<CivConversation[]>(() => {
    if (pulseData?.communications?.length) return pulseData.communications;
    return data?.active_conversations || [];
  }, [pulseData?.communications, data?.active_conversations]);

  const mapConversations = useMemo<CivConversation[]>(() => {
    const base = data?.active_conversations?.length
      ? data.active_conversations
      : allComms.slice(0, 12);
    if (spotlightConvId && !base.some(c => c.id === spotlightConvId)) {
      const selected = allComms.find(c => c.id === spotlightConvId);
      if (selected) return [selected, ...base];
    }
    return base;
  }, [data?.active_conversations, allComms, spotlightConvId]);

  const filteredComms = useMemo(() => {
    const q = commQuery.trim().toLowerCase();
    return allComms.filter(item => {
      if (commFilter !== "all" && item.source !== commFilter) return false;
      if (!q) return true;
      return (
        item.topic.toLowerCase().includes(q)
        || item.excerpt.toLowerCase().includes(q)
        || item.participants.some(p => p.name.toLowerCase().includes(q))
        || item.turns.some(t => t.text.toLowerCase().includes(q))
      );
    });
  }, [allComms, commFilter, commQuery]);

  const filteredCitizens = useMemo(() => {
    const list = data?.citizens || [];
    const q = citizenQuery.trim().toLowerCase();
    return list.filter(c => {
      if (tierFilter !== "all" && c.model_tier !== tierFilter) return false;
      if (activityFilter !== "all" && (c.activity_state || "commons") !== activityFilter) return false;
      if (!q) return true;
      return (
        c.name.toLowerCase().includes(q)
        || c.occupation.toLowerCase().includes(q)
        || (c.employer_name || "").toLowerCase().includes(q)
        || c.city_name.toLowerCase().includes(q)
      );
    });
  }, [data?.citizens, citizenQuery, tierFilter, activityFilter]);

  const displayedCitizens = showAllCitizens ? filteredCitizens : filteredCitizens.slice(0, 40);

  const maxCohortWealth = useMemo(
    () => Math.max(1, ...(data?.model_iq_leaderboard || []).map(r => r.avg_net_worth_cents ?? 0)),
    [data?.model_iq_leaderboard],
  );
  const maxCohortDegrees = useMemo(
    () => Math.max(1, ...(data?.model_iq_leaderboard || []).map(r => r.degrees_earned)),
    [data?.model_iq_leaderboard],
  );

  const handleLocateCitizen = (agentId: number) => {
    const citizen = data?.citizens.find(c => c.id === agentId);
    if (citizen?.region_id != null && citizen.region_id !== selectedCityId) {
      setSelectedCityId(citizen.region_id);
    }
    setLocateCitizenId(agentId);
    setLocateCitizenNonce(n => n + 1);
  };

  const handleLocateConversation = (conv: CivConversation) => {
    const participantCityId = conv.participants
      .map(p => data?.citizens.find(c => c.id === p.id)?.region_id)
      .find((cid): cid is number => cid != null);
    if (participantCityId != null && participantCityId !== selectedCityId) {
      setSelectedCityId(participantCityId);
    }
    setSpotlightConvId(conv.id);
    setLocateConvNonce(n => n + 1);
  };

  const handleOpenCommInConsole = (convId: string) => {
    setSpotlightConvId(convId);
    setActiveTab("comms");
    setCommFilter("all");
    setCommQuery("");
    setScrollToConvNonce(n => n + 1);
  };

  const onTabKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, current: TabKey) => {
    const idx = TAB_ORDER.indexOf(current);
    let nextIdx = idx;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % TAB_ORDER.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + TAB_ORDER.length) % TAB_ORDER.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = TAB_ORDER.length - 1;
    else return;
    e.preventDefault();
    const target = TAB_ORDER[nextIdx];
    setActiveTab(target);
    tabRefs.current[target]?.focus();
  };

  const effectiveRunId = runId || data?.meta.run_id || "run";
  const totalCommsCount = (data?.meta.total_conversations ?? 0) + (data?.meta.total_direct_messages ?? 0);
  const listedCount = data?.stock_market.filter(s => s.status === "listed").length ?? 0;
  const canRetryRun =
    !hosted &&
    (!runStatus.data?.run_id || runStatus.data.run_id === effectiveRunId) &&
    !runStatus.data?.running;
  const closePanel = () => {
    const preserved = new URLSearchParams();
    const tickParam = (searchParams.get("tick") || "").trim();
    const forkParam = (searchParams.get("fork") || "").trim();
    if (tickParam && tickParam !== "live") preserved.set("tick", tickParam);
    if (forkParam) preserved.set("fork", forkParam);
    const qs = preserved.toString();
    const target = qs
      ? `/runs/${encodeURIComponent(effectiveRunId)}/world?${qs}`
      : `/runs/${encodeURIComponent(effectiveRunId)}/civilization`;
    navigate(target, { flushSync: true });
  };

  return (
    <div className="lc-workspace" role="region" aria-label="Living Civilization Observatory">
      <div inert={panel ? true : undefined} aria-hidden={panel ? true : undefined}>
      {/* Slim Unified Vitals & Actions Strip (replaces bulky double header + 5 tall KPI cards!) */}
      <header className="lc-slim-bar">
        <div className="lc-slim-left">
          <h1 className="world-os-visually-hidden">
            {data?.cities[0]?.name || "Foundersburg"} Observatory
          </h1>
          <span
            className={`lc-ledger-dot ${data?.meta.ledger_conserved === false ? "is-drift" : ""}`}
            role="img"
            title={data?.meta.ledger_conserved === false ? "Ledger Drift Detected" : "Ledger Conserved (0 drift)"}
            aria-label={data?.meta.ledger_conserved === false ? "Ledger Drift" : "Ledger OK"}
          />

          <nav className="lc-vitals-strip" aria-label="Jump to civilization metrics">
            <button type="button" className="lc-vital-pill" onClick={() => setActiveTab("citizens")}>
              <strong>{data?.meta.living_citizens ?? "—"}</strong> citizens
            </button>
            <button type="button" className="lc-vital-pill" onClick={() => setActiveTab("comms")}>
              <strong>{totalCommsCount || allComms.length || "—"}</strong> comms
            </button>
            <button type="button" className="lc-vital-pill" onClick={() => setActiveTab("economy")}>
              <strong>{data?.meta.firms_count ?? "—"}</strong> firms ({listedCount} IPO)
            </button>
            <button type="button" className="lc-vital-pill" onClick={() => { setActiveTab("pulse"); setPulseFilter("courts"); }}>
              <strong>{data ? `${data.meta.open_court_cases}` : "—"}</strong> cases · <strong>{data?.meta.enacted_bills ?? "—"}</strong> enacted
            </button>
            <span className="lc-vital-pill lc-vital-pill--static">
              <strong>{data?.meta.total_spend_usd != null ? `$${data.meta.total_spend_usd.toFixed(2)}` : "—"}</strong> · {syncedTick}d
            </span>
          </nav>
        </div>

        <div className="lc-slim-actions">
          {!hosted && (
            <>
              <button type="button" className="lc-chip-btn" onClick={() => setModelsModalOpen(true)}>
                Models
              </button>
              <button type="button" className="lc-chip-btn is-on" onClick={() => setForkModalOpen(true)}>
                Fork
              </button>
            </>
          )}
          <button
            type="button"
            className="lc-chip-btn"
            onClick={toggleTheme}
            aria-label={`${theme === "dark" ? "Light Mode" : "Dark Mode"} — switch color theme`}
          >
            {theme === "dark" ? "Light Mode" : "Dark Mode"}
          </button>
        </div>
      </header>

      {/* Pause Reason Alert Banner with 1-Click Recovery */}
      {activePauseText && (
        <div className="lc-alert-bar" role="alert">
          <div>
            <strong>Simulation Paused:</strong> {activePauseText}
            {retryNotice && <span style={{ marginLeft: 10 }}>({retryNotice})</span>}
          </div>
          {!hosted && (
            <button
              type="button"
              className="lc-btn lc-btn--primary"
              disabled={retryMutation.isPending || !canRetryRun}
              title={!canRetryRun ? "Retry is only available for the currently served paused run." : undefined}
              onClick={() => {
                if (canRetryRun) retryMutation.mutate();
              }}
            >
              {retryMutation.isPending ? "Retrying…" : "Retry Failed & Resume"}
            </button>
          )}
        </div>
      )}

      {overview.isError && (
        <p className="lc-empty" role="alert">
          Could not load civilization overview. Make sure the local server is running.
        </p>
      )}

      {/* Main Split Stage filling 1440×900 above the fold! */}
      <div className="lc-stage">
        <CivilizationMap
          cities={data?.cities || []}
          corridors={data?.corridors || []}
          buildings={data?.buildings || []}
          citizens={data?.citizens || []}
          conversations={mapConversations}
          routedModels={routedModels}
          selectedCityId={effectiveCityId}
          onSelectCity={setSelectedCityId}
          selectedCitizenId={selectedCitizenId}
          locateCitizenId={locateCitizenId}
          onSelectCitizen={setSelectedCitizenId}
          spotlightConvId={spotlightConvId}
          onSpotlightConv={setSpotlightConvId}
          onOpenCommInConsole={handleOpenCommInConsole}
          locateCitizenNonce={locateCitizenNonce}
          locateConvNonce={locateConvNonce}
          theme={theme}
        />

        <section className="lc-panel lc-console-panel" aria-labelledby="lc-console-heading">
          <h2 id="lc-console-heading" className="world-os-visually-hidden">Observatory Console</h2>
          <header className="lc-panel-head">
            <div className="lc-segmented lc-tabs-row" role="tablist" aria-label="Observatory panels">
              <button
                ref={el => { tabRefs.current.comms = el; }}
                id="lc-tab-comms"
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "comms"}
                aria-controls="lc-panel-comms"
                tabIndex={activeTab === "comms" ? 0 : -1}
                onKeyDown={e => onTabKeyDown(e, "comms")}
                onClick={() => setActiveTab("comms")}
              >
                Comms ({allComms.length})
              </button>
              <button
                ref={el => { tabRefs.current.pulse = el; }}
                id="lc-tab-pulse"
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "pulse"}
                aria-controls="lc-panel-pulse"
                tabIndex={activeTab === "pulse" ? 0 : -1}
                onKeyDown={e => onTabKeyDown(e, "pulse")}
                onClick={() => setActiveTab("pulse")}
              >
                City Pulse
              </button>
              <button
                ref={el => { tabRefs.current.economy = el; }}
                id="lc-tab-economy"
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "economy"}
                aria-controls="lc-panel-economy"
                tabIndex={activeTab === "economy" ? 0 : -1}
                onKeyDown={e => onTabKeyDown(e, "economy")}
                onClick={() => setActiveTab("economy")}
              >
                Economy &amp; IQ
              </button>
              <button
                ref={el => { tabRefs.current.citizens = el; }}
                id="lc-tab-citizens"
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "citizens"}
                aria-controls="lc-panel-citizens"
                tabIndex={activeTab === "citizens" ? 0 : -1}
                onKeyDown={e => onTabKeyDown(e, "citizens")}
                onClick={() => setActiveTab("citizens")}
              >
                Citizens ({data?.citizens.length ?? 0})
              </button>
            </div>
          </header>

          <div
            id={`lc-panel-${activeTab}`}
            role="tabpanel"
            aria-labelledby={`lc-tab-${activeTab}`}
            tabIndex={0}
            className="lc-console-body"
          >
            {/* TAB 1: LIVE AGENT COMMUNICATIONS */}
            {activeTab === "comms" && (
              <>
                <div className="lc-filter-row">
                  <input
                    type="search"
                    className="lc-input lc-comms-search"
                    placeholder="Search speakers or quotes…"
                    aria-label="Search agent communications"
                    value={commQuery}
                    onChange={e => setCommQuery(e.target.value)}
                  />
                  <div className="lc-segmented" role="group" aria-label="Communication type">
                    <button type="button" className="lc-seg-btn" aria-pressed={commFilter === "all"} onClick={() => setCommFilter("all")}>All</button>
                    <button type="button" className="lc-seg-btn" aria-pressed={commFilter === "conversation"} onClick={() => setCommFilter("conversation")}>Talks</button>
                    <button type="button" className="lc-seg-btn" aria-pressed={commFilter === "direct_message"} onClick={() => setCommFilter("direct_message")}>DMs</button>
                  </div>
                </div>

                {totalCommsCount > allComms.length && (
                  <p className="lc-feed-hint">
                    Latest {allComms.length} of {totalCommsCount} recorded exchanges · Click any card to spotlight on map
                  </p>
                )}

                {filteredComms.length === 0 ? (
                  <p className="lc-empty">No matching agent conversations yet.</p>
                ) : (
                  filteredComms.map(conv => {
                    const isPinned = spotlightConvId === conv.id;
                    return (
                      <article
                        key={conv.id}
                        ref={el => {
                          if (el) commCardRefs.current.set(conv.id, el);
                          else commCardRefs.current.delete(conv.id);
                        }}
                        className={`lc-card lc-comm-card ${isPinned ? "is-spotlight" : ""}`}
                        onClick={() => handleLocateConversation(conv)}
                      >
                        <div className="lc-card-head">
                          <h3 className="lc-card-title">{normalizeTickCopy(conv.topic)}</h3>
                          <span className={`lc-pill ${conv.source === "direct_message" ? "lc-pill--accent" : "lc-pill--pos"}`}>
                            {conv.source === "direct_message" ? "DM" : "Talk"} · D{conv.tick}
                          </span>
                        </div>

                        <div className="lc-comm-participants">
                          {conv.participants.map(p => (
                            <button
                              key={`${conv.id}-${p.id}`}
                              type="button"
                              className="lc-chip-btn"
                              aria-label={`${p.name} (${p.tier} tier) — open biography`}
                              onClick={e => {
                                e.stopPropagation();
                                setSelectedCitizenId(p.id);
                              }}
                            >
                              <span className="lc-swatch lc-swatch--circle" style={{ background: tierColorDot(p.tier) }} aria-hidden="true" />
                              {p.name}
                            </button>
                          ))}
                        </div>

                        <div className="lc-comm-turns">
                          {conv.turns.map(t => (
                            <div key={t.id} className="lc-comm-turn">
                              <strong>{t.name}:</strong> “{t.text}”
                            </div>
                          ))}
                        </div>

                        <div className="lc-card-meta" style={{ justifyContent: "flex-end", alignItems: "center" }}>
                          <button
                            type="button"
                            className="lc-link-btn"
                            onClick={e => {
                              e.stopPropagation();
                              handleLocateConversation(conv);
                            }}
                          >
                            {isPinned ? "Spotlighted on map" : <>Spotlight on map <span aria-hidden="true">→</span></>}
                          </button>
                        </div>
                      </article>
                    );
                  })
                )}
              </>
            )}

            {/* TAB 2: CITY PULSE with Sub-Filter Chips! */}
            {activeTab === "pulse" && (
              <>
                <div className="lc-segmented" role="group" aria-label="Filter city pulse">
                  <button type="button" className="lc-seg-btn" aria-pressed={pulseFilter === "all"} onClick={() => setPulseFilter("all")}>All</button>
                  <button type="button" className="lc-seg-btn" aria-pressed={pulseFilter === "news"} onClick={() => setPulseFilter("news")}>News ({pulseData?.articles.length ?? 0})</button>
                  <button type="button" className="lc-seg-btn" aria-pressed={pulseFilter === "courts"} onClick={() => setPulseFilter("courts")}>Courts ({pulseData?.trials.length ?? 0})</button>
                  <button type="button" className="lc-seg-btn" aria-pressed={pulseFilter === "laws"} onClick={() => setPulseFilter("laws")}>Laws ({pulseData?.bills.length ?? 0})</button>
                </div>

                {(pulseFilter === "all" || pulseFilter === "news") && (
                  <div>
                    <h3 className="lc-section-title">
                      <span>Newspaper Front Page</span>
                      <span>{pulseData?.articles.length ?? 0} dispatches</span>
                    </h3>
                    {!pulseData?.articles.length ? (
                      <p className="lc-empty">No newspaper dispatches published yet.</p>
                    ) : (
                      pulseData.articles.slice(0, 6).map(art => {
                        const pct = Math.round(Math.min(1, Math.max(0, art.distortion_score)) * 100);
                        const barColor = pct <= 15 ? "var(--ae-pos)" : pct <= 45 ? "var(--ae-caution)" : "var(--ae-neg)";
                        return (
                          <article key={art.id} className="lc-card" style={{ marginBottom: 8 }}>
                            <div className="lc-card-head">
                              <h4 className="lc-card-title">{normalizeTickCopy(art.headline)}</h4>
                              <span className="lc-pill lc-pill--accent">{art.beat}</span>
                            </div>
                            <p className="lc-card-body">{art.body}</p>
                            <div className="lc-card-meta">
                              <span>{art.outlet_name} · Day {art.tick}</span>
                              <span>{art.source_event_ids.length} citations</span>
                              <span>Distortion {pct}%</span>
                            </div>
                            <div className="lc-meter" role="progressbar" aria-label={`Distortion score`} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
                              <div className="lc-meter-fill" style={{ width: `${Math.max(4, pct)}%`, background: barColor }} />
                            </div>
                          </article>
                        );
                      })
                    )}
                  </div>
                )}

                {(pulseFilter === "all" || pulseFilter === "courts") && (pulseData?.trials.length || 0) > 0 && (
                  <div>
                    <h3 className="lc-section-title">
                      <span>Court Docket</span>
                      <span>
                        {pulseData!.trials.length} cases
                        {(pulseData?.precedents.length || 0) > 0 ? ` · ${pulseData!.precedents.length} precedents` : ""}
                      </span>
                    </h3>
                    {pulseData!.trials.slice(0, 6).map(tr => (
                      <div key={tr.id} className="lc-card" style={{ marginBottom: 8 }}>
                        <div className="lc-card-head">
                          <h4 className="lc-card-title">Matter #{tr.id} · {tr.claim_type}</h4>
                          <span className={`lc-pill ${tr.outcome ? "lc-pill--pos" : "lc-pill--caution"}`}>
                            {tr.outcome ? tr.outcome : tr.status}
                          </span>
                        </div>
                        {tr.transcript.length > 0 ? (
                          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                            {tr.transcript.map(turn => (
                              <div
                                key={turn.turn_index}
                                className={`lc-turn ${turn.role === "defense_counsel" ? "lc-turn--defense" : turn.role === "judge" ? "lc-turn--judge" : ""}`}
                              >
                                <div className="lc-turn-role">
                                  {turn.role.replace("_", " ")} · {turn.speaker_name}
                                </div>
                                <div>{turn.argument_text}</div>
                              </div>
                            ))}
                          </div>
                        ) : (
                          tr.rationale_summary && <p className="lc-card-body">{tr.rationale_summary}</p>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {(pulseFilter === "all" || pulseFilter === "laws") &&
                  ((pulseData?.bills.length || 0) > 0 || (pulseData?.promises.length || 0) > 0) && (
                    <div>
                      <h3 className="lc-section-title">
                        <span>City Hall &amp; Laws</span>
                        <span>{pulseData?.bills.length ?? 0} bills</span>
                      </h3>
                      {pulseData?.bills.slice(0, 6).map(b => (
                        <div key={b.id} className="lc-card" style={{ marginBottom: 6 }}>
                          <div className="lc-card-head">
                            <h4 className="lc-card-title">Bill #{b.id}: {b.title}</h4>
                            <span className={`lc-pill ${b.status === "enacted" ? "lc-pill--pos" : ""}`}>{b.status}</span>
                          </div>
                        </div>
                      ))}
                      {pulseData?.promises.slice(0, 6).map(pr => (
                        <div key={pr.id} className="lc-card" style={{ marginBottom: 6 }}>
                          <div className="lc-card-head">
                            <button type="button" className="lc-chip-btn" onClick={() => setSelectedCitizenId(pr.agent_id)}>
                              {pr.agent_name}
                            </button>
                            <span className={`lc-pill ${pr.status === "kept" ? "lc-pill--pos" : pr.status === "broken" ? "lc-pill--neg" : "lc-pill--caution"}`}>
                              {pr.status}
                            </span>
                          </div>
                          <p className="lc-card-body"><strong>{pr.target_rule}</strong> ({pr.direction}): {pr.summary}</p>
                        </div>
                      ))}
                    </div>
                  )}
              </>
            )}

            {/* TAB 3: ECONOMY & MODEL-IQ */}
            {activeTab === "economy" && (
              <>
                <div>
                  <h3 className="lc-section-title">
                    <span>Model-IQ Cohort Comparison</span>
                  </h3>
                  <div className="lc-iq-grid">
                    {(data?.model_iq_leaderboard || []).map(row => {
                      const wealthPct = row.avg_net_worth_cents != null
                        ? Math.round((row.avg_net_worth_cents / maxCohortWealth) * 100)
                        : 0;
                      const degPct = Math.round((row.degrees_earned / maxCohortDegrees) * 100);
                      const barCol = tierColorDot(row.tier);
                      return (
                        <div key={row.tier} className="lc-card lc-iq-card">
                          <div className="lc-card-head">
                            <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontWeight: 700, color: "var(--ae-text-hi)" }}>
                              <span className="lc-swatch lc-swatch--circle" style={{ background: barCol }} aria-hidden="true" />
                              {tierDisplayName(row.tier, row.label)}
                            </span>
                            <span className="lc-pill">{row.citizens_living} citizens</span>
                          </div>
                          <div className="lc-bar-row">
                            <div className="lc-bar-meta">
                              <span>Avg Net Worth</span>
                              <strong className="lc-num">{fmtUsd(row.avg_net_worth_cents)}</strong>
                            </div>
                            <div className="lc-meter" role="progressbar" aria-label={`${tierDisplayName(row.tier)} average net worth`} aria-valuenow={wealthPct} aria-valuemin={0} aria-valuemax={100}>
                              <div className="lc-meter-fill" style={{ width: `${Math.max(4, wealthPct)}%`, background: barCol }} />
                            </div>
                          </div>
                          <div className="lc-bar-row">
                            <div className="lc-bar-meta">
                              <span>Degrees Earned</span>
                              <strong className="lc-num">{row.degrees_earned} · {row.firms_founded} firms</strong>
                            </div>
                            <div className="lc-meter" role="progressbar" aria-label={`${tierDisplayName(row.tier)} degrees earned`} aria-valuenow={degPct} aria-valuemin={0} aria-valuemax={100}>
                              <div className="lc-meter-fill" style={{ width: `${Math.max(4, degPct)}%`, background: barCol }} />
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <h3 className="lc-section-title">
                    <span>Stock Exchange &amp; Companies</span>
                    <span>{data?.stock_market.length ?? 0} active</span>
                  </h3>
                  <div className="lc-table-wrap" tabIndex={0} aria-label="Stock Exchange and Companies table">
                    <table className="lc-table">
                      <caption className="world-os-visually-hidden">Active companies and share prices</caption>
                      <thead>
                        <tr>
                          <th scope="col">Company</th>
                          <th scope="col">Sector</th>
                          <th scope="col" className="lc-num">Share Price</th>
                          <th scope="col" className="lc-num">Staff</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(data?.stock_market || []).slice(0, 12).map(s => (
                          <tr key={s.id}>
                            <td style={{ fontWeight: 600, color: "var(--ae-text-hi)" }}>
                              {s.name}{" "}
                              {s.status === "listed" && <span className="lc-pill lc-pill--pos">IPO</span>}
                            </td>
                            <td>{s.sector}</td>
                            <td className="lc-num">{s.last_price_cents !== null ? fmtUsd(s.last_price_cents) : "Unpriced"}</td>
                            <td className="lc-num">{s.employees}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {(data?.universities.length || 0) > 0 && (
                  <div>
                    <h3 className="lc-section-title">
                      <span>Universities</span>
                      <span>{data!.universities.length} programs</span>
                    </h3>
                    <div className="lc-table-wrap" tabIndex={0} aria-label="Universities table">
                      <table className="lc-table">
                        <caption className="world-os-visually-hidden">University programs and enrollment</caption>
                        <thead>
                          <tr>
                            <th scope="col">School</th>
                            <th scope="col">Major</th>
                            <th scope="col" className="lc-num">Enrolled</th>
                            <th scope="col" className="lc-num">Grads</th>
                          </tr>
                        </thead>
                        <tbody>
                          {data!.universities.map(u => (
                            <tr key={u.program_id}>
                              <td style={{ fontWeight: 600, color: "var(--ae-text-hi)" }}>{u.name}</td>
                              <td>{u.major}</td>
                              <td className="lc-num">{u.enrolled}/{u.seats}</td>
                              <td className="lc-num">{u.graduates}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </>
            )}

            {/* TAB 4: CITIZENS DIRECTORY (Keyboard-accessible Bio button + Show all toggle!) */}
            {activeTab === "citizens" && (
              <>
                <div className="lc-filter-row">
                  <input
                    type="search"
                    className="lc-input lc-comms-search"
                    placeholder="Search citizen, job, firm…"
                    aria-label="Search citizens"
                    value={citizenQuery}
                    onChange={e => setCitizenQuery(e.target.value)}
                  />
                  <select
                    className="lc-select"
                    aria-label="Filter by AI model"
                    value={tierFilter}
                    onChange={e => setTierFilter(e.target.value as "all" | "local" | "flash" | "premium")}
                  >
                    <option value="all">All Models</option>
                    <option value="local">{tierDisplayName("local")}</option>
                    <option value="flash">{tierDisplayName("flash")}</option>
                    <option value="premium">{tierDisplayName("premium")}</option>
                  </select>
                  <select
                    className="lc-select"
                    aria-label="Filter by activity"
                    value={activityFilter}
                    onChange={e => setActivityFilter(e.target.value)}
                  >
                    <option value="all">All Activity</option>
                    <option value="conversing">Conversing</option>
                    <option value="working">Working</option>
                    <option value="studying">Studying</option>
                    <option value="litigating">Litigating</option>
                    <option value="distressed">Distressed</option>
                  </select>
                </div>

                <div className="lc-table-wrap" tabIndex={0} aria-label="Citizens directory table">
                  <table className="lc-table">
                    <caption className="world-os-visually-hidden">Living citizens directory</caption>
                    <thead>
                      <tr>
                        <th scope="col">Citizen</th>
                        <th scope="col">Activity</th>
                        <th scope="col" className="lc-num">Net Worth</th>
                        <th scope="col" className="lc-num">Map</th>
                      </tr>
                    </thead>
                    <tbody>
                      {displayedCitizens.map(cit => (
                        <tr key={cit.id}>
                          <td>
                            <button
                              type="button"
                              className="lc-citizen-link"
                              onClick={() => setSelectedCitizenId(cit.id)}
                            >
                              <span className="lc-swatch lc-swatch--circle" style={{ background: tierColorDot(cit.model_tier) }} aria-hidden="true" />
                              {cit.name}
                            </button>
                            <div style={{ fontSize: "11px", color: "var(--ae-text-3)" }}>
                              {cit.occupation} · {routedModels[cit.model_tier] || cit.model_tier}
                            </div>
                          </td>
                          <td>
                            <span className={`lc-pill ${cit.activity_state === "conversing" ? "lc-pill--accent" : cit.activity_state === "distressed" ? "lc-pill--neg" : cit.activity_state === "litigating" ? "lc-pill--caution" : ""}`}>
                              {cit.activity_state || "commons"}
                            </span>
                          </td>
                          <td className="lc-num">{fmtUsd(cit.net_worth_cents)}</td>
                          <td className="lc-num">
                            <button
                              type="button"
                              className="lc-chip-btn"
                              aria-label={`Locate ${cit.name} on map`}
                              onClick={() => handleLocateCitizen(cit.id)}
                            >
                              Locate
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {filteredCitizens.length > 40 && (
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: "12px", color: "var(--ae-text-2)" }}>
                    <span>Showing {displayedCitizens.length} of {filteredCitizens.length} citizens</span>
                    <button type="button" className="lc-chip-btn" onClick={() => setShowAllCitizens(v => !v)}>
                      {showAllCitizens ? "Show fewer" : `Show all (${filteredCitizens.length})`}
                    </button>
                  </div>
                )}
              </>
            )}
          </div>
        </section>
      </div>

      {/* Fork Timeline Modal (focus-trapped with useModalFocus!) */}
      {forkModalOpen && (
        <div
          className="lc-modal-backdrop"
          onMouseDown={e => {
            if (e.currentTarget === e.target) setForkModalOpen(false);
          }}
        >
          <div ref={forkModalRef as React.RefObject<HTMLDivElement>} className="lc-modal" role="dialog" aria-modal="true" aria-labelledby="lc-fork-title">
            <header className="lc-modal-head">
              <div>
                <p className="lc-kicker">Counterfactual Lab</p>
                <h2 id="lc-fork-title" className="lc-panel-title">Fork Timeline at Day {syncedTick}</h2>
              </div>
              <button type="button" className="lc-chip-btn" onClick={() => setForkModalOpen(false)} aria-label="Close fork modal">×</button>
            </header>
            <p className="lc-card-body">
              Clone this exact simulation state into a paired A/B counterfactual branch to compare alternate policies or models.
            </p>
            <input
              type="text"
              className="lc-input"
              placeholder="Branch label (e.g. Tax cut experiment)…"
              aria-label="Fork branch label"
              value={forkLabel}
              onChange={e => setForkLabel(e.target.value)}
            />
            {forkNotice && <p className="lc-card-meta" role="status" style={{ color: "var(--ae-accent)" }}>{forkNotice}</p>}
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", flexWrap: "wrap" }}>
              <Link className="lc-btn" to={`/runs/${encodeURIComponent(effectiveRunId)}/multiverse`}>
                Open Multiverse Diff
              </Link>
              <button
                type="button"
                className="lc-btn lc-btn--primary"
                disabled={forkMutation.isPending || !operatorSession.data?.csrf_token || !servedRunMatches}
                title={!servedRunMatches ? "Forking is only available for the currently served run." : undefined}
                onClick={() => {
                  if (servedRunMatches) forkMutation.mutate();
                }}
              >
                {forkMutation.isPending ? "Forking…" : "Create Paired Fork"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Models & Presets Modal (focus-trapped with useModalFocus!) */}
      {modelsModalOpen && (
        <div
          className="lc-modal-backdrop"
          onMouseDown={e => {
            if (e.currentTarget === e.target) setModelsModalOpen(false);
          }}
        >
          <div ref={modelsModalRef as React.RefObject<HTMLDivElement>} className="lc-modal lc-modal--wide" role="dialog" aria-modal="true" aria-labelledby="lc-models-title">
            <header className="lc-modal-head">
              <div>
                <p className="lc-kicker">Run Launcher Presets · Run {effectiveRunId}</p>
                <h2 id="lc-models-title" className="lc-panel-title">Models &amp; Simulation Profiles</h2>
              </div>
              <button type="button" className="lc-chip-btn" onClick={() => setModelsModalOpen(false)} aria-label="Close models modal">×</button>
            </header>
            <div className="lc-preset-list">
              {(data?.meta.presets || []).map(preset => (
                <div key={preset.id} className="lc-card">
                  <div className="lc-card-head">
                    <strong style={{ color: "var(--ae-text-hi)" }}>{preset.name}</strong>
                    <span className={`lc-pill ${preset.env_configured ? "lc-pill--pos" : "lc-pill--caution"}`}>
                      {preset.env_configured ? "Ready" : `Needs ${preset.required_env}`}
                    </span>
                  </div>
                  <p className="lc-card-body">{preset.summary}</p>
                  <div className="lc-card-meta" style={{ justifyContent: "space-between", alignItems: "center" }}>
                    <code className="lc-code-inline">{preset.models.join(" · ")}</code>
                    <button
                      type="button"
                      className="lc-chip-btn"
                      onClick={async () => {
                        setCopyErrorPreset(null);
                        try {
                          if (!navigator.clipboard?.writeText) {
                            throw new Error("Clipboard unavailable");
                          }
                          await navigator.clipboard.writeText(preset.cli_command);
                          setCopiedPreset(preset.id);
                          window.setTimeout(() => setCopiedPreset(cur => (cur === preset.id ? null : cur)), 2000);
                        } catch {
                          setCopiedPreset(null);
                          setCopyErrorPreset(preset.id);
                        }
                      }}
                    >
                      {copiedPreset === preset.id
                        ? "Copied CLI!"
                        : copyErrorPreset === preset.id
                          ? "Copy failed"
                          : "Copy Run Command"}
                    </button>
                  </div>
                  {copyErrorPreset === preset.id && (
                    <p className="lc-card-meta" role="alert" style={{ marginTop: 4 }}>
                      Clipboard unavailable — copy manually: <code className="lc-code-inline">{preset.cli_command}</code>
                    </p>
                  )}
                </div>
              ))}
            </div>
            <p className="world-os-visually-hidden" role="status" aria-live="polite">
              {copiedPreset ? `Copied run command for ${copiedPreset}.` : ""}
            </p>
          </div>
        </div>
      )}

      {/* Slide-Over Citizen Biography Drawer */}
      <CitizenBiographyDrawer
        agentId={selectedCitizenId}
        onClose={closeCitizenDrawer}
        onLocateCitizen={handleLocateCitizen}
        onSelectCitizen={setSelectedCitizenId}
        routedModels={routedModels}
        runId={effectiveRunId}
        asOfTick={syncedTick}
        fork={forkId ?? null}
      />
      </div>
      {panel && <CityDetailPanel title={panel} onClose={closePanel}>{children}</CityDetailPanel>}
    </div>
  );
}
