# free signals: https://194-242-56-10.sslip.io/m/gh
"""Additive Semantics-29 Living Civilization tables (city charters, corridors, scholarships, invites)."""
from __future__ import annotations

NAME = "living_civilization_foundation"

TABLES = frozenset({
    "city_charters",
    "city_corridors",
    "education_scholarships",
    "education_scholarship_awards",
    "external_invite_codes",
})

SQL = r"""
CREATE TABLE city_charters (
    id                  INTEGER PRIMARY KEY,
    region_id           INTEGER NOT NULL UNIQUE REFERENCES regions(id),
    region_key          TEXT NOT NULL UNIQUE,
    name                TEXT NOT NULL,
    currency_code       TEXT NOT NULL,
    founder_agent_id    INTEGER NOT NULL REFERENCES agents(id),
    funding_firm_id     INTEGER REFERENCES firms(id),
    origin_region_id    INTEGER REFERENCES regions(id),
    cost_cents          INTEGER NOT NULL CHECK(cost_cents >= 0),
    transaction_id      INTEGER REFERENCES transactions(id),
    chartered_tick      INTEGER NOT NULL CHECK(chartered_tick >= 0),
    request_key         TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'dissolved')),
    UNIQUE(founder_agent_id, request_key)
);
CREATE INDEX ix_city_charters_region ON city_charters(region_id, chartered_tick);

CREATE TABLE city_corridors (
    id                      INTEGER PRIMARY KEY,
    origin_region_id        INTEGER NOT NULL REFERENCES regions(id),
    destination_region_id   INTEGER NOT NULL REFERENCES regions(id),
    founder_agent_id        INTEGER NOT NULL REFERENCES agents(id),
    funding_firm_id         INTEGER REFERENCES firms(id),
    cost_cents              INTEGER NOT NULL CHECK(cost_cents >= 0),
    currency_code           TEXT NOT NULL,
    transaction_id          INTEGER REFERENCES transactions(id),
    transit_discount_bps    INTEGER NOT NULL DEFAULT 5000 CHECK(transit_discount_bps BETWEEN 0 AND 9000),
    created_tick            INTEGER NOT NULL CHECK(created_tick >= 0),
    request_key             TEXT NOT NULL,
    status                  TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'closed')),
    CHECK(origin_region_id < destination_region_id),
    UNIQUE(origin_region_id, destination_region_id),
    UNIQUE(founder_agent_id, request_key)
);
CREATE INDEX ix_city_corridors_regions ON city_corridors(origin_region_id, destination_region_id, status);

CREATE TABLE education_scholarships (
    id                      INTEGER PRIMARY KEY,
    program_id              INTEGER NOT NULL REFERENCES education_programs(id),
    donor_type              TEXT NOT NULL CHECK(donor_type IN ('agent', 'firm', 'government')),
    donor_id                INTEGER NOT NULL,
    actor_agent_id          INTEGER NOT NULL REFERENCES agents(id),
    endowment_account_id    INTEGER NOT NULL UNIQUE REFERENCES accounts(id),
    grant_per_student_cents INTEGER NOT NULL CHECK(grant_per_student_cents > 0),
    initial_endowment_cents INTEGER NOT NULL CHECK(initial_endowment_cents > 0),
    remaining_cents         INTEGER NOT NULL CHECK(remaining_cents >= 0),
    currency_code           TEXT NOT NULL,
    funding_transaction_id  INTEGER NOT NULL REFERENCES transactions(id),
    created_tick            INTEGER NOT NULL CHECK(created_tick >= 0),
    request_key             TEXT NOT NULL,
    status                  TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'exhausted', 'closed')),
    UNIQUE(actor_agent_id, request_key)
);
CREATE INDEX ix_education_scholarships_program ON education_scholarships(program_id, status, id);

CREATE TABLE education_scholarship_awards (
    id                      INTEGER PRIMARY KEY,
    scholarship_id          INTEGER NOT NULL REFERENCES education_scholarships(id),
    enrollment_id           INTEGER NOT NULL REFERENCES education_enrollments(id),
    student_id              INTEGER NOT NULL REFERENCES agents(id),
    granted_cents           INTEGER NOT NULL CHECK(granted_cents > 0),
    returned_cents          INTEGER NOT NULL DEFAULT 0 CHECK(returned_cents >= 0 AND returned_cents <= granted_cents),
    grant_transaction_id    INTEGER NOT NULL REFERENCES transactions(id),
    return_transaction_id   INTEGER REFERENCES transactions(id),
    awarded_tick            INTEGER NOT NULL CHECK(awarded_tick >= 0),
    returned_tick           INTEGER CHECK(returned_tick >= 0),
    CHECK((returned_cents > 0) = (return_transaction_id IS NOT NULL)),
    UNIQUE(scholarship_id, enrollment_id)
);
CREATE INDEX ix_education_scholarship_awards_enrollment ON education_scholarship_awards(enrollment_id, id);
CREATE INDEX ix_education_scholarship_awards_student ON education_scholarship_awards(scholarship_id, student_id, id);

CREATE TABLE external_invite_codes (
    id              INTEGER PRIMARY KEY,
    code_hash       TEXT NOT NULL UNIQUE,
    world_slug      TEXT NOT NULL,
    label           TEXT NOT NULL DEFAULT '',
    max_uses        INTEGER NOT NULL DEFAULT 1 CHECK(max_uses >= 1),
    uses_count      INTEGER NOT NULL DEFAULT 0 CHECK(uses_count >= 0),
    expires_at      TEXT,
    created_at      TEXT NOT NULL,
    revoked_at      TEXT
);
CREATE INDEX ix_external_invite_codes_world ON external_invite_codes(world_slug, created_at);
"""


def verify(conn) -> None:
    for table in sorted(TABLES):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            raise RuntimeError(f"missing {table}")
