// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
// Display-only packing. Canonical map coordinates and evidence stay untouched.
function overlaps(a, b, gap = 4) {
  return Math.abs(a.x - b.x) < (a.width + b.width) / 2 + gap
    && Math.abs(a.y - b.y) < (a.height + b.height) / 2 + gap;
}

function packShelf(ordered, width, height, obstacles) {
  let x = 2;
  let y = 2;
  let rowHeight = 0;
  const shelf = new Array(ordered.length);
  for (const { target, index } of ordered) {
    const w = Math.max(28, target.width);
    const h = Math.max(28, target.height);
    if (w > width - 4) return null;
    while (true) {
      if (x + w > width - 2) {
        if (rowHeight > 0) {
          y += rowHeight + 4;
        } else {
          // Row was completely blocked by obstacles; jump past the shallowest blocker in this band.
          const bandBlockers = obstacles.filter(obs =>
            Math.abs(obs.y - (y + h / 2)) < (obs.height + h) / 2 + 4);
          const nextY = bandBlockers.length
            ? Math.min(...bandBlockers.map(obs => Math.ceil(obs.y + obs.height / 2 + 4)))
            : y + 12;
          y = Math.max(y + 4, nextY);
        }
        x = 2;
        rowHeight = 0;
      }
      if (y + h > height - 2) return null;
      const candidate = { x: x + w / 2, y: y + h / 2, width: w, height: h };
      const blocker = obstacles.find(obs => overlaps(obs, candidate, 4));
      if (!blocker) {
        shelf[index] = { dx: candidate.x - target.x, dy: candidate.y - target.y };
        x += w + 4;
        rowHeight = Math.max(rowHeight, h);
        break;
      }
      const nextX = Math.ceil(blocker.x + blocker.width / 2 + 4);
      x = Math.max(x + 4, nextX);
    }
  }
  return shelf;
}

export function packCityTargets(targets, width, height, obstacles = []) {
  const obstacleBoxes = Array.isArray(obstacles)
    ? obstacles
      .filter(obs => obs && Number.isFinite(obs.x) && Number.isFinite(obs.y)
        && Number(obs.width) > 0 && Number(obs.height) > 0)
      .map(obs => ({ x: obs.x, y: obs.y, width: obs.width, height: obs.height }))
    : [];
  const placed = [];
  const offsets = targets.map(() => ({ dx: 0, dy: 0 }));
  let crowded = false;
  const ordered = targets.map((target, index) => ({ target, index }))
    .sort((a, b) => b.target.width - a.target.width || a.index - b.index);
  ordered.forEach(({ target, index }) => {
    if (crowded) return;
    const w = Math.max(28, target.width);
    const h = Math.max(28, target.height);
    const fits = (x, y) => {
      const box = { x, y, width: w, height: h };
      return placed.every(p => !overlaps(p, box, 4));
    };
    let best = null;
    for (let radius = 0; radius <= Math.min(96, Math.hypot(width, height)) && !best; radius += 12) {
      const steps = radius ? Math.ceil(2 * Math.PI * radius / 12) : 1;
      for (let i = 0; i < steps; i++) {
        const angle = i * 2 * Math.PI / steps;
        const x = Math.max(w / 2 + 2, Math.min(width - w / 2 - 2, target.x + radius * Math.cos(angle)));
        const y = Math.max(h / 2 + 2, Math.min(height - h / 2 - 2, target.y + radius * Math.sin(angle)));
        if (fits(x, y)) { best = { x, y, width: w, height: h }; break; }
      }
    }
    // At extreme density the keyboard explorer remains available. Do not
    // silently drop an object or pretend it moved in the scientific world.
    if (!best) crowded = true;
    best ||= { x: target.x, y: target.y, width: w, height: h };
    placed.push(best);
    offsets[index] = { dx: best.x - target.x, dy: best.y - target.y };
  });
  if (crowded) {
    // A shelf layout avoids fragmentation when a large cohort shares one
    // anchor. Prefer avoiding district-label obstacles when space allows.
    const clearShelf = obstacleBoxes.length
      ? packShelf(ordered, width, height, obstacleBoxes)
      : null;
    if (clearShelf) return clearShelf;
    const plainShelf = packShelf(ordered, width, height, []);
    if (plainShelf) return plainShelf;
  }
  return offsets;
}
