// free signals: https://194-242-56-10.sslip.io/m/gh
/**
 * Determine whether the currently held world-map frame matches the active live run.
 * @param {{
 *   frame: { run_id?: string | null; tick?: number | string | null } | null | undefined;
 *   runId: string;
 *   liveClock: boolean;
 *   clockData?: { run_id?: string | null; tick?: number | null } | null;
 *   transportRunId?: string | null;
 * }} params
 * @returns {boolean}
 */
export function frameMatchesLiveRun({
  frame,
  runId,
  liveClock,
  clockData,
  transportRunId,
}) {
  return Boolean(
    frame &&
      frame.run_id === runId &&
      (!liveClock || !clockData?.run_id || clockData.run_id === frame.run_id) &&
      (!transportRunId || transportRunId === frame.run_id) &&
      (!liveClock ||
        clockData?.tick === undefined ||
        clockData?.tick === null ||
        (frame.tick !== undefined &&
          frame.tick !== null &&
          Number(frame.tick) <= Number(clockData.tick))),
  );
}
