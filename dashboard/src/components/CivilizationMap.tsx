// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  MAP_VIEW_W,
  MAP_VIEW_H,
  ROAD_HALF_WIDTH,
  assignBuildingsToLots,
  buildCityGrid,
  computeCitizenMotion,
  computeVehiclePosition,
  shortBuildingLabel,
  type GridPoint,
  type IsoPoint,
  type PlacedBuilding,
} from "./cityIsoLayout";

export type CivCity = {
  id: number;
  region_key: string;
  name: string;
  currency_code: string;
  x: number;
  y: number;
  population: number;
  firms_count: number;
  hospitals_count: number;
  universities_count: number;
  buildings_count: number;
  parcels_total: number;
  parcels_occupied: number;
  max_ring: number;
};

export type CivCorridor = {
  id: number;
  origin_region_id: number;
  destination_region_id: number;
  origin_name: string;
  destination_name: string;
  corridor_kind: string;
  capacity: number;
  status: string;
};

export type CivBuilding = {
  id: string;
  project_id: number | null;
  place_id: number | null;
  parcel_id: number | null;
  region_id: number;
  building_type: string;
  name: string;
  display_name?: string;
  subtitle?: string;
  firm_id: number | null;
  firm_name: string | null;
  firm_status?: string | null;
  firm_sector?: string | null;
  firm_inventory?: number | null;
  last_price_cents?: number | null;
  is_university?: boolean;
  status: string;
  requested_tick?: number | null;
  completion_tick?: number | null;
  construction_progress?: number | null;
  zone_key: string;
  ring: number;
  slot_index: number;
  x: number;
  y: number;
  occupant_count?: number;
  occupant_ids?: number[];
};

export type CivCitizen = {
  id: number;
  name: string;
  occupation: string;
  role: string;
  age: number;
  health: string;
  alive: boolean;
  region_id: number;
  city_name: string;
  model_tier: "local" | "flash" | "premium";
  net_worth_cents?: number | null;
  employer_id?: number | null;
  employer_name: string | null;
  degrees: string[];
  degree_count?: number;
  is_legislator: boolean;
  is_external: boolean;
  firms_founded?: number;
  home_place_id?: number | null;
  work_place_id?: number | null;
  current_place_id?: number | null;
  presence_source?: string;
  activity_state?: string;
  last_quote?: {
    text: string;
    tick: number;
    partner_id: number | null;
    partner_name: string | null;
    source: "conversation" | "direct_message";
  } | null;
};

export type CivCommParticipant = {
  id: number;
  name: string;
  tier: string;
  occupation: string;
};

export type CivCommTurn = {
  id: number;
  agent_id: number;
  name: string;
  tier: string;
  occupation: string;
  text: string;
  excerpt: string;
  tick: number;
  seq: number;
};

export type CivConversation = {
  id: string;
  source: "conversation" | "direct_message";
  tick: number;
  topic: string;
  visibility: string;
  participants: CivCommParticipant[];
  turns: CivCommTurn[];
  excerpt: string;
};

type Palette = {
  skyTop: string;
  skyMid: string;
  skyBottom: string;
  islandGlow: string;
  slabSideL: string;
  slabSideR: string;
  slabStrata: string;
  grass: string;
  grassAlt: string;
  parkGrass: string;
  plazaStone: string;
  sidewalk: string;
  road: string;
  roadLine: string;
  crosswalk: string;
  water: string;
  waterDeep: string;
  waterHighlight: string;
  bridge: string;
  shadow: string;
  treeTop: string;
  treeMid: string;
  treeShade: string;
  trunk: string;
  windowLit: string;
  windowCool: string;
  windowDim: string;
  labelBg: string;
  labelInk: string;
  labelBorder: string;
  districtInk: string;
  arcPublic: string;
  arcDm: string;
  outline: string;
  lampGlow: string;
};

const DARK_PALETTE: Palette = {
  skyTop: "#09111d",
  skyMid: "#0e1a2b",
  skyBottom: "#14243b",
  islandGlow: "rgba(56, 189, 248, 0.14)",
  slabSideL: "#17263a",
  slabSideR: "#0f1a2a",
  slabStrata: "#253a54",
  grass: "#1b362a",
  grassAlt: "#172d23",
  parkGrass: "#224a36",
  plazaStone: "#33465c",
  sidewalk: "#2c3d52",
  road: "#19222f",
  roadLine: "#506b8d",
  crosswalk: "#cbd5e1",
  water: "#134e6f",
  waterDeep: "#0d364d",
  waterHighlight: "#7dd3fc",
  bridge: "#475c77",
  shadow: "rgba(2, 6, 14, 0.48)",
  treeTop: "#3d8b5c",
  treeMid: "#2c6c45",
  treeShade: "#1c4a2e",
  trunk: "#59412e",
  windowLit: "#fbbf24",
  windowCool: "#7dd3fc",
  windowDim: "#1f2e42",
  labelBg: "rgba(9, 17, 29, 0.92)",
  labelInk: "#f8fafc",
  labelBorder: "rgba(148, 163, 184, 0.55)",
  districtInk: "rgba(203, 213, 225, 0.72)",
  arcPublic: "#38bdf8",
  arcDm: "#c4b5fd",
  outline: "#070e18",
  lampGlow: "rgba(251, 191, 36, 0.24)",
};

const LIGHT_PALETTE: Palette = {
  skyTop: "#cfe3ea",
  skyMid: "#e3eef0",
  skyBottom: "#f1f6f3",
  islandGlow: "rgba(14, 116, 144, 0.08)",
  slabSideL: "#8d9fa8",
  slabSideR: "#6e828c",
  slabStrata: "#a8b8c0",
  grass: "#c6deb9",
  grassAlt: "#b7d3a9",
  parkGrass: "#9fcb91",
  plazaStone: "#e9ece6",
  sidewalk: "#d8dfdb",
  road: "#435060",
  roadLine: "#e2e8f0",
  crosswalk: "#f8fafc",
  water: "#4c9dbb",
  waterDeep: "#387f9b",
  waterHighlight: "#e0f2fe",
  bridge: "#d5ddd9",
  shadow: "rgba(18, 35, 63, 0.19)",
  treeTop: "#5aa05e",
  treeMid: "#43844a",
  treeShade: "#2f6135",
  trunk: "#6e4e34",
  windowLit: "#e0f2fe",
  windowCool: "#bae6fd",
  windowDim: "#64748b",
  labelBg: "rgba(255, 255, 255, 0.96)",
  labelInk: "#0f2035",
  labelBorder: "rgba(18, 35, 63, 0.45)",
  districtInk: "rgba(18, 35, 63, 0.65)",
  arcPublic: "#0369a1",
  arcDm: "#6d28d9",
  outline: "#ffffff",
  lampGlow: "rgba(251, 191, 36, 0.08)",
};

function tierColor(tier: string, theme: "dark" | "light"): string {
  if (tier === "premium") return theme === "dark" ? "#34d399" : "#047857";
  if (tier === "flash") return theme === "dark" ? "#fbbf24" : "#b45309";
  return theme === "dark" ? "#60a5fa" : "#1d4ed8";
}

function buildingColors(
  b: CivBuilding,
  theme: "dark" | "light",
): { roof: string; left: string; right: string; accent: string } {
  const dark = theme === "dark";
  if (b.firm_status === "bankrupt") {
    return dark
      ? { roof: "#3f262a", left: "#301d20", right: "#241417", accent: "#f87171" }
      : { roof: "#c9b0b3", left: "#a8898d", right: "#87696d", accent: "#b91c1c" };
  }
  const t = b.is_university ? "university" : b.building_type.toLowerCase();
  if (t === "university") {
    return dark
      ? { roof: "#856a41", left: "#5d4a2d", right: "#40321d", accent: "#fbbf24" }
      : { roof: "#dcc399", left: "#bfa175", right: "#9c8056", accent: "#92400e" };
  }
  if (t === "hospital") {
    return dark
      ? { roof: "#45637c", left: "#30485e", right: "#213344", accent: "#fb7185" }
      : { roof: "#f8fafc", left: "#d5dfe9", right: "#aebdce", accent: "#b91c1c" };
  }
  if (t === "public_commons") {
    return dark
      ? { roof: "#2b5e46", left: "#1f4533", right: "#173325", accent: "#4ade80" }
      : { roof: "#b1d9a7", left: "#8cb682", right: "#6e9865", accent: "#15803d" };
  }
  if (t === "licensing_office" || t === "courthouse" || t === "civic_hall") {
    return dark
      ? { roof: "#587190", left: "#3e536d", right: "#2c3d52", accent: "#7dd3fc" }
      : { roof: "#d4e2ee", left: "#a4bacf", right: "#7e99b3", accent: "#1d4ed8" };
  }
  if (t === "residential_district" || t === "housing") {
    return dark
      ? { roof: "#8c513e", left: "#553b36", right: "#3d2925", accent: "#f59e0b" }
      : { roof: "#cf7d61", left: "#f3ebe1", right: "#d8c7b5", accent: "#9a3412" };
  }
  if (b.firm_status === "listed") {
    return dark
      ? { roof: "#2e6496", left: "#1f4870", right: "#153352", accent: "#34d399" }
      : { roof: "#7fa8d4", left: "#5480b0", right: "#3a5f88", accent: "#047857" };
  }
  if (t === "retail" || t === "food") {
    return dark
      ? { roof: "#2e6b70", left: "#205054", right: "#173b3e", accent: "#5eead4" }
      : { roof: "#7ebbc0", left: "#56969c", right: "#3c747a", accent: "#0f766e" };
  }
  if (t === "media_house") {
    return dark
      ? { roof: "#5d4e8c", left: "#423666", right: "#2f264a", accent: "#c4b5fd" }
      : { roof: "#b5a8db", left: "#8a7ab8", right: "#695a94", accent: "#6d28d9" };
  }
  return dark
    ? { roof: "#42556e", left: "#2d3c52", right: "#1f2a3b", accent: "#93c5fd" }
    : { roof: "#c3cfdd", left: "#93a5bb", right: "#6b7f96", accent: "#1e40af" };
}

function fmtMoneyShort(cents: number): string {
  const dollars = cents / 100;
  if (dollars >= 1000) return `$${(dollars / 1000).toFixed(1)}k`;
  return `$${dollars.toFixed(dollars < 100 ? 0 : 0)}`;
}

/** Draw skewed isometric window parallelograms aligned cleanly to left or right wall plane. */
function isoWindowQuad(
  origin: IsoPoint,
  along: IsoPoint,
  h: number,
  u0: number,
  u1: number,
  z0: number,
  z1: number,
): string {
  const x0 = origin.x + (along.x - origin.x) * u0;
  const y0 = origin.y + (along.y - origin.y) * u0;
  const x1 = origin.x + (along.x - origin.x) * u1;
  const y1 = origin.y + (along.y - origin.y) * u1;
  const zb = h * z0;
  const zt = h * z1;
  return `${x0.toFixed(1)},${(y0 - zb).toFixed(1)} ${x1.toFixed(1)},${(y1 - zb).toFixed(1)} ${x1.toFixed(1)},${(y1 - zt).toFixed(1)} ${x0.toFixed(1)},${(y0 - zt).toFixed(1)}`;
}

export function CivilizationMap({
  cities,
  corridors,
  buildings,
  citizens,
  conversations,
  routedModels,
  selectedCityId,
  onSelectCity,
  selectedCitizenId,
  locateCitizenId,
  onSelectCitizen,
  spotlightConvId,
  onSpotlightConv,
  onOpenCommInConsole,
  locateCitizenNonce,
  locateConvNonce,
  theme,
}: {
  cities: CivCity[];
  corridors: CivCorridor[];
  buildings: CivBuilding[];
  citizens: CivCitizen[];
  conversations: CivConversation[];
  routedModels?: Record<string, string>;
  selectedCityId: number;
  onSelectCity: (cityId: number) => void;
  selectedCitizenId: number | null;
  locateCitizenId?: number | null;
  onSelectCitizen: (agentId: number) => void;
  spotlightConvId: string | null;
  onSpotlightConv: (convId: string | null) => void;
  onOpenCommInConsole?: (convId: string) => void;
  locateCitizenNonce?: number;
  locateConvNonce?: number;
  theme: "dark" | "light";
}) {
  const pal = theme === "dark" ? DARK_PALETTE : LIGHT_PALETTE;
  const [viewMode, setViewMode] = useState<"city" | "atlas">("city");
  const [showDock, setShowDock] = useState(true);
  const [showArcs, setShowArcs] = useState(true);
  const [showLabels, setShowLabels] = useState(true);
  const [reducedMotion, setReducedMotion] = useState(() => (
    typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches)
  ));
  const [motionEnabled, setMotionEnabled] = useState(() => (
    !(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches)
  ));
  const [rotationPaused, setRotationPaused] = useState(() => (
    typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches)
  ));
  const [dockFocusedOrHovered, setDockFocusedOrHovered] = useState(false);

  const [selectedBuildingId, setSelectedBuildingId] = useState<string | null>(null);
  const [hoveredBuildingId, setHoveredBuildingId] = useState<string | null>(null);
  const [hoveredCitizenId, setHoveredCitizenId] = useState<number | null>(null);
  const [autoConvIndex, setAutoConvIndex] = useState(0);

  const svgRef = useRef<SVGSVGElement | null>(null);
  const buildingTriggerRefs = useRef(new Map<string, SVGGElement>());

  // Listen live to OS prefers-reduced-motion changes
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => {
      setReducedMotion(e.matches);
      if (e.matches) {
        setMotionEnabled(false);
        setRotationPaused(true);
      }
    };
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);

  // Camera transform (pan/zoom inside viewBox)
  const [zoom, setZoom] = useState(1.0);
  const [pan, setPan] = useState<IsoPoint>({ x: 0, y: 0 });
  const dragRef = useRef<{ x: number; y: number; startPanX: number; startPanY: number } | null>(null);

  const clampPan = useCallback((x: number, y: number, z: number): IsoPoint => {
    const maxX = Math.max(0, (z - 0.85) * 380);
    const maxY = Math.max(0, (z - 0.85) * 230);
    return {
      x: Math.max(-maxX, Math.min(maxX, x)),
      y: Math.max(-maxY, Math.min(maxY, y)),
    };
  }, []);

  // Animation clock
  const [animSec, setAnimSec] = useState(0);
  useEffect(() => {
    if (!motionEnabled || reducedMotion) return;
    let raf = 0;
    const start = performance.now();
    const tick = (now: number) => {
      setAnimSec((now - start) / 1000);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [motionEnabled, reducedMotion]);

  const closeBuildingPopover = useCallback(() => {
    const prevId = selectedBuildingId;
    setSelectedBuildingId(null);
    if (prevId) {
      window.setTimeout(() => buildingTriggerRefs.current.get(prevId)?.focus(), 0);
    }
  }, [selectedBuildingId]);

  useEffect(() => {
    if (!selectedBuildingId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeBuildingPopover();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedBuildingId, closeBuildingPopover]);

  const activeCity = useMemo(
    () => cities.find(c => c.id === selectedCityId) || cities[0] || null,
    [cities, selectedCityId],
  );

  const cityBuildings = useMemo(
    () => buildings.filter(b => !activeCity || b.region_id === activeCity.id),
    [buildings, activeCity],
  );

  const cityCitizens = useMemo(
    () => citizens.filter(c => c.alive && (!activeCity || c.region_id === activeCity.id)),
    [citizens, activeCity],
  );

  const citizenById = useMemo(() => {
    const m = new Map<number, CivCitizen>();
    for (const c of cityCitizens) m.set(c.id, c);
    return m;
  }, [cityCitizens]);

  const grid = useMemo(
    () => buildCityGrid(cityBuildings.length, activeCity?.max_ring ?? 0, cityCitizens.length),
    [cityBuildings.length, activeCity?.max_ring, cityCitizens.length],
  );

  const layout = useMemo(
    () => assignBuildingsToLots(cityBuildings, grid, cityCitizens.length),
    [cityBuildings, grid, cityCitizens.length],
  );

  const stagedConversations = useMemo(() => {
    const out: CivConversation[] = [];
    for (const conv of conversations) {
      if (conv.participants.length === 0) continue;
      if (!conv.participants.some(p => citizenById.has(p.id))) continue;
      out.push(conv);
      if (out.length >= 4) break;
    }
    return out;
  }, [conversations, citizenById]);

  const pinnedConv = useMemo(
    () => (spotlightConvId ? conversations.find(c => c.id === spotlightConvId) || null : null),
    [conversations, spotlightConvId],
  );

  const displayedConvs = useMemo(() => {
    const list = [...stagedConversations];
    if (pinnedConv && !list.some(c => c.id === pinnedConv.id)) list.unshift(pinnedConv);
    return list.slice(0, 4);
  }, [stagedConversations, pinnedConv]);

  // Auto-rotate spotlight every 7s unless pinned, paused, hovered, focused, or reduced-motion
  useEffect(() => {
    if (spotlightConvId || rotationPaused || dockFocusedOrHovered || displayedConvs.length <= 1) return;
    const id = window.setInterval(() => {
      setAutoConvIndex(i => (i + 1) % displayedConvs.length);
    }, 7000);
    return () => window.clearInterval(id);
  }, [spotlightConvId, rotationPaused, dockFocusedOrHovered, displayedConvs.length]);

  const activeDockConv = useMemo(() => {
    if (pinnedConv) return pinnedConv;
    if (displayedConvs.length === 0) return null;
    return displayedConvs[autoConvIndex % displayedConvs.length];
  }, [pinnedConv, displayedConvs, autoConvIndex]);

  // Place conversing pairs facing each other at scenic Civic Park / plaza spots
  const conversationAnchors = useMemo(() => {
    const anchors = new Map<number, { point: GridPoint; facing: -1 | 1; convId: string }>();
    displayedConvs.forEach((conv, idx) => {
      const spot = grid.conversationSpots[idx % grid.conversationSpots.length];
      const parts = conv.participants.slice(0, 2);
      if (parts.length === 1) {
        if (!anchors.has(parts[0].id)) anchors.set(parts[0].id, { point: spot, facing: 1, convId: conv.id });
        return;
      }
      parts.forEach((p, pidx) => {
        if (anchors.has(p.id)) return;
        const dx = pidx === 0 ? -0.24 : 0.24;
        anchors.set(p.id, { point: { gx: spot.gx + dx, gy: spot.gy }, facing: pidx === 0 ? 1 : -1, convId: conv.id });
      });
    });
    return anchors;
  }, [displayedConvs, grid.conversationSpots]);

  const citizenFrames = useMemo(() => {
    return cityCitizens
      .map(cit => ({
        citizen: cit,
        frame: computeCitizenMotion(
          cit,
          layout.byPlaceId,
          conversationAnchors.get(cit.id),
          animSec,
          motionEnabled && !reducedMotion,
          grid,
        ),
      }))
      .sort((a, b) => (a.frame.point.gx + a.frame.point.gy) - (b.frame.point.gx + b.frame.point.gy));
  }, [cityCitizens, layout.byPlaceId, conversationAnchors, animSec, motionEnabled, reducedMotion, grid]);

  const frameByCitizenId = useMemo(() => {
    const m = new Map<number, IsoPoint>();
    for (const item of citizenFrames) m.set(item.citizen.id, item.frame.screen);
    return m;
  }, [citizenFrames]);

  // Locate citizen camera centering (clamped neatly inside bounds)
  useEffect(() => {
    const targetId = locateCitizenId ?? selectedCitizenId;
    if (!locateCitizenNonce || targetId == null) return;
    const pt = frameByCitizenId.get(targetId);
    if (!pt) return;
    setViewMode("city");
    const targetZoom = Math.max(zoom, 1.3);
    setZoom(targetZoom);
    setPan(clampPan((MAP_VIEW_W / 2 - pt.x) * targetZoom, (MAP_VIEW_H / 2 - pt.y) * targetZoom, targetZoom));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locateCitizenNonce, locateCitizenId, selectedCitizenId, selectedCityId]);

  // Spotlight conversation camera centering (gentle zoom, never clips the island edge)
  useEffect(() => {
    if (!locateConvNonce || !spotlightConvId) return;
    setViewMode("city");
    setShowDock(true);
    setShowArcs(true);
    const conv = conversations.find(c => c.id === spotlightConvId);
    if (!conv || conv.participants.length === 0) return;
    const p0 = frameByCitizenId.get(conv.participants[0].id);
    const p1 = conv.participants[1] ? frameByCitizenId.get(conv.participants[1].id) : undefined;
    const anchor = p0 && p1 ? { x: (p0.x + p1.x) / 2, y: (p0.y + p1.y) / 2 } : (p0 ?? p1);
    if (!anchor) return;
    const targetZoom = Math.max(1.0, Math.min(1.22, zoom < 1.1 ? 1.15 : zoom));
    setZoom(targetZoom);
    setPan(clampPan((MAP_VIEW_W / 2 - anchor.x) * targetZoom, (MAP_VIEW_H / 2 - anchor.y) * targetZoom, targetZoom));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locateConvNonce, spotlightConvId, selectedCityId, pinnedConv?.id]);

  const resetCamera = useCallback(() => {
    setZoom(1.0);
    setPan({ x: 0, y: 0 });
  }, []);

  const nudgePan = useCallback((dx: number, dy: number) => {
    setPan(p => clampPan(p.x + dx, p.y + dy, Math.max(zoom, 1.05)));
  }, [clampPan, zoom]);

  const selectedBuilding: PlacedBuilding<CivBuilding> | null = useMemo(
    () => (selectedBuildingId ? layout.byId.get(selectedBuildingId) || null : null),
    [selectedBuildingId, layout.byId],
  );

  // Communication arcs (staggered pulse timings!)
  const commArcs = useMemo(() => {
    const arcs: Array<{
      id: string;
      idx: number;
      a: IsoPoint;
      b: IsoPoint;
      ctrl: IsoPoint;
      source: "conversation" | "direct_message";
      isActive: boolean;
    }> = [];
    displayedConvs.forEach((conv, idx) => {
      const p0 = conv.participants[0];
      const p1 = conv.participants[1];
      if (!p0 || !p1) return;
      const a = frameByCitizenId.get(p0.id);
      const b = frameByCitizenId.get(p1.id);
      if (!a || !b) return;
      const midX = (a.x + b.x) / 2;
      const dist = Math.hypot(b.x - a.x, b.y - a.y);
      const lift = Math.max(38, Math.min(86, dist * 0.42 + 30));
      arcs.push({
        id: conv.id,
        idx,
        a,
        b,
        ctrl: { x: midX, y: Math.min(a.y, b.y) - lift },
        source: conv.source,
        isActive: activeDockConv?.id === conv.id,
      });
    });
    return arcs;
  }, [displayedConvs, frameByCitizenId, activeDockConv?.id]);

  // Collapse repetitive residential building labels into ONE clean "Homes (N)" district sign at default zoom
  const residentialClusterLabel = useMemo(() => {
    const res = layout.placed.filter(pb => {
      const t = pb.data.building_type.toLowerCase();
      return t === "residential_district" || t === "housing";
    });
    if (res.length <= 1 || zoom >= 1.32) return null;
    const avgX = res.reduce((acc, r) => acc + r.screenCenter.x, 0) / res.length;
    const avgY = res.reduce((acc, r) => acc + r.screenCenter.y - r.heightPx, 0) / res.length;
    return { count: res.length, x: avgX, y: avgY - 12 };
  }, [layout.placed, zoom]);

  const cameraTransform = `translate(${(MAP_VIEW_W / 2 + pan.x).toFixed(1)}, ${(MAP_VIEW_H / 2 + pan.y).toFixed(1)}) scale(${zoom.toFixed(3)}) translate(${(-MAP_VIEW_W / 2).toFixed(1)}, ${(-MAP_VIEW_H / 2).toFixed(1)})`;

  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if ((e.target as Element).closest?.("[data-interactive='true']")) return;
    if (zoom <= 1.02 && window.innerWidth <= 640) return;
    dragRef.current = { x: e.clientX, y: e.clientY, startPanX: pan.x, startPanY: pan.y };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!dragRef.current) return;
    const dx = e.clientX - dragRef.current.x;
    const dy = e.clientY - dragRef.current.y;
    setPan(clampPan(dragRef.current.startPanX + dx * 1.15, dragRef.current.startPanY + dy * 1.15, zoom));
  };
  const onPointerUp = () => {
    dragRef.current = null;
  };
  // Non-passive wheel zoom listener (avoids browser passive-listener preventDefault warning)
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg || viewMode !== "city") return;
    const handleWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.1 : 0.91;
      setZoom(z => {
        const next = Math.max(0.85, Math.min(2.3, z * factor));
        setPan(p => clampPan(p.x, p.y, next));
        return next;
      });
    };
    svg.addEventListener("wheel", handleWheel, { passive: false });
    return () => svg.removeEventListener("wheel", handleWheel);
  }, [viewMode, clampPan]);
  const onSvgKeyDown = (e: React.KeyboardEvent<SVGSVGElement>) => {
    if (e.target !== e.currentTarget) return;
    if (e.key === "ArrowLeft") { e.preventDefault(); nudgePan(50, 0); }
    else if (e.key === "ArrowRight") { e.preventDefault(); nudgePan(-50, 0); }
    else if (e.key === "ArrowUp") { e.preventDefault(); nudgePan(0, 40); }
    else if (e.key === "ArrowDown") { e.preventDefault(); nudgePan(0, -40); }
  };

  const dockSpeaker = activeDockConv?.turns[activeDockConv.turns.length - 1] ?? null;
  const dockRecipient = activeDockConv?.participants.find(p => p.id !== dockSpeaker?.agent_id) ?? null;

  const localModel = routedModels?.local || "local";
  const flashModel = routedModels?.flash || "flash";
  const premiumModel = routedModels?.premium || "premium";
  const duplicateTierModels = new Set([localModel, flashModel, premiumModel]).size < 3;
  const localLabel = duplicateTierModels ? `Local · ${localModel}` : localModel;
  const flashLabel = duplicateTierModels ? `Flash · ${flashModel}` : flashModel;
  const premiumLabel = duplicateTierModels ? `Premium · ${premiumModel}` : premiumModel;

  const g0 = grid.project(grid.minX, grid.minY);
  const g1 = grid.project(grid.maxX, grid.minY);
  const g2 = grid.project(grid.maxX, grid.maxY + grid.canalDepth);
  const g3 = grid.project(grid.minX, grid.maxY + grid.canalDepth);
  const slabDepth = 20;

  // Canal water taxi animation
  const boatU = ((animSec * 0.045) % 1) * (grid.maxX - grid.minX - 1.6) + grid.minX + 0.8;
  const boatPt = grid.project(boatU, grid.maxY + 0.68, 2);

  const stageSummary = `${grid.stageLabel} · ${layout.placed.length}/${grid.lots.length} lots${grid.maxRing > 0 ? ` · Ring ${grid.maxRing}` : ""}`;

  return (
    <section className="lc-panel lc-map-panel" aria-labelledby="lc-map-heading">
      <h2 id="lc-map-heading" className="world-os-visually-hidden">Interactive City Map</h2>

      {/* Sleek Single-Row Map Toolbar */}
      <header className="lc-panel-head lc-map-toolbar">
        {cities.length > 1 ? (
          <div className="lc-segmented" role="group" aria-label="Map view mode">
            <button type="button" className="lc-seg-btn" aria-pressed={viewMode === "city"} onClick={() => setViewMode("city")}>
              City
            </button>
            <button type="button" className="lc-seg-btn" aria-pressed={viewMode === "atlas"} onClick={() => setViewMode("atlas")}>
              Atlas ({cities.length})
            </button>
          </div>
        ) : (
          <span className="lc-map-city-badge">{stageSummary}</span>
        )}

        <div className="lc-map-controls" role="group" aria-label="Map layers and camera">
          {viewMode === "city" && (
            <>
              <button type="button" className={`lc-chip-btn ${showDock ? "is-on" : ""}`} aria-pressed={showDock} onClick={() => setShowDock(v => !v)}>
                Quotes
              </button>
              <button type="button" className={`lc-chip-btn ${showArcs ? "is-on" : ""}`} aria-pressed={showArcs} onClick={() => setShowArcs(v => !v)}>
                Arcs
              </button>
              <button type="button" className={`lc-chip-btn ${showLabels ? "is-on" : ""}`} aria-pressed={showLabels} onClick={() => setShowLabels(v => !v)}>
                Labels
              </button>
              <button
                type="button"
                className={`lc-chip-btn ${motionEnabled && !reducedMotion ? "is-on" : ""}`}
                aria-pressed={motionEnabled && !reducedMotion}
                disabled={reducedMotion}
                title={reducedMotion ? "Disabled by your system reduced-motion setting" : "Toggle animated citizen walk and street traffic"}
                onClick={() => setMotionEnabled(v => !v)}
              >
                Motion
              </button>
            </>
          )}
          <div className="lc-zoom-group" role="group" aria-label="Zoom and reset camera">
            <button type="button" className="lc-chip-btn" aria-label="Zoom out" onClick={() => setZoom(z => { const n = Math.max(0.85, z / 1.18); setPan(p => clampPan(p.x, p.y, n)); return n; })}>−</button>
            <button type="button" className="lc-chip-btn" aria-label="Reset camera" onClick={resetCamera}>Reset</button>
            <button type="button" className="lc-chip-btn" aria-label="Zoom in" onClick={() => setZoom(z => Math.min(2.3, z * 1.18))}>+</button>
          </div>
        </div>
      </header>

      <div className="lc-map-wrap">
        {viewMode === "city" ? (
          <svg
            ref={svgRef}
            className={`lc-map-svg ${zoom <= 1.02 ? "is-unzoomed" : ""}`}
            style={{ background: `linear-gradient(180deg, ${pal.skyTop} 0%, ${pal.skyMid} 55%, ${pal.skyBottom} 100%)` }}
            viewBox={`0 0 ${MAP_VIEW_W} ${MAP_VIEW_H}`}
            preserveAspectRatio="xMidYMid meet"
            role="group"
            tabIndex={0}
            aria-label={`Isometric ${grid.stageLabel.toLowerCase()} of ${activeCity?.name || "Foundersburg"} with ${layout.placed.length} of ${grid.lots.length} lots used and ${cityCitizens.length} citizens. Use arrow keys to pan.`}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onKeyDown={onSvgKeyDown}
          >
            <defs>
              <linearGradient id="lc-sky-grad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={pal.skyTop} />
                <stop offset="55%" stopColor={pal.skyMid} />
                <stop offset="100%" stopColor={pal.skyBottom} />
              </linearGradient>
              <radialGradient id="lc-island-glow" cx="50%" cy="54%" r="48%">
                <stop offset="0%" stopColor={pal.islandGlow} stopOpacity="1" />
                <stop offset="100%" stopColor={pal.islandGlow} stopOpacity="0" />
              </radialGradient>
              <radialGradient id="lc-lamp-glow" cx="50%" cy="50%" r="50%">
                <stop offset="0%" stopColor={pal.lampGlow} stopOpacity="1" />
                <stop offset="100%" stopColor={pal.lampGlow} stopOpacity="0" />
              </radialGradient>
              <filter id="lc-arc-glow" x="-30%" y="-30%" width="160%" height="160%">
                <feGaussianBlur stdDeviation="2.5" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>

            {/* Atmospheric Backdrop + Subtle Horizon Glow */}
            <rect x="0" y="0" width={MAP_VIEW_W} height={MAP_VIEW_H} fill="url(#lc-sky-grad)" />
            <ellipse cx={MAP_VIEW_W / 2} cy={MAP_VIEW_H * 0.56} rx="490" ry="230" fill="url(#lc-island-glow)" aria-hidden="true" />

            <g transform={cameraTransform}>
              {/* Soft Island Ground Drop Shadow */}
              <polygon
                points={`${g0.x},${g0.y + 34} ${g1.x},${g1.y + 34} ${g2.x},${g2.y + 38} ${g3.x},${g3.y + 34}`}
                fill={pal.shadow}
                opacity="0.55"
                aria-hidden="true"
              />

              {/* 2.5D Island Base Slab with Geological Strata Line */}
              <polygon points={`${g3.x},${g3.y} ${g2.x},${g2.y} ${g2.x},${g2.y + slabDepth} ${g3.x},${g3.y + slabDepth}`} fill={pal.slabSideL} />
              <polygon points={`${g2.x},${g2.y} ${g1.x},${g1.y} ${g1.x},${g1.y + slabDepth} ${g2.x},${g2.y + slabDepth}`} fill={pal.slabSideR} />
              <line x1={g3.x} y1={g3.y + 8} x2={g2.x} y2={g2.y + 8} stroke={pal.slabStrata} strokeWidth="2.2" aria-hidden="true" />
              <line x1={g2.x} y1={g2.y + 8} x2={g1.x} y2={g1.y + 8} stroke={pal.slabStrata} strokeWidth="2.2" opacity="0.65" aria-hidden="true" />

              {/* Top Ground Lawn Surface */}
              <polygon
                points={grid.rectPolygon(grid.minX, grid.minY, grid.maxX - grid.minX, grid.maxY - grid.minY)}
                fill={pal.grass}
              />

              {/* Scenic Canal Riverfront along South Edge */}
              <polygon
                points={grid.rectPolygon(grid.minX, grid.maxY, grid.maxX - grid.minX, grid.canalDepth)}
                fill={pal.water}
              />
              <polygon
                points={grid.rectPolygon(grid.minX, grid.maxY + 0.92, grid.maxX - grid.minX, 0.43)}
                fill={pal.waterDeep}
                opacity="0.55"
              />
              {/* Animated Canal Shimmer Lines */}
              {grid.canalShimmers.map((wx, idx) => {
                const shift = motionEnabled && !reducedMotion ? Math.sin(animSec * 1.4 + idx) * 0.25 : 0;
                const a = grid.project(wx + shift, grid.maxY + 0.36 + (idx % 2) * 0.36);
                const b = grid.project(wx + 0.9 + shift, grid.maxY + 0.36 + (idx % 2) * 0.36);
                return (
                  <line key={wx} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={pal.waterHighlight} strokeWidth="1.8" strokeOpacity="0.42" strokeLinecap="round" aria-hidden="true" />
                );
              })}

              {/* Small Animated Canal Water Taxi with Wake */}
              <g transform={`translate(${boatPt.x.toFixed(1)}, ${boatPt.y.toFixed(1)})`} aria-hidden="true">
                <line x1="-22" y1="-6" x2="-6" y2="-2" stroke={pal.waterHighlight} strokeWidth="1.8" strokeOpacity="0.55" strokeLinecap="round" />
                <polygon points="-9,1 7,5 12,1 -4,-3" fill={theme === "dark" ? "#e2e8f0" : "#ffffff"} stroke={pal.outline} strokeWidth="0.7" />
                <rect x="-3" y="-4" width="6" height="4" rx="1" fill={pal.arcPublic} />
              </g>

              {/* Pedestrian Canal Bridges */}
              {grid.bridges.map(bx => (
                <g key={`bridge-${bx}`} aria-hidden="true">
                  <polygon points={grid.rectPolygon(bx - 0.38, grid.maxY - 0.04, 0.76, grid.canalDepth + 0.07, 4)} fill={pal.bridge} stroke={pal.roadLine} strokeWidth="1" />
                </g>
              ))}

              {/* Slightly raised sidewalk pads under each urban block */}
              {grid.blocks.map(blk => (
                <polygon
                  key={`blk-${blk.col}-${blk.row}`}
                  points={grid.rectPolygon(blk.gx, blk.gy, blk.w, blk.d)}
                  fill={blk.isCivicPark ? pal.parkGrass : pal.sidewalk}
                  stroke={pal.grassAlt}
                  strokeWidth="1"
                />
              ))}

              {/* Subtle Painted Corner District Signage */}
              {grid.districtSigns.map(ds => {
                const pt = grid.project(ds.gx, ds.gy);
                return (
                  <text
                    key={ds.label}
                    x={pt.x}
                    y={pt.y}
                    textAnchor="middle"
                    fill={pal.districtInk}
                    fontSize="8.5"
                    fontWeight="700"
                    letterSpacing="0.09em"
                    aria-hidden="true"
                  >
                    {ds.label}
                  </text>
                );
              })}

              {/* Central Founders Civic Park Plaza, Radial Paths & Stone Fountain */}
              <polygon points={grid.rectPolygon(grid.parkPlazaRect.gx, grid.parkPlazaRect.gy, grid.parkPlazaRect.w, grid.parkPlazaRect.d)} fill={pal.plazaStone} opacity="0.94" />
              {(() => {
                const fc = grid.project(grid.fountainCenter.gx, grid.fountainCenter.gy);
                const ripple = motionEnabled && !reducedMotion ? (animSec * 1.05) % 1 : 0.4;
                return (
                  <g aria-hidden="true">
                    <ellipse cx={fc.x} cy={fc.y} rx="21" ry="11" fill={pal.water} stroke={pal.plazaStone} strokeWidth="3" />
                    <ellipse
                      cx={fc.x}
                      cy={fc.y}
                      rx={6 + ripple * 13}
                      ry={3 + ripple * 6.5}
                      fill="none"
                      stroke={pal.waterHighlight}
                      strokeOpacity={0.78 - ripple * 0.65}
                      strokeWidth="1.2"
                    />
                    <circle cx={fc.x} cy={fc.y - 4.5} r="3" fill={pal.waterHighlight} />
                  </g>
                );
              })()}

              {/* Shared Boulevard Road Network */}
              {grid.roadX.map(rx => (
                <g key={`rx-${rx}`} aria-hidden="true">
                  <polygon points={grid.rectPolygon(rx - ROAD_HALF_WIDTH, grid.minY, ROAD_HALF_WIDTH * 2, grid.maxY - grid.minY)} fill={pal.road} />
                  {Array.from({ length: grid.rows * 3 }, (_, idx) => 1.6 + Math.floor(idx / 3) * 4 + (idx % 3) * 1.2).map(gy => {
                    const p0 = grid.project(rx, gy);
                    const p1 = grid.project(rx, gy + 0.52);
                    return <line key={`dl-x-${rx}-${gy}`} x1={p0.x} y1={p0.y} x2={p1.x} y2={p1.y} stroke={pal.roadLine} strokeWidth="1.4" strokeDasharray="4 4" />;
                  })}
                </g>
              ))}
              {grid.roadY.map(ry => (
                <g key={`ry-${ry}`} aria-hidden="true">
                  <polygon points={grid.rectPolygon(grid.minX, ry - ROAD_HALF_WIDTH, grid.maxX - grid.minX, ROAD_HALF_WIDTH * 2)} fill={pal.road} />
                  {Array.from({ length: grid.cols * 3 }, (_, idx) => 1.8 + Math.floor(idx / 3) * 4 + (idx % 3) * 1.2).map(gx => {
                    const p0 = grid.project(gx, ry);
                    const p1 = grid.project(gx + 0.52, ry);
                    return <line key={`dl-y-${ry}-${gx}`} x1={p0.x} y1={p0.y} x2={p1.x} y2={p1.y} stroke={pal.roadLine} strokeWidth="1.4" strokeDasharray="4 4" />;
                  })}
                </g>
              ))}

              {/* Intersection Zebra Crosswalk Markers */}
              {grid.roadX.map(rx =>
                grid.roadY.map(ry => {
                  const pt = grid.project(rx, ry);
                  return <circle key={`xw-${rx}-${ry}`} cx={pt.x} cy={pt.y} r="3.4" fill={pal.crosswalk} opacity="0.34" aria-hidden="true" />;
                }),
              )}

              {/* Twilight Boulevard Streetlamps + Soft Light Pools */}
              {grid.lamps.map((lp, idx) => {
                const pt = grid.project(lp.gx, lp.gy);
                return (
                  <g key={`lamp-${idx}`} aria-hidden="true">
                    {theme === "dark" && <ellipse cx={pt.x} cy={pt.y} rx="22" ry="11" fill="url(#lc-lamp-glow)" />}
                    <line x1={pt.x} y1={pt.y} x2={pt.x} y2={pt.y - 13} stroke={theme === "dark" ? "#94a3b8" : "#475569"} strokeWidth="1.3" />
                    <circle cx={pt.x} cy={pt.y - 14} r="2.2" fill={theme === "dark" ? "#fde68a" : "#e2e8f0"} />
                  </g>
                );
              })}

              {/* Animated Lane-Offset Street Traffic */}
              {grid.vehicles.map(v => {
                const pos = computeVehiclePosition(v, motionEnabled && !reducedMotion ? animSec : 0, grid);
                const pt = grid.project(pos.point.gx, pos.point.gy, 2);
                const bodyCol = v.kind === "shuttle" ? (theme === "dark" ? "#38bdf8" : "#0284c7") : v.kind === "van" ? (theme === "dark" ? "#f59e0b" : "#b45309") : (theme === "dark" ? "#e2e8f0" : "#e44732");
                const len = v.kind === "shuttle" ? 13 : 9;
                return (
                  <g key={v.id} transform={`translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})`} aria-hidden="true">
                    <ellipse cx="0" cy="2" rx={len * 0.6} ry="3.2" fill={pal.shadow} />
                    <rect x={-len / 2} y="-4.2" width={len} height="5.2" rx="1.8" fill={bodyCol} stroke={pal.outline} strokeWidth="0.6" />
                    <rect x={-len / 4} y="-6.2" width={len / 2} height="2.6" rx="1" fill={theme === "dark" ? "#0f172a" : "#bae6fd"} opacity="0.82" />
                  </g>
                );
              })}

              {/* Layered Multi-Cluster Isometric Shade Trees */}
              {grid.trees.map((tr, i) => {
                const pt = grid.project(tr.gx, tr.gy);
                const s = tr.scale;
                return (
                  <g key={`tree-${i}`} transform={`translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)}) scale(${s})`} aria-hidden="true">
                    <ellipse cx="2.5" cy="2" rx="10" ry="5" fill={pal.shadow} />
                    <rect x="-1.6" y="-9" width="3.2" height="10" rx="0.8" fill={pal.trunk} />
                    <circle cx="-4" cy="-12" r="5.8" fill={pal.treeShade} />
                    <circle cx="4" cy="-11.5" r="5.4" fill={pal.treeMid} />
                    <circle cx="0" cy="-16.5" r="6.8" fill={pal.treeTop} />
                  </g>
                );
              })}

              {/* 2.5D Handcrafted Architectural Buildings (back-to-front painter's order) */}
              {layout.placed.map(pb => {
                const b = pb.data;
                const { gx, gy, w, d } = pb.lot;
                const h = pb.heightPx;
                const col = buildingColors(b, theme);
                const isSelected = selectedBuildingId === b.id;
                const isHovered = hoveredBuildingId === b.id;
                const isBuilding = b.status === "building";
                const isBankrupt = b.firm_status === "bankrupt";
                const isUniv = Boolean(b.is_university || b.building_type === "university");
                const isHosp = b.building_type === "hospital";
                const isListed = b.firm_status === "listed";
                const isRes = b.building_type === "residential_district" || b.building_type === "housing";
                const isRetail = b.building_type === "retail" || b.building_type === "food";
                const isCivic = b.building_type === "licensing_office" || b.building_type === "courthouse" || b.building_type === "civic_hall";
                const isFactory = b.firm_sector === "manufacturing" || b.firm_sector === "energy";
                const resTier = pb.resTier ?? "cottage";

                const b0 = grid.project(gx, gy);
                const b1 = grid.project(gx + w, gy);
                const b2 = grid.project(gx + w, gy + d);
                const b3 = grid.project(gx, gy + d);
                const t0 = grid.project(gx, gy, h);
                const t1 = grid.project(gx + w, gy, h);
                const t2 = grid.project(gx + w, gy + d, h);
                const t3 = grid.project(gx, gy + d, h);
                const rc = grid.project(gx + w / 2, gy + d / 2, h);
                const labelText = b.display_name || b.name;
                const rows = h >= 44 ? [0.2, 0.42, 0.64, 0.82] : h >= 34 ? [0.22, 0.46, 0.7] : h >= 24 ? [0.26, 0.58] : [0.35];
                const craneSwing = motionEnabled && !reducedMotion ? Math.sin(animSec * 0.6 + b.slot_index) * 14 : 6;

                return (
                  <g
                    key={b.id}
                    ref={el => {
                      if (el) buildingTriggerRefs.current.set(b.id, el);
                      else buildingTriggerRefs.current.delete(b.id);
                    }}
                    data-interactive="true"
                    role="button"
                    tabIndex={0}
                    aria-label={`${labelText}${b.subtitle ? `, ${b.subtitle}` : ""}, ${b.occupant_count ?? 0} citizens`}
                    style={{ cursor: "pointer" }}
                    onMouseEnter={() => setHoveredBuildingId(b.id)}
                    onMouseLeave={() => setHoveredBuildingId(cur => (cur === b.id ? null : cur))}
                    onClick={e => {
                      e.stopPropagation();
                      setSelectedBuildingId(cur => (cur === b.id ? null : b.id));
                    }}
                    onKeyDown={e => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setSelectedBuildingId(cur => (cur === b.id ? null : b.id));
                      }
                    }}
                  >
                    {/* Ground Drop Shadow */}
                    <polygon
                      points={`${b3.x + 8},${b3.y + 5} ${b2.x + 14},${b2.y + 7} ${b1.x + 11},${b1.y + 5} ${b0.x + 4},${b0.y + 3}`}
                      fill={pal.shadow}
                    />

                    {/* Selection / Hover Footprint Halo */}
                    {(isSelected || isHovered) && (
                      <polygon
                        points={grid.rectPolygon(gx - 0.14, gy - 0.14, w + 0.28, d + 0.28, 1)}
                        fill="none"
                        stroke={col.accent}
                        strokeWidth={isSelected ? 2.8 : 1.8}
                      />
                    )}

                    {/* Extruded Left & Right Walls */}
                    <polygon points={`${b3.x},${b3.y} ${b2.x},${b2.y} ${t2.x},${t2.y} ${t3.x},${t3.y}`} fill={col.left} stroke={pal.outline} strokeWidth="0.7" strokeOpacity="0.48" />
                    <polygon points={`${b2.x},${b2.y} ${b1.x},${b1.y} ${t1.x},${t1.y} ${t2.x},${t2.y}`} fill={col.right} stroke={pal.outline} strokeWidth="0.7" strokeOpacity="0.48" />

                    {/* Isometric Skewed Windows on BOTH Walls! */}
                    {h >= 18 && rows.map((z0, rIdx) => (
                      <g key={`win-${rIdx}`} aria-hidden="true">
                        {[0.16, 0.44, 0.72].map((u0, cIdx) => {
                          const litL = !isBankrupt && ((b.slot_index + rIdx + cIdx) % 3 !== 0);
                          const litR = !isBankrupt && ((b.slot_index + rIdx + cIdx + 1) % 3 !== 0);
                          return (
                            <g key={`wc-${cIdx}`}>
                              <polygon
                                points={isoWindowQuad(b3, b2, h, u0, u0 + 0.14, z0, z0 + 0.14)}
                                fill={litL ? pal.windowLit : pal.windowDim}
                                opacity={litL ? 0.9 : 0.45}
                              />
                              <polygon
                                points={isoWindowQuad(b2, b1, h, u0, u0 + 0.14, z0, z0 + 0.14)}
                                fill={litR ? pal.windowCool : pal.windowDim}
                                opacity={litR ? 0.75 : 0.4}
                              />
                            </g>
                          );
                        })}
                      </g>
                    ))}

                    {/* Retail Striped Awning */}
                    {isRetail && !isBankrupt && (
                      <polygon
                        points={isoWindowQuad(b3, b2, h, 0.06, 0.94, 0.16, 0.34)}
                        fill={col.accent}
                        opacity="0.7"
                        aria-hidden="true"
                      />
                    )}

                    {/* Bankrupt Warning Stripe */}
                    {isBankrupt && (
                      <polygon
                        points={isoWindowQuad(b3, b2, h, 0.0, 1.0, 0.1, 0.24)}
                        fill="#b91c1c"
                        opacity="0.88"
                        aria-hidden="true"
                      />
                    )}

                    {/* Roof Face */}
                    <polygon
                      points={`${t0.x},${t0.y} ${t1.x},${t1.y} ${t2.x},${t2.y} ${t3.x},${t3.y}`}
                      fill={col.roof}
                      stroke={isSelected || isHovered ? col.accent : pal.outline}
                      strokeWidth={isSelected ? 1.8 : 0.7}
                      strokeOpacity={isSelected || isHovered ? 1 : 0.48}
                    />

                    {/* Distinct Silhouettes by Building Archetype & Density */}
                    {isBuilding && (
                      <g aria-hidden="true">
                        {/* Exposed steel/amber X-braced scaffolding on both visible walls */}
                        <line x1={b3.x} y1={b3.y} x2={t2.x} y2={t2.y} stroke="#f59e0b" strokeWidth="1.2" strokeOpacity="0.88" />
                        <line x1={b2.x} y1={b2.y} x2={t3.x} y2={t3.y} stroke="#f59e0b" strokeWidth="1.2" strokeOpacity="0.88" />
                        <line x1={b2.x} y1={b2.y} x2={t1.x} y2={t1.y} stroke="#d97706" strokeWidth="1.2" strokeOpacity="0.85" />
                        <line x1={b1.x} y1={b1.y} x2={t2.x} y2={t2.y} stroke="#d97706" strokeWidth="1.2" strokeOpacity="0.85" />
                        {/* Steel framing border around roof slab */}
                        <polygon
                          points={`${t0.x},${t0.y} ${t1.x},${t1.y} ${t2.x},${t2.y} ${t3.x},${t3.y}`}
                          fill="none"
                          stroke="#f59e0b"
                          strokeWidth="1.6"
                          strokeDasharray="4 2"
                        />
                        {/* Animated Lattice Tower Crane & Hook Line */}
                        <rect x={rc.x - 14} y={rc.y - 38} width="4" height="39" fill="#d97706" stroke={pal.outline} strokeWidth="0.6" />
                        <line x1={rc.x - 26} y1={rc.y - 35} x2={rc.x + 14 + craneSwing * 0.4} y2={rc.y - 37} stroke="#f59e0b" strokeWidth="2.8" strokeLinecap="round" />
                        <line x1={rc.x - 12} y1={rc.y - 43} x2={rc.x + 14 + craneSwing * 0.4} y2={rc.y - 37} stroke="#fbbf24" strokeWidth="1" />
                        <line x1={rc.x - 12} y1={rc.y - 43} x2={rc.x - 24} y2={rc.y - 35} stroke="#fbbf24" strokeWidth="1" />
                        <rect x={rc.x - 27} y={rc.y - 36.5} width="5.5" height="4" rx="0.6" fill="#475569" />
                        <line x1={rc.x + 10 + craneSwing * 0.35} y1={rc.y - 36.5} x2={rc.x + 10 + craneSwing * 0.35} y2={rc.y - 19} stroke="#e2e8f0" strokeWidth="0.9" />
                        <rect x={rc.x + 7.5 + craneSwing * 0.35} y={rc.y - 19} width="5" height="4" rx="0.5" fill="#f59e0b" />
                      </g>
                    )}

                    {!isBuilding && isRes && (resTier === "cottage" || resTier === "townhouse") && (
                      <g aria-hidden="true">
                        {/* Proper gabled pitched roof with ridge line + chimney */}
                        <polygon points={`${t3.x},${t3.y} ${t2.x},${t2.y} ${rc.x + 8},${rc.y - 12} ${rc.x - 10},${rc.y - 18}`} fill={col.roof} stroke={pal.outline} strokeWidth="0.6" />
                        <polygon points={`${t0.x},${t0.y} ${t3.x},${t3.y} ${rc.x - 10},${rc.y - 18} ${t1.x},${t1.y}`} fill={col.accent} opacity={resTier === "townhouse" ? "0.68" : "0.52"} />
                        <rect x={rc.x - 14} y={rc.y - 21} width="5" height="9" fill={col.right} />
                        {resTier === "townhouse" && (
                          <rect x={rc.x + 4} y={rc.y - 15} width="5" height="7" fill={col.right} />
                        )}
                      </g>
                    )}

                    {!isBuilding && isRes && resTier === "apartment" && (
                      <g aria-hidden="true">
                        {/* Parapet roofline + rooftop skylight & garden planter */}
                        <polygon points={grid.rectPolygon(gx + 0.14, gy + 0.14, w - 0.28, d - 0.28, h + 4)} fill={col.left} stroke={col.accent} strokeWidth="0.9" />
                        <polygon points={grid.rectPolygon(gx + 0.28, gy + 0.26, 0.36, 0.34, h + 6)} fill={pal.windowCool} opacity="0.82" />
                        <ellipse cx={rc.x + 7} cy={rc.y - 4} rx="5.5" ry="3" fill={pal.treeTop} />
                      </g>
                    )}

                    {!isBuilding && isRes && resTier === "highrise" && (
                      <g aria-hidden="true">
                        {/* Condo tower setback crown + terrace greenery */}
                        <polygon points={grid.rectPolygon(gx + 0.2, gy + 0.18, w - 0.4, d - 0.36, h + 10)} fill={col.roof} stroke={col.accent} strokeWidth="1.05" />
                        <polygon points={grid.rectPolygon(gx + 0.32, gy + 0.3, w - 0.64, d - 0.6, h + 16)} fill={col.left} stroke={col.accent} strokeWidth="0.85" />
                        <ellipse cx={rc.x - 8} cy={rc.y - 6} rx="4" ry="2.2" fill={pal.treeTop} />
                        <ellipse cx={rc.x + 8} cy={rc.y - 6} rx="4" ry="2.2" fill={pal.treeTop} />
                      </g>
                    )}

                    {!isBuilding && isUniv && (
                      <g aria-hidden="true">
                        {/* Stepped academic clock turret + peaked copper roof */}
                        <polygon points={grid.rectPolygon(gx + 0.3, gy + 0.25, w - 0.6, d - 0.5, h + 11)} fill={col.roof} stroke={col.accent} strokeWidth="1" />
                        <rect x={rc.x - 8} y={rc.y - 28} width="16" height="17" rx="1.5" fill={col.left} stroke={col.accent} strokeWidth="1" />
                        <circle cx={rc.x} cy={rc.y - 20} r="4" fill={theme === "dark" ? "#fef3c7" : "#ffffff"} stroke={col.accent} strokeWidth="0.9" />
                        <polygon points={`${rc.x - 11},${rc.y - 28} ${rc.x},${rc.y - 39} ${rc.x + 11},${rc.y - 28}`} fill={col.accent} />
                      </g>
                    )}

                    {!isBuilding && isHosp && (
                      <g aria-hidden="true">
                        {/* Rooftop Helipad circle + crimson cross */}
                        <ellipse cx={rc.x} cy={rc.y} rx="11" ry="6" fill={theme === "dark" ? "#334155" : "#e2e8f0"} stroke={col.accent} strokeWidth="1.2" />
                        <rect x={rc.x - 2.6} y={rc.y - 7} width="5.2" height="14" rx="1" fill={col.accent} />
                        <rect x={rc.x - 7} y={rc.y - 2.6} width="14" height="5.2" rx="1" fill={col.accent} />
                      </g>
                    )}

                    {!isBuilding && isCivic && (
                      <g aria-hidden="true">
                        {/* Neoclassical rotunda dome + flagpole */}
                        <ellipse cx={rc.x} cy={rc.y - 3} rx="13" ry="7" fill={col.accent} opacity="0.35" />
                        <path d={`M ${rc.x - 11} ${rc.y - 2} A 11 11 0 0 1 ${rc.x + 11} ${rc.y - 2} Z`} fill={col.roof} stroke={col.accent} strokeWidth="1" />
                        <line x1={rc.x} y1={rc.y - 13} x2={rc.x} y2={rc.y - 22} stroke={col.accent} strokeWidth="1.3" />
                      </g>
                    )}

                    {!isBuilding && isListed && (
                      <g aria-hidden="true">
                        {/* Setback skyline penthouse + illuminated spire */}
                        <polygon points={grid.rectPolygon(gx + 0.24, gy + 0.22, w - 0.48, d - 0.44, h + 13)} fill={col.roof} stroke={col.accent} strokeWidth="1.1" />
                        <line x1={rc.x} y1={rc.y - 12} x2={rc.x} y2={rc.y - 30} stroke={col.accent} strokeWidth="2" />
                        <circle cx={rc.x} cy={rc.y - 31} r="3" fill={col.accent} opacity={motionEnabled && !reducedMotion ? (0.55 + 0.45 * Math.sin(animSec * 3.5)) : 1} />
                      </g>
                    )}

                    {!isBuilding && isFactory && !isListed && !isBankrupt && (
                      <g aria-hidden="true">
                        {/* Twin smokestacks with gentle rising wisps */}
                        {[rc.x - 10, rc.x + 4].map((sx, sIdx) => {
                          const puff = motionEnabled && !reducedMotion ? (animSec * 0.4 + sIdx * 0.5) % 1 : 0.4;
                          return (
                            <g key={sx}>
                              <rect x={sx} y={rc.y - 18} width="5" height="16" rx="1" fill={theme === "dark" ? "#64748b" : "#475569"} />
                              <circle cx={sx + 4 + puff * 6} cy={rc.y - 21 - puff * 10} r={2.5 + puff * 3.5} fill={theme === "dark" ? "#cbd5e1" : "#94a3b8"} opacity={0.42 - puff * 0.38} />
                            </g>
                          );
                        })}
                      </g>
                    )}
                  </g>
                );
              })}

              {/* Recognizable Articulated Citizens */}
              {citizenFrames.map(({ citizen, frame }) => {
                const jacket = tierColor(citizen.model_tier, theme);
                const isSelected = selectedCitizenId === citizen.id;
                const isLocated = locateCitizenId === citizen.id;
                const isHighlighted = isSelected || isLocated;
                const isHovered = hoveredCitizenId === citizen.id;
                const isTalking = frame.conversing;
                const isDistressed = citizen.activity_state === "distressed";
                const legOffset = frame.moving ? frame.stride * 3 : 0;
                const bob = frame.conversing && motionEnabled && !reducedMotion ? Math.sin(animSec * 4.2 + citizen.id) * 1.1 : 0;

                return (
                  <g
                    key={citizen.id}
                    data-interactive="true"
                    role="button"
                    tabIndex={isHighlighted || isTalking ? 0 : -1}
                    aria-label={`${citizen.name}, ${citizen.occupation}, ${citizen.activity_state || "active"}, ${citizen.model_tier} tier`}
                    transform={`translate(${frame.screen.x.toFixed(1)}, ${(frame.screen.y + bob).toFixed(1)})`}
                    style={{ cursor: "pointer" }}
                    onMouseEnter={() => setHoveredCitizenId(citizen.id)}
                    onMouseLeave={() => setHoveredCitizenId(cur => (cur === citizen.id ? null : cur))}
                    onClick={e => {
                      e.stopPropagation();
                      onSelectCitizen(citizen.id);
                    }}
                    onKeyDown={e => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectCitizen(citizen.id);
                      }
                    }}
                  >
                    {/* Enlarged invisible hit zone for easier clicking */}
                    <circle cx="0" cy="-7" r="10" fill="transparent" />
                    <ellipse cx="0" cy="2" rx={isHighlighted ? 8.5 : 5.8} ry={isHighlighted ? 4.2 : 2.7} fill={pal.shadow} />

                    {(isHighlighted || isTalking || isDistressed) && (
                      <ellipse
                        cx="0"
                        cy="1.5"
                        rx={isHighlighted ? 11 : 8.5}
                        ry={isHighlighted ? 5.8 : 4.4}
                        fill="none"
                        stroke={isHighlighted ? "#facc15" : isDistressed ? "#ef4444" : pal.arcPublic}
                        strokeWidth={isHighlighted ? 2 : 1.5}
                      />
                    )}

                    <line x1="-1.9" y1="-2" x2={-1.9 - legOffset} y2="2" stroke={theme === "dark" ? "#cbd5e1" : "#1e293b"} strokeWidth="2" strokeLinecap="round" />
                    <line x1="1.9" y1="-2" x2={1.9 + legOffset} y2="2" stroke={theme === "dark" ? "#cbd5e1" : "#1e293b"} strokeWidth="2" strokeLinecap="round" />
                    <rect x="-3.8" y="-10" width="7.6" height="8.5" rx="2.6" fill={jacket} stroke={pal.outline} strokeWidth="0.95" />
                    <circle cx="0" cy="-13.2" r="3.4" fill={theme === "dark" ? "#fde6c4" : "#f3c79b"} stroke={pal.outline} strokeWidth="0.95" />

                    {/* Mortarboard hint for degree holders */}
                    {(citizen.degree_count || citizen.degrees.length) > 0 && (
                      <polygon points="-4,-16 0,-18.2 4,-16 0,-14.4" fill={theme === "dark" ? "#e2e8f0" : "#1e293b"} stroke={pal.outline} strokeWidth="0.5" />
                    )}
                    {/* Gold marker for legislators */}
                    {citizen.is_legislator && (
                      <circle cx="0" cy="-19" r="2.1" fill="#facc15" stroke={pal.outline} strokeWidth="0.7" />
                    )}
                    {/* Speech beacon dot for active speakers */}
                    {isTalking && (
                      <circle cx="5.2" cy="-15.8" r="2.8" fill={pal.arcPublic} stroke={pal.outline} strokeWidth="0.8" />
                    )}
                    {/* Hover/Selected/Located Nameplate */}
                    {(isHighlighted || isHovered) && (
                      <g transform="translate(0, -25)">
                        <rect
                          x={-Math.max(30, citizen.name.length * 3.3 + 8)}
                          y="-9"
                          width={Math.max(60, citizen.name.length * 6.6 + 16)}
                          height="16"
                          rx="4"
                          fill={pal.labelBg}
                          stroke={isHighlighted ? "#facc15" : pal.arcPublic}
                          strokeWidth="1.2"
                        />
                        <text x="0" y="2.2" textAnchor="middle" fill={pal.labelInk} fontSize="9.5" fontWeight="700">
                          {citizen.name}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}

              {/* Glowing Agent-to-Agent Communication Arcs (staggered pulses!) */}
              {showArcs &&
                commArcs.map(arc => {
                  const strokeCol = arc.source === "direct_message" ? pal.arcDm : pal.arcPublic;
                  const d = `M ${arc.a.x.toFixed(1)} ${(arc.a.y - 16).toFixed(1)} Q ${arc.ctrl.x.toFixed(1)} ${arc.ctrl.y.toFixed(1)} ${arc.b.x.toFixed(1)} ${(arc.b.y - 16).toFixed(1)}`;
                  const pulseT = motionEnabled && !reducedMotion ? (animSec * 0.42 + arc.idx * 0.27) % 1 : 0.5;
                  const qx = (1 - pulseT) * (1 - pulseT) * arc.a.x + 2 * (1 - pulseT) * pulseT * arc.ctrl.x + pulseT * pulseT * arc.b.x;
                  const qy = (1 - pulseT) * (1 - pulseT) * (arc.a.y - 16) + 2 * (1 - pulseT) * pulseT * arc.ctrl.y + pulseT * pulseT * (arc.b.y - 16);
                  return (
                    <g key={arc.id} aria-hidden="true" filter={arc.isActive ? "url(#lc-arc-glow)" : undefined}>
                      <path d={d} fill="none" stroke={strokeCol} strokeWidth={arc.isActive ? 2.8 : 1.5} strokeOpacity={arc.isActive ? 0.96 : 0.46} strokeDasharray={arc.source === "direct_message" ? "5 4" : undefined} />
                      <circle cx={qx} cy={qy} r={arc.isActive ? 3.8 : 2.3} fill={strokeCol} />
                    </g>
                  );
                })}

              {/* HOISTED TOP LABEL & STATUS BADGE LAYER (zero roof clipping!) */}
              {(showLabels || selectedBuildingId) && (
                <g className="lc-label-layer" aria-hidden="true" style={{ pointerEvents: "none" }}>
                  {residentialClusterLabel && (
                    <g transform={`translate(${residentialClusterLabel.x.toFixed(1)}, ${residentialClusterLabel.y.toFixed(1)})`}>
                      <rect x="-42" y="-9" width="84" height="17" rx="4" fill={pal.labelBg} stroke={pal.labelBorder} strokeWidth="1" />
                      <text x="0" y="2.8" textAnchor="middle" fill={pal.labelInk} fontSize="9.5" fontWeight="700">
                        Homes ({residentialClusterLabel.count})
                      </text>
                    </g>
                  )}

                  {layout.placed.map(pb => {
                    const b = pb.data;
                    const t = b.building_type.toLowerCase();
                    const isRes = t === "residential_district" || t === "housing";
                    const isSelected = selectedBuildingId === b.id;
                    const isHovered = hoveredBuildingId === b.id;
                    const isBuilding = b.status === "building";
                    const isBankrupt = b.firm_status === "bankrupt";
                    const isListed = b.firm_status === "listed";
                    const isUniv = Boolean(b.is_university || t === "university");

                    if (isRes && residentialClusterLabel && !isSelected && !isHovered && !isBuilding) return null;
                    if (!showLabels && !isSelected && !isHovered && !isBankrupt && !isListed && !isBuilding) return null;

                    const label = shortBuildingLabel(b.display_name || b.name, t, isUniv);
                    const yBase = pb.screenCenter.y - pb.heightPx - (isBuilding ? 46 : isUniv ? 44 : isListed ? 36 : 16);
                    const pillW = Math.max(56, label.length * 5.8 + 14);
                    const pct = Math.round((pb.constructionProgress ?? 0.35) * 100);

                    return (
                      <g key={`lbl-${b.id}`} transform={`translate(${pb.screenCenter.x.toFixed(1)}, ${yBase.toFixed(1)})`}>
                        {isBuilding && (
                          <g transform="translate(0, -19)">
                            <rect x="-44" y="-9" width="88" height="16" rx="4" fill="#92400e" />
                            <text x="0" y="2.8" textAnchor="middle" fill="#ffffff" fontSize="9" fontWeight="800">
                              {`BUILDING ${pct}%`}
                            </text>
                          </g>
                        )}
                        {!isBuilding && isBankrupt && (
                          <g transform="translate(0, -19)">
                            <rect x="-32" y="-9" width="64" height="16" rx="4" fill="#b91c1c" />
                            <text x="0" y="2.8" textAnchor="middle" fill="#ffffff" fontSize="9" fontWeight="800">
                              BANKRUPT
                            </text>
                          </g>
                        )}
                        {!isBuilding && isListed && b.last_price_cents != null && (
                          <g transform="translate(0, -19)">
                            <rect x="-25" y="-9" width="50" height="16" rx="4" fill="#047857" />
                            <text x="0" y="2.8" textAnchor="middle" fill="#ffffff" fontSize="9.5" fontWeight="800">
                              {fmtMoneyShort(b.last_price_cents)}
                            </text>
                          </g>
                        )}
                        {(showLabels || isSelected || isHovered) && (
                          <>
                            <rect
                              x={-pillW / 2}
                              y="-9"
                              width={pillW}
                              height="17"
                              rx="4"
                              fill={pal.labelBg}
                              stroke={isSelected || isHovered ? pal.arcPublic : pal.labelBorder}
                              strokeWidth={isSelected || isHovered ? 1.5 : 0.9}
                            />
                            <text x="0" y="2.8" textAnchor="middle" fill={pal.labelInk} fontSize="9.5" fontWeight="600">
                              {label}
                            </text>
                          </>
                        )}
                      </g>
                    );
                  })}
                </g>
              )}
            </g>
          </svg>
        ) : (
          /* World Atlas Multi-City View */
          <svg
            className="lc-map-svg"
            viewBox={`0 0 ${MAP_VIEW_W} ${MAP_VIEW_H}`}
            role="group"
            aria-label={`World Atlas showing ${cities.length} cities and ${corridors.length} corridors`}
          >
            <rect x="0" y="0" width={MAP_VIEW_W} height={MAP_VIEW_H} fill={pal.skyTop} />
            {corridors.map(cor => {
              const o = cities.find(c => c.id === cor.origin_region_id);
              const d = cities.find(c => c.id === cor.destination_region_id);
              if (!o || !d) return null;
              return (
                <line key={cor.id} x1={180 + o.x * 760} y1={100 + o.y * 380} x2={180 + d.x * 760} y2={100 + d.y * 380} stroke={pal.arcPublic} strokeWidth="3" strokeDasharray="6 6" opacity="0.7" />
              );
            })}
            {cities.map(city => {
              const cx = 180 + city.x * 760;
              const cy = 100 + city.y * 380;
              const isSel = city.id === activeCity?.id;
              return (
                <g
                  key={city.id}
                  role="button"
                  tabIndex={0}
                  style={{ cursor: "pointer" }}
                  aria-label={`Open ${city.name}, population ${city.population}`}
                  onClick={() => { onSelectCity(city.id); setViewMode("city"); }}
                  onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelectCity(city.id); setViewMode("city"); } }}
                >
                  <circle cx={cx} cy={cy} r={isSel ? 46 : 36} fill={pal.slabSideL} stroke={isSel ? pal.arcPublic : pal.labelBorder} strokeWidth={isSel ? 3 : 1.5} />
                  <circle cx={cx} cy={cy} r="10" fill={pal.arcPublic} />
                  <text x={cx} y={cy + 62} textAnchor="middle" fill={pal.labelInk} fontSize="14" fontWeight="700">{city.name}</text>
                  <text x={cx} y={cy + 80} textAnchor="middle" fill={pal.labelInk} fontSize="11" opacity="0.85">{city.population} citizens · {city.firms_count} firms</text>
                </g>
              );
            })}
          </svg>
        )}

        {/* Building Inspector Popover (non-modal region with safe scrolling & focus return) */}
        {selectedBuilding && viewMode === "city" && (
          <div className="lc-building-popover" role="region" aria-label={`Building details: ${selectedBuilding.data.display_name || selectedBuilding.data.name}`}>
            <div className="lc-building-pop-head">
              <div>
                <strong>{selectedBuilding.data.display_name || selectedBuilding.data.name}</strong>
                <div className="lc-card-meta">
                  <span>{selectedBuilding.data.subtitle || selectedBuilding.data.building_type}</span>
                  {selectedBuilding.data.firm_status && (
                    <span className={`lc-pill ${selectedBuilding.data.firm_status === "bankrupt" ? "lc-pill--neg" : selectedBuilding.data.firm_status === "listed" ? "lc-pill--pos" : ""}`}>
                      {selectedBuilding.data.firm_status}
                    </span>
                  )}
                </div>
              </div>
              <button type="button" className="lc-chip-btn" aria-label="Close building details" onClick={closeBuildingPopover}>×</button>
            </div>
            <div className="lc-building-pop-stats">
              <span>Occupants: <strong>{selectedBuilding.data.occupant_count ?? 0}</strong></span>
              {selectedBuilding.data.status === "building" && (
                <span>
                  Progress: <strong>{Math.round((selectedBuilding.constructionProgress ?? 0.35) * 100)}%</strong>
                  {selectedBuilding.data.completion_tick != null ? ` (Est. Day ${selectedBuilding.data.completion_tick})` : ""}
                </span>
              )}
              {selectedBuilding.resTier && (
                <span>Density: <strong>{selectedBuilding.resTier}</strong></span>
              )}
              {selectedBuilding.data.last_price_cents != null && (
                <span>Share: <strong>{fmtMoneyShort(selectedBuilding.data.last_price_cents)}</strong></span>
              )}
              {selectedBuilding.data.firm_inventory != null && (
                <span>Stock: <strong>{selectedBuilding.data.firm_inventory}</strong></span>
              )}
            </div>
            {(selectedBuilding.data.occupant_ids?.length || 0) > 0 && (
              <div className="lc-occ-chips">
                {selectedBuilding.data.occupant_ids!.slice(0, 6).map(cid => {
                  const c = citizenById.get(cid);
                  if (!c) return null;
                  return (
                    <button key={cid} type="button" className="lc-chip-btn" onClick={() => onSelectCitizen(cid)}>
                      {c.name}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Sleek Docked Spotlight Conversation Bar (ZERO city occlusion!) */}
      {showDock && viewMode === "city" && activeDockConv && dockSpeaker && (
        <div
          className="lc-spotlight-dock"
          onMouseEnter={() => setDockFocusedOrHovered(true)}
          onMouseLeave={() => setDockFocusedOrHovered(false)}
          onFocus={() => setDockFocusedOrHovered(true)}
          onBlur={e => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setDockFocusedOrHovered(false);
            }
          }}
          role="region"
          aria-label="Spotlighted citizen conversation"
        >
          <div className="lc-dock-meta">
            <span className="lc-speech-speaker">
              <span className="lc-swatch lc-swatch--circle" style={{ background: tierColor(dockSpeaker.tier, theme) }} aria-hidden="true" />
              <strong>{dockSpeaker.name}</strong>
              {dockRecipient && (
                <>
                  <span aria-hidden="true" style={{ color: "var(--ae-text-3)" }}>→</span>
                  <span>{dockRecipient.name}</span>
                </>
              )}
            </span>
            <span className={`lc-pill ${activeDockConv.source === "direct_message" ? "lc-pill--accent" : "lc-pill--pos"}`}>
              {activeDockConv.source === "direct_message" ? "DM" : "Talk"} · D{activeDockConv.tick}
            </span>
          </div>
          <p className="lc-dock-quote">“{dockSpeaker.excerpt}”</p>
          <div className="lc-dock-actions">
            <button type="button" className="lc-link-btn" onClick={() => onOpenCommInConsole?.(activeDockConv.id)}>
              <span>Read exchange</span>
              <span className="lc-arrow" aria-hidden="true">→</span>
            </button>
            {displayedConvs.length > 1 && (
              <div className="lc-speech-nav" role="group" aria-label="Spotlight conversation navigation">
                <button
                  type="button"
                  aria-label="Previous conversation"
                  onClick={() => {
                    const curIdx = activeDockConv
                      ? displayedConvs.findIndex(c => c.id === activeDockConv.id)
                      : autoConvIndex;
                    const baseIdx = curIdx >= 0 ? curIdx : 0;
                    const prevIdx = (baseIdx - 1 + displayedConvs.length) % displayedConvs.length;
                    setAutoConvIndex(prevIdx);
                    onSpotlightConv(displayedConvs[prevIdx]?.id ?? null);
                  }}
                >
                  ‹
                </button>
                <button
                  type="button"
                  aria-label="Pause auto-rotation"
                  aria-pressed={rotationPaused}
                  onClick={() => {
                    setRotationPaused(v => {
                      const nextPaused = !v;
                      if (!nextPaused) {
                        const curIdx = activeDockConv
                          ? displayedConvs.findIndex(c => c.id === activeDockConv.id)
                          : autoConvIndex;
                        if (curIdx >= 0) setAutoConvIndex(curIdx);
                        onSpotlightConv(null);
                      }
                      return nextPaused;
                    });
                  }}
                >
                  {rotationPaused ? "▶" : "❚❚"}
                </button>
                <button
                  type="button"
                  aria-label="Next conversation"
                  onClick={() => {
                    const curIdx = activeDockConv
                      ? displayedConvs.findIndex(c => c.id === activeDockConv.id)
                      : autoConvIndex;
                    const baseIdx = curIdx >= 0 ? curIdx : 0;
                    const nextIdx = (baseIdx + 1) % displayedConvs.length;
                    setAutoConvIndex(nextIdx);
                    onSpotlightConv(displayedConvs[nextIdx]?.id ?? null);
                  }}
                >
                  ›
                </button>
              </div>
            )}
            <button type="button" className="lc-chip-btn" aria-label="Hide quotes bar" onClick={() => setShowDock(false)}>×</button>
          </div>
        </div>
      )}

      {/* Compact Single-Line Legend Footer */}
      <footer className="lc-map-caption">
        <div className="lc-legend" role="group" aria-label="Model tier legend">
          <span className="lc-legend-item">
            <span className="lc-swatch lc-swatch--circle" style={{ background: tierColor("local", theme) }} aria-hidden="true" />
            {localLabel}
          </span>
          <span className="lc-legend-item">
            <span className="lc-swatch lc-swatch--circle" style={{ background: tierColor("flash", theme) }} aria-hidden="true" />
            {flashLabel}
          </span>
          <span className="lc-legend-item">
            <span className="lc-swatch lc-swatch--circle" style={{ background: tierColor("premium", theme) }} aria-hidden="true" />
            {premiumLabel}
          </span>
        </div>
        <span>Drag or Arrow keys to pan · Scroll to zoom · Click a citizen or building</span>
      </footer>
    </section>
  );
}
