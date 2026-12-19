// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
/**
 * Pure formatting and normalization helpers for the AgentsCity Season Broadcast view.
 */

export function normalizeSeasonBroadcast(raw) {
  if (!raw || typeof raw !== "object") return null;
  const data = raw.data && typeof raw.data === "object" && raw.data.season ? raw.data : raw;
  if (!data.season || typeof data.season !== "object") return null;
  return {
    season: data.season,
    macro_weather: data.macro_weather || {},
    dossier: data.dossier || { stories: [], authority_labels: [] },
    press_dispatches: Array.isArray(data.press_dispatches) ? data.press_dispatches : [],
    leaderboard: Array.isArray(data.leaderboard) ? data.leaderboard : [],
    leaderboard_scope: data.leaderboard_scope || "current_full_balance_sheet",
    leaderboard_omitted_reason: data.leaderboard_omitted_reason || null,
    citizen_standings: Array.isArray(data.citizen_standings) ? data.citizen_standings : [],
  };
}

/**
 * @param {{
 *   publicSpectator?: { dossierHtmlPath?: string | null } | null;
 *   routing?: { hosted?: boolean; tenantId?: string | null; runId?: string | null } | null;
 *   tick?: string | number | null;
 *   includeCanonicalHash?: boolean;
 * }} [options]
 */
export function buildDossierHtmlHref({
  publicSpectator = null,
  routing = null,
  tick = "latest",
  includeCanonicalHash = false,
} = {}) {
  const encodedTick = encodeURIComponent(String(tick ?? "latest"));
  const hashParam = includeCanonicalHash ? "&include_canonical_hash=true" : "";
  if (publicSpectator?.dossierHtmlPath) {
    return `${publicSpectator.dossierHtmlPath}?tick=${encodedTick}${hashParam}`;
  }
  if (routing?.hosted && routing.tenantId && routing.runId) {
    return `/api/v2/tenants/${encodeURIComponent(String(routing.tenantId))}/runs/${encodeURIComponent(String(routing.runId))}/season/dossier.html?tick=${encodedTick}${hashParam}`;
  }
  return `/api/v2/season/dossier?format=html&tick=${encodedTick}${hashParam}`;
}

export function formatCents(cents, { signed = false } = {}) {
  const num = Number(cents || 0);
  if (!Number.isFinite(num)) return "$0.00";
  const abs = Math.abs(num) / 100;
  const formatted = abs.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (num < 0) return `-$${formatted}`;
  if (signed && num > 0) return `+$${formatted}`;
  return `$${formatted}`;
}

/**
 * Format integer cents in a specific world currency (USD uses "$", others suffix the ISO/world code).
 * When `currencyCode` is explicitly `null` or `""` (ambiguous/multi-currency), renders a neutral
 * decimal amount without inventing a "$" prefix.
 * @param {number | null | undefined} cents
 * @param {string | null | undefined} [currencyCode]
 * @param {{ signed?: boolean }} [options]
 */
export function formatCurrencyCents(cents, currencyCode = "USD", { signed = false } = {}) {
  const code = currencyCode === undefined
    ? "USD"
    : currencyCode === null
      ? ""
      : String(currencyCode).trim().toUpperCase();
  if (code === "USD") return formatCents(cents, { signed });
  const num = Number(cents || 0);
  const suffix = code ? ` ${code}` : "";
  if (!Number.isFinite(num)) return `0.00${suffix}`;
  const formatted = (Math.abs(num) / 100).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (num < 0) return `-${formatted}${suffix}`;
  if (signed && num > 0) return `+${formatted}${suffix}`;
  return `${formatted}${suffix}`;
}

/**
 * Format scalar macro money supply (major units) without fabricating "$" on multi-currency worlds.
 * @param {number} moneySupply
 * @param {string | null | undefined} [currencyCode]
 * @param {{ multiCurrency?: boolean }} [options]
 */
export function formatMoneySupply(moneySupply, currencyCode = null, { multiCurrency = false } = {}) {
  const ms = Number(moneySupply);
  if (!Number.isFinite(ms)) return "—";
  const scaled = Math.abs(ms) >= 1_000_000
    ? `${(ms / 1_000_000).toFixed(2)}M`
    : ms.toLocaleString("en-US", { maximumFractionDigits: 0 });
  const code = currencyCode ? String(currencyCode).trim().toUpperCase() : "";
  if (code === "USD") return `$${scaled}`;
  if (code) return `${scaled} ${code}`;
  return multiCurrency ? `${scaled} (multi-currency)` : scaled;
}

/**
 * Format per-currency ledger totals without mixing distinct currencies,
 * falling back to `fallbackCents` in `fallbackCurrency` when no breakdown exists.
 * @param {Record<string, number> | null | undefined} totalsByCurrency
 * @param {number | null | undefined} [fallbackCents]
 * @param {string | null | undefined} [fallbackCurrency]
 */
export function formatCurrencyTotals(totalsByCurrency, fallbackCents = 0, fallbackCurrency = "USD") {
  if (totalsByCurrency && typeof totalsByCurrency === "object") {
    const entries = Object.entries(totalsByCurrency)
      .filter(([, value]) => Number.isFinite(Number(value)) && Math.trunc(Number(value)) !== 0)
      .sort(([a], [b]) => a.localeCompare(b));
    if (entries.length > 0) {
      return entries.map(([code, cents]) => formatCurrencyCents(Number(cents), code)).join(" · ");
    }
  }
  return formatCurrencyCents(fallbackCents, fallbackCurrency);
}

export function formatBpsPercent(bps, { signed = false } = {}) {
  const num = Number(bps || 0);
  if (!Number.isFinite(num)) return "0.0%";
  const pct = num / 100;
  const prefix = signed && pct > 0 ? "+" : "";
  return `${prefix}${pct.toFixed(1)}%`;
}

/**
 * Render a bank's reserve ratio, matching OrganizationsWorkspace's zero-deposit handling.
 * @param {{ reserve_ratio_bps?: number | null; deposits_cents?: number | null } | null | undefined} bank
 */
export function formatBankReserveRatio(bank) {
  if (typeof bank?.deposits_cents === "number" && Number.isFinite(bank.deposits_cents) && bank.deposits_cents <= 0) {
    return "No deposits";
  }
  if (typeof bank?.reserve_ratio_bps === "number" && Number.isFinite(bank.reserve_ratio_bps)) {
    return formatBpsPercent(bank.reserve_ratio_bps);
  }
  return "—";
}

export function formatUnsealingCountdown(season) {
  if (!season || typeof season !== "object") {
    return { headline: "Awaiting broadcast", detail: "Connecting to read-only season projection" };
  }
  if (!season.unsealing_enabled) {
    return {
      headline: "Delayed unsealing off",
      detail: "Private backchannels remain permanently sealed to external observers",
    };
  }
  const lag = Number(season.unseal_lag_ticks || 0);
  const sealed = Number(season.sealed_private_total || 0);
  const nextTick = season.next_unseal_tick;
  const ticksUntil = season.ticks_until_next_unseal;
  if (nextTick === null || nextTick === undefined) {
    return {
      headline: sealed > 0 ? `${sealed} sealed in vault` : "Vault clear",
      detail: `${lag}-day disclosure lag active`,
    };
  }
  if (Number(ticksUntil) <= 0) {
    return {
      headline: `Unsealing live · Day ${nextTick}`,
      detail: `${lag}-day disclosure lag · ${sealed} still inside window`,
    };
  }
  const days = Number(ticksUntil);
  return {
    headline: `Unsealing in ${days} ${days === 1 ? "day" : "days"}`,
    detail: `Next batch unlocks Day ${nextTick} (${lag}-day lag · ${sealed} sealed)`,
  };
}

export function bankStressTone(stressLevel) {
  switch (String(stressLevel || "").toLowerCase()) {
    case "failed":
    case "critical":
      return "neg";
    case "strained":
      return "caution";
    default:
      return "pos";
  }
}

export function formatStoryCitations(story) {
  const citations = story?.citations || {};
  const list = [];
  if (citations.message_id !== null && citations.message_id !== undefined) {
    const id = Number(citations.message_id);
    list.push({
      key: `message:${id}`,
      kind: "message",
      id,
      label: `MSG #${id}`,
      href: null,
    });
  }
  for (const rawEventId of (citations.event_ids || []).slice(0, 5)) {
    const id = Number(rawEventId);
    list.push({
      key: `event:${id}`,
      kind: "event",
      id,
      label: `EVT #${id}`,
      href: null,
    });
  }
  for (const rawTxnId of (citations.txn_ids || []).slice(0, 5)) {
    const id = Number(rawTxnId);
    list.push({
      key: `ledger_transaction:${id}`,
      kind: "ledger_transaction",
      id,
      label: `TXN #${id}`,
      href: null,
    });
  }
  return list;
}

export function summarizeMacroWeather(weather) {
  const banks = Array.isArray(weather?.banks) ? weather.banks : [];
  const stressedBanks = banks.filter((b) =>
    ["strained", "critical", "failed"].includes(String(b?.stress_level || "").toLowerCase()),
  );
  const tiers = weather?.compute_tiers;
  const hasTiers = tiers !== null && tiers !== undefined && typeof tiers === "object";
  const local = hasTiers ? Number(tiers.local || 0) : 0;
  const flash = hasTiers ? Number(tiers.flash || 0) : 0;
  const premium = hasTiers ? Number(tiers.premium || 0) : 0;
  const totalTiers = local + flash + premium;
  return {
    bankCount: banks.length,
    stressedBankCount: stressedBanks.length,
    weatherAlert:
      stressedBanks.length > 0
        ? `${stressedBanks.length} bank${stressedBanks.length === 1 ? "" : "s"} under solvency stress`
        : "Banking system within reserve bounds",
    computeMixAvailable: hasTiers,
    computeMix: {
      local,
      flash,
      premium,
      total: totalTiers,
    },
  };
}
