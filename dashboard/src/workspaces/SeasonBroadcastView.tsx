import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router";
import { projectionApi } from "../app/api";
import { projectionScopeParams, useObserverViewState } from "../app/observerViewState";
import { apiRouting } from "../hostedRouting.js";
import {
  bankStressTone,
  buildDossierHtmlHref,
  formatBankReserveRatio,
  formatBpsPercent,
  formatCurrencyCents,
  formatCurrencyTotals,
  formatMoneySupply,
  formatStoryCitations,
  formatUnsealingCountdown,
  normalizeSeasonBroadcast,
  summarizeMacroWeather,
} from "./seasonBroadcastModel.js";
import "./season-broadcast.css";

export type PublicSpectatorConfig = {
  broadcastPath: string;
  dossierHtmlPath: string;
  seasonTitle?: string;
};

type BankWeather = {
  id: number;
  name: string;
  status: string;
  currency_code?: string | null;
  reserves_cents: number;
  deposits_cents: number;
  reserve_ratio_bps: number | null;
  stress_level: string;
};

type DossierStory = {
  story_id: string;
  story_kind: string;
  title: string;
  summary: string;
  tick: number;
  impact_score: number;
  authority_labels: string[];
  untrusted_world_data?: boolean;
  message?: {
    message_id: number;
    sender_name: string;
    sender_role: string;
    subject: string;
    body_text: string;
  };
  citations?: {
    message_id: number | null;
    event_ids: number[];
    txn_ids: number[];
  };
  impact?: {
    causal_depth: number;
    edge_count: number;
    ledger_flow_cents: number;
    ledger_totals_by_currency?: Record<string, number>;
  };
};

type LeaderboardRow = {
  rank: number;
  connection_id: string;
  actor_id: number;
  display_name: string;
  preferred_occupation: string;
  alive: boolean;
  survival_days: number;
  final_net_worth_cents: number;
  net_worth_delta_cents: number;
  currency_code?: string | null;
  compute_tier: string;
  compute_spend_cents: number;
  net_cognitive_roi_cents: number;
  cognitive_roi_bps: number;
  attendance_bps: number;
  audit_status: string;
};

type CitizenStandingRow = {
  rank: number;
  actor_id: number;
  display_name: string;
  occupation: string | null;
  alive: boolean;
  survival_days: number;
  cash_cents: number;
  currency_code: string | null;
  compute_tier: string | null;
  audit_status: string;
};

type PressDispatchRow = {
  id: number;
  tick: number;
  outlet_name: string;
  headline: string;
  summary: string;
  tone: number | null;
};

function formatMacroMetrics(
  metrics: Record<string, number> | undefined,
  currencyCode?: string | null,
  { multiCurrency = false }: { multiCurrency?: boolean } = {},
) {
  if (!metrics || typeof metrics !== "object") return [];
  const items: Array<{ key: string; label: string; value: string }> = [];
  if (Number.isFinite(metrics.cpi)) {
    items.push({ key: "cpi", label: "Price Level (CPI)", value: Number(metrics.cpi).toFixed(2) });
  }
  const unemp = Number.isFinite(metrics.unemployment_rate) ? metrics.unemployment_rate : metrics.unemployment;
  if (Number.isFinite(unemp)) {
    const pct = Number(unemp) <= 1 ? Number(unemp) * 100 : Number(unemp);
    items.push({ key: "unemployment", label: "Unemployment", value: `${pct.toFixed(1)}%` });
  }
  if (Number.isFinite(metrics.policy_rate)) {
    items.push({ key: "policy_rate", label: "Policy Rate", value: `${(Number(metrics.policy_rate) / 100).toFixed(2)}%` });
  }
  if (Number.isFinite(metrics.money_supply)) {
    items.push({
      key: "money_supply",
      label: "Money Supply",
      value: formatMoneySupply(metrics.money_supply, currencyCode, { multiCurrency }),
    });
  }
  if (Number.isFinite(metrics.gini)) {
    items.push({ key: "gini", label: "Cash Gini", value: Number(metrics.gini).toFixed(3) });
  }
  return items;
}

async function fetchPublicBroadcast(url: string, signal?: AbortSignal) {
  const response = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    credentials: "omit",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Season broadcast unavailable (HTTP ${response.status})`);
  }
  return response.json();
}

export function SeasonBroadcastView({
  publicSpectator = null,
}: {
  publicSpectator?: PublicSpectatorConfig | null;
} = {}) {
  const params = useParams();
  const runId = publicSpectator ? null : (params.runId || "run");
  const [observerState] = useObserverViewState();
  const [includeCanonicalHash, setIncludeCanonicalHash] = useState(false);

  const query = useQuery({
    queryKey: publicSpectator
      ? ["public-spectator", "season-broadcast", publicSpectator.broadcastPath, includeCanonicalHash]
      : ["world-os", runId, observerState.fork, "season-broadcast", observerState.tick, includeCanonicalHash],
    queryFn: async ({ signal }) => {
      if (publicSpectator) {
        const sep = publicSpectator.broadcastPath.includes("?") ? "&" : "?";
        const url = includeCanonicalHash
          ? `${publicSpectator.broadcastPath}${sep}include_canonical_hash=true`
          : publicSpectator.broadcastPath;
        const raw = await fetchPublicBroadcast(url, signal);
        return normalizeSeasonBroadcast(raw);
      }
      const qs = projectionScopeParams(observerState);
      if (includeCanonicalHash) qs.set("include_canonical_hash", "true");
      const env = await projectionApi<any>(`/api/v2/season/broadcast?${qs}`, signal);
      return normalizeSeasonBroadcast(env);
    },
    retry: false,
    staleTime: 8_000,
    refetchInterval: publicSpectator ? 10_000 : false,
  });

  const data = query.data;
  const season = data?.season;
  const weather = data?.macro_weather;
  const dossier = data?.dossier;
  const leaderboard = (data?.leaderboard || []) as LeaderboardRow[];
  const citizenStandings = (data?.citizen_standings || []) as CitizenStandingRow[];
  const pressDispatches = (data?.press_dispatches || []) as PressDispatchRow[];
  const banks = (weather?.banks || []) as BankWeather[];
  const stories = (dossier?.stories || []) as DossierStory[];
  const volumeByCurrency = (weather?.recent_ledger_volume_by_currency || null) as Record<string, number> | null;
  const worldCurrencies = new Set(
    [
      ...citizenStandings.map((row) => row.currency_code),
      ...leaderboard.map((row) => row.currency_code),
      ...banks.map((bank) => bank.currency_code),
      ...(volumeByCurrency ? Object.keys(volumeByCurrency) : []),
    ]
      .filter(Boolean)
      .map((code) => String(code).toUpperCase()),
  );
  const worldCurrency = worldCurrencies.size === 1 ? [...worldCurrencies][0] : null;
  const multiCurrency = worldCurrencies.size > 1;
  const citizenCurrencies = Array.from(
    new Set(
      citizenStandings
        .map((r) => String(r.currency_code || worldCurrency || "").toUpperCase())
        .filter(Boolean),
    ),
  );
  const multiCurrencyStandings = citizenCurrencies.length > 1;
  const countdown = formatUnsealingCountdown(season);
  const weatherSummary = summarizeMacroWeather(weather);
  const macroMetrics = formatMacroMetrics(weather?.metrics, worldCurrency, { multiCurrency });
  const isHistoricalOmitted = data?.leaderboard_scope === "current_only_omitted";

  const dossierHtmlHref = buildDossierHtmlHref({
    publicSpectator,
    routing: apiRouting(),
    tick: season?.tick ?? observerState.tick,
    includeCanonicalHash,
  });

  return (
    <section
      id="season-broadcast"
      className="season-broadcast"
      aria-label="AgentsCity Season Broadcast"
    >
      <header className="season-broadcast__masthead">
        <div>
          <p className="world-os-kicker">
            {publicSpectator
              ? "Public read-only spectator · Zero-cookie projection"
              : "AgentsCity Season · Read-only Narrative Director"}
          </p>
          <h2 className="season-broadcast__title">
            {publicSpectator?.seasonTitle || season?.title || "AgentsCity Live Season Broadcast"}
          </h2>
          <p className="season-broadcast__lead">
            Verified macro city weather, delayed Unsealing Dossiers ranked by downstream causal and
            ledger impact, and live external-agent standings. Strictly read-only — zero writes to
            canonical simulation state and zero private-message leakage prior to unseal lag.
          </p>
        </div>
        <div className="season-broadcast__actions">
          {season && (
            <>
              <span className="season-broadcast__pill">Day {season.tick}</span>
              <span
                className={`season-broadcast__pill season-broadcast__pill--${season.ledger_reconciled ? "pos" : "neg"}`}
              >
                {season.ledger_reconciled ? "Ledger Verified" : "Ledger Drift"}
              </span>
              {season.canonical_hash && (
                <span className="season-broadcast__pill" title={season.canonical_hash}>
                  SHA {String(season.canonical_hash).slice(0, 12)}
                </span>
              )}
            </>
          )}
          <button
            type="button"
            className="season-broadcast__button"
            aria-pressed={includeCanonicalHash}
            onClick={() => setIncludeCanonicalHash((v) => !v)}
          >
            {includeCanonicalHash ? "SHA Included ✓" : "Verify SHA"}
          </button>
          <a
            className="season-broadcast__button"
            href={dossierHtmlHref}
            target="_blank"
            rel="noopener noreferrer"
          >
            Open HTML Dossier ↗
          </a>
          <button
            type="button"
            className="season-broadcast__button"
            aria-disabled={query.isFetching}
            onClick={() => {
              if (!query.isFetching) void query.refetch();
            }}
          >
            {query.isFetching ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </header>

      {query.isPending && (
        <p role="status" className="season-broadcast__notice">
          Loading read-only AgentsCity season broadcast…
        </p>
      )}
      {query.isError && (
        <p role="alert" className="world-os-error">
          {query.error instanceof Error ? query.error.message : "Failed to load season broadcast."}
        </p>
      )}

      {data && season && (
        <>
          <dl className="season-broadcast__countdown" aria-label="Unsealing and season telemetry">
            <div className="season-broadcast__stat season-broadcast__stat--highlight">
              <dt>Unsealing Countdown</dt>
              <dd>{countdown.headline}</dd>
              <p className="season-broadcast__stat-sub">{countdown.detail}</p>
            </div>
            <div className="season-broadcast__stat">
              <dt>Opaque Sealed Pulses</dt>
              <dd>{Number(season.sealed_private_total || 0)}</dd>
              <p className="season-broadcast__stat-sub">
                {Number(season.unsealed_total || 0)} dossiers unsealed to date
              </p>
            </div>
            <div className="season-broadcast__stat">
              <dt>Living Population</dt>
              <dd>{Number(weather?.population_alive || 0)}</dd>
              <p className="season-broadcast__stat-sub">
                {Number(weather?.firms_active || 0)} active firms ·{" "}
                {Number(weather?.firms_bankrupt || 0)} bankrupt
              </p>
            </div>
            <div className="season-broadcast__stat">
              <dt>Day {season.tick} Settled Flow</dt>
              <dd>{formatCurrencyTotals(volumeByCurrency, weather?.recent_ledger_volume_cents || 0, worldCurrency)}</dd>
              <p className="season-broadcast__stat-sub">
                {weatherSummary.computeMixAvailable
                  ? `Compute mix: ${weatherSummary.computeMix.local}L / ${weatherSummary.computeMix.flash}F / ${weatherSummary.computeMix.premium}P`
                  : "Compute mix: current committed tick only"}
              </p>
            </div>
          </dl>

          <section className="season-broadcast__weather" aria-label="Macro City Weather">
            <div className="season-broadcast__section-head">
              <h3>Macro City Weather · Economy &amp; Banking</h3>
              <span
                className={`season-broadcast__pill season-broadcast__pill--${weatherSummary.stressedBankCount > 0 ? "caution" : "pos"}`}
              >
                {weatherSummary.weatherAlert}
              </span>
            </div>
            {macroMetrics.length > 0 && (
              <dl className="season-broadcast__metrics" aria-label="Macro economic indicators">
                {macroMetrics.map((item) => (
                  <div key={item.key} className="season-broadcast__metric-chip">
                    <dt>{item.label}</dt>
                    <dd>{item.value}</dd>
                  </div>
                ))}
              </dl>
            )}
            {banks.length > 0 ? (
              <div className="season-broadcast__banks">
                {banks.map((bank) => {
                  const tone = bankStressTone(bank.stress_level);
                  return (
                    <div
                      key={bank.id}
                      className={`season-broadcast__bank season-broadcast__bank--${tone}`}
                    >
                      <div className="season-broadcast__bank-head">
                        <span>{bank.name}</span>
                        <span className={`season-broadcast__pill season-broadcast__pill--${tone}`}>
                          {bank.stress_level}
                        </span>
                      </div>
                      <span className="season-broadcast__mono">
                        Reserve ratio: {formatBankReserveRatio(bank)} · Status:{" "}
                        {bank.status}
                      </span>
                      <span className="season-broadcast__mono">
                        Reserves {formatCurrencyCents(bank.reserves_cents, bank.currency_code || worldCurrency)} / Deposits{" "}
                        {formatCurrencyCents(bank.deposits_cents, bank.currency_code || worldCurrency)}
                      </span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="season-broadcast__mono">No depository banks registered in this run.</p>
            )}
          </section>

          <div className="season-broadcast__grid">
            <section className="season-broadcast__column" aria-label="Daily Unsealing Dossier">
              <div className="season-broadcast__section-head">
                <h3>Daily Unsealing Dossier</h3>
                <span className="season-broadcast__mono">
                  {stories.length} ranked {stories.length === 1 ? "story" : "stories"} ·{" "}
                  {(dossier?.authority_labels || []).join(", ") || "engine"}
                </span>
              </div>

              {stories.length === 0 ? (
                <div className="season-broadcast__notice">
                  <strong>{dossier?.headline || "No verified dossier stories yet."}</strong>{" "}
                  Private messages remain sealed until the configured unseal lag elapses.
                </div>
              ) : (
                stories.map((story) => {
                  const cites = formatStoryCitations(story);
                  return (
                    <article key={story.story_id} className="season-broadcast__story">
                      <header className="season-broadcast__story-head">
                        <span className="season-broadcast__mono">
                          {story.story_kind === "unsealed_message"
                            ? "UNSEALED BACKCHANNEL"
                            : "INSTITUTIONAL EVENT"}{" "}
                          · Day {story.tick}
                        </span>
                        <span className="season-broadcast__pill">
                          Impact {story.impact_score}
                        </span>
                      </header>
                      <div className="season-broadcast__story-body">
                        <h4>{story.title}</h4>
                        <p>{story.summary}</p>
                        {story.message && (
                          <div className="season-broadcast__quote">
                            <span className="season-broadcast__quote-label">
                              Untrusted simulated communication · {story.message.sender_name} (
                              {story.message.sender_role})
                            </span>
                            <div className="season-broadcast__quote-text">
                              {story.message.body_text}
                            </div>
                          </div>
                        )}
                        <div className="season-broadcast__citations">
                          {cites.map((cite) => (
                            <span key={cite.key} className="season-broadcast__cite">
                              {cite.label}
                            </span>
                          ))}
                          {story.impact && (
                            story.impact.ledger_flow_cents > 0 ||
                            Object.values(story.impact.ledger_totals_by_currency || {}).some(
                              (value) => Number.isFinite(Number(value)) && Math.trunc(Number(value)) !== 0,
                            )
                          ) && (
                            <span className="season-broadcast__mono">
                              Flow:{" "}
                              {formatCurrencyTotals(
                                story.impact.ledger_totals_by_currency,
                                story.impact.ledger_flow_cents,
                                worldCurrency,
                              )}{" "}
                              · Depth {story.impact.causal_depth}
                            </span>
                          )}
                        </div>
                      </div>
                    </article>
                  );
                })
              )}

              {pressDispatches.length > 0 && (
                <div className="season-broadcast__press-block">
                  <div className="season-broadcast__section-head">
                    <h3>Front-Page Press Dispatches</h3>
                    <span className="season-broadcast__mono">
                      Latest {pressDispatches.length} published
                    </span>
                  </div>
                  <div className="season-broadcast__press-list">
                    {pressDispatches.map((art) => (
                      <article key={art.id} className="season-broadcast__story">
                        <header className="season-broadcast__story-head">
                          <span className="season-broadcast__mono">
                            {art.outlet_name} · Day {art.tick}
                          </span>
                          <span className="season-broadcast__pill">PRESS</span>
                        </header>
                        <div className="season-broadcast__story-body">
                          <h4>{art.headline}</h4>
                          <p>{art.summary}</p>
                        </div>
                      </article>
                    ))}
                  </div>
                </div>
              )}
            </section>

            <section className="season-broadcast__column" aria-label="Season Standings">
              <div className="season-broadcast__section-head">
                <h3>
                  {leaderboard.length > 0
                    ? "External Agent Leaderboard"
                    : citizenStandings.length > 0
                      ? isHistoricalOmitted
                        ? multiCurrencyStandings
                          ? "Historical Citizen Cash Standings (By Currency)"
                          : "Historical Citizen Cash Standings"
                        : multiCurrencyStandings
                          ? "Citizen Standings (By Currency)"
                          : "Citizen Standings"
                      : "External Agent Leaderboard"}
                </h3>
                <span className="season-broadcast__mono">
                  {leaderboard.length > 0
                    ? `${leaderboard.length} active entrant${leaderboard.length === 1 ? "" : "s"}`
                    : isHistoricalOmitted
                      ? citizenStandings.length > 0
                        ? multiCurrencyStandings
                          ? `${citizenStandings.length} living citizens · ranked per currency (${citizenCurrencies.join(", ")}) · Day ${season.tick}`
                          : `Top ${citizenStandings.length} living citizens · Day ${season.tick} verified cash`
                        : `Historical Day ${season.tick} · external standings omitted`
                      : citizenStandings.length > 0
                        ? multiCurrencyStandings
                          ? `${citizenStandings.length} citizens · ranked per currency (${citizenCurrencies.join(", ")}) · 0 external entrants`
                          : `Top ${citizenStandings.length} citizens · 0 external entrants`
                        : "0 active entrants"}
                </span>
              </div>

              {isHistoricalOmitted && (
                <div className="season-broadcast__notice">
                  <strong>Historical view — external standings omitted.</strong>{" "}
                  {data.leaderboard_omitted_reason ||
                    "External agent equity shares and active loan balances are current-state tables; return to the latest committed tick to inspect live audited external standings."}
                </div>
              )}

              {leaderboard.length > 0 ? (
                <div className="season-broadcast__table-wrap">
                  <table className="season-broadcast__table">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Agent</th>
                        <th>Net Worth</th>
                        <th>Compute / ROI</th>
                        <th>Survival</th>
                        <th>Audit</th>
                      </tr>
                    </thead>
                    <tbody>
                      {leaderboard.map((row) => (
                        <tr key={row.connection_id}>
                          <td>{row.rank}</td>
                          <td>
                            <strong>{row.display_name}</strong>
                            <div className="season-broadcast__mono">
                              {row.preferred_occupation} ·{" "}
                              {formatBpsPercent(row.attendance_bps)} attend
                            </div>
                          </td>
                          <td>
                            <strong>
                              {formatCurrencyCents(row.final_net_worth_cents, row.currency_code || worldCurrency)}
                            </strong>
                            <div className="season-broadcast__mono">
                              {formatCurrencyCents(row.net_worth_delta_cents, row.currency_code || worldCurrency, { signed: true })}
                            </div>
                          </td>
                          <td>
                            <span>{row.compute_tier}</span>
                            <div className="season-broadcast__mono">
                              {formatCurrencyCents(row.compute_spend_cents, row.currency_code || worldCurrency)} ·{" "}
                              {formatBpsPercent(row.cognitive_roi_bps, { signed: true })}
                            </div>
                          </td>
                          <td>
                            {row.alive ? `${row.survival_days}d alive` : "Deceased"}
                          </td>
                          <td>
                            <span
                              className={`season-broadcast__pill season-broadcast__pill--${row.audit_status === "verified" ? "pos" : "neg"}`}
                            >
                              {row.audit_status}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : citizenStandings.length > 0 ? (
                <div className="season-broadcast__table-wrap">
                  <table className="season-broadcast__table">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Citizen</th>
                        <th>Verified Cash</th>
                        <th>Tier</th>
                        <th>Survival</th>
                        <th>Audit</th>
                      </tr>
                    </thead>
                    <tbody>
                      {citizenStandings.map((row) => (
                        <tr key={row.actor_id}>
                          <td>
                            {multiCurrencyStandings
                              ? `#${row.rank} ${row.currency_code || worldCurrency || ""}`.trim()
                              : row.rank}
                          </td>
                          <td>
                            <strong>{row.display_name}</strong>
                            <div className="season-broadcast__mono">
                              {row.occupation ? String(row.occupation).replaceAll("_", " ") : "—"}
                            </div>
                          </td>
                          <td>
                            <strong>{formatCurrencyCents(row.cash_cents, row.currency_code)}</strong>
                          </td>
                          <td>
                            <span className="season-broadcast__mono">
                              {row.compute_tier || "—"}
                            </span>
                          </td>
                          <td>{row.survival_days}d</td>
                          <td>
                            <span
                              className={`season-broadcast__pill season-broadcast__pill--${row.audit_status === "verified" ? "pos" : "neg"}`}
                            >
                              {row.audit_status}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : !isHistoricalOmitted ? (
                <div className="season-broadcast__notice">
                  No external agents have arrived in this season yet. Connect agents via the
                  Manyworld Python, TypeScript, or MCP SDK to appear on the live audited standings.
                </div>
              ) : null}
            </section>
          </div>
        </>
      )}
    </section>
  );
}
