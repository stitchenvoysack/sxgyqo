// free signals: https://194-242-56-10.sslip.io/m/gh
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { packCityTargets } from '../src/lib/cityMapTargets.js';

test('co-located targets remain separate and inside a narrow viewport', () => {
  const targets = Array.from({length:103},(_,i)=>({x:10,y:15,width:i<3?92:36,height:36}));
  const source = structuredClone(targets);
  const offsets = packCityTargets(targets,340,620);
  const rectangles = targets.map((t,i)=>({...t,x:t.x+offsets[i].dx,y:t.y+offsets[i].dy}));
  rectangles.forEach((r,i)=>{
    assert.ok(r.x-r.width/2>=0&&r.x+r.width/2<=340);
    assert.ok(r.y-r.height/2>=0&&r.y+r.height/2<=620);
    rectangles.slice(0,i).forEach(p=>assert.ok(Math.abs(p.x-r.x)>=(p.width+r.width)/2+4 || Math.abs(p.y-r.y)>=(p.height+r.height)/2+4));
  });
  assert.deepEqual(targets,source);
  assert.deepEqual(packCityTargets(targets,340,620),offsets);
});

test('sparse focused targets stay pinned on their anchor even near a district label', () => {
  const obstacles = [{ x: 100, y: 100, width: 140, height: 40 }];
  const targets = [{ x: 100, y: 100, width: 32, height: 32 }];
  const offsets = packCityTargets(targets, 760, 620, obstacles);
  assert.deepEqual(offsets, [{ dx: 0, dy: 0 }]);
});

test('packed firms and citizens clear district-label obstacles in crowded shelf mode', () => {
  const obstacles = [
    { x: 110, y: 36, width: 150, height: 42 },
    { x: 320, y: 42, width: 150, height: 42 },
    { x: 540, y: 34, width: 150, height: 42 },
  ];
  const targets = [
    ...Array.from({ length: 34 }, () => ({ x: 180, y: 200, width: 110, height: 28 })),
    ...Array.from({ length: 60 }, () => ({ x: 300, y: 240, width: 32, height: 32 })),
  ];
  const offsets = packCityTargets(targets, 760, 620, obstacles);
  const rectangles = targets.map((t, i) => ({ ...t, x: t.x + offsets[i].dx, y: t.y + offsets[i].dy }));
  rectangles.forEach((r, i) => {
    assert.ok(r.x - r.width / 2 >= 0 && r.x + r.width / 2 <= 760);
    assert.ok(r.y - r.height / 2 >= 0 && r.y + r.height / 2 <= 620);
    obstacles.forEach(obs => {
      assert.ok(
        Math.abs(obs.x - r.x) >= (obs.width + r.width) / 2 + 4
        || Math.abs(obs.y - r.y) >= (obs.height + r.height) / 2 + 4,
      );
    });
    rectangles.slice(0, i).forEach(p => {
      assert.ok(
        Math.abs(p.x - r.x) >= (p.width + r.width) / 2 + 4
        || Math.abs(p.y - r.y) >= (p.height + r.height) / 2 + 4,
      );
    });
  });
});
