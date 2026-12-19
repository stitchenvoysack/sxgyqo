// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

test("causal graph zoom steps land exactly on their bounds", async () => {
  const vite = await createServer({
    appType: "custom", logLevel: "silent", server: { middlewareMode: true },
  });
  try {
    const { clampGraphZoom, computeDagLayout, computeForceLayout } = await vite.ssrLoadModule("/src/visualizations/CausalGraph.tsx");

    /* Four .2 steps in floating point give 1.7999999999999998: a readout of
       180% beside a + button that is still enabled and does nothing. */
    let zoom = 1;
    for (let step = 0; step < 4; step += 1) zoom = clampGraphZoom(zoom + .2);
    assert.equal(zoom, 1.8);
    assert.equal(clampGraphZoom(zoom + .2), 1.8);

    let out = 1;
    for (let step = 0; step < 2; step += 1) out = clampGraphZoom(out - .2);
    assert.equal(out, .7);
    assert.equal(clampGraphZoom(out - .2), .7);

    assert.equal(clampGraphZoom(1.2 + .2), 1.4);
    assert.equal(clampGraphZoom(1), 1);

    const nodes = [
      { kind: "event", id: 1, tick: 1 },
      { kind: "memory", id: 2, tick: 2 },
      { kind: "belief", id: 3, tick: 3 },
    ];
    const edges = [
      { id: "e1", source: nodes[0], target: nodes[1], relation: "observed" },
      { id: "e2", source: nodes[1], target: nodes[2], relation: "triggered" },
    ];
    const dag = computeDagLayout(nodes, edges);
    assert.equal(dag.length, 3);
    assert.ok(dag[0].x < dag[1].x && dag[1].x < dag[2].x, "DAG layout must progress monotonically left-to-right by tick");

    const f1 = computeForceLayout(nodes, edges);
    const f2 = computeForceLayout(nodes, edges);
    assert.deepEqual(f1.map(p => [p.x, p.y]), f2.map(p => [p.x, p.y]), "Force layout must be 100% deterministic");
  } finally {
    await vite.close();
  }
});
