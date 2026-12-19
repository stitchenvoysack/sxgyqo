// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import { useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import type { CausalEdge, CausalNode, StableReference } from "../generated/worldOs";

export type GraphLayoutMode = "dag" | "force" | "circle";

type PositionedNode = { node: CausalNode; x: number; y: number };

const FORCE_ITERATIONS = 120;
const VIEW_W = 480;
const VIEW_H = 380;
const PAD_X = 56;
const PAD_Y = 52;

function key(ref: StableReference): string { return `${ref.kind}:${ref.id}`; }

/* Zoom moves in .2 steps and floats accumulate: four zoom-ins give
   1.7999999999999998, which the readout shows as 180% while the + button stays
   enabled and does nothing. One decimal is the step's own precision, so the
   clamp lands exactly on its bounds. */
export const clampGraphZoom = (value: number) => Math.round(Math.min(1.8, Math.max(.7, value)) * 10) / 10;

/** Deterministic layered DAG layout grouped by tick (monotonic left→right) with barycenter row ordering. */
export function computeDagLayout(nodes: CausalNode[], edges: CausalEdge[]): PositionedNode[] {
  if (nodes.length === 0) return [];
  const ticks = Array.from(new Set(nodes.map(n => n.tick))).sort((a, b) => a - b);
  const layers = new Map<number, CausalNode[]>();
  for (const t of ticks) layers.set(t, []);
  for (const n of nodes) layers.get(n.tick)!.push(n);
  for (const list of layers.values()) list.sort((a, b) => key(a).localeCompare(key(b)));

  const incoming = new Map<string, string[]>();
  const outgoing = new Map<string, string[]>();
  for (const e of edges) {
    const s = key(e.source);
    const t = key(e.target);
    if (!incoming.has(t)) incoming.set(t, []);
    incoming.get(t)!.push(s);
    if (!outgoing.has(s)) outgoing.set(s, []);
    outgoing.get(s)!.push(t);
  }

  // Two deterministic barycenter sweeps to reduce crossings.
  const orderIndex = new Map<string, number>();
  const rebuildIndex = () => {
    for (const t of ticks) {
      layers.get(t)!.forEach((n, i) => orderIndex.set(key(n), i));
    }
  };
  rebuildIndex();
  for (let sweep = 0; sweep < 2; sweep += 1) {
    const seq = sweep % 2 === 0 ? ticks : [...ticks].reverse();
    for (const t of seq) {
      const layer = layers.get(t)!;
      layer.sort((a, b) => {
        const nbrsA = (sweep % 2 === 0 ? incoming.get(key(a)) : outgoing.get(key(a))) ?? [];
        const nbrsB = (sweep % 2 === 0 ? incoming.get(key(b)) : outgoing.get(key(b))) ?? [];
        const avgA = nbrsA.length ? nbrsA.reduce((acc, id) => acc + (orderIndex.get(id) ?? 0), 0) / nbrsA.length : (orderIndex.get(key(a)) ?? 0);
        const avgB = nbrsB.length ? nbrsB.reduce((acc, id) => acc + (orderIndex.get(id) ?? 0), 0) / nbrsB.length : (orderIndex.get(key(b)) ?? 0);
        if (avgA !== avgB) return avgA - avgB;
        return key(a).localeCompare(key(b));
      });
      rebuildIndex();
    }
  }

  const colSpan = Math.max(1, ticks.length - 1);
  const out: PositionedNode[] = [];
  ticks.forEach((t, colIdx) => {
    const layer = layers.get(t)!;
    const x = ticks.length === 1 ? VIEW_W / 2 : PAD_X + ((VIEW_W - PAD_X * 2) * colIdx) / colSpan;
    layer.forEach((node, rowIdx) => {
      const y = layer.length === 1
        ? VIEW_H / 2
        : PAD_Y + ((VIEW_H - PAD_Y * 2) * rowIdx) / Math.max(1, layer.length - 1);
      out.push({ node, x, y });
    });
  });
  return out;
}

/** Deterministic seeded Fruchterman-Reingold force layout (zero Math.random()). */
export function computeForceLayout(nodes: CausalNode[], edges: CausalEdge[]): PositionedNode[] {
  if (nodes.length === 0) return [];
  const sorted = [...nodes].sort((a, b) => key(a).localeCompare(key(b)));
  const n = sorted.length;
  const radius = n < 4 ? 95 : 135;
  const pos = sorted.map((node, idx) => {
    const angle = (Math.PI * 2 * idx) / Math.max(1, n) - Math.PI / 2;
    return { node, x: VIEW_W / 2 + Math.cos(angle) * radius, y: VIEW_H / 2 + Math.sin(angle) * radius };
  });
  const indexByKey = new Map(pos.map((p, i) => [key(p.node), i]));
  const area = (VIEW_W - PAD_X * 2) * (VIEW_H - PAD_Y * 2);
  const k = Math.sqrt(area / Math.max(1, n));
  const maxStep = 18;

  for (let iter = 0; iter < FORCE_ITERATIONS; iter += 1) {
    const dispX = new Float64Array(n);
    const dispY = new Float64Array(n);
    const temp = Math.max(1, maxStep * (1 - iter / FORCE_ITERATIONS));
    for (let i = 0; i < n; i += 1) {
      for (let j = i + 1; j < n; j += 1) {
        const dx = pos[i].x - pos[j].x || 0.01;
        const dy = pos[i].y - pos[j].y || 0.01;
        const dist = Math.max(1, Math.hypot(dx, dy));
        const force = (k * k) / dist;
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        dispX[i] += fx;
        dispY[i] += fy;
        dispX[j] -= fx;
        dispY[j] -= fy;
      }
    }
    for (const e of edges) {
      const i = indexByKey.get(key(e.source));
      const j = indexByKey.get(key(e.target));
      if (i === undefined || j === undefined || i === j) continue;
      const dx = pos[i].x - pos[j].x;
      const dy = pos[i].y - pos[j].y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const force = (dist * dist) / k;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      dispX[i] -= fx;
      dispY[i] -= fy;
      dispX[j] += fx;
      dispY[j] += fy;
    }
    for (let i = 0; i < n; i += 1) {
      const mag = Math.hypot(dispX[i], dispY[i]);
      if (mag > 0) {
        const step = Math.min(mag, temp);
        pos[i].x = Math.min(VIEW_W - PAD_X, Math.max(PAD_X, pos[i].x + (dispX[i] / mag) * step));
        pos[i].y = Math.min(VIEW_H - PAD_Y, Math.max(PAD_Y, pos[i].y + (dispY[i] / mag) * step));
      }
    }
  }
  return pos;
}

export function CausalGraph({
  nodes,
  edges,
  selected,
  onSelect,
  layout = "dag",
  enabledRelations,
  onToggleRelation,
}: {
  nodes: CausalNode[];
  edges: CausalEdge[];
  selected: string | null;
  onSelect: (ref: StableReference) => void;
  layout?: GraphLayoutMode;
  enabledRelations?: ReadonlySet<string>;
  onToggleRelation?: (relation: string) => void;
}) {
  const [zoom, setZoom] = useState(1);
  const [activeLayout, setActiveLayout] = useState<GraphLayoutMode>(layout);
  const [localHidden, setLocalHidden] = useState<Set<string>>(() => new Set());
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const dragRef = useRef<{ x: number; y: number; px: number; py: number } | null>(null);

  const relations = useMemo(
    () => Array.from(new Set(edges.map(e => e.relation))).sort(),
    [edges],
  );
  const visibleEdges = useMemo(() => {
    if (enabledRelations) return edges.filter(e => enabledRelations.has(e.relation));
    if (localHidden.size === 0) return edges;
    return edges.filter(e => !localHidden.has(e.relation));
  }, [edges, enabledRelations, localHidden]);

  const positioned = useMemo(() => {
    if (activeLayout === "dag") return computeDagLayout(nodes, visibleEdges);
    if (activeLayout === "force") return computeForceLayout(nodes, visibleEdges);
    return nodes.map((node, index) => {
      const angle = (Math.PI * 2 * index) / Math.max(1, nodes.length) - Math.PI / 2;
      const radius = nodes.length < 4 ? 105 : 145;
      return { node, x: 240 + Math.cos(angle) * radius, y: 190 + Math.sin(angle) * radius };
    });
  }, [nodes, visibleEdges, activeLayout]);

  const byKey = new Map(positioned.map(item => [key(item.node), item]));
  if (nodes.length > 120 || typeof SVGSVGElement === "undefined") {
    return <div className="world-os-graph-fallback" role="status">
      Graph renderer fallback active. Use the synchronized semantic table for this bounded large state.
    </div>;
  }
  const changeZoom = (value: number) => setZoom(clampGraphZoom(value));
  const toggleRel = (rel: string) => {
    if (onToggleRelation) {
      onToggleRelation(rel);
      return;
    }
    setLocalHidden(prev => {
      const next = new Set(prev);
      if (next.has(rel)) next.delete(rel);
      else next.add(rel);
      return next;
    });
  };
  const onPointerDown = (event: ReactPointerEvent<SVGSVGElement>) => {
    if ((event.target as Element)?.closest?.('[role="button"]')) return;
    dragRef.current = { x: event.clientX, y: event.clientY, px: pan.x, py: pan.y };
  };
  const onPointerMove = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (!dragRef.current) return;
    setPan({
      x: dragRef.current.px + (event.clientX - dragRef.current.x),
      y: dragRef.current.py + (event.clientY - dragRef.current.y),
    });
  };
  const onPointerUp = () => { dragRef.current = null; };

  return <div className="world-os-graph-viewport" style={{ background: "var(--ae-surface-1)", color: "var(--ae-text)", borderColor: "var(--ae-border)" }}>
    <div className="world-os-graph-controls" role="group" aria-label="Causal graph controls">
      <button type="button" onClick={() => changeZoom(zoom - .2)} aria-label="Zoom out" disabled={zoom <= .7}>−</button>
      <output aria-live="polite">{Math.round(zoom * 100)}%</output>
      <button type="button" onClick={() => changeZoom(zoom + .2)} aria-label="Zoom in" disabled={zoom >= 1.8}>+</button>
      <button type="button" onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }); }} aria-label="Reset graph zoom">Reset</button>
      {(["dag", "force", "circle"] as const).map(mode => (
        <button
          key={mode}
          type="button"
          aria-pressed={activeLayout === mode}
          aria-label={`Switch layout to ${mode}`}
          onClick={() => setActiveLayout(mode)}
          style={activeLayout === mode ? { background: "var(--ae-wash-accent)", color: "var(--ae-text-hi)", borderColor: "var(--ae-accent)" } : undefined}
        >
          {mode.toUpperCase()}
        </button>
      ))}
    </div>
    {relations.length > 0 && (
      <div className="world-os-graph-relations" role="group" aria-label="Edge relation filter" style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem", padding: "0.25rem 0.5rem" }}>
        {relations.map(rel => {
          const active = enabledRelations ? enabledRelations.has(rel) : !localHidden.has(rel);
          return <button
            key={rel}
            type="button"
            aria-pressed={active}
            aria-label={`Toggle ${rel} edges`}
            onClick={() => toggleRel(rel)}
            style={{
              fontSize: "0.75rem",
              padding: "0.15rem 0.5rem",
              borderRadius: "999px",
              border: `1px solid ${active ? "var(--ae-accent)" : "var(--ae-border)"}`,
              background: active ? "var(--ae-wash-accent)" : "var(--ae-surface-2)",
              color: active ? "var(--ae-text-hi)" : "var(--ae-text-2)",
            }}
          >
            {rel}
          </button>;
        })}
      </div>
    )}
    <svg
      className="world-os-causal-graph"
      viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
      role="group"
      aria-label="Causal graph"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerLeave={onPointerUp}
      style={{ color: "var(--ae-text)", touchAction: "none" }}
    >
      <defs>
        <marker id="causal-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
          <path d="M0,0 L0,6 L7,3 z" fill="var(--ae-text-2)" />
        </marker>
      </defs>
      <g
        className="world-os-graph-canvas"
        transform={`translate(${240 + pan.x} ${190 + pan.y}) scale(${zoom}) translate(-240 -190)`}
      >
        {visibleEdges.map(edge => {
          const source = byKey.get(key(edge.source));
          const target = byKey.get(key(edge.target));
          if (!source || !target) return null;
          return <g key={edge.id}>
            <line
              x1={source.x} y1={source.y} x2={target.x} y2={target.y}
              stroke="var(--ae-border)" strokeWidth="1.5" markerEnd="url(#causal-arrow)"
            />
            <text
              x={(source.x + target.x) / 2} y={(source.y + target.y) / 2}
              fill="var(--ae-text-2)" fontSize="9" textAnchor="middle"
            >{edge.relation}</text>
          </g>;
        })}
        {positioned.map(({ node, x, y }) => {
          const isSelected = selected === key(node);
          return <g
            key={key(node)}
            role="button"
            tabIndex={0}
            aria-label={`${node.kind} ${node.id} at tick ${node.tick}`}
            className={isSelected ? "selected" : ""}
            transform={`translate(${x} ${y})`}
            onClick={() => onSelect(node)}
            onKeyDown={event => {
              if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelect(node); }
            }}
          >
            <circle
              r="27"
              fill={isSelected ? "var(--ae-wash-accent)" : "var(--ae-surface-2)"}
              stroke={isSelected ? "var(--ae-accent)" : "var(--ae-border)"}
              strokeWidth={isSelected ? "2.5" : "1.5"}
            />
            <text textAnchor="middle" y="-2" fill="var(--ae-text-hi)" fontSize="9">
              {node.kind.replace("action_proposal", "proposal")}
            </text>
            <text textAnchor="middle" y="12" fill="var(--ae-text-2)" fontSize="9">
              {node.id}
            </text>
          </g>;
        })}
      </g>
    </svg>
  </div>;
}
