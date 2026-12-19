// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import test from "node:test";
import assert from "node:assert/strict";
import {
  buildDayLegMarkers,
  buildEventMarkers,
  clampElapsed,
  playbackElapsed,
  seekPlayback,
  stepPlaybackToEvent,
  updatePlayback,
} from "../src/lib/recordedPlayback.js";
import { dayClock, legPlan } from "../src/lib/liveCity.js";

test("play, pause, resume and speed changes preserve a continuous presentation clock", () => {
  let clock = { elapsed: 0, startedAt: null, speed: 1 };
  assert.equal(playbackElapsed(clock, 1000), 0);
  clock = updatePlayback(clock, { playing: true, speed: 1 }, 1000);
  assert.equal(playbackElapsed(clock, 2000), 1000);
  clock = updatePlayback(clock, { playing: true, speed: 4 }, 2000);
  assert.equal(playbackElapsed(clock, 2000), 1000);
  assert.equal(playbackElapsed(clock, 2500), 3000);
  clock = updatePlayback(clock, { playing: false, speed: 0.5 }, 2500);
  assert.equal(playbackElapsed(clock, 9000), 3000);
  clock = updatePlayback(clock, { playing: true, speed: 0.5 }, 9000);
  assert.equal(playbackElapsed(clock, 10000), 3500);
});

test("seekPlayback, buildEventMarkers and stepPlaybackToEvent operate deterministically", () => {
  assert.equal(clampElapsed(-50, 1000), 0);
  assert.equal(clampElapsed(1500, 1000), 1000);
  const clock = { elapsed: 200, startedAt: 5000, speed: 2 };
  const sought = seekPlayback(clock, 800, 1000, 6000);
  assert.equal(sought.elapsed, 800);
  assert.equal(sought.speed, 2);
  assert.equal(sought.startedAt, 6000);

  const markers = buildEventMarkers(
    [{ id: "b", tick: 10, kind: "trade" }, { id: "a", tick: 0, kind: "open" }, { id: "c", tick: 5, kind: "news" }],
    { maxTick: 10, durationMs: 1000 },
  );
  assert.deepEqual(markers.map(m => m.elapsed), [0, 500, 1000]);

  const paused = { elapsed: 0, startedAt: null, speed: 1 };
  const fwd1 = stepPlaybackToEvent(paused, markers, 1, 1000, 1000);
  assert.equal(fwd1.elapsed, 500);
  const fwd2 = stepPlaybackToEvent(fwd1, markers, 1, 1000, 1000);
  assert.equal(fwd2.elapsed, 1000);
  const back1 = stepPlaybackToEvent(fwd2, markers, -1, 1000, 1000);
  assert.equal(back1.elapsed, 500);
  assert.deepEqual(stepPlaybackToEvent(paused, [], 1, 1000, 1000), paused);
});

test("buildDayLegMarkers maps weighted legs without wrapping evening to morning", () => {
  const agents = [
    // movers: leg0 (morning->business)=2, leg1 (business->evening)=1, leg2 (evening->morning)=2 -> total=5
    { anchors: [{ placeId: 1 }, { placeId: 2 }, { placeId: 2 }] },
    { anchors: [{ placeId: 1 }, { placeId: 2 }, { placeId: 3 }] },
  ];
  const plan = legPlan(agents, { dayMs: 90000 });
  const markers = buildDayLegMarkers(plan, 5);
  assert.equal(markers.length, 3);
  assert.deepEqual(markers.map(m => m.kind), ["morning", "business", "evening"]);
  // Weighted boundaries: leg0=2/5 (0..36000), leg1=1/5 (36000..54000), leg2=2/5 (54000..90000).
  assert.deepEqual(markers.map(m => m.elapsed), [0, 36000, 54000]);
  assert.equal(dayClock(markers[0].elapsed, plan).nearIndex, 0);
  assert.equal(dayClock(markers[1].elapsed, plan).nearIndex, 1);
  assert.equal(dayClock(markers[2].elapsed, plan).nearIndex, 2);
  assert.ok(markers[2].elapsed < plan.dayMs);

  // When evening->morning has 0 movers, evening marker still resolves to nearIndex 2 without wrapping.
  const twoLegAgents = [
    { anchors: [{ placeId: 1 }, { placeId: 2 }, { placeId: 1 }] },
  ];
  const twoLegPlan = legPlan(twoLegAgents, { dayMs: 90000 });
  const twoMarkers = buildDayLegMarkers(twoLegPlan, 6);
  const eveningMarker = twoMarkers.find(m => m.kind === "evening");
  assert.ok(eveningMarker);
  assert.ok(eveningMarker.elapsed < twoLegPlan.dayMs);
  assert.equal(dayClock(eveningMarker.elapsed, twoLegPlan).nearIndex, 2);
});
