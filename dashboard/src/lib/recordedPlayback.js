// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
/** Elapsed presentation time; never a simulation tick or a world command. */
export function playbackElapsed(clock, now) {
  return clock.elapsed + (clock.startedAt === null ? 0 : Math.max(0, now - clock.startedAt) * clock.speed);
}

/** Accumulate with the OLD speed before changing it, so the day cannot jump. */
export function updatePlayback(clock, { playing, speed }, now) {
  return { elapsed: playbackElapsed(clock, now), startedAt: playing ? now : null,
    speed: [0.5, 1, 2, 4].includes(speed) ? speed : 1 };
}

/** Clamp presentation elapsed time into [0, durationMs]. */
export function clampElapsed(elapsed, durationMs) {
  const max = Number.isFinite(durationMs) && durationMs > 0 ? durationMs : 0;
  const val = Number.isFinite(elapsed) ? elapsed : 0;
  return Math.min(max, Math.max(0, val));
}

/** Seek cleanly without changing playing/speed state. */
export function seekPlayback(clock, targetElapsed, durationMs, now) {
  const clamped = clampElapsed(targetElapsed, durationMs);
  return {
    ...clock,
    elapsed: clamped,
    startedAt: clock.startedAt !== null ? now : null,
  };
}

/** Build sorted, normalized scrub markers from recorded tick events. */
export function buildEventMarkers(events, { maxTick = 1, durationMs = 1 } = {}) {
  if (!Array.isArray(events) || events.length === 0) return [];
  const safeMaxTick = Number.isFinite(maxTick) && maxTick > 0 ? maxTick : 1;
  const safeDuration = Number.isFinite(durationMs) && durationMs > 0 ? durationMs : 1;
  const markers = events
    .filter(ev => ev && Number.isFinite(Number(ev.tick)))
    .map(ev => {
      const tick = Number(ev.tick);
      const frac = Math.min(1, Math.max(0, tick / safeMaxTick));
      return {
        id: ev.id ?? `${tick}:${ev.kind ?? "event"}`,
        tick,
        kind: String(ev.kind ?? "event"),
        label: String(ev.label ?? ev.kind ?? `Tick ${tick}`),
        elapsed: Math.round(frac * safeDuration),
      };
    });
  markers.sort((a, b) => a.elapsed - b.elapsed || a.tick - b.tick || String(a.id).localeCompare(String(b.id)));
  return markers;
}

const DAY_SLOT_LABELS = [
  { index: 0, kind: "morning", label: "Morning" },
  { index: 1, kind: "business", label: "Business" },
  { index: 2, kind: "evening", label: "Evening" },
];

/**
 * Derive scrub markers directly from a day's movement-weighted playback legs.
 * Each marker sits strictly inside [0, dayMs - 1] at the leg boundary for that
 * phase so `dayClock()` never wraps Evening back onto Morning of the next cycle.
 */
export function buildDayLegMarkers(plan, tick = 0) {
  const legs = Array.isArray(plan?.legs) ? plan.legs : [];
  const dayMs = Number.isFinite(plan?.dayMs) && plan.dayMs > 0 ? plan.dayMs : 1;
  const maxWithin = Math.max(0, Math.round(dayMs) - 1);
  if (legs.length < 3) {
    return DAY_SLOT_LABELS.map((slot, idx) => ({
      id: `t${tick}-${slot.kind}`,
      tick: idx,
      kind: slot.kind,
      label: slot.label,
      elapsed: Math.min(maxWithin, Math.round((idx / 3) * dayMs)),
    }));
  }
  const markers = [];
  for (const slot of DAY_SLOT_LABELS) {
    const leg = legs[slot.index];
    const prevLeg = legs[(slot.index + 2) % 3];
    let elapsed = null;
    if (leg && leg.ms > 0) {
      elapsed = Math.min(maxWithin, Math.max(0, Math.round(leg.startMs)));
    } else if (prevLeg && prevLeg.ms > 0) {
      elapsed = Math.min(maxWithin, Math.max(0, Math.round(prevLeg.endMs) - 1));
    }
    if (elapsed !== null) {
      markers.push({
        id: `t${tick}-${slot.kind}`,
        tick: slot.index,
        kind: slot.kind,
        label: slot.label,
        elapsed,
      });
    }
  }
  markers.sort((a, b) => a.elapsed - b.elapsed || a.tick - b.tick);
  return markers;
}

/** Jump to the previous or next event marker relative to current elapsed. */
export function stepPlaybackToEvent(clock, markers, direction, durationMs, now) {
  if (!Array.isArray(markers) || markers.length === 0) return clock;
  const current = playbackElapsed(clock, now);
  if (direction >= 0) {
    const next = markers.find(m => m.elapsed > current + 1);
    return next ? seekPlayback(clock, next.elapsed, durationMs, now) : clock;
  }
  let prev = null;
  for (let i = markers.length - 1; i >= 0; i -= 1) {
    if (markers[i].elapsed < current - 1) {
      prev = markers[i];
      break;
    }
  }
  return prev ? seekPlayback(clock, prev.elapsed, durationMs, now) : seekPlayback(clock, 0, durationMs, now);
}
