// free signals: https://194-242-56-10.sslip.io/m/gh
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { shouldInvalidateOnHello } from "../src/app/projectionSocketCursor.js";
import { frameMatchesLiveRun } from "../src/workspaces/worldWorkspaceLiveFrame.js";

test("frameMatchesLiveRun blocks stale cached frames from a prior run or higher tick on a Tick 0 server", () => {
  assert.equal(
    frameMatchesLiveRun({
      frame: null,
      runId: "run-new",
      liveClock: true,
      clockData: { run_id: "run-new", tick: 0 },
      transportRunId: "run-new",
    }),
    false,
  );

  // Stale tab still pointing at /runs/run-old/world while server booted on run-new at Tick 0
  assert.equal(
    frameMatchesLiveRun({
      frame: { run_id: "run-old", tick: 25 },
      runId: "run-old",
      liveClock: true,
      clockData: { run_id: "run-new", tick: 0 },
      transportRunId: "run-new",
    }),
    false,
  );

  // Clock query has not arrived yet, but projection socket hello already announced run-new
  assert.equal(
    frameMatchesLiveRun({
      frame: { run_id: "run-old", tick: 25 },
      runId: "run-old",
      liveClock: true,
      clockData: undefined,
      transportRunId: "run-new",
    }),
    false,
  );

  // Frame from another run_id than the active route
  assert.equal(
    frameMatchesLiveRun({
      frame: { run_id: "run-old", tick: 25 },
      runId: "run-new",
      liveClock: true,
      clockData: { run_id: "run-new", tick: 0 },
      transportRunId: "run-new",
    }),
    false,
  );

  // Same run_id reused on a fresh Tick 0 server while tab holds cached tick 25
  assert.equal(
    frameMatchesLiveRun({
      frame: { run_id: "run-new", tick: 25 },
      runId: "run-new",
      liveClock: true,
      clockData: { run_id: "run-new", tick: 0 },
      transportRunId: "run-new",
    }),
    false,
  );
});

test("frameMatchesLiveRun allows matching live and historical frames", () => {
  assert.equal(
    frameMatchesLiveRun({
      frame: { run_id: "run-new", tick: 0 },
      runId: "run-new",
      liveClock: true,
      clockData: { run_id: "run-new", tick: 0 },
      transportRunId: "run-new",
    }),
    true,
  );

  // Clock ticked forward before the next snapshot envelope committed
  assert.equal(
    frameMatchesLiveRun({
      frame: { run_id: "run-new", tick: 0 },
      runId: "run-new",
      liveClock: true,
      clockData: { run_id: "run-new", tick: 3 },
      transportRunId: "run-new",
    }),
    true,
  );

  // Live clock status still loading or without tick field
  assert.equal(
    frameMatchesLiveRun({
      frame: { run_id: "run-new", tick: 4 },
      runId: "run-new",
      liveClock: true,
      clockData: { run_id: "run-new" },
      transportRunId: "run-new",
    }),
    true,
  );

  // Historical inspection does not require live clock alignment
  assert.equal(
    frameMatchesLiveRun({
      frame: { run_id: "run-old", tick: 12 },
      runId: "run-old",
      liveClock: false,
      clockData: undefined,
      transportRunId: null,
    }),
    true,
  );
});

test("shouldInvalidateOnHello invalidates when hello changes run_id or fork_id even when event_cursor resets to 0", () => {
  // Server restarted at Tick 0 (event_cursor == 0 <= beforeCursor 42) with a new run_id
  assert.equal(
    shouldInvalidateOnHello({
      historical: false,
      recoveringLineage: false,
      reconnect: true,
      helloCursor: 0,
      beforeCursor: 42,
      previousState: { runId: "run-old", forkId: null },
      message: { type: "hello", run_id: "run-new", fork_id: null, event_cursor: 0 },
    }),
    true,
  );

  // Fork changed even when cursor did not advance past beforeCursor
  assert.equal(
    shouldInvalidateOnHello({
      historical: false,
      recoveringLineage: false,
      reconnect: true,
      helloCursor: 0,
      beforeCursor: 10,
      previousState: { runId: "run-1", forkId: null },
      message: { type: "hello", run_id: "run-1", fork_id: "fork-2", event_cursor: 0 },
    }),
    true,
  );

  assert.equal(
    shouldInvalidateOnHello({
      historical: false,
      recoveringLineage: false,
      reconnect: true,
      helloCursor: 5,
      beforeCursor: 5,
      previousState: { runId: "run-1", forkId: "fork-2" },
      message: { type: "hello", run_id: "run-1", fork_id: null, event_cursor: 5 },
    }),
    true,
  );

  // Normal same-run reconnect with cursor advance or lineage recovery invalidates
  assert.equal(
    shouldInvalidateOnHello({
      historical: false,
      recoveringLineage: false,
      reconnect: true,
      helloCursor: 12,
      beforeCursor: 10,
      previousState: { runId: "run-1", forkId: null },
      message: { type: "hello", run_id: "run-1", fork_id: null, event_cursor: 12 },
    }),
    true,
  );

  assert.equal(
    shouldInvalidateOnHello({
      historical: false,
      recoveringLineage: true,
      reconnect: true,
      helloCursor: 0,
      beforeCursor: 10,
      previousState: { runId: "run-1", forkId: null },
      message: { type: "hello", run_id: "run-1", fork_id: null, event_cursor: 0 },
    }),
    true,
  );

  // Same lineage and non-advancing cursor does not invalidate unnecessarily
  assert.equal(
    shouldInvalidateOnHello({
      historical: false,
      recoveringLineage: false,
      reconnect: true,
      helloCursor: 10,
      beforeCursor: 10,
      previousState: { runId: "run-1", forkId: null },
      message: { type: "hello", run_id: "run-1", fork_id: null, event_cursor: 10 },
    }),
    false,
  );

  // Historical views never invalidate on hello
  assert.equal(
    shouldInvalidateOnHello({
      historical: true,
      recoveringLineage: true,
      reconnect: true,
      helloCursor: 0,
      beforeCursor: 42,
      previousState: { runId: "run-old", forkId: null },
      message: { type: "hello", run_id: "run-new", fork_id: null, event_cursor: 0 },
    }),
    false,
  );
});

test("WorldWorkspace and useProjectionSocket wire the stale-tab guards cleanly", () => {
  const worldSource = readFileSync(
    new URL("../src/workspaces/WorldWorkspace.tsx", import.meta.url),
    "utf8",
  );
  assert.match(worldSource, /import \{ frameMatchesLiveRun \} from '\.\/worldWorkspaceLiveFrame\.js';/);
  assert.match(worldSource, /\/api\/run\/status/);
  assert.match(worldSource, /tick\?:number/);
  assert.match(worldSource, /const liveFrameMatches=frameMatchesLiveRun\(/);
  assert.match(worldSource, /enabled:cityState\.view==='recorded'&&liveFrameMatches/);
  assert.match(worldSource, /'communications-summary',frame\?\.run_id\?\?null,frame\?\.tick\?\?tick/);
  assert.match(worldSource, /enabled:liveFrameMatches,retry:false/);

  const socketSource = readFileSync(
    new URL("../src/app/useProjectionSocket.ts", import.meta.url),
    "utf8",
  );
  assert.match(socketSource, /import \{ shouldInvalidateOnHello \} from "\.\/projectionSocketCursor\.js";/);
  assert.match(
    socketSource,
    /const previousState = cursorState\.current;[\s\S]*if \(message\.type === "hello"\)/,
  );
  assert.match(socketSource, /shouldInvalidateOnHello\(/);
  assert.match(socketSource, /invalidateQueries\(\{ queryKey: \["city-run-status"\] \}\)/);
});
