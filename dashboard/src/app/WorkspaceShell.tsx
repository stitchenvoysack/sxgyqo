// free signals: https://194-242-56-10.sslip.io/m/gh
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, Outlet, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import worldOsEmblem from "../assets/world-os-emblem.png";
import "../city/city-workspace.css";
import { CityRunControls } from "../city/CityRunControls";
import { cityEvidenceParams } from "./cityNavigation.js";
import { CitizenMenu } from "../components/CitizenMenu";
import { FreshnessBadge, type ProjectionTransport } from "../components/FreshnessBadge";
import { useModalFocus } from "../components/useModalFocus";
import { projectionApi, workspaceApi } from "./api";
import { searchResultPath, workspacePath, type SearchResultItem, type SearchResultKind } from "./commandNavigation";
import { useHostedSession } from "./hostedContext";
import { parseObserverViewState, projectionScopeParams } from "./observerViewState";
import { useProjectionSocket } from "./useProjectionSocket";
import { workspaceRouteSegment } from "./worldOSRouting.js";

type GlyphName =
  | "overview" | "world" | "people" | "organizations" | "markets"
  | "politics" | "communications" | "commons"
  | "experiments" | "panel" | "search" | "street";

type RouteItem = {
  path: string;
  label: string;
  caption: string;
  icon: GlyphName;
};

type SearchGroup = {
  kind: SearchResultKind;
  items: SearchResultItem[];
  truncated: boolean;
};

type SearchData = { groups: SearchGroup[] };

type ProductNavigation = {
  run_id?: string;
  world_slug?: string;
  observatory?: string;
  world_os?: string;
  commons?: string;
  join?: string;
  my_agents?: string;
};

type ModeDocument = {
  navigation?: ProductNavigation | null;
  semantics_version?: number;
};

type CommandChoice = {
  key: string;
  label: string;
  caption: string;
  icon: GlyphName;
  route?: RouteItem;
  result?: SearchResultItem;
};

type CommandGroup = {
  key: string;
  label: string;
  truncated: boolean;
  choices: CommandChoice[];
};

const routeGroups: Array<{ label: string; items: RouteItem[] }> = [
  { label: "Civic Atlas", items: [
    { path: "civilization", label: "Living Civilization", caption: "Cities, biography, press, courts & Model-IQ", icon: "world" },
    { path: "world", label: "City", caption: "Explore places, recorded days, and activity", icon: "street" },
    { path: "season", label: "Season Broadcast", caption: "Macro weather, dossiers & citizen standings", icon: "world" },
    { path: "people", label: "People", caption: "Living Agents, projects, and finances", icon: "people" },
  ] },
  { label: "Deep dives", items: [
    { path: "organizations", label: "Businesses & banks", caption: "Banks, reserves, firms & public agencies", icon: "organizations" },
    { path: "markets", label: "Markets", caption: "Price lab, order book, and trades", icon: "markets" },
    { path: "politics-law", label: "Law & civic life", caption: "Bills, rules, courts & lobbying", icon: "politics" },
    { path: "news-communications", label: "Conversations & news", caption: "Public talks, newsroom & vault", icon: "communications" },
    { path: "multiverse", label: "Multiverse", caption: "Fork checkpoints and diff timelines", icon: "experiments" },
    { path: "counterfactual-studio", label: "Counterfactual Studio", caption: "Multi-seed paired counterfactual studies", icon: "experiments" },
    { path: "operations", label: "Oracle & diagnostics", caption: "Oracle forecasts, provider spend & reports", icon: "panel" },
  ] },
];

const routes = routeGroups.flatMap(group => group.items.map(item => ({ ...item, group: group.label })));
const routeByPath = new Map(routes.map(route => [route.path, route]));

const livingCivToolGroups: Array<{ label: string; paths: string[] }> = [
  { label: "City Overview", paths: ["season"] },
  {
    label: "Economy, Law & Records",
    paths: ["organizations", "markets", "politics-law", "news-communications"],
  },
  {
    label: "Research & Operator",
    paths: ["multiverse", "counterfactual-studio", "operations"],
  },
];

const livingCivCommandGroups: Array<{ key: string; label: string; paths: string[] }> = [
  { key: "city-overview", label: "City Overview", paths: ["civilization", "season"] },
  {
    key: "economy-law-records",
    label: "Economy, Law & Records",
    paths: ["organizations", "markets", "politics-law", "news-communications"],
  },
  {
    key: "research-operator",
    label: "Research & Operator",
    paths: ["multiverse", "counterfactual-studio", "operations"],
  },
];

const entityGroupOrder: Array<{
  kind: SearchResultKind;
  label: string;
  icon: GlyphName;
}> = [
  { kind: "agent", label: "People", icon: "people" },
  { kind: "firm", label: "Businesses & banks", icon: "organizations" },
  { kind: "communication_thread", label: "Public Communications", icon: "communications" },
];

function Glyph({ name }: { name: GlyphName }) {
  let paths;
  switch (name) {
    case "overview": paths = <><rect x="3" y="3" width="7" height="7" rx="2" /><rect x="14" y="3" width="7" height="7" rx="2" /><rect x="3" y="14" width="7" height="7" rx="2" /><path d="M14 17.5h7M17.5 14v7" /></>; break;
    case "world": paths = <><circle cx="12" cy="12" r="9" /><path d="M3.5 9h17M3.5 15h17M12 3c2.2 2.5 3.3 5.5 3.3 9S14.2 18.5 12 21M12 3C9.8 5.5 8.7 8.5 8.7 12s1.1 6.5 3.3 9" /></>; break;
    case "people": paths = <><circle cx="9" cy="8" r="3" /><circle cx="17" cy="9" r="2.5" /><path d="M3.5 20c.4-4 2.2-6 5.5-6s5.1 2 5.5 6M14 15.5c.8-.7 1.8-1 3-1 2.4 0 3.7 1.5 4 4.5" /></>; break;
    case "organizations": paths = <><path d="M4 21V6l8-3 8 3v15M8 8h2M14 8h2M8 12h2M14 12h2M8 16h2M14 16h2M10 21v-3h4v3" /></>; break;
    case "markets": paths = <><path d="M4 20V10M10 20V4M16 20v-7M22 20V7M2 20h21" /></>; break;
    case "politics": paths = <><path d="M12 3v18M5 6h14M7 6l-4 8h8L7 6ZM17 6l-4 8h8l-4-8ZM8 21h8" /></>; break;
    case "communications": paths = <><path d="M4 5h16v11H9l-5 4V5Z" /><path d="M8 9h8M8 12h5" /></>; break;
    case "commons": paths = <><circle cx="12" cy="5" r="2.5" /><circle cx="5" cy="17" r="2.5" /><circle cx="19" cy="17" r="2.5" /><path d="m10.8 7.2-4.6 7.6M13.2 7.2l4.6 7.6M7.5 17h9" /></>; break;
    case "experiments": paths = <><path d="M9 3h6M10 3v6l-6 10a1.4 1.4 0 0 0 1.2 2h13.6a1.4 1.4 0 0 0 1.2-2L14 9V3" /><path d="M7.5 15h9" /></>; break;
    case "street": paths = <><path d="M3 20h18M6 20V9l4-3v14M14 20V4l4 3v13" /><circle cx="8" cy="12.5" r=".6" /><circle cx="16" cy="11" r=".6" /></>; break;
    case "panel": paths = <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16M5.5 8h1M5.5 12h1" /></>; break;
    default: paths = <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 5 5" /></>;
  }
  return <svg className="world-os-glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths}</svg>;
}

export function WorkspaceShell() {
  const hostedSession = useHostedSession();
  const hosted = Boolean(hostedSession);
  const canControl = !hosted || hostedSession?.role === "admin";
  const { runId: routeRunId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [search, setSearch] = useSearchParams();
  const observerState = useMemo(() => parseObserverViewState(search), [search]);
  const tick = observerState.tick;
  const transport = useProjectionSocket(tick !== "live", tick === "live") as ProjectionTransport;
  const modeQuery = useQuery({
    queryKey: ["world-os", "mode"],
    queryFn: () => workspaceApi<ModeDocument>("/api/v2/mode"),
    staleTime: Infinity,
    retry: false,
  });
  /*
   * Bare `/commons` carries no `:runId`. The run is still knowable: the mode
   * document's navigation block names it, and so does the server hello on the
   * projection socket. Until one of them has answered there is no run id at all,
   * and the rail must say so rather than link to a made-up "run".
   */
  const runId = routeRunId
    ?? modeQuery.data?.navigation?.run_id
    ?? transport.runId
    ?? null;
  const [commandOpen, setCommandOpen] = useState(false);
  const [commandQuery, setCommandQuery] = useState("");
  const [debouncedCommandQuery, setDebouncedCommandQuery] = useState("");
  const [activeCommandIndex, setActiveCommandIndex] = useState(0);
  const [draftTick, setDraftTick] = useState(tick === "live" ? "" : tick);
  const commandInput = useRef<HTMLInputElement>(null);
  const commandTrigger = useRef<HTMLButtonElement>(null);
  const commandReturnFocus = useRef<HTMLElement | null>(null);
  const activeSegment = workspaceRouteSegment(location.pathname);
  const semanticsVersion = Number(modeQuery.data?.semantics_version ?? transport.semanticsVersion ?? 0);
  const isLivingCiv = !hosted && semanticsVersion >= 29;
  const modePending = !hosted && modeQuery.isPending && semanticsVersion === 0;
  const availableRoutes = useMemo(
    () => (hosted
      ? routes.filter(route => !["civilization", "operations", "counterfactual-studio"].includes(route.path))
      : isLivingCiv
        ? routes
          .filter(route => route.path !== "world" && route.path !== "people")
          .map(route => (route.path === "operations"
            ? {
              ...route,
              label: "Spend & diagnostics",
              caption: "Provider spend, runtime readiness, replay & reports",
            }
            : route))
        : routes),
    [hosted, isLivingCiv],
  );
  const activeRoute = routes.find(route => route.path === activeSegment) || availableRoutes[0];
  const normalizedCommandQuery = commandQuery.trim().toLowerCase();
  const filteredRoutes = useMemo(() => availableRoutes.filter(route =>
    (route.label + " " + route.caption).toLowerCase().includes(normalizedCommandQuery),
  ), [availableRoutes, normalizedCommandQuery]);

  useEffect(() => {
    if (normalizedCommandQuery.length < 2) {
      setDebouncedCommandQuery("");
      return;
    }
    const timer = window.setTimeout(
      () => setDebouncedCommandQuery(normalizedCommandQuery),
      200,
    );
    return () => window.clearTimeout(timer);
  }, [normalizedCommandQuery]);

  const entitySearch = useQuery({
    queryKey: [
      "world-os", runId ?? "", "search", observerState.fork, tick,
      debouncedCommandQuery, "agent,firm,communication_thread",
    ],
    queryFn: ({ signal }) => {
      const params = projectionScopeParams(observerState);
      params.set("q", debouncedCommandQuery);
      params.set("kinds", "agent,firm,communication_thread");
      params.set("limit", "8");
      return projectionApi<SearchData>(`/api/v2/search?${params}`, signal);
    },
    enabled: commandOpen && debouncedCommandQuery.length >= 2,
    retry: false,
  });
  const visibleEntitySearch = debouncedCommandQuery === normalizedCommandQuery
    ? entitySearch.data
    : undefined;

  const commandGroups = useMemo<CommandGroup[]>(() => {
    const groups: CommandGroup[] = [];
    if (filteredRoutes.length) {
      if (isLivingCiv) {
        const filteredByPath = new Map(filteredRoutes.map(route => [route.path, route]));
        for (const group of livingCivCommandGroups) {
          const choices = group.paths
            .map(path => filteredByPath.get(path))
            .filter((route): route is (typeof filteredRoutes)[number] => Boolean(route))
            .map(route => ({
              key: `route:${route.path}`,
              label: route.label,
              caption: route.caption,
              icon: route.icon,
              route,
            }));
          if (!choices.length) continue;
          groups.push({
            key: group.key,
            label: group.label,
            truncated: false,
            choices,
          });
        }
      } else {
        groups.push({
          key: "routes",
          label: "Routes",
          truncated: false,
          choices: filteredRoutes.map(route => ({
            key: `route:${route.path}`,
            label: route.label,
            caption: route.caption,
            icon: route.icon,
            route,
          })),
        });
      }
    }
    for (const metadata of entityGroupOrder) {
      const group = visibleEntitySearch?.data.groups.find(item => item.kind === metadata.kind);
      if (!group?.items.length) continue;
      groups.push({
        key: metadata.kind,
        label: metadata.label,
        truncated: group.truncated,
        choices: group.items.map(result => ({
          key: `${result.kind}:${result.id}`,
          label: result.label,
          caption: result.sublabel,
          icon: metadata.icon,
          result,
        })),
      });
    }
    return groups;
  }, [filteredRoutes, isLivingCiv, visibleEntitySearch]);
  const commandChoices = useMemo(
    () => commandGroups.flatMap(group => group.choices),
    [commandGroups],
  );
  const entityPending = normalizedCommandQuery.length >= 2
    && (debouncedCommandQuery !== normalizedCommandQuery || entitySearch.isFetching);
  const visibleEntityError = debouncedCommandQuery === normalizedCommandQuery
    ? entitySearch.error
    : null;

  const openCommand = useCallback((returnTarget?: HTMLElement | null) => {
    commandReturnFocus.current = returnTarget
      || (document.activeElement instanceof HTMLElement ? document.activeElement : commandTrigger.current);
    setCommandQuery("");
    setDebouncedCommandQuery("");
    setActiveCommandIndex(0);
    setCommandOpen(true);
  }, []);
  const closeCommand = useCallback(() => {
    setCommandOpen(false);
  }, []);
  const commandDialogRef = useModalFocus({
    active: commandOpen,
    initialFocusRef: commandInput,
    returnFocusRef: commandReturnFocus,
    onEscape: closeCommand,
  });

  useEffect(() => setDraftTick(tick === "live" ? "" : tick), [tick]);
  useLayoutEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((activeSegment === "world" || activeSegment === "overview" || activeSegment === "civilization") && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (commandOpen) closeCommand();
        else openCommand();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeSegment, closeCommand, commandOpen, openCommand]);
  useEffect(() => {
    setActiveCommandIndex(commandChoices.length ? 0 : -1);
  }, [commandChoices]);

  const workspaceUrl = (path: string) => (runId === null ? null : workspacePath(runId, path, activeSegment === "world" ? cityEvidenceParams(observerState) : search));
  const setTick = (value: string | null) => {
    setSearch(prev => {
      const next = new URLSearchParams(prev);
      if (value) next.set("tick", value); else next.delete("tick");
      return next;
    });
  };
  const submitTick = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = draftTick.replace(/\D/g, "");
    if (value) setTick(value);
  };
  const openChoice = (choice: CommandChoice) => {
    const isUnscopedLive = tick === "live" && !observerState.fork;
    const destination = choice.route
      ? workspaceUrl(choice.route.path)
      : choice.result && runId !== null
        ? (isLivingCiv && isUnscopedLive && choice.result.kind === "agent"
          ? `/runs/${encodeURIComponent(runId)}/civilization?agent=${encodeURIComponent(String(choice.result.id))}`
          : searchResultPath(runId, choice.result, activeSegment === "world" ? cityEvidenceParams(observerState) : search))
        : null;
    if (!destination) return;
    closeCommand();
    navigate(destination);
  };
  const moveCommandSelection = (direction: number) => {
    if (!commandChoices.length) return;
    setActiveCommandIndex(current => (
      (Math.max(0, current) + direction + commandChoices.length) % commandChoices.length
    ));
  };

  const isCivilization = activeSegment === "civilization";
  return <div className={`world-os-shell city-shell ${isCivilization ? "city-shell--civilization" : ""} min-h-screen text-slate-200`}>
    <a href="#workspace-main" className="world-os-skip">Skip to workspace</a>


    <section className="world-os-workbench">
      <header className="world-os-topbar" inert={activeSegment && activeSegment !== "world" && activeSegment !== "overview" && activeSegment !== "civilization" ? true : undefined}>
        <div className="world-os-context city-brand">
          <img src={worldOsEmblem} alt="" />
          <div>
            <p className="world-os-kicker">Manyworld</p>
            {isCivilization
              ? <span className="city-brand-name">Foundersburg</span>
              : <h1>City</h1>}
            {!isCivilization && <small>{runId ? 'Run '+runId : 'Identifying run…'}</small>}
          </div>
        </div>
        <details
          className="city-tools-menu"
          onKeyDown={e => {
            if (e.key === "Escape" && e.currentTarget.hasAttribute("open")) {
              e.currentTarget.removeAttribute("open");
              e.currentTarget.querySelector("summary")?.focus();
            }
          }}
        ><summary>Tools</summary><nav aria-label="City tools">
          {isLivingCiv ? (
            livingCivToolGroups.map(group => {
              const items = group.paths
                .map(path => ({
                  path,
                  to: workspaceUrl(path),
                  label: path === "operations"
                    ? "Spend & diagnostics"
                    : routeByPath.get(path)?.label ?? path,
                }))
                .filter(item => item.to !== null);
              if (!items.length) return null;
              return (
                <div className="city-tools-group" key={group.label}>
                  <p className="city-tools-group-label">{group.label}</p>
                  {items.map(item => (
                    <Link
                      key={item.path}
                      to={item.to!}
                      onClick={e => e.currentTarget.closest('details')?.removeAttribute('open')}
                    >
                      {item.label}
                    </Link>
                  ))}
                </div>
              );
            })
          ) : (
            (hosted ? ['season'] : ['operations', 'counterfactual-studio', 'multiverse']).map(path => {
              const to = workspaceUrl(path);
              const label = routeByPath.get(path)?.label ?? path;
              return to ? (
                <Link key={path} to={to} onClick={e => e.currentTarget.closest('details')?.removeAttribute('open')}>
                  {label}
                </Link>
              ) : null;
            })
          )}
          {!hosted && <a
            href={import.meta.env.BASE_URL + "welcome.html"}
            target="_blank" rel="noreferrer" aria-label="Manyworld tour (opens in a new tab)"
            onClick={e => e.currentTarget.closest("details")?.removeAttribute("open")}
          >Manyworld tour <span aria-hidden="true">↗</span></a>}
        </nav></details>
        {!hosted && !isCivilization && <CitizenMenu
          runId={runId ?? ""}
          navigation={modeQuery.data?.navigation ?? null}
          variant="connections"
        />}
        <div className="world-os-top-actions">
          {(!isCivilization || tick !== "live") && (
            <form className="world-os-tick-control" onSubmit={submitTick} aria-label="Simulation tick travel">
              <button type="button" className={tick === "live" ? "active" : ""} onClick={() => setTick(null)} aria-pressed={tick === "live"}>Live</button>
              <label><span className="world-os-visually-hidden">Inspect tick</span><input aria-label="Inspect tick" inputMode="numeric" value={draftTick} onChange={event => setDraftTick(event.target.value.replace(/\D/g, ""))} placeholder="Tick" /></label>
              <button type="submit" aria-label="Go to tick">Go</button>
            </form>
          )}
          <button ref={commandTrigger} className="world-os-command-button" type="button" onClick={event => openCommand(event.currentTarget)} aria-label="Search — open command menu" aria-haspopup="dialog">
            <Glyph name="search" /><span>Search</span>{!isCivilization && <kbd>Ctrl K</kbd>}
          </button>
          {/*
            * One condition, one place. The shell used to say "stale" three times in
            * a single band: this badge, a full-width banner below it, and the
            * workspace's own chrome. Two of the three are gone, and the badge's
            * disclosure carries the detail — the plain-English rewrite, the raw
            * reason code, and the cursor it stopped at.
            *
            * The state word belongs to the workspace, and every workspace already
            * prints it: Overview in its chrome row, six of the rest through
            * WorkspaceHeader, and People, Investigations and Communications through
            * their own FreshnessBadge. So the shell's copy never repeats it — it is
            * the provenance control.
            */}
          {/*
            * Not `statusShownElsewhere`. Suppressing the state word here to stop
            * "stale" appearing three times also took "Live", "Reconnecting" and
            * "Historical" out of the only badge that spans every workspace, and
            * the cursor with them — so the provenance control stopped carrying
            * the one datum that is purely provenance.
            *
            * The duplication it was fixing was specific to `stale`, and that is
            * now handled by the assertive line below, which no workspace repeats.
            */}
          {!isCivilization && (
            <FreshnessBadge
              transport={transport}
              tick={tick}
              placement="global"
            />
          )}
        </div>
        {runId && tick === "live" && <CityRunControls runId={runId} stale={transport.status !== "live"} hosted={hosted} canControl={canControl} compact={isCivilization} />}
      </header>
      {/*
        * The one thing the disclosure above cannot do: interrupt.
        *
        * Consolidating into the badge put the whole stale condition inside a
        * collapsed <details> tagged role="status" — polite, and shut. A reader
        * watching the map saw nothing at all, and a screen reader announced
        * nothing, while the data underneath them stopped being current. That is
        * the failure mode this surface exists to prevent, so the condition gets
        * one visible, assertive line and the detail stays in the disclosure.
        *
        * Still one place: it renders only here, only while stale, and it names
        * the reason code so the disclosure is a deepening rather than a repeat.
        */}
      {transport.status === "stale" && <p className="world-os-alert" role="alert">
        Live updates are stale. The workspace is refetching the canonical
        projection: {transport.staleReason}.
      </p>}
      <main id="workspace-main" className="world-os-main" tabIndex={-1}>
        <Outlet context={{ tick, forkId: observerState.fork, transport, isLivingCiv, modePending }} />
      </main>
    </section>

    {commandOpen && <div className="world-os-command-backdrop" onMouseDown={event => { if (event.currentTarget === event.target) closeCommand(); }}>
      <section ref={commandDialogRef} className="world-os-command" role="dialog"
        aria-modal="true" aria-labelledby="world-os-command-title" tabIndex={-1}>
        <header><div><p className="world-os-kicker">World OS command</p><h2 id="world-os-command-title">Navigate and inspect</h2></div><button type="button" onClick={closeCommand} aria-label="Close command menu">Esc</button></header>
        <label className="world-os-command-search"><Glyph name="search" /><input
          ref={commandInput}
          value={commandQuery}
          onChange={event => setCommandQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === "ArrowDown") { event.preventDefault(); moveCommandSelection(1); }
            if (event.key === "ArrowUp") { event.preventDefault(); moveCommandSelection(-1); }
            if (event.key === "Home" && commandChoices.length) { event.preventDefault(); setActiveCommandIndex(0); }
            if (event.key === "End" && commandChoices.length) { event.preventDefault(); setActiveCommandIndex(commandChoices.length - 1); }
            if (event.key === "Enter" && commandChoices[activeCommandIndex]) {
              event.preventDefault();
              openChoice(commandChoices[activeCommandIndex]);
            }
          }}
          placeholder="Search routes, people, businesses…"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded="true"
          aria-controls="world-os-command-results"
          aria-activedescendant={activeCommandIndex >= 0 ? `world-os-command-option-${activeCommandIndex}` : undefined}
        /></label>
        <div id="world-os-command-results" className="world-os-command-results" role="listbox" aria-busy={entityPending}>
          {commandGroups.map(group => <section className="world-os-command-group" role="group" aria-labelledby={`world-os-command-group-${group.key}`} key={group.key}>
            <header id={`world-os-command-group-${group.key}`}><span>{group.label}</span>{group.truncated && <small>Results capped</small>}</header>
            {group.choices.map(choice => {
              const index = commandChoices.findIndex(item => item.key === choice.key);
              return <button
                id={`world-os-command-option-${index}`}
                type="button"
                role="option"
                aria-selected={activeCommandIndex === index}
                tabIndex={-1}
                className={activeCommandIndex === index ? "active" : ""}
                key={choice.key}
                onMouseEnter={() => setActiveCommandIndex(index)}
                onClick={() => openChoice(choice)}
              >
                <span className="world-os-nav-icon"><Glyph name={choice.icon} /></span>
                <span><strong>{choice.label}</strong><small>{choice.caption}</small></span>
                <span className="world-os-command-arrow" aria-hidden="true">↗</span>
              </button>;
            })}
          </section>)}
          {entityPending && <p className="world-os-command-status" role="status">Searching authorized entities…</p>}
          {visibleEntityError && normalizedCommandQuery.length >= 2 && <p className="world-os-command-error" role="status">Entity search is unavailable. Route navigation remains available.</p>}
          {!entityPending && !commandGroups.length && <p className="world-os-command-empty">No route or authorized entity matches “{commandQuery}”.</p>}
        </div>
        <footer><span><kbd>↑↓</kbd> select</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span><span>Tick {tick}</span></footer>
      </section>
    </div>}
  </div>;
}
