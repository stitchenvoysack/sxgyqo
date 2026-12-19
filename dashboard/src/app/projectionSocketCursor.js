/**
 * Determine whether a projection socket "hello" message should invalidate
 * cached World OS and run-status queries.
 * @param {{
 *   historical: boolean;
 *   recoveringLineage: boolean;
 *   reconnect: boolean;
 *   helloCursor: number;
 *   beforeCursor: number;
 *   previousState?: { runId?: string | null; forkId?: string | null } | null;
 *   message?: { run_id?: string | null; fork_id?: string | null } | null;
 * }} params
 * @returns {boolean}
 */
export function shouldInvalidateOnHello({
  historical,
  recoveringLineage,
  reconnect,
  helloCursor,
  beforeCursor,
  previousState,
  message,
}) {
  if (historical) return false;
  return Boolean(
    recoveringLineage ||
      (reconnect && helloCursor > beforeCursor) ||
      (Boolean(previousState?.runId) && message?.run_id !== previousState?.runId) ||
      (previousState?.forkId !== undefined &&
        previousState.forkId !== (message?.fork_id ?? null)),
  );
}
