// free signals: https://194-242-56-10.sslip.io/m/gh
import { useRef } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import {
  filterOrganizations,
  normalizeOrganizationsWorkspace,
} from "./organizationsWorkspaceModel.js";
import {
  validatedSelectedId,
  WorkspaceHeader,
  WorkspaceState,
  WorkspaceTable,
  workspaceUrl,
  useWorkspaceProjection,
} from "./workspaceShared";
import {
  organizationIdentity,
  organizationWorkspaceUrl,
  validatedOrganizationType,
} from "./workspaceRouteState.js";

type Organization = {
  id: number; name?: string; type?: string; status?: string; active?: boolean;
  sector?: string; region_id?: number; region_name?: string; currency_code?: string;
  employees?: number; balance_cents?: number; reserve_cents?: number; equity_cents?: number;
  reserve_requirement_bps?: number; deposits_cents?: number; deposit_accounts_count?: number;
  reserve_ratio_bps?: number; loans_count?: number; loans_principal_cents?: number;
  active_loans_count?: number; loans_outstanding_cents?: number; avg_trust?: number;
  last_trade_price_cents?: number;
  founded_tick?: number; listed_tick?: number; bankrupt_tick?: number; mandate?: string;
  capacity?: number;
};
type OrganizationProjection = {
  organizations?: Organization[];
  firms?: Organization[];
  banks?: Organization[];
  institutions?: { legal_enabled?: boolean; politics_enabled?: boolean; agencies?: Organization[] };
  contracts?: Array<Record<string, unknown>>;
  disclosures?: Array<Record<string, unknown>>;
};

function label(value: unknown, fallback = "—") {
  if (value === null || value === undefined || value === "") return fallback;
  return String(value).replaceAll("_", " ");
}

function money(cents: unknown, currency: unknown) {
  if (typeof cents !== "number" || !Number.isFinite(cents)) return "—";
  const formatted = (cents / 100).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${formatted} ${label(currency, "currency not exposed")}`;
}

function compactMoney(cents: unknown, currency: unknown) {
  if (typeof cents !== "number" || !Number.isFinite(cents)) return "—";
  const abs = Math.abs(cents) / 100;
  const sign = cents < 0 ? "-" : "";
  const code = currency ? ` ${String(currency)}` : "";
  if (abs >= 1_000_000) return `${sign}${(abs / 1_000_000).toFixed(2)}M${code}`;
  if (abs >= 10_000) return `${sign}${(abs / 1_000).toFixed(1)}K${code}`;
  return `${sign}${abs.toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 2 })}${code}`;
}

function bpsPercent(bps: unknown) {
  if (typeof bps !== "number" || !Number.isFinite(bps)) return "—";
  return `${(bps / 100).toFixed(1)}%`;
}

function reserveRatioLabel(bank: Organization) {
  if (typeof bank.deposits_cents === "number" && Number.isFinite(bank.deposits_cents) && bank.deposits_cents <= 0) {
    return "No deposits";
  }
  if (typeof bank.reserve_ratio_bps === "number" && Number.isFinite(bank.reserve_ratio_bps)) {
    return bpsPercent(bank.reserve_ratio_bps);
  }
  return "—";
}

function trustLabel(trust: unknown) {
  if (typeof trust !== "number" || !Number.isFinite(trust)) return "—";
  return `${(trust * 100).toFixed(1)}%`;
}

function bankHealth(bank: Organization): { label: string; tone: "pos" | "caution" | "neg" } {
  if (bank.status && bank.status !== "open") return { label: bank.status, tone: "neg" };
  const ratio = bank.reserve_ratio_bps;
  const req = bank.reserve_requirement_bps ?? 1000;
  if (typeof ratio === "number" && Number.isFinite(ratio)) {
    if (ratio < Math.max(1200, req)) return { label: "strained", tone: "neg" };
    if (ratio < Math.max(2200, req * 2)) return { label: "watch", tone: "caution" };
  }
  return { label: "healthy", tone: "pos" };
}

function keyMetricSummary(org: Organization): string {
  if (org.type === "bank") {
    const parts: string[] = [];
    if (typeof org.deposits_cents === "number") parts.push(`Dep ${compactMoney(org.deposits_cents, org.currency_code)}`);
    if (typeof org.reserve_cents === "number") parts.push(`Res ${compactMoney(org.reserve_cents, org.currency_code)}`);
    if (typeof org.reserve_ratio_bps === "number") parts.push(bpsPercent(org.reserve_ratio_bps));
    return parts.length ? parts.join(" · ") : "Open bank";
  }
  if (org.type === "firm") {
    const parts: string[] = [];
    if (typeof org.employees === "number") parts.push(`${org.employees} staff`);
    if (typeof org.balance_cents === "number") parts.push(compactMoney(org.balance_cents, org.currency_code));
    if (typeof org.last_trade_price_cents === "number") parts.push(`Share ${compactMoney(org.last_trade_price_cents, org.currency_code)}`);
    return parts.length ? parts.join(" · ") : "—";
  }
  if (org.type === "agency") {
    return org.capacity != null ? `Capacity ${org.capacity}` : "Public agency";
  }
  return "—";
}

export function OrganizationsWorkspace() {
  const projection = useWorkspaceProjection<OrganizationProjection>("workspace.organizations", "/api/v2/workspaces/organizations");
  const { organizationType, organizationId } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const searchRevision = searchParams.toString();
  const pendingSearchParams = useRef(searchRevision);
  if (pendingSearchParams.current !== searchRevision) {
    pendingSearchParams.current = searchRevision;
  }
  const model = normalizeOrganizationsWorkspace(projection.data || {});
  const filters = {
    q: searchParams.get("q") || "",
    type: searchParams.get("type") || "",
    sector: searchParams.get("sector") || "",
    region: searchParams.get("region") || "",
    status: searchParams.get("status") || "",
    activeOnly: searchParams.get("active") === "1",
  };
  const filtered = filterOrganizations(model.organizations, filters) as Organization[];
  const selectedId = validatedSelectedId(organizationId);
  const selectedType = validatedOrganizationType(organizationType);
  const selectedCandidates = selectedId === null
    ? []
    : model.organizations.filter(item => Number(item.id) === selectedId) as Organization[];
  const routedSelected = selectedType
    ? selectedCandidates.find(item => validatedOrganizationType(item.type) === selectedType)
    : selectedCandidates.length === 1 ? selectedCandidates[0] : undefined;
  const selected = selectedId === null ? (filtered[0] ?? undefined) : routedSelected;
  const selectedIdentity = selected ? organizationIdentity(selected.type, selected.id) : null;
  const ambiguousLegacyId = selectedId !== null && selectedType === null && selectedCandidates.length > 1;
  const disclosures = selected?.type === "firm"
    ? model.disclosures.filter(item => Number(item.firm_id) === Number(selected.id))
    : [];
  const unique = (key: keyof Organization) => [...new Set(model.organizations.map(item => item[key]).filter(Boolean).map(String))].sort();
  const patchFilter = (key: string, value: string | boolean) => {
    const next = new URLSearchParams(pendingSearchParams.current);
    if (value === "" || value === false) next.delete(key);
    else next.set(key, value === true ? "1" : String(value));
    pendingSearchParams.current = next.toString();
    setSearchParams(next, { replace: key === "q" });
  };
  const changeTypeFilter = (value: string) => {
    if (organizationId) {
      const base = workspaceUrl(projection.runId, "organizations", projection.observerState);
      const url = new URL(base, "http://civic-atlas.local");
      const next = new URLSearchParams(pendingSearchParams.current);
      if (!value) next.delete("type");
      else next.set("type", value);
      for (const [k, v] of next.entries()) url.searchParams.set(k, v);
      pendingSearchParams.current = next.toString();
      navigate(`${url.pathname}${url.search}`);
    } else {
      patchFilter("type", value);
    }
  };
  const detailUrl = (organization: Organization) => {
    const base = organizationWorkspaceUrl(
      projection.runId,
      organization.type,
      organization.id,
      projection.observerState,
    ) || workspaceUrl(projection.runId, "organizations", projection.observerState);
    const url = new URL(base, "http://civic-atlas.local");
    for (const [key, value] of [
      ["q", filters.q], ["type", filters.type], ["sector", filters.sector],
      ["region", filters.region], ["status", filters.status],
    ] as const) {
      if (value) url.searchParams.set(key, value);
    }
    if (filters.activeOnly) url.searchParams.set("active", "1");
    return `${url.pathname}${url.search}`;
  };
  const visibleBanks = filtered.filter(item => item.type === "bank");
  const showBanksOverview = visibleBanks.length > 0;

  return <section className="world-os-organizations-workspace">
    <WorkspaceHeader title="Organizations" kicker="Authorized organization directory"
      sourceLabel="Organizations workspace committed projection" envelope={projection.envelope} />
    <WorkspaceState loading={projection.loading} error={projection.error}>
      <dl className="world-os-summary-strip" aria-label="Organization summary">
        <div><dt>Organizations</dt><dd>{model.organizations.length}</dd></div>
        <div><dt>Active</dt><dd>{model.organizations.filter(item => item.active === true).length}</dd></div>
        <div><dt>Firms</dt><dd>{model.firms.length}</dd></div>
        <div><dt>Banks</dt><dd>{model.banks.length}</dd></div>
        <div><dt>Agencies</dt><dd>{model.agencies.length}</dd></div>
      </dl>
      <div className="world-os-institution-state" aria-label="Institution configuration">
        {!model.institutions.legalEnabled && <p className="world-os-disabled-callout">Legal institutions are disabled for this run.</p>}
        {!model.institutions.politicsEnabled && <p className="world-os-disabled-callout">Political institutions are disabled for this run.</p>}
      </div>
      <div className="world-os-view-switch" role="group" aria-label="Filter by organization type" style={{ marginBottom: 10 }}>
        {([
          ["", `All (${model.organizations.length})`],
          ["bank", `Banks (${model.banks.length})`],
          ["firm", `Businesses (${model.firms.length})`],
          ["agency", `Agencies (${model.agencies.length})`],
        ] as const).map(([value, caption]) => (
          <button
            key={value || "all"}
            type="button"
            aria-pressed={filters.type === value}
            onClick={() => changeTypeFilter(value)}
          >
            {caption}
          </button>
        ))}
      </div>

      {showBanksOverview && (
        <section className="world-os-workspace-card world-os-org-banks-section" aria-label="Depository banks overview">
          <header>
            <div>
              <p className="world-os-kicker">Banking system &amp; solvency</p>
              <h3>Banks ({visibleBanks.length})</h3>
            </div>
          </header>
          <div className="world-os-org-bank-grid">
            {visibleBanks.map(bank => {
              const health = bankHealth(bank);
              const isSelected = selected?.type === "bank" && Number(selected.id) === Number(bank.id);
              return (
                <article
                  key={bank.id}
                  className={`world-os-org-bank-card world-os-org-bank-card--${health.tone} ${isSelected ? "is-selected" : ""}`}
                >
                  <header className="world-os-org-bank-head">
                    <Link to={detailUrl(bank)}><strong>{label(bank.name, `Bank ${bank.id}`)}</strong></Link>
                    <span className={`world-os-org-badge world-os-org-badge--${health.tone}`}>{health.label}</span>
                  </header>
                  <dl className="world-os-org-bank-stats">
                    <div><dt>Deposits</dt><dd>{money(bank.deposits_cents, bank.currency_code)}</dd></div>
                    <div><dt>Reserves</dt><dd>{money(bank.reserve_cents, bank.currency_code)}</dd></div>
                    <div>
                      <dt>Reserve ratio</dt>
                      <dd>
                        {reserveRatioLabel(bank)}
                        {bank.reserve_requirement_bps != null && <small> (min {bpsPercent(bank.reserve_requirement_bps)})</small>}
                      </dd>
                    </div>
                    <div><dt>Equity</dt><dd>{money(bank.equity_cents, bank.currency_code)}</dd></div>
                    <div>
                      <dt>Loans</dt>
                      <dd>
                        {bank.active_loans_count != null
                          ? bank.active_loans_count > 0
                            ? `${bank.active_loans_count} active · ${compactMoney(bank.loans_outstanding_cents, bank.currency_code)}`
                            : "0"
                          : bank.loans_count != null && bank.loans_count > 0
                            ? `${bank.loans_count} originated · ${compactMoney(bank.loans_principal_cents, bank.currency_code)}`
                            : "0"}
                      </dd>
                    </div>
                    <div>
                      <dt>{bank.avg_trust != null ? "Avg trust" : "Deposit accounts"}</dt>
                      <dd>{bank.avg_trust != null ? trustLabel(bank.avg_trust) : (bank.deposit_accounts_count ?? "—")}</dd>
                    </div>
                  </dl>
                </article>
              );
            })}
          </div>
        </section>
      )}

      <div className="world-os-filters" aria-label="Organization filters">
        <label>Search <input type="search" value={filters.q} onChange={event => patchFilter("q", event.target.value)} /></label>
        <label>Type <select value={filters.type} onChange={event => changeTypeFilter(event.target.value)}><option value="">All</option>{unique("type").map(value => <option key={value}>{value}</option>)}</select></label>
        <label>Sector <select value={filters.sector} onChange={event => patchFilter("sector", event.target.value)}><option value="">All</option>{unique("sector").map(value => <option key={value}>{value}</option>)}</select></label>
        <label>Region <select value={filters.region} onChange={event => patchFilter("region", event.target.value)}><option value="">All</option>{unique("region_name").map(value => <option key={value}>{value}</option>)}</select></label>
        <label>Status <select value={filters.status} onChange={event => patchFilter("status", event.target.value)}><option value="">All</option>{unique("status").map(value => <option key={value}>{value}</option>)}</select></label>
        <label><input type="checkbox" checked={filters.activeOnly} onChange={event => patchFilter("active", event.target.checked)} /> Active only</label>
      </div>
      <div className="world-os-organization-grid">
        <article className="world-os-workspace-card">
          <header><div><p className="world-os-kicker">Directory</p><h3>{filtered.length} matching organizations</h3></div></header>
          <WorkspaceTable caption="Organization directory" rows={filtered} selectedId={selectedIdentity}
            rowKey={organization => organizationIdentity(organization.type, organization.id) || `unknown:${organization.id}`}
            onSelect={organization => navigate(detailUrl(organization))}
            columns={[
              { key: "name", label: "Organization", render: row => <Link to={detailUrl(row)}>{label(row.name, `Organization ${row.id}`)}</Link> },
              { key: "type", label: "Type", render: row => label(row.type) },
              { key: "sector", label: "Sector", render: row => label(row.sector || (row.type === "bank" ? "banking" : row.type === "agency" ? "agency" : null)) },
              { key: "status", label: "Status", render: row => label(row.status) },
              { key: "summary", label: "Summary", render: row => keyMetricSummary(row) },
            ]} />
        </article>
        <aside className="world-os-workspace-card world-os-organization-detail" aria-live="polite">
          <header><div><p className="world-os-kicker">Authoritative detail</p><h3>{selected ? label(selected.name) : selectedId ? "Organization unavailable" : "Select an organization"}</h3></div></header>
          {selected ? <>
            <dl>
              <div><dt>Type</dt><dd>{label(selected.type)}</dd></div>
              <div><dt>Status</dt><dd>{label(selected.status)}</dd></div>
              {selected.region_name && <div><dt>Region</dt><dd>{label(selected.region_name)}</dd></div>}
              {selected.type === "bank" && <>
                <div><dt>Deposits</dt><dd>{money(selected.deposits_cents, selected.currency_code)}</dd></div>
                <div><dt>Reserves</dt><dd>{money(selected.reserve_cents, selected.currency_code)}</dd></div>
                <div><dt>Reserve ratio</dt><dd>{reserveRatioLabel(selected)}{selected.reserve_requirement_bps != null ? ` (req ${bpsPercent(selected.reserve_requirement_bps)})` : ""}</dd></div>
                <div><dt>Equity</dt><dd>{money(selected.equity_cents, selected.currency_code)}</dd></div>
                {selected.deposit_accounts_count != null && <div><dt>Deposit accounts</dt><dd>{selected.deposit_accounts_count}</dd></div>}
                <div>
                  <dt>{selected.active_loans_count != null ? "Active loans" : "Loans originated"}</dt>
                  <dd>
                    {selected.active_loans_count != null
                      ? selected.active_loans_count > 0
                        ? `${selected.active_loans_count} (${money(selected.loans_outstanding_cents, selected.currency_code)})`
                        : "0"
                      : selected.loans_count != null && selected.loans_count > 0
                        ? `${selected.loans_count} (${money(selected.loans_principal_cents, selected.currency_code)})`
                        : "0"}
                  </dd>
                </div>
                {selected.avg_trust != null && <div><dt>Avg citizen trust</dt><dd>{trustLabel(selected.avg_trust)}</dd></div>}
              </>}
              {selected.type === "firm" && <>
                {selected.sector && <div><dt>Sector</dt><dd>{label(selected.sector)}</dd></div>}
                <div><dt>Employment</dt><dd>{label(selected.employees)}</dd></div>
                <div><dt>Public balance</dt><dd>{money(selected.balance_cents, selected.currency_code)}</dd></div>
                {selected.last_trade_price_cents != null && <div><dt>Last share price</dt><dd>{money(selected.last_trade_price_cents, selected.currency_code)}</dd></div>}
                <div><dt>Founded</dt><dd>{selected.founded_tick == null ? "—" : `Day ${selected.founded_tick}`}</dd></div>
                {selected.listed_tick != null && <div><dt>Listed (IPO)</dt><dd>Day {selected.listed_tick}</dd></div>}
                {selected.bankrupt_tick != null && <div><dt>Bankrupt</dt><dd>Day {selected.bankrupt_tick}</dd></div>}
              </>}
              {selected.type === "agency" && <>
                {selected.mandate && <div><dt>Mandate</dt><dd>{label(selected.mandate)}</dd></div>}
                {selected.capacity != null && <div><dt>Capacity</dt><dd>{selected.capacity}</dd></div>}
              </>}
            </dl>
            {disclosures.length > 0 && <section><h4>Public disclosures ({disclosures.length})</h4><ul>{disclosures.map(item => <li key={String(item.id)}>Day {label(item.tick)} · {label(item.disclosure_type)}</li>)}</ul></section>}
          </> : <p>{ambiguousLegacyId
            ? "This legacy ID matches multiple organization types. Choose a typed directory row."
            : selectedId ? "The requested organization is not present in this authorized projection." : "Choose a validated directory row to inspect public fields."}</p>}
        </aside>
      </div>
      {model.contracts.length > 0 && <article className="world-os-workspace-card world-os-organization-contracts">
        <header><div><p className="world-os-kicker">Public contract registry</p><h3>Contracts</h3></div></header>
        <WorkspaceTable caption="Public contracts" rows={model.contracts}
          columns={[
            { key: "title", label: "Contract", render: row => label(row.title, `Contract ${row.id}`) },
            { key: "type", label: "Type", render: row => label(row.contract_type) },
            { key: "jurisdiction", label: "Jurisdiction", render: row => label(row.jurisdiction) },
            { key: "status", label: "Status", render: row => label(row.status) },
            { key: "tick", label: "Offered", render: row => row.offered_tick == null ? "—" : `Day ${row.offered_tick}` },
          ]} />
      </article>}
    </WorkspaceState>
  </section>;
}
