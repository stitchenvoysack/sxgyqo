// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation, useParams } from "react-router";
import { HostedSessionContext, type HostedSession } from "./hostedContext";
import { WorkspaceShell } from "./WorkspaceShell";
import { useWorkspaceOutletContext } from "../components/FreshnessBadge";
import { CityInformationPanel } from "../workspaces/CityInformationPanel";
import { CommonsWorkspace } from "../workspaces/CommonsWorkspace";
import { PeopleWorkspace } from "../workspaces/PeopleWorkspace";
import { WorldWorkspace } from "../workspaces/WorldWorkspace";
import { OrganizationsWorkspace } from "../workspaces/OrganizationsWorkspace";
import { MarketsWorkspace } from "../workspaces/MarketsWorkspace";
import { PoliticsLawWorkspace } from "../workspaces/PoliticsLawWorkspace";
import { ExperimentsWorkspace } from "../workspaces/ExperimentsWorkspace";
import { CounterfactualStudioWorkspace } from "../workspaces/CounterfactualStudioWorkspace";
import { CityOperationsWorkspace } from "../workspaces/CityOperationsWorkspace";
import { MultiverseDiffWorkspace } from "../workspaces/MultiverseDiffWorkspace";
import { SeasonBroadcastView } from "../workspaces/SeasonBroadcastView";
import { LivingCivilizationWorkspace } from "../workspaces/LivingCivilizationWorkspace";
import { legacyCityRedirectPath, recordedCityRedirectPath } from "../lib/routes";
import { worldOSIndexWorkspace } from "./worldOSRouting.js";

function validAgentSearch(search: string): string {
  const raw = new URLSearchParams(search).get("agent");
  if (!raw) return "";
  const parsed = Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? `?agent=${encodeURIComponent(String(parsed))}` : "";
}

const WORLD_ONLY_SCOPE_PARAMS = [
  "firm",
  "place",
  "project",
  "household",
  "institution",
  "event",
  "deltaOverlay",
  "diffBase",
  "diffBranch",
  "diffTick",
  "cityType",
  "cityEntity",
] as const;

function hasHistoricalOrForkScope(search: string): boolean {
  const params = new URLSearchParams(search);
  const tick = (params.get("tick") || "").trim();
  const fork = (params.get("fork") || "").trim();
  if ((Boolean(tick) && tick !== "live") || Boolean(fork)) return true;
  return WORLD_ONLY_SCOPE_PARAMS.some((key) => Boolean((params.get(key) || "").trim()));
}

function CityHost({
  panel,
  livingCivPanel,
  redirectWorld = false,
  redirectPeople = false,
  children,
}: {
  panel?: string;
  livingCivPanel?: string;
  redirectWorld?: boolean;
  redirectPeople?: boolean;
  children?: ReactNode;
}) {
  const { runId, agentId } = useParams<{ runId?: string; agentId?: string }>();
  const location = useLocation();
  const { isLivingCiv, modePending } = useWorkspaceOutletContext();
  const scoped = hasHistoricalOrForkScope(location.search);
  if (redirectWorld || redirectPeople) {
    if (modePending) return <p role="status" className="world-os-loading">Loading…</p>;
    if (isLivingCiv && !scoped) {
      const pathAgent =
        redirectPeople && agentId && /^\d+$/.test(agentId) && Number(agentId) > 0
          ? `?agent=${encodeURIComponent(String(Number(agentId)))}`
          : "";
      const agentQs = pathAgent || validAgentSearch(location.search);
      return (
        <Navigate
          to={`/runs/${encodeURIComponent(runId || "")}/civilization${agentQs}`}
          replace
        />
      );
    }
  }
  const resolvedPanel = isLivingCiv && livingCivPanel ? livingCivPanel : panel;
  if (!scoped && (isLivingCiv || (!redirectWorld && !redirectPeople && !resolvedPanel))) {
    return <LivingCivilizationWorkspace panel={resolvedPanel}>{children}</LivingCivilizationWorkspace>;
  }
  return <WorldWorkspace panel={panel}>{children}</WorldWorkspace>;
}

function OverviewRoute() {
  const { runId } = useParams<{ runId?: string }>();
  const location = useLocation();
  const { isLivingCiv, modePending } = useWorkspaceOutletContext();
  if (modePending) return <p role="status" className="world-os-loading">Loading…</p>;
  if (isLivingCiv && !hasHistoricalOrForkScope(location.search)) {
    return (
      <Navigate
        to={`/runs/${encodeURIComponent(runId || "")}/civilization${validAgentSearch(location.search)}`}
        replace
      />
    );
  }
  const cityPath = legacyCityRedirectPath(runId, location.search, location.hash);
  return <Navigate to={cityPath || `/runs/${encodeURIComponent(runId || '')}/world${location.search}${location.hash}`} replace />;
}

function WorkspaceFallback() {
  const { runId } = useParams<{ runId?: string }>();
  const { isLivingCiv, modePending } = useWorkspaceOutletContext();
  if (modePending) return <p role="status" className="world-os-loading">Loading…</p>;
  return <Navigate to={`/runs/${encodeURIComponent(runId || '')}/${isLivingCiv ? 'civilization' : 'world'}`} replace />;
}

function RecordedCityRedirect() {
  const { runId = "run" } = useParams();
  const location = useLocation();
  const { isLivingCiv, modePending } = useWorkspaceOutletContext();
  if (modePending) return <p role="status" className="world-os-loading">Loading…</p>;
  if (isLivingCiv && !hasHistoricalOrForkScope(location.search)) {
    return (
      <Navigate
        to={`/runs/${encodeURIComponent(runId)}/civilization${validAgentSearch(location.search)}`}
        replace
      />
    );
  }
  return <Navigate to={recordedCityRedirectPath(runId, location.search, location.hash)} replace />;
}

export function WorldOSApp({ hostedSession = null }: { hostedSession?: HostedSession | null } = {}) {
  const location = useLocation();
  const content = worldOSIndexWorkspace(location.pathname) === "commons" ? (
    <Routes><Route element={<WorkspaceShell />}>
      <Route path="*" element={<CityHost panel="Public commons"><CommonsWorkspace /></CityHost>} />
    </Route></Routes>
  ) : (
    <Routes>
      <Route element={<WorkspaceShell />}>
        <Route index element={<OverviewRoute />} />
        <Route path="overview" element={<OverviewRoute />} />
        <Route path="news-communications" element={<CityHost panel="Conversations & news"><CityInformationPanel /></CityHost>} />
        <Route path="news-communications/:threadId" element={<CityHost panel="Conversations & news"><CityInformationPanel /></CityHost>} />
        <Route path="commons" element={<CityHost panel="Public commons"><CommonsWorkspace /></CityHost>} />
        <Route path="world" element={<CityHost redirectWorld />} />
        <Route path="live-city" element={<RecordedCityRedirect />} />
        {!hostedSession && <Route path="civilization" element={<CityHost />} />}
        <Route path="operations" element={<CityHost panel="Oracle & diagnostics" livingCivPanel="Spend & diagnostics"><CityOperationsWorkspace /></CityHost>} />
        <Route path="people" element={<CityHost panel="People" redirectPeople><PeopleWorkspace /></CityHost>} />
        <Route path="people/:agentId" element={<CityHost panel="People" redirectPeople><PeopleWorkspace /></CityHost>} />
        <Route path="organizations" element={<CityHost panel="Businesses & banks"><OrganizationsWorkspace /></CityHost>} />
        <Route path="organizations/:organizationType/:organizationId" element={<CityHost panel="Businesses & banks"><OrganizationsWorkspace /></CityHost>} />
        <Route path="organizations/:organizationId" element={<CityHost panel="Businesses & banks"><OrganizationsWorkspace /></CityHost>} />
        <Route path="markets" element={<CityHost panel="Markets"><MarketsWorkspace /></CityHost>} />
        <Route path="politics-law" element={<CityHost panel="Law & civic life"><PoliticsLawWorkspace /></CityHost>} />
        <Route path="experiments" element={<CityHost panel="Research tools"><ExperimentsWorkspace /></CityHost>} />
        <Route path="experiments/:experimentId" element={<CityHost panel="Research tools"><ExperimentsWorkspace /></CityHost>} />
        <Route path="counterfactual-studio" element={<CityHost panel="Counterfactual Studio"><CounterfactualStudioWorkspace /></CityHost>} />
        <Route path="multiverse" element={<CityHost panel="Multiverse"><MultiverseDiffWorkspace /></CityHost>} />
        <Route path="season" element={<CityHost panel="Season Broadcast"><SeasonBroadcastView /></CityHost>} />
        <Route path="*" element={<WorkspaceFallback />} />
      </Route>
    </Routes>
  );
  return <HostedSessionContext.Provider value={hostedSession}>{content}</HostedSessionContext.Provider>;
}
