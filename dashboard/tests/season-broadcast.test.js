// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  bankStressTone,
  buildDossierHtmlHref,
  formatBankReserveRatio,
  formatBpsPercent,
  formatCents,
  formatCurrencyCents,
  formatCurrencyTotals,
  formatMoneySupply,
  formatStoryCitations,
  formatUnsealingCountdown,
  normalizeSeasonBroadcast,
  summarizeMacroWeather,
} from "../src/workspaces/seasonBroadcastModel.js";

const viewSource = readFileSync(
  new URL("../src/workspaces/SeasonBroadcastView.tsx", import.meta.url),
  "utf8",
);
const hostedShellSource = readFileSync(
  new URL("../src/components/HostedShell.jsx", import.meta.url),
  "utf8",
);

test("normalizeSeasonBroadcast handles both v2 envelopes and direct payloads", () => {
  const payload = {
    season: { tick: 10, unsealing_enabled: true, unseal_lag_ticks: 3 },
    macro_weather: { banks: [] },
    dossier: { stories: [] },
    leaderboard: [],
  };
  assert.equal(normalizeSeasonBroadcast({ data: payload })?.season.tick, 10);
  assert.equal(normalizeSeasonBroadcast(payload)?.season.tick, 10);
  assert.equal(normalizeSeasonBroadcast(null), null);
});

test("formatUnsealingCountdown distinguishes disabled, sealed countdown, and live unsealing", () => {
  assert.equal(
    formatUnsealingCountdown({ unsealing_enabled: false, sealed_private_total: 4 }).headline,
    "Delayed unsealing off",
  );
  assert.equal(
    formatUnsealingCountdown({
      unsealing_enabled: true,
      unseal_lag_ticks: 3,
      sealed_private_total: 5,
      next_unseal_tick: 8,
      ticks_until_next_unseal: 2,
    }).headline,
    "Unsealing in 2 days",
  );
  assert.equal(
    formatUnsealingCountdown({
      unsealing_enabled: true,
      unseal_lag_ticks: 3,
      sealed_private_total: 1,
      next_unseal_tick: 6,
      ticks_until_next_unseal: 0,
    }).headline,
    "Unsealing live · Day 6",
  );
});

test("seasonBroadcastModel formats currency, bps, stress tones, weather, and citations", () => {
  assert.equal(formatCents(125050), "$1,250.50");
  assert.equal(formatCents(-500, { signed: true }), "-$5.00");
  assert.equal(formatCents(500, { signed: true }), "+$5.00");
  assert.equal(formatCurrencyCents(125050), "$1,250.50");
  assert.equal(formatCurrencyCents(125050, "NSD"), "1,250.50 NSD");
  assert.equal(formatCurrencyCents(-500, "NSD", { signed: true }), "-5.00 NSD");
  assert.equal(formatCurrencyCents(500, "NSD", { signed: true }), "+5.00 NSD");
  assert.equal(formatCurrencyCents(125050, "USD"), "$1,250.50");
  assert.equal(formatCurrencyCents(125050, null), "1,250.50");
  assert.equal(formatCurrencyCents(-500, null, { signed: true }), "-5.00");
  assert.equal(formatCurrencyCents(500, null, { signed: true }), "+5.00");
  assert.equal(formatCurrencyTotals({ NSD: 18338821 }, 18338821, "USD"), "183,388.21 NSD");
  assert.equal(formatCurrencyTotals({ USD: 5000, NSD: 12500 }, 17500, "USD"), "125.00 NSD · $50.00");
  assert.equal(formatCurrencyTotals({}, 0, "NSD"), "0.00 NSD");
  assert.equal(formatCurrencyTotals({}, 0, null), "0.00");
  assert.equal(formatMoneySupply(9149124.52, "NSD"), "9.15M NSD");
  assert.equal(formatMoneySupply(9149124.52, "USD"), "$9.15M");
  assert.equal(formatMoneySupply(9149124.52, null, { multiCurrency: true }), "9.15M (multi-currency)");
  assert.equal(formatMoneySupply(9149124.52, null), "9.15M");
  assert.equal(formatBpsPercent(2850), "28.5%");
  assert.equal(formatBpsPercent(1200, { signed: true }), "+12.0%");
  assert.equal(formatBankReserveRatio({ reserve_ratio_bps: 5717, deposits_cents: 1000 }), "57.2%");
  assert.equal(formatBankReserveRatio({ reserve_ratio_bps: null, deposits_cents: 0 }), "No deposits");
  assert.equal(formatBankReserveRatio({ reserve_ratio_bps: 10000, deposits_cents: 0 }), "No deposits");
  assert.equal(formatBankReserveRatio({ reserve_ratio_bps: null, deposits_cents: 500 }), "—");
  assert.equal(bankStressTone("healthy"), "pos");
  assert.equal(bankStressTone("strained"), "caution");
  assert.equal(bankStressTone("critical"), "neg");

  const weather = summarizeMacroWeather({
    banks: [
      { id: 1, stress_level: "strained" },
      { id: 2, stress_level: "healthy" },
    ],
    compute_tiers: { local: 10, flash: 5, premium: 2 },
  });
  assert.equal(weather.stressedBankCount, 1);
  assert.equal(weather.computeMix.total, 17);

  const cites = formatStoryCitations(
    { citations: { message_id: 7, event_ids: [14], txn_ids: [99] } },
  );
  assert.deepEqual(
    cites.map((c) => c.label),
    ["MSG #7", "EVT #14", "TXN #99"],
  );
  assert.ok(cites.every((c) => c.href === null));
});

test("SeasonBroadcastView and HostedShell preserve cookie-free read-only spectator isolation", () => {
  assert.match(viewSource, /credentials:\s*"omit"/);
  assert.doesNotMatch(viewSource, /truth=true/);
  assert.match(hostedShellSource, /HostedSpectatorLanding/);
  assert.match(hostedShellSource, /config\?\.spectator\?\.enabled/);
});

test("buildDossierHtmlHref routes local, hosted signed-in, and public spectator downloads accurately", () => {
  assert.equal(
    buildDossierHtmlHref({ tick: 7 }),
    "/api/v2/season/dossier?format=html&tick=7",
  );
  assert.equal(
    buildDossierHtmlHref({
      routing: {
        hosted: true,
        tenantId: "11111111-1111-4111-8111-111111111111",
        runId: "22222222-2222-4222-8222-222222222222",
      },
      tick: 7,
    }),
    "/api/v2/tenants/11111111-1111-4111-8111-111111111111/runs/22222222-2222-4222-8222-222222222222/season/dossier.html?tick=7",
  );
  assert.equal(
    buildDossierHtmlHref({
      publicSpectator: { dossierHtmlPath: "/api/v2/public/season/dossier.html" },
      tick: 7,
    }),
    "/api/v2/public/season/dossier.html?tick=7",
  );
  assert.equal(
    buildDossierHtmlHref({ tick: 7, includeCanonicalHash: true }),
    "/api/v2/season/dossier?format=html&tick=7&include_canonical_hash=true",
  );
});
