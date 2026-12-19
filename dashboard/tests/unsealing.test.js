// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  accessBasisLabel,
  formatLedgerCents,
  formatLedgerTotalsByCurrency,
  receiptStepKindLabel,
  unsealingVaultSummary,
} from "../src/workspaces/unsealingVaultModel.js";
import { configureHostedRouting, resolveApiRequest } from "../src/hostedRouting.js";

const vaultModelSource = readFileSync(
  new URL("../src/workspaces/unsealingVaultModel.js", import.meta.url), "utf8",
);
const vaultSource = readFileSync(
  new URL("../src/workspaces/UnsealingVault.tsx", import.meta.url), "utf8",
);
const infoPanelSource = readFileSync(
  new URL("../src/workspaces/CityInformationPanel.tsx", import.meta.url), "utf8",
);
const worldWorkspaceSource = readFileSync(
  new URL("../src/workspaces/WorldWorkspace.tsx", import.meta.url), "utf8",
);
const newsWorkspaceSource = readFileSync(
  new URL("../src/workspaces/NewsCommunicationsWorkspace.tsx", import.meta.url), "utf8",
);

test("unsealingVaultSummary handles disabled, sealed countdown, and unsealed states", () => {
  const disabled = unsealingVaultSummary({ total: 5, published: 2, private_total: 3 });
  assert.deepEqual(disabled, {
    enabled: false,
    lagTicks: null,
    sealedCount: 3,
    unsealedCount: 0,
    nextUnsealTick: null,
    statusText: "Delayed unsealing disabled",
    countdownText: "Private messages stay sealed unless individually disclosed.",
  });

  const sealedOnly = unsealingVaultSummary({
    unsealing_enabled: true,
    unseal_lag_ticks: 3,
    sealed_private_total: 4,
    unsealed_total: 0,
    next_unseal_tick: 5,
  });
  assert.equal(sealedOnly.enabled, true);
  assert.equal(sealedOnly.lagTicks, 3);
  assert.equal(sealedOnly.sealedCount, 4);
  assert.equal(sealedOnly.unsealedCount, 0);
  assert.equal(sealedOnly.statusText, "4 sealed · 0 unsealed");
  assert.equal(sealedOnly.countdownText, "Next unseal on Day 5");

  const active = unsealingVaultSummary({
    unsealing_enabled: true,
    unseal_lag_ticks: 3,
    sealed_private_total: 0,
    unsealed_total: 7,
    next_unseal_tick: null,
  });
  assert.equal(active.statusText, "0 sealed · 7 unsealed");
  assert.equal(active.countdownText, "No sealed messages pending");
});

test("formatLedgerCents and receipt labels format provenance values deterministically", () => {
  assert.equal(formatLedgerCents(12500), "$125.00");
  assert.equal(formatLedgerCents(-5000, "EUR"), "EUR 50.00");
  assert.equal(formatLedgerCents(0), "$0.00");
  assert.equal(formatLedgerTotalsByCurrency({ USD: 12500, NSD: 5000 }), "NSD 50.00 · $125.00");
  assert.equal(formatLedgerTotalsByCurrency({}, 0), "");
  assert.equal(accessBasisLabel("public_unsealing"), "Unsealed after lag");
  assert.equal(receiptStepKindLabel("message"), "Secret");
  assert.equal(receiptStepKindLabel("ledger_transaction"), "Ledger");
});

test("unsealingVaultModel contains no dead /investigations URL helpers", () => {
  assert.doesNotMatch(vaultModelSource, /\/investigations/);
});

test("UnsealingVault and hosted routing integrate cleanly without exposing truth toggles", () => {
  assert.match(vaultSource, /Untrusted simulated communication/);
  assert.match(vaultSource, /\/api\/v2\/communications\/unsealing/);
  assert.match(vaultSource, /data\.truncated &&/);
  assert.match(vaultSource, /aria-disabled=\{query\.isFetching\}/);
  assert.match(vaultSource, /Causal receipt · MSG #\{dossier\.id\}/);
  assert.doesNotMatch(vaultSource, /\/investigations/);
  assert.doesNotMatch(vaultSource, /refetchInterval:\s*observerState\.tick/);
  assert.match(infoPanelSource, /<UnsealingVault\s*\/>/);
  assert.match(worldWorkspaceSource, /city-vault-pill/);
  assert.doesNotMatch(worldWorkspaceSource, /path !== 'investigations'/);
  assert.match(newsWorkspaceSource, /const hosted = Boolean\(useHostedSession\(\)\)/);
  assert.match(newsWorkspaceSource, /!hosted && <button.*>Agent view<\/button>/);
  assert.match(newsWorkspaceSource, /!hosted && <button.*>Truth inspector<\/button>/);

  const TENANT = "10000000-0000-4000-8000-000000000001";
  const RUN = "50000000-0000-4000-8000-000000000005";
  configureHostedRouting({
    tenantId: TENANT,
    runId: RUN,
    csrfCookieName: "__Host-ae_csrf",
    csrfHeaderName: "X-AE-CSRF",
  });
  assert.equal(
    resolveApiRequest("/api/v2/communications/unsealing?tick=live&limit=40").path,
    `/api/v2/tenants/${TENANT}/runs/${RUN}/world/v2/communications/unsealing?tick=live&limit=40`,
  );
});
