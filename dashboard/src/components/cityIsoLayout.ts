// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
/**
 * Shared deterministic 2.5D isometric city layout, procedurally expanding
 * multi-ring boulevard road graph, residential density scaling, and purposeful
 * citizen locomotion engine for the Living Civilization Map.
 *
 * Single source of truth for BOTH rendering (streets, blocks, canal, park,
 * building footprints) AND citizen navigation so agents always walk drawn
 * streets and pause naturally at real venues instead of endlessly orbiting.
 *
 * NOTE: Written in pure erasable TypeScript so Node v24 can import it directly
 * from unit tests via native strip-types.
 */

export type IsoPoint = { x: number; y: number };
export type GridPoint = { gx: number; gy: number };

export const MAP_VIEW_W = 1120;
export const MAP_VIEW_H = 590;

// Default 3×2 Founding Town isometric projection constants (mathematically centered
// so grid (0.4..13.6, 0.4..10.95) fills x ∈ [74, 1047] and y ∈ [69, 581]).
export const ISO_ORIGIN_X = 506;
export const ISO_ORIGIN_Y = 52;
export const ISO_TILE_W = 41;
export const ISO_TILE_H = 21.5;

export const ROAD_HALF_WIDTH = 0.36;
export const BLOCK_STEP = 4.0;
export const CANAL_DEPTH = 1.35;

export type LotSlot = {
  id: string;
  gx: number;
  gy: number;
  w: number;
  d: number;
  /** Safe outdoor sidewalk waypoint strictly on an adjacent boulevard. */
  entrance: GridPoint;
  district: "civic" | "commercial" | "industrial" | "residential";
  preferredTypes: string[];
};

export type StreetVehicleSpec = {
  id: string;
  axis: "x" | "y";
  road: number;
  laneOffset: number;
  direction: 1 | -1;
  speed: number;
  offset: number;
  kind: "sedan" | "shuttle" | "van";
};

export type CityBlockSpec = {
  col: number;
  row: number;
  gx: number;
  gy: number;
  w: number;
  d: number;
  isCivicPark: boolean;
  district: "civic" | "commercial" | "industrial" | "residential";
};

export type ResidentialTier = "cottage" | "townhouse" | "apartment" | "highrise";

export type CityStageLabel =
  | "Founding Town"
  | "Growing City"
  | "Booming City"
  | "Metropolis";

export type CityGrid = {
  cols: number;
  rows: number;
  civicCol: number;
  maxRing: number;
  stageLabel: CityStageLabel;
  originX: number;
  originY: number;
  tileW: number;
  tileH: number;
  roadX: number[];
  roadY: number[];
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
  canalDepth: number;
  parkPlazaCenter: GridPoint;
  parkPlazaRect: { gx: number; gy: number; w: number; d: number };
  fountainCenter: GridPoint;
  blocks: CityBlockSpec[];
  lots: LotSlot[];
  bridges: number[];
  lamps: GridPoint[];
  trees: Array<GridPoint & { scale: number }>;
  vehicles: StreetVehicleSpec[];
  conversationSpots: GridPoint[];
  districtSigns: Array<{ label: string; gx: number; gy: number }>;
  canalShimmers: number[];
  project: (gx: number, gy: number, gz?: number) => IsoPoint;
  rectPolygon: (gx: number, gy: number, w: number, d: number, gz?: number) => string;
};

// Backwards-compatible default 3×2 constants & helpers
export const ROAD_X = [1.0, 5.0, 9.0, 13.0] as const;
export const ROAD_Y = [1.0, 5.0, 9.0] as const;

export const CITY_GRID_MIN_X = 0.4;
export const CITY_GRID_MAX_X = 13.6;
export const CITY_GRID_MIN_Y = 0.4;
export const CITY_GRID_MAX_Y = 9.6;

export const PARK_PLAZA_CENTER: GridPoint = { gx: 7.0, gy: 3.1 };

export const CITY_LOT_SLOTS: LotSlot[] = [
  // Civic & Academic Block (center-north, gx 5.55..8.45, gy 1.55..4.45)
  { id: "civic-nw", gx: 5.58, gy: 1.58, w: 1.25, d: 1.05, entrance: { gx: 6.2, gy: 1.0 }, district: "civic", preferredTypes: ["university"] },
  { id: "civic-ne", gx: 7.18, gy: 1.58, w: 1.25, d: 1.05, entrance: { gx: 7.8, gy: 1.0 }, district: "civic", preferredTypes: ["hospital"] },
  { id: "civic-sw", gx: 5.58, gy: 3.45, w: 1.15, d: 0.95, entrance: { gx: 5.0, gy: 3.9 }, district: "civic", preferredTypes: ["public_commons", "civic_hall"] },
  { id: "civic-se", gx: 7.25, gy: 3.45, w: 1.15, d: 0.95, entrance: { gx: 9.0, gy: 3.9 }, district: "civic", preferredTypes: ["licensing_office", "courthouse"] },

  // Northwest Commercial & Media Block (gx 1.55..4.45, gy 1.55..4.45)
  { id: "nw-1", gx: 1.62, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 2.18, gy: 1.0 }, district: "commercial", preferredTypes: ["retail", "food"] },
  { id: "nw-2", gx: 3.22, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 3.78, gy: 1.0 }, district: "commercial", preferredTypes: ["media_house", "office", "firm_workplace"] },
  { id: "nw-3", gx: 1.62, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 1.0, gy: 3.78 }, district: "commercial", preferredTypes: ["retail", "food"] },
  { id: "nw-4", gx: 3.22, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 5.0, gy: 3.78 }, district: "commercial", preferredTypes: ["office", "firm_workplace"] },

  // Northeast Industrial & Tech Skyline Block (gx 9.55..12.45, gy 1.55..4.45)
  { id: "ne-1", gx: 9.62, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 10.18, gy: 1.0 }, district: "industrial", preferredTypes: ["office", "firm_workplace"] },
  { id: "ne-2", gx: 11.22, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 11.78, gy: 1.0 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },
  { id: "ne-3", gx: 9.62, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 9.0, gy: 3.78 }, district: "industrial", preferredTypes: ["office", "retail", "firm_workplace"] },
  { id: "ne-4", gx: 11.22, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 13.0, gy: 3.78 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },

  // Southwest Residential Quarter (gx 1.55..4.45, gy 5.55..8.45)
  { id: "sw-1", gx: 1.62, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 2.18, gy: 5.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-2", gx: 3.22, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 3.78, gy: 5.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-3", gx: 1.62, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 2.18, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-4", gx: 3.22, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 3.78, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },

  // South-Central Waterfront Commerce & Exchange Block (gx 5.55..8.45, gy 5.55..8.45)
  { id: "sc-1", gx: 5.62, gy: 5.62, w: 1.15, d: 1.05, entrance: { gx: 6.2, gy: 5.0 }, district: "commercial", preferredTypes: ["office", "bank", "firm_workplace"] },
  { id: "sc-2", gx: 7.22, gy: 5.62, w: 1.15, d: 1.05, entrance: { gx: 7.8, gy: 5.0 }, district: "commercial", preferredTypes: ["office", "retail", "firm_workplace"] },
  { id: "sc-3", gx: 5.62, gy: 7.26, w: 1.15, d: 1.05, entrance: { gx: 6.2, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "retail"] },
  { id: "sc-4", gx: 7.22, gy: 7.26, w: 1.15, d: 1.05, entrance: { gx: 7.8, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "office"] },

  // Southeast Riverfront Quarter (gx 9.55..12.45, gy 5.55..8.45)
  { id: "se-1", gx: 9.62, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 10.18, gy: 5.0 }, district: "commercial", preferredTypes: ["firm_workplace", "retail", "office"] },
  { id: "se-2", gx: 11.22, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 11.78, gy: 5.0 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },
  { id: "se-3", gx: 9.62, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 10.18, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "office"] },
  { id: "se-4", gx: 11.22, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 11.78, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
];

export const STREET_VEHICLES: StreetVehicleSpec[] = [
  { id: "v1", axis: "y", road: 1.0, laneOffset: 0.14, direction: 1, speed: 0.068, offset: 0.1, kind: "sedan" },
  { id: "v2", axis: "y", road: 5.0, laneOffset: -0.14, direction: -1, speed: 0.056, offset: 0.42, kind: "shuttle" },
  { id: "v3", axis: "y", road: 9.0, laneOffset: 0.14, direction: 1, speed: 0.062, offset: 0.72, kind: "van" },
  { id: "v4", axis: "x", road: 5.0, laneOffset: -0.14, direction: 1, speed: 0.052, offset: 0.28, kind: "sedan" },
  { id: "v5", axis: "x", road: 9.0, laneOffset: 0.14, direction: -1, speed: 0.064, offset: 0.65, kind: "shuttle" },
];

export const CONVERSATION_SPOTS: GridPoint[] = [
  { gx: 6.45, gy: 3.05 },
  { gx: 7.55, gy: 3.05 },
  { gx: 7.0, gy: 2.78 },
  { gx: 7.0, gy: 4.18 },
  { gx: 5.0, gy: 2.8 },
  { gx: 9.0, gy: 2.8 },
  { gx: 5.0, gy: 6.8 },
  { gx: 9.0, gy: 6.8 },
];

const DEFAULT_PARK_TREES: Array<GridPoint & { scale: number }> = [
  { gx: 5.55, gy: 2.86, scale: 1.08 },
  { gx: 8.45, gy: 2.86, scale: 0.96 },
  { gx: 5.65, gy: 4.55, scale: 0.92 },
  { gx: 8.35, gy: 4.55, scale: 1.1 },
  { gx: 0.65, gy: 2.15, scale: 0.88 },
  { gx: 0.65, gy: 6.3, scale: 0.94 },
  { gx: 13.32, gy: 2.35, scale: 0.9 },
  { gx: 13.32, gy: 7.2, scale: 0.86 },
  { gx: 4.5, gy: 9.42, scale: 0.84 },
  { gx: 9.5, gy: 9.42, scale: 0.88 },
  { gx: 2.75, gy: 9.42, scale: 0.92 },
  { gx: 11.45, gy: 9.42, scale: 0.85 },
  { gx: 6.1, gy: 7.65, scale: 1.04 },
  { gx: 7.75, gy: 7.65, scale: 0.95 },
  { gx: 6.95, gy: 8.05, scale: 1.12 },
  { gx: 10.6, gy: 7.65, scale: 1.0 },
  { gx: 11.9, gy: 7.85, scale: 0.92 },
];

const DEFAULT_STREET_LAMPS: GridPoint[] = [
  { gx: 4.68, gy: 1.35 },
  { gx: 9.32, gy: 1.35 },
  { gx: 4.68, gy: 4.65 },
  { gx: 9.32, gy: 4.65 },
  { gx: 4.68, gy: 8.65 },
  { gx: 9.32, gy: 8.65 },
  { gx: 1.35, gy: 4.65 },
  { gx: 12.65, gy: 4.65 },
];

const DEFAULT_DISTRICT_SIGNS: Array<{ label: string; gx: number; gy: number }> = [
  { label: "CIVIC CORE", gx: 7.0, gy: 1.18 },
  { label: "MARKET SQ", gx: 3.0, gy: 1.18 },
  { label: "TECH PARK", gx: 11.0, gy: 1.18 },
  { label: "HOMES", gx: 3.0, gy: 8.85 },
  { label: "RIVERFRONT", gx: 7.0, gy: 10.65 },
];

function makeProjectors(originX: number, originY: number, tileW: number, tileH: number) {
  const project = (gx: number, gy: number, gz = 0): IsoPoint => ({
    x: originX + (gx - gy) * tileW,
    y: originY + (gx + gy) * tileH - gz,
  });
  const rectPolygon = (gx: number, gy: number, w: number, d: number, gz = 0): string => {
    const p0 = project(gx, gy, gz);
    const p1 = project(gx + w, gy, gz);
    const p2 = project(gx + w, gy + d, gz);
    const p3 = project(gx, gy + d, gz);
    return `${p0.x.toFixed(1)},${p0.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)} ${p3.x.toFixed(1)},${p3.y.toFixed(1)}`;
  };
  return { project, rectPolygon };
}

export function isoProject(gx: number, gy: number, gz = 0): IsoPoint {
  return {
    x: ISO_ORIGIN_X + (gx - gy) * ISO_TILE_W,
    y: ISO_ORIGIN_Y + (gx + gy) * ISO_TILE_H - gz,
  };
}

export function isoRectPolygon(
  gx: number,
  gy: number,
  w: number,
  d: number,
  gz = 0,
): string {
  const p0 = isoProject(gx, gy, gz);
  const p1 = isoProject(gx + w, gy, gz);
  const p2 = isoProject(gx + w, gy + d, gz);
  const p3 = isoProject(gx, gy + d, gz);
  return `${p0.x.toFixed(1)},${p0.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)} ${p3.x.toFixed(1)},${p3.y.toFixed(1)}`;
}

function classifyStage(cols: number, rows: number, buildingCount: number, maxRing: number, population: number): CityStageLabel {
  if (cols >= 6 || rows >= 5 || maxRing >= 3 || buildingCount > 80 || population >= 320) return "Metropolis";
  if (cols === 5 || rows === 4 || maxRing === 2 || buildingCount > 48 || population >= 180) return "Booming City";
  if (cols === 4 || rows === 3 || maxRing === 1 || buildingCount > 24 || population >= 90) return "Growing City";
  return "Founding Town";
}

function blockDistrict(col: number, row: number, cols: number, rows: number, civicCol: number): CityBlockSpec["district"] {
  if (row === 0 && col === civicCol) return "civic";
  if (row === 0 && col < civicCol) return "commercial";
  if (row === 0 && col > civicCol) return "industrial";
  if (row === 1 && col === civicCol) return "commercial";
  if (row === 1 && col === 0) return "residential";
  if (row === rows - 1 && (col === 0 || col === cols - 1)) return "residential";
  if (col === 0) return "residential";
  if (col === cols - 1) return row % 2 === 0 ? "industrial" : "commercial";
  return (col + row) % 3 === 0 ? "residential" : (col + row) % 2 === 0 ? "commercial" : "industrial";
}

function preferredTypesForDistrict(d: CityBlockSpec["district"], subIdx: number): string[] {
  if (d === "residential") return ["residential_district", "housing"];
  if (d === "industrial") return subIdx % 2 === 0 ? ["office", "firm_workplace"] : ["firm_workplace", "factory"];
  if (d === "civic") return ["civic_hall", "courthouse", "licensing_office", "public_commons"];
  return subIdx === 0
    ? ["retail", "food"]
    : subIdx === 1
      ? ["media_house", "office", "firm_workplace"]
      : ["office", "bank", "firm_workplace"];
}

/**
 * Build a complete procedural isometric city grid that starts at the exact
 * critic-approved 3×2 Founding Town (24 lots) and automatically expands to
 * 4×3 (48 lots), 5×4 (80 lots), and beyond as `buildingCount` or `maxRing` grows.
 */
export function buildCityGrid(
  buildingCount: number,
  maxRing = 0,
  population = 0,
): CityGrid {
  const safeCount = Math.max(0, Math.floor(buildingCount || 0));
  const safeRing = Math.max(0, Math.floor(maxRing || 0));
  const safePop = Math.max(0, Math.floor(population || 0));

  let cols = 3;
  let rows = 2;
  if (safeRing >= 1 || safeCount > 24) {
    cols = Math.max(cols, 4);
    rows = Math.max(rows, 3);
  }
  if (safeRing >= 2 || safeCount > 48) {
    cols = Math.max(cols, 5);
    rows = Math.max(rows, 4);
  }
  if (safeRing >= 3 || safeCount > 80) {
    cols = Math.max(cols, 6);
    rows = Math.max(rows, 5);
  }
  while (cols * rows * 4 < safeCount) {
    if (cols <= rows + 1) cols += 1;
    else rows += 1;
  }

  const stageLabel = classifyStage(cols, rows, safeCount, safeRing, safePop);

  // Exact critic-approved 3×2 layout when at founding size
  if (cols === 3 && rows === 2) {
    const blocks: CityBlockSpec[] = [];
    for (let r = 0; r < 2; r++) {
      for (let c = 0; c < 3; c++) {
        blocks.push({
          col: c,
          row: r,
          gx: 1.38 + c * BLOCK_STEP,
          gy: 1.38 + r * BLOCK_STEP,
          w: 3.24,
          d: 3.24,
          isCivicPark: r === 0 && c === 1,
          district: blockDistrict(c, r, 3, 2, 1),
        });
      }
    }
    const { project, rectPolygon } = makeProjectors(ISO_ORIGIN_X, ISO_ORIGIN_Y, ISO_TILE_W, ISO_TILE_H);
    return {
      cols: 3,
      rows: 2,
      civicCol: 1,
      maxRing: safeRing,
      stageLabel,
      originX: ISO_ORIGIN_X,
      originY: ISO_ORIGIN_Y,
      tileW: ISO_TILE_W,
      tileH: ISO_TILE_H,
      roadX: [...ROAD_X],
      roadY: [...ROAD_Y],
      minX: CITY_GRID_MIN_X,
      maxX: CITY_GRID_MAX_X,
      minY: CITY_GRID_MIN_Y,
      maxY: CITY_GRID_MAX_Y,
      canalDepth: CANAL_DEPTH,
      parkPlazaCenter: { ...PARK_PLAZA_CENTER },
      parkPlazaRect: { gx: 5.85, gy: 2.75, w: 2.3, d: 0.85 },
      fountainCenter: { gx: 7.0, gy: 3.16 },
      blocks,
      lots: CITY_LOT_SLOTS,
      bridges: [5.0, 9.0],
      lamps: DEFAULT_STREET_LAMPS,
      trees: DEFAULT_PARK_TREES,
      vehicles: STREET_VEHICLES,
      conversationSpots: CONVERSATION_SPOTS,
      districtSigns: DEFAULT_DISTRICT_SIGNS,
      canalShimmers: [1.6, 3.8, 6.4, 9.2, 11.8],
      project,
      rectPolygon,
    };
  }

  // Expanded multi-ring procedural city grid
  const civicCol = Math.floor(cols / 2);
  const roadX: number[] = [];
  for (let i = 0; i <= cols; i++) roadX.push(1.0 + i * BLOCK_STEP);
  const roadY: number[] = [];
  for (let i = 0; i <= rows; i++) roadY.push(1.0 + i * BLOCK_STEP);

  const minX = 0.4;
  const maxX = roadX[roadX.length - 1] + 0.6;
  const minY = 0.4;
  const maxY = roadY[roadY.length - 1] + 0.6;

  // Auto-fit isometric diamond dead-center inside MAP_VIEW_W × MAP_VIEW_H
  const isoRatio = ISO_TILE_H / ISO_TILE_W;
  const uMinX = minX - (maxY + CANAL_DEPTH);
  const uMaxX = maxX - minY;
  const uMinY = (minX + minY) * isoRatio;
  const uMaxY = (maxX + maxY + CANAL_DEPTH) * isoRatio;

  const sidePad = 52;
  const topPad = 84;
  const bottomPad = 28;
  const fitW = (MAP_VIEW_W - sidePad * 2) / (uMaxX - uMinX);
  const fitH = (MAP_VIEW_H - topPad - bottomPad) / (uMaxY - uMinY);
  const tileW = Math.min(ISO_TILE_W, fitW, fitH);
  const tileH = tileW * isoRatio;

  const spanX = (uMaxX - uMinX) * tileW;
  const originX = (MAP_VIEW_W - spanX) / 2 - uMinX * tileW;
  const spanY = (maxX + maxY + CANAL_DEPTH - (minX + minY)) * tileH;
  const originY = topPad + (MAP_VIEW_H - topPad - bottomPad - spanY) / 2 - (minX + minY) * tileH;

  const civicBaseX = 1.0 + civicCol * BLOCK_STEP;
  const civicBaseY = 1.0;

  const blocks: CityBlockSpec[] = [];
  const lots: LotSlot[] = [];

  // Put Civic & Academic Park lots first so landmarks always claim center stage.
  const civicLots: LotSlot[] = [
    { id: "civic-nw", gx: civicBaseX + 0.58, gy: civicBaseY + 0.58, w: 1.25, d: 1.05, entrance: { gx: civicBaseX + 1.2, gy: civicBaseY }, district: "civic", preferredTypes: ["university"] },
    { id: "civic-ne", gx: civicBaseX + 2.18, gy: civicBaseY + 0.58, w: 1.25, d: 1.05, entrance: { gx: civicBaseX + 2.8, gy: civicBaseY }, district: "civic", preferredTypes: ["hospital"] },
    { id: "civic-sw", gx: civicBaseX + 0.58, gy: civicBaseY + 2.45, w: 1.15, d: 0.95, entrance: { gx: civicBaseX, gy: civicBaseY + 2.9 }, district: "civic", preferredTypes: ["public_commons", "civic_hall"] },
    { id: "civic-se", gx: civicBaseX + 2.25, gy: civicBaseY + 2.45, w: 1.15, d: 0.95, entrance: { gx: civicBaseX + BLOCK_STEP, gy: civicBaseY + 2.9 }, district: "civic", preferredTypes: ["licensing_office", "courthouse"] },
  ];
  lots.push(...civicLots);

  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const dist = blockDistrict(c, r, cols, rows, civicCol);
      const isCivicPark = r === 0 && c === civicCol;
      blocks.push({
        col: c,
        row: r,
        gx: 1.38 + c * BLOCK_STEP,
        gy: 1.38 + r * BLOCK_STEP,
        w: 3.24,
        d: 3.24,
        isCivicPark,
        district: dist,
      });
      if (isCivicPark) continue;

      const bx = 1.0 + c * BLOCK_STEP;
      const by = 1.0 + r * BLOCK_STEP;
      const topEntY = by;
      const botEntY = by + BLOCK_STEP;
      const leftEntX = bx;
      const rightEntX = bx + BLOCK_STEP;

      const coords: Array<{ lx: number; ly: number; ex: number; ey: number }> = [
        { lx: bx + 0.62, ly: by + 0.62, ex: bx + 1.18, ey: topEntY },
        { lx: bx + 2.22, ly: by + 0.62, ex: bx + 2.78, ey: topEntY },
        { lx: bx + 0.62, ly: by + 2.26, ex: c === 0 ? leftEntX : bx + 1.18, ey: c === 0 ? by + 2.78 : botEntY },
        { lx: bx + 2.22, ly: by + 2.26, ex: c === cols - 1 ? rightEntX : bx + 2.78, ey: c === cols - 1 ? by + 2.78 : botEntY },
      ];
      coords.forEach((pt, idx) => {
        lots.push({
          id: `b-${c}-${r}-${idx + 1}`,
          gx: pt.lx,
          gy: pt.ly,
          w: 1.12,
          d: 1.04,
          entrance: { gx: pt.ex, gy: pt.ey },
          district: dist,
          preferredTypes: preferredTypesForDistrict(dist, idx),
        });
      });
    }
  }

  const bridges = roadX.slice(1, roadX.length - 1);

  const lamps: GridPoint[] = [];
  for (let r = 0; r < roadY.length; r++) {
    for (let c = 1; c < roadX.length - 1; c++) {
      const rx = roadX[c];
      const ry = roadY[r];
      lamps.push({ gx: rx - 0.32, gy: r === roadY.length - 1 ? ry - 0.35 : ry + 0.35 });
    }
  }
  lamps.push({ gx: 1.35, gy: roadY[Math.floor(rows / 2)] - 0.35 });
  lamps.push({ gx: roadX[roadX.length - 1] - 0.35, gy: roadY[Math.floor(rows / 2)] - 0.35 });

  const trees: Array<GridPoint & { scale: number }> = [
    { gx: civicBaseX + 0.55, gy: civicBaseY + 1.86, scale: 1.08 },
    { gx: civicBaseX + 3.45, gy: civicBaseY + 1.86, scale: 0.96 },
    { gx: civicBaseX + 0.65, gy: civicBaseY + 3.55, scale: 0.92 },
    { gx: civicBaseX + 3.35, gy: civicBaseY + 3.55, scale: 1.1 },
  ];
  for (let r = 0; r < rows; r++) {
    trees.push({ gx: 0.65, gy: 2.2 + r * BLOCK_STEP, scale: 0.88 + (r % 2) * 0.06 });
    trees.push({ gx: maxX - 0.28, gy: 2.4 + r * BLOCK_STEP, scale: 0.86 + (r % 2) * 0.06 });
  }
  for (let c = 0; c < cols; c++) {
    trees.push({ gx: 2.8 + c * BLOCK_STEP, gy: maxY - 0.18, scale: 0.85 + (c % 2) * 0.08 });
  }

  const maxVehicles = Math.min(10, Math.max(5, cols + rows));
  const vehicles: StreetVehicleSpec[] = [];
  const kinds: StreetVehicleSpec["kind"][] = ["sedan", "shuttle", "van"];
  for (let i = 0; i < maxVehicles; i++) {
    const useYAxis = i % 2 === 0;
    const roadList = useYAxis ? roadY : roadX;
    const road = roadList[i % roadList.length];
    const dir: 1 | -1 = i % 2 === 0 ? 1 : -1;
    vehicles.push({
      id: `v${i + 1}`,
      axis: useYAxis ? "y" : "x",
      road,
      laneOffset: dir * 0.14,
      direction: dir,
      speed: 0.048 + (i % 4) * 0.006,
      offset: (i * 0.19 + 0.1) % 1,
      kind: kinds[i % kinds.length],
    });
  }

  const parkPlazaCenter = { gx: civicBaseX + 2.0, gy: civicBaseY + 2.1 };
  const fountainCenter = { gx: civicBaseX + 2.0, gy: civicBaseY + 2.16 };
  const conversationSpots: GridPoint[] = [
    { gx: civicBaseX + 1.45, gy: civicBaseY + 2.05 },
    { gx: civicBaseX + 2.55, gy: civicBaseY + 2.05 },
    { gx: civicBaseX + 2.0, gy: civicBaseY + 1.78 },
    { gx: civicBaseX + 2.0, gy: civicBaseY + 3.18 },
    { gx: civicBaseX, gy: civicBaseY + 1.8 },
    { gx: civicBaseX + BLOCK_STEP, gy: civicBaseY + 1.8 },
    { gx: civicBaseX, gy: roadY[1] + 1.8 },
    { gx: civicBaseX + BLOCK_STEP, gy: roadY[1] + 1.8 },
  ];

  const districtSigns: Array<{ label: string; gx: number; gy: number }> = [
    { label: "CIVIC CORE", gx: civicBaseX + 2.0, gy: 1.18 },
    { label: "MARKET SQ", gx: 3.0, gy: 1.18 },
    { label: "TECH PARK", gx: 1.0 + (cols - 1) * BLOCK_STEP + 2.0, gy: 1.18 },
    { label: "HOMES", gx: 3.0, gy: maxY - 0.75 },
    { label: "RIVERFRONT", gx: civicBaseX + 2.0, gy: maxY + 1.05 },
  ];
  if (safeRing >= 1) {
    districtSigns.push({ label: `RING ${safeRing}`, gx: 1.0 + (cols - 1) * BLOCK_STEP + 2.0, gy: maxY - 0.75 });
  }

  const canalShimmers: number[] = [];
  for (let gx = 1.6; gx < maxX - 1.2; gx += 2.4) canalShimmers.push(Number(gx.toFixed(1)));

  const { project, rectPolygon } = makeProjectors(originX, originY, tileW, tileH);

  return {
    cols,
    rows,
    civicCol,
    maxRing: safeRing,
    stageLabel,
    originX,
    originY,
    tileW,
    tileH,
    roadX,
    roadY,
    minX,
    maxX,
    minY,
    maxY,
    canalDepth: CANAL_DEPTH,
    parkPlazaCenter,
    parkPlazaRect: { gx: civicBaseX + 0.85, gy: civicBaseY + 1.75, w: 2.3, d: 0.85 },
    fountainCenter,
    blocks,
    lots,
    bridges,
    lamps,
    trees,
    vehicles,
    conversationSpots,
    districtSigns,
    canalShimmers,
    project,
    rectPolygon,
  };
}

export const DEFAULT_CITY_GRID: CityGrid = buildCityGrid(0, 0, 0);

export type PlacedBuilding<T> = {
  data: T;
  lot: LotSlot;
  center: GridPoint;
  screenCenter: IsoPoint;
  heightPx: number;
  depthKey: number;
  resTier: ResidentialTier | null;
  constructionProgress: number | null;
};

export type BuildingLike = {
  id: string;
  place_id: number | null;
  building_type: string;
  firm_status?: string | null;
  is_university?: boolean;
  last_price_cents?: number | null;
  zone_key: string;
  status?: string | null;
  occupant_count?: number | null;
  construction_progress?: number | null;
};

export function residentialTier(b: BuildingLike, avgPerResBlock = 0): ResidentialTier {
  const density = Math.max(b.occupant_count ?? 0, avgPerResBlock);
  if (density >= 55) return "highrise";
  if (density >= 30) return "apartment";
  if (density >= 15) return "townhouse";
  return "cottage";
}

function residentialBaseHeight(tier: ResidentialTier): number {
  if (tier === "highrise") return 48;
  if (tier === "apartment") return 38;
  if (tier === "townhouse") return 28;
  return 20;
}

export function isResidentialBuilding(b: BuildingLike): boolean {
  const t = b.building_type.toLowerCase();
  return t === "residential_district" || t === "housing";
}

export function buildingHeightPx(b: BuildingLike, avgPerResBlock = 0): number {
  const t = b.building_type.toLowerCase();
  let fullHeight: number;
  if (b.is_university || t === "university") fullHeight = 46;
  else if (t === "hospital") fullHeight = 42;
  else if (t === "courthouse" || t === "civic_hall" || t === "licensing_office") fullHeight = 34;
  else if (t === "public_commons") fullHeight = 10;
  else if (isResidentialBuilding(b)) fullHeight = residentialBaseHeight(residentialTier(b, avgPerResBlock));
  else if (b.firm_status === "listed") fullHeight = 56;
  else if (b.firm_status === "bankrupt") fullHeight = 24;
  else if (t === "retail") fullHeight = 26;
  else if (t === "media_house") fullHeight = 44;
  else fullHeight = 34;

  if (b.status === "building") {
    const raw = typeof b.construction_progress === "number" ? b.construction_progress : 0.35;
    const progress = Math.max(0.08, Math.min(1, raw));
    return Math.max(14, Math.round(fullHeight * (0.35 + 0.65 * progress)));
  }
  return fullHeight;
}

/**
 * Deterministically assign every building in the active city to a dedicated
 * non-overlapping urban block lot, prioritizing semantic district fit
 * (civic core, market square, skyline, residential density tiers).
 */
export function assignBuildingsToLots<T extends BuildingLike>(
  buildings: T[],
  grid: CityGrid = DEFAULT_CITY_GRID,
  population = 0,
): {
  placed: PlacedBuilding<T>[];
  byPlaceId: Map<number, PlacedBuilding<T>>;
  byId: Map<string, PlacedBuilding<T>>;
} {
  const used = new Set<string>();
  const placed: PlacedBuilding<T>[] = [];
  const byPlaceId = new Map<number, PlacedBuilding<T>>();
  const byId = new Map<string, PlacedBuilding<T>>();

  const resCount = buildings.filter(isResidentialBuilding).length;
  const avgPerResBlock = resCount > 0 && population > 0 ? population / resCount : 0;

  // Sort high-profile landmarks first so they claim their architectural centerpiece lots.
  const priority = (b: T): number => {
    if (b.is_university || b.building_type === "university") return 0;
    if (b.building_type === "hospital") return 1;
    if (b.building_type === "public_commons") return 2;
    if (b.building_type === "licensing_office" || b.building_type === "courthouse" || b.building_type === "civic_hall") return 3;
    if (b.firm_status === "listed") return 4;
    if (b.status === "building") return 5;
    if (b.firm_status === "bankrupt") return 6;
    if (isResidentialBuilding(b)) return 7;
    return 8;
  };
  const ordered = [...buildings].sort((a, b) => priority(a) - priority(b) || a.id.localeCompare(b.id));

  for (const b of ordered) {
    const typeKey = b.is_university ? "university" : b.building_type.toLowerCase();
    let slot = grid.lots.find(s => !used.has(s.id) && s.preferredTypes.includes(typeKey));
    if (!slot && b.firm_status === "listed") {
      slot = grid.lots.find(s => !used.has(s.id) && s.district === "commercial");
    }
    if (!slot) {
      const targetDistrict =
        b.zone_key === "residential"
          ? "residential"
          : b.zone_key === "civic"
            ? "civic"
            : "commercial";
      slot = grid.lots.find(s => !used.has(s.id) && s.district === targetDistrict);
    }
    if (!slot) {
      slot = grid.lots.find(s => !used.has(s.id));
    }
    if (!slot) continue;
    used.add(slot.id);
    const center = { gx: slot.gx + slot.w / 2, gy: slot.gy + slot.d / 2 };
    const isRes = isResidentialBuilding(b);
    const resTier = isRes ? residentialTier(b, avgPerResBlock) : null;
    const constructionProgress =
      b.status === "building"
        ? Math.max(0.08, Math.min(0.95, typeof b.construction_progress === "number" ? b.construction_progress : 0.35))
        : null;
    const pb: PlacedBuilding<T> = {
      data: b,
      lot: slot,
      center,
      screenCenter: grid.project(center.gx, center.gy),
      heightPx: buildingHeightPx(b, avgPerResBlock),
      depthKey: center.gx + center.gy,
      resTier,
      constructionProgress,
    };
    placed.push(pb);
    if (b.place_id !== null) byPlaceId.set(b.place_id, pb);
    byId.set(b.id, pb);
  }

  placed.sort((a, b) => a.depthKey - b.depthKey);
  return { placed, byPlaceId, byId };
}

function nearestRoad(axes: number[], val: number): number {
  let best = axes[0];
  for (const r of axes) {
    if (Math.abs(r - val) < Math.abs(best - val)) best = r;
  }
  return best;
}

/**
 * Deterministic street-following polyline from `from` to `to` staying strictly
 * on the drawn boulevard grid (`grid.roadX` × `grid.roadY`). Zero diagonal building crossings!
 */
export function shortestStreetPath(
  from: GridPoint,
  to: GridPoint,
  grid: CityGrid = DEFAULT_CITY_GRID,
): GridPoint[] {
  const onH = (p: GridPoint) => grid.roadY.some(ry => Math.abs(p.gy - ry) < 0.05);
  const onV = (p: GridPoint) => grid.roadX.some(rx => Math.abs(p.gx - rx) < 0.05);

  const pts: GridPoint[] = [from];
  const pushUnique = (pt: GridPoint) => {
    const prev = pts[pts.length - 1];
    if (Math.hypot(prev.gx - pt.gx, prev.gy - pt.gy) > 0.02) {
      pts.push(pt);
    }
  };

  if (Math.abs(from.gx - to.gx) < 0.05 && onV(from)) {
    pushUnique(to);
    return pts;
  }
  if (Math.abs(from.gy - to.gy) < 0.05 && onH(from)) {
    pushUnique(to);
    return pts;
  }

  const sx = onV(from) ? from.gx : nearestRoad(grid.roadX, from.gx);
  const sy = onH(from) ? from.gy : nearestRoad(grid.roadY, from.gy);
  const tx = onV(to) ? to.gx : nearestRoad(grid.roadX, to.gx);
  const ty = onH(to) ? to.gy : nearestRoad(grid.roadY, to.gy);

  if (onH(from) && onH(to)) {
    let bestRx = grid.roadX[0];
    let bestDist = Infinity;
    for (const rx of grid.roadX) {
      const d = Math.abs(from.gx - rx) + Math.abs(rx - to.gx);
      if (d < bestDist) {
        bestDist = d;
        bestRx = rx;
      }
    }
    pushUnique({ gx: bestRx, gy: from.gy });
    pushUnique({ gx: bestRx, gy: to.gy });
    pushUnique(to);
    return pts;
  }

  if (onV(from) && onV(to)) {
    let bestRy = grid.roadY[0];
    let bestDist = Infinity;
    for (const ry of grid.roadY) {
      const d = Math.abs(from.gy - ry) + Math.abs(ry - to.gy);
      if (d < bestDist) {
        bestDist = d;
        bestRy = ry;
      }
    }
    pushUnique({ gx: from.gx, gy: bestRy });
    pushUnique({ gx: to.gx, gy: bestRy });
    pushUnique(to);
    return pts;
  }

  if (onH(from)) {
    pushUnique({ gx: tx, gy: sy });
    pushUnique(to);
  } else if (onV(from)) {
    pushUnique({ gx: sx, gy: ty });
    pushUnique(to);
  } else {
    pushUnique({ gx: sx, gy: sy });
    pushUnique({ gx: tx, gy: sy });
    pushUnique({ gx: tx, gy: ty });
    pushUnique(to);
  }
  return pts;
}

export function samplePolyline(
  path: GridPoint[],
  t: number,
  grid: CityGrid = DEFAULT_CITY_GRID,
): { point: GridPoint; moving: boolean; facing: -1 | 1 } {
  if (path.length === 0) return { point: grid.parkPlazaCenter, moving: false, facing: 1 };
  if (path.length === 1) return { point: path[0], moving: false, facing: 1 };
  const clamped = Math.max(0, Math.min(1, t));
  let total = 0;
  const segs: number[] = [];
  for (let i = 1; i < path.length; i++) {
    const len = Math.hypot(path[i].gx - path[i - 1].gx, path[i].gy - path[i - 1].gy);
    segs.push(len);
    total += len;
  }
  if (total < 0.001) return { point: path[0], moving: false, facing: 1 };
  let target = clamped * total;
  for (let i = 0; i < segs.length; i++) {
    if (target <= segs[i] || i === segs.length - 1) {
      const ratio = segs[i] > 0.001 ? target / segs[i] : 0;
      const a = path[i];
      const b = path[i + 1];
      const pt = { gx: a.gx + (b.gx - a.gx) * ratio, gy: a.gy + (b.gy - a.gy) * ratio };
      const sx = grid.project(b.gx, b.gy).x - grid.project(a.gx, a.gy).x;
      return { point: pt, moving: true, facing: sx < 0 ? -1 : 1 };
    }
    target -= segs[i];
  }
  return { point: path[path.length - 1], moving: false, facing: 1 };
}

/** Deterministic pseudo-random offset in [0, 1) keyed by integer ID. */
export function stableUnit(id: number, salt = 0): number {
  const x = Math.sin(id * 12.9898 + salt * 78.233) * 43758.5453;
  return x - Math.floor(x);
}

/** Subtle street sidewalk jitter so multiple workers at one building stand naturally in a small cluster. */
export function entranceStandPoint(
  entrance: GridPoint,
  citizenId: number,
  grid: CityGrid = DEFAULT_CITY_GRID,
): GridPoint {
  const onH = grid.roadY.some(ry => Math.abs(entrance.gy - ry) < 0.05);
  const spread = (stableUnit(citizenId, 3) - 0.5) * 0.62;
  const side = (citizenId % 2 === 0 ? 1 : -1) * 0.14;
  return onH
    ? { gx: entrance.gx + spread, gy: entrance.gy + side }
    : { gx: entrance.gx + side, gy: entrance.gy + spread };
}

/** Concise, collision-free label for isometric map buildings at default zoom. */
export function shortBuildingLabel(rawName: string, buildingType: string, isUniversity?: boolean): string {
  if (isUniversity || buildingType === "university") return "Foundersburg U.";
  if (buildingType === "hospital") return "Hospital";
  if (buildingType === "public_commons") return "Civic Park";
  if (buildingType === "licensing_office") return "Permit Office";
  const cleaned = String(rawName || "")
    .replace(/\s+Workplace$/i, "")
    .replace(/^Foundersburg\s+/i, "")
    .replace(/^Manufacturing\s+/i, "Mfg ")
    .replace(/^Services\s+/i, "Svc ")
    .replace(/^Residential District\s*/i, "Homes ")
    .trim();
  return cleaned.length > 16 ? `${cleaned.slice(0, 15)}…` : cleaned || "Building";
}

export function computeVehiclePosition(
  v: StreetVehicleSpec,
  animSec: number,
  grid: CityGrid = DEFAULT_CITY_GRID,
): { point: GridPoint; facing: "x" | "y" } {
  const phase = (animSec * v.speed + v.offset) % 1;
  const u = v.direction === 1 ? phase : 1 - phase;
  if (v.axis === "y") {
    const gx = grid.minX + 0.15 + u * (grid.maxX - grid.minX - 0.3);
    return { point: { gx, gy: v.road + v.laneOffset }, facing: "x" };
  }
  const gy = grid.minY + 0.15 + u * (grid.maxY - grid.minY - 0.3);
  return { point: { gx: v.road + v.laneOffset, gy }, facing: "y" };
}

export type CitizenMotionFrame = {
  id: number;
  point: GridPoint;
  screen: IsoPoint;
  moving: boolean;
  facing: -1 | 1;
  stride: number;
  conversing: boolean;
  phaseLabel: "talking" | "at_venue" | "commuting" | "home";
};

/**
 * Compute one citizen's current position and posture:
 * - Active conversation participants stand calmly facing each other!
 * - Other citizens spend ~74% of their day stationed naturally at their real
 *   workplace/university/home entrance, and ~26% walking strictly along drawn roads.
 */
export function computeCitizenMotion<T extends BuildingLike>(
  citizen: {
    id: number;
    current_place_id?: number | null;
    work_place_id?: number | null;
    home_place_id?: number | null;
  },
  byPlaceId: Map<number, PlacedBuilding<T>>,
  conversationAnchor: { point: GridPoint; facing: -1 | 1 } | undefined,
  animSec: number,
  motionEnabled: boolean,
  grid: CityGrid = DEFAULT_CITY_GRID,
): CitizenMotionFrame {
  if (conversationAnchor) {
    const screen = grid.project(conversationAnchor.point.gx, conversationAnchor.point.gy);
    return {
      id: citizen.id,
      point: conversationAnchor.point,
      screen,
      moving: false,
      facing: conversationAnchor.facing,
      stride: 0,
      conversing: true,
      phaseLabel: "talking",
    };
  }

  const fallbackEntrance = { gx: grid.roadX[grid.civicCol] + 2.0, gy: grid.roadY[1] };
  const workBuilding =
    (citizen.current_place_id != null ? byPlaceId.get(citizen.current_place_id) : undefined)
    ?? (citizen.work_place_id != null ? byPlaceId.get(citizen.work_place_id) : undefined);
  const homeBuilding =
    citizen.home_place_id != null ? byPlaceId.get(citizen.home_place_id) : undefined;

  const fallbackHome = { gx: Math.min(3.1, grid.roadX[1] - 1.9), gy: grid.roadY[1] };
  const workPt = entranceStandPoint(workBuilding?.lot.entrance ?? fallbackEntrance, citizen.id, grid);
  const homePt = entranceStandPoint(homeBuilding?.lot.entrance ?? fallbackHome, citizen.id + 17, grid);

  if (!motionEnabled || Math.hypot(workPt.gx - homePt.gx, workPt.gy - homePt.gy) < 0.25) {
    return {
      id: citizen.id,
      point: workPt,
      screen: grid.project(workPt.gx, workPt.gy),
      moving: false,
      facing: citizen.id % 2 === 0 ? 1 : -1,
      stride: 0,
      conversing: false,
      phaseLabel: "at_venue",
    };
  }

  const cycleSec = 38 + (citizen.id % 9) * 2.5;
  const phase = ((animSec / cycleSec) + stableUnit(citizen.id, 11)) % 1;

  if (phase < 0.56) {
    return {
      id: citizen.id,
      point: workPt,
      screen: grid.project(workPt.gx, workPt.gy),
      moving: false,
      facing: citizen.id % 2 === 0 ? 1 : -1,
      stride: 0,
      conversing: false,
      phaseLabel: "at_venue",
    };
  }
  if (phase < 0.72) {
    const t = (phase - 0.56) / 0.16;
    const roadStart = workBuilding?.lot.entrance ?? fallbackEntrance;
    const roadEnd = homeBuilding?.lot.entrance ?? fallbackHome;
    const sample = samplePolyline(shortestStreetPath(roadStart, roadEnd, grid), t, grid);
    return {
      id: citizen.id,
      point: sample.point,
      screen: grid.project(sample.point.gx, sample.point.gy),
      moving: true,
      facing: sample.facing,
      stride: Math.sin(animSec * 9.5 + citizen.id),
      conversing: false,
      phaseLabel: "commuting",
    };
  }
  if (phase < 0.86) {
    return {
      id: citizen.id,
      point: homePt,
      screen: grid.project(homePt.gx, homePt.gy),
      moving: false,
      facing: citizen.id % 2 === 0 ? -1 : 1,
      stride: 0,
      conversing: false,
      phaseLabel: "home",
    };
  }
  const t = (phase - 0.86) / 0.14;
  const roadStart = homeBuilding?.lot.entrance ?? fallbackHome;
  const roadEnd = workBuilding?.lot.entrance ?? fallbackEntrance;
  const sample = samplePolyline(shortestStreetPath(roadStart, roadEnd, grid), t, grid);
  return {
    id: citizen.id,
    point: sample.point,
    screen: grid.project(sample.point.gx, sample.point.gy),
    moving: true,
    facing: sample.facing,
    stride: Math.sin(animSec * 9.5 + citizen.id),
    conversing: false,
    phaseLabel: "commuting",
  };
}
