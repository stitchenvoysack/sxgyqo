// free signals: https://194-242-56-10.sslip.io/m/gh
import test from "node:test";
import assert from "node:assert/strict";

import {
  MAP_VIEW_W,
  MAP_VIEW_H,
  ISO_ORIGIN_X,
  ISO_ORIGIN_Y,
  ISO_TILE_W,
  ISO_TILE_H,
  buildCityGrid,
  assignBuildingsToLots,
  shortestStreetPath,
  residentialTier,
  buildingHeightPx,
} from "../src/components/cityIsoLayout.ts";

function makeBuildings(count, extra = []) {
  const out = [
    { id: "u1", place_id: 1, building_type: "university", is_university: true, zone_key: "civic" },
    { id: "h1", place_id: 2, building_type: "hospital", zone_key: "civic" },
    { id: "p1", place_id: 3, building_type: "public_commons", zone_key: "civic" },
    { id: "c1", place_id: 4, building_type: "licensing_office", zone_key: "civic" },
  ];
  for (let i = out.length; i < count; i++) {
    out.push({
      id: `b${i}`,
      place_id: i + 1,
      building_type: i % 5 === 0 ? "residential_district" : i % 3 === 0 ? "retail" : "firm_workplace",
      zone_key: i % 5 === 0 ? "residential" : "commercial",
    });
  }
  return [...out, ...extra];
}

function rectsOverlap(a, b) {
  return (
    a.gx < b.gx + b.w - 0.001 &&
    a.gx + a.w > b.gx + 0.001 &&
    a.gy < b.gy + b.d - 0.001 &&
    a.gy + a.d > b.gy + 0.001
  );
}

test("default 3x2 Founding Town preserves exact critic-approved projection constants", () => {
  const grid = buildCityGrid(18, 0, 60);
  assert.equal(grid.cols, 3);
  assert.equal(grid.rows, 2);
  assert.equal(grid.lots.length, 24);
  assert.equal(grid.stageLabel, "Founding Town");
  assert.equal(grid.originX, ISO_ORIGIN_X);
  assert.equal(grid.originY, ISO_ORIGIN_Y);
  assert.equal(grid.tileW, ISO_TILE_W);
  assert.equal(grid.tileH, ISO_TILE_H);
});

test("auto-expands cleanly to 4x3 and 5x4+ with zero dropped buildings and zero overlapping lots", () => {
  for (const spec of [
    { count: 32, ring: 0, pop: 120, minCols: 4, minRows: 3, stage: "Growing City" },
    { count: 18, ring: 1, pop: 80, minCols: 4, minRows: 3, stage: "Growing City" },
    { count: 60, ring: 0, pop: 220, minCols: 5, minRows: 4, stage: "Booming City" },
    { count: 18, ring: 2, pop: 150, minCols: 5, minRows: 4, stage: "Booming City" },
    { count: 96, ring: 3, pop: 360, minCols: 6, minRows: 5, stage: "Metropolis" },
  ]) {
    const grid = buildCityGrid(spec.count, spec.ring, spec.pop);
    assert.ok(grid.cols >= spec.minCols, `expected cols >= ${spec.minCols}, got ${grid.cols}`);
    assert.ok(grid.rows >= spec.minRows, `expected rows >= ${spec.minRows}, got ${grid.rows}`);
    assert.equal(grid.stageLabel, spec.stage);

    // Zero overlapping lots
    for (let i = 0; i < grid.lots.length; i++) {
      for (let j = i + 1; j < grid.lots.length; j++) {
        assert.equal(
          rectsOverlap(grid.lots[i], grid.lots[j]),
          false,
          `lots ${grid.lots[i].id} and ${grid.lots[j].id} overlap on ${grid.cols}x${grid.rows}`,
        );
      }
    }

    // Zero dropped buildings & all projected buildings fit inside viewBox
    const buildings = makeBuildings(spec.count);
    const placed = assignBuildingsToLots(buildings, grid, spec.pop);
    assert.equal(placed.placed.length, buildings.length);
    for (const pb of placed.placed) {
      assert.ok(pb.screenCenter.x >= 0 && pb.screenCenter.x <= MAP_VIEW_W, `x out of bounds: ${pb.screenCenter.x}`);
      assert.ok(pb.screenCenter.y >= 0 && pb.screenCenter.y <= MAP_VIEW_H, `y out of bounds: ${pb.screenCenter.y}`);
      const roofY = pb.screenCenter.y - pb.heightPx;
      assert.ok(roofY >= -5 && roofY <= MAP_VIEW_H, `roofY out of bounds: ${roofY}`);
    }
  }
});

test("shortestStreetPath stays strictly on drawn road axes on an expanded 5x4 grid", () => {
  const grid = buildCityGrid(60, 2, 200);
  const lots = grid.lots;
  const pairs = [
    [lots[0].entrance, lots[lots.length - 1].entrance],
    [lots[4].entrance, lots[28].entrance],
    [lots[10].entrance, lots[35].entrance],
  ];
  for (const [from, to] of pairs) {
    const path = shortestStreetPath(from, to, grid);
    assert.ok(path.length >= 2);
    for (let i = 1; i < path.length; i++) {
      const a = path[i - 1];
      const b = path[i];
      const horizontal = Math.abs(a.gy - b.gy) < 0.05 && grid.roadY.some(ry => Math.abs(ry - a.gy) < 0.05);
      const vertical = Math.abs(a.gx - b.gx) < 0.05 && grid.roadX.some(rx => Math.abs(rx - a.gx) < 0.05);
      assert.ok(horizontal || vertical, `off-road segment from (${a.gx},${a.gy}) to (${b.gx},${b.gy})`);
    }
  }
});

test("residential density tiers and heights evolve from cottage to highrise", () => {
  const mk = occ => ({ id: `r-${occ}`, place_id: occ, building_type: "residential_district", zone_key: "residential", occupant_count: occ });
  assert.equal(residentialTier(mk(10)), "cottage");
  assert.equal(buildingHeightPx(mk(10)), 20);
  assert.equal(residentialTier(mk(20)), "townhouse");
  assert.equal(buildingHeightPx(mk(20)), 28);
  assert.equal(residentialTier(mk(40)), "apartment");
  assert.equal(buildingHeightPx(mk(40)), 38);
  assert.equal(residentialTier(mk(65)), "highrise");
  assert.equal(buildingHeightPx(mk(65)), 48);
  // Population average elevates otherwise-empty residential blocks too.
  assert.equal(residentialTier(mk(0), 32), "apartment");
});

test("construction projects scale floor-by-floor height by progress", () => {
  const base = { id: "p1", place_id: null, building_type: "office", zone_key: "commercial", status: "completed" };
  const full = buildingHeightPx(base);
  const early = buildingHeightPx({ ...base, status: "building", construction_progress: 0.1 });
  const mid = buildingHeightPx({ ...base, status: "building", construction_progress: 0.5 });
  const late = buildingHeightPx({ ...base, status: "building", construction_progress: 0.95 });
  assert.ok(early >= 14 && early < mid && mid < late && late <= full, JSON.stringify({ early, mid, late, full }));
});
