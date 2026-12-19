// free signals: https://194-242-56-10.sslip.io/m/gh
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { normalizeMarketsWorkspace } from "../src/workspaces/marketsWorkspaceModel.js";
import { normalizeOrganizationsWorkspace } from "../src/workspaces/organizationsWorkspaceModel.js";
import { normalizeSeasonBroadcast } from "../src/workspaces/seasonBroadcastModel.js";

const worldWorkspaceSource = readFileSync(
  new URL("../src/workspaces/WorldWorkspace.tsx", import.meta.url), "utf8",
);
const workspaceShellSource = readFileSync(
  new URL("../src/app/WorkspaceShell.tsx", import.meta.url), "utf8",
);
const worldOSAppSource = readFileSync(
  new URL("../src/app/WorldOSApp.tsx", import.meta.url), "utf8",
);
const cityActivitySource = readFileSync(
  new URL("../src/city/CityActivityPanel.tsx", import.meta.url), "utf8",
);
const urbanDevSource = readFileSync(
  new URL("../src/city/UrbanDevelopment.tsx", import.meta.url), "utf8",
);
const cityViewportSource = readFileSync(
  new URL("../src/city/CityViewport.tsx", import.meta.url), "utf8",
);
const unsealingVaultSource = readFileSync(
  new URL("../src/workspaces/UnsealingVault.tsx", import.meta.url), "utf8",
);
const organizationsSource = readFileSync(
  new URL("../src/workspaces/OrganizationsWorkspace.tsx", import.meta.url), "utf8",
);
const seasonViewSource = readFileSync(
  new URL("../src/workspaces/SeasonBroadcastView.tsx", import.meta.url), "utf8",
);
const seasonModelSource = readFileSync(
  new URL("../src/workspaces/seasonBroadcastModel.js", import.meta.url), "utf8",
);
const unsealingModelSource = readFileSync(
  new URL("../src/workspaces/unsealingVaultModel.js", import.meta.url), "utf8",
);
const commandNavSource = readFileSync(
  new URL("../src/app/commandNavigation.ts", import.meta.url), "utf8",
);
const commonsWorkspaceSource = readFileSync(
  new URL("../src/workspaces/CommonsWorkspace.tsx", import.meta.url), "utf8",
);

test("stale Economy and Evidence pages and all dead /investigations links are removed", () => {
  assert.doesNotMatch(worldWorkspaceSource, /\['economy'/);
  assert.doesNotMatch(worldWorkspaceSource, /\['investigations'/);
  assert.doesNotMatch(worldOSAppSource, /path="economy"/);
  assert.doesNotMatch(worldOSAppSource, /path="investigations"/);
  assert.doesNotMatch(workspaceShellSource, /path:\s*"investigations"/);
  assert.doesNotMatch(workspaceShellSource, /case\s*"investigations"/);
  assert.doesNotMatch(workspaceShellSource, /path:\s*"commons"/);
  assert.doesNotMatch(workspaceShellSource, /path:\s*"experiments"/);
  assert.doesNotMatch(workspaceShellSource, /Evidence search/);
  assert.doesNotMatch(workspaceShellSource, /Public commons/);
  assert.doesNotMatch(workspaceShellSource, /Research & experiments/);
  assert.doesNotMatch(cityActivitySource, /\/investigations/);
  assert.doesNotMatch(urbanDevSource, /\/investigations/);
  assert.doesNotMatch(cityViewportSource, /\/investigations/);
  assert.doesNotMatch(unsealingVaultSource, /\/investigations/);
  assert.doesNotMatch(seasonModelSource, /\/investigations/);
  assert.doesNotMatch(unsealingModelSource, /\/investigations/);
  assert.doesNotMatch(commandNavSource, /\/investigations/);
  assert.doesNotMatch(commonsWorkspaceSource, /\/investigations/);
  assert.match(organizationsSource, /const visibleBanks = filtered\.filter/);
  assert.match(organizationsSource, /onChange=\{event => changeTypeFilter\(event\.target\.value\)\}/);
  assert.match(seasonViewSource, /isHistoricalOmitted/);
  assert.match(seasonViewSource, /formatBankReserveRatio/);
  assert.match(seasonViewSource, /formatCurrencyTotals/);
  assert.doesNotMatch(seasonViewSource, /\bformatCents\(/);

  // Legacy /world schematic page is redirected & consolidated onto /civilization for Living Civ runs
  const livingCivSource = readFileSync(
    new URL("../src/workspaces/LivingCivilizationWorkspace.tsx", import.meta.url), "utf8",
  );
  assert.doesNotMatch(livingCivSource, /Explore 3D/);
  assert.match(worldOSAppSource, /function CityHost\(/);
  assert.match(worldOSAppSource, /path="world" element=\{<CityHost redirectWorld \/>\}/);
  assert.match(workspaceShellSource, /route\.path !== "world"/);
  assert.match(livingCivSource, /searchParams\.get\("agent"\)/);

  // /live-city redirects to /civilization inside WorkspaceShell for Living Civ runs
  assert.match(worldOSAppSource, /function RecordedCityRedirect\(\)[\s\S]*?isLivingCiv[\s\S]*?\/civilization/);
  const shellRouteStart = worldOSAppSource.indexOf("<Route element={<WorkspaceShell />}>");
  const liveCityRouteIdx = worldOSAppSource.indexOf('path="live-city"');
  assert.ok(shellRouteStart >= 0 && liveCityRouteIdx > shellRouteStart);

  // Tools and Command menus are organized into 3 named groups for Living Civ runs
  assert.match(workspaceShellSource, /livingCivToolGroups/);
  assert.match(workspaceShellSource, /"City Overview"/);
  assert.match(workspaceShellSource, /"Economy, Law & Records"/);
  assert.match(workspaceShellSource, /"Research & Operator"/);

  // /people is retired onto Living Civ Biography Drawer (with HouseholdFinances embedded)
  const bioDrawerSource = readFileSync(
    new URL("../src/components/CitizenBiographyDrawer.tsx", import.meta.url), "utf8",
  );
  const opsSource = readFileSync(
    new URL("../src/workspaces/CityOperationsWorkspace.jsx", import.meta.url), "utf8",
  );
  assert.match(bioDrawerSource, /import \{ HouseholdFinances \}/);
  assert.match(bioDrawerSource, /<HouseholdFinances/);
  assert.match(workspaceShellSource, /route\.path !== "world" && route\.path !== "people"/);
  const toolGroupsBlock = workspaceShellSource.match(/const livingCivToolGroups[\s\S]*?\n\];/)?.[0] ?? "";
  assert.ok(toolGroupsBlock.length > 0);
  assert.doesNotMatch(toolGroupsBlock, /"people"/);
  assert.match(workspaceShellSource, /"Spend & diagnostics"/);
  assert.match(worldOSAppSource, /path="people"[^>]*redirectPeople/);
  assert.match(worldOSAppSource, /livingCivPanel="Spend & diagnostics"/);

  // /operations promotes CostPanel and hides/collapses empty Oracle/Calibration panels
  assert.ok(opsSource.indexOf("<CostPanel") < opsSource.indexOf("<OraclePanel"));
  assert.match(opsSource, /hasCalibration\s*&&\s*<CalibrationPanel/);
  assert.match(opsSource, /<details className="city-secondary" open=\{hasOraclePredictions \|\| undefined\}>/);
  assert.match(opsSource, /Ask the Oracle \(no forecasts recorded\)/);
});

test("organization workspace model keeps bank solvency and firm share price while dropping private fields", () => {
  const model = normalizeOrganizationsWorkspace({
    organizations: [
      {
        id: 1,
        type: "bank",
        name: "Founders First Bank",
        status: "open",
        active: true,
        region_name: "Foundersburg",
        currency_code: "NSD",
        reserve_cents: 522213197,
        deposits_cents: 913419695,
        deposit_accounts_count: 190,
        reserve_ratio_bps: 5717,
        reserve_requirement_bps: 1000,
        equity_cents: 134323185,
        loans_count: 10,
        loans_principal_cents: 16150000,
        active_loans_count: 10,
        loans_outstanding_cents: 16150000,
        avg_trust: 0.6005,
        private_owner: "drop-me",
        owner_id: 99,
      },
      {
        id: 2,
        type: "firm",
        name: "Food Co 1",
        status: "listed",
        active: true,
        sector: "food",
        employees: 4,
        balance_cents: 454290,
        last_trade_price_cents: 2100,
        currency_code: "NSD",
      },
    ],
  });

  assert.equal(model.banks.length, 1);
  assert.equal(model.banks[0].deposits_cents, 913419695);
  assert.equal(model.banks[0].reserve_ratio_bps, 5717);
  assert.equal(model.banks[0].active_loans_count, 10);
  assert.equal(model.banks[0].avg_trust, 0.6005);
  assert.equal("private_owner" in model.banks[0], false);
  assert.equal("owner_id" in model.banks[0], false);
  assert.equal(model.firms[0].last_trade_price_cents, 2100);
});

test("markets workspace model preserves firm_name on equity orders", () => {
  const model = normalizeMarketsWorkspace({
    orders: [
      { id: 1, tick: 30, firm_id: 1, firm_name: "Food Co 1", side: "buy", qty: 5, qty_remaining: 5, limit_price_cents: 2100, status: "open" },
    ],
  });
  assert.equal(model.orders[0].firm_name, "Food Co 1");
});

test("MW-61 UI polish: counterfactual studio route, consistent tab casing, and right-aligned table headers", () => {
  const marketsSource = readFileSync(
    new URL("../src/workspaces/MarketsWorkspace.tsx", import.meta.url), "utf8",
  );
  const politicsSource = readFileSync(
    new URL("../src/workspaces/PoliticsLawWorkspace.tsx", import.meta.url), "utf8",
  );
  const livingCivCss = readFileSync(
    new URL("../src/workspaces/living-civilization.css", import.meta.url), "utf8",
  );
  const bioDrawerSource = readFileSync(
    new URL("../src/components/CitizenBiographyDrawer.tsx", import.meta.url), "utf8",
  );

  assert.match(
    worldOSAppSource,
    /path="counterfactual-studio" element=\{<CityHost panel="Counterfactual Studio"><CounterfactualStudioWorkspace \/><\/CityHost>\}/,
  );
  assert.match(marketsSource, /"Orders"[\s\S]*"Trades"[\s\S]*"FX"/);
  assert.match(politicsSource, /"Legislation"[\s\S]*"Lobbying"[\s\S]*"Legal"/);
  assert.match(livingCivCss, /\.lc-table th\.lc-num[\s\S]*?text-align:\s*right;/);
  assert.match(bioDrawerSource, /\{bio\.finances && \(/);
  assert.match(bioDrawerSource, /\{bio\.life_plan !== undefined && \(/);
  assert.match(bioDrawerSource, /\(bio\.portfolio\?\.length \?\? 0\) > 0/);
  assert.match(bioDrawerSource, /bio\.employment\.wage_cents != null/);
});

test("season broadcast normalizer preserves citizen_standings and press_dispatches with safe empty defaults", () => {
  const minimal = normalizeSeasonBroadcast({ season: { tick: 5 } });
  assert.deepEqual(minimal?.citizen_standings, []);
  assert.deepEqual(minimal?.press_dispatches, []);

  const rich = normalizeSeasonBroadcast({
    data: {
      season: { tick: 30, sealed_private_total: 280 },
      citizen_standings: [{ rank: 1, actor_id: 68, display_name: "Xu Cohen", cash_cents: 81696312 }],
      press_dispatches: [{ id: 60, tick: 30, outlet_name: "Commons Dispatch", headline: "Test", summary: "Body" }],
    },
  });
  assert.equal(rich?.citizen_standings.length, 1);
  assert.equal(rich?.citizen_standings[0].display_name, "Xu Cohen");
  assert.equal(rich?.press_dispatches.length, 1);
  assert.equal(rich?.press_dispatches[0].outlet_name, "Commons Dispatch");
});
