# free signals: https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 06: cascade virality metrics & read-only extraction."""
from __future__ import annotations

import math
from pathlib import Path

from engine.store import Store
from research.emergence_diagnostics import (
    compute_cascade_metrics,
    extract_commons_cascades,
    normalized_cascade_rmse,
)


def test_cascade_single_node_star_chain_and_cycles():
    single = compute_cascade_metrics(1, [])
    assert single.total_scale == 1
    assert single.total_depth == 0
    assert single.total_max_breadth == 0
    assert single.structural_virality == 0.0

    # Star of 5 nodes (root + 4 children): depth=1, max_breadth=4
    star = compute_cascade_metrics(1, [(1, 2), (1, 3), (1, 4), (1, 5)])
    assert star.total_scale == 5 and star.total_depth == 1 and star.total_max_breadth == 4

    # Chain of 5 nodes: depth=4, max_breadth=1, Wiener virality = 2.0 > star (1.6)
    chain = compute_cascade_metrics(1, [(1, 2), (2, 3), (3, 4), (4, 5)])
    assert chain.total_scale == 5 and chain.total_depth == 4 and chain.total_max_breadth == 1
    assert math.isclose(chain.structural_virality, 2.0)
    assert chain.structural_virality > star.structural_virality

    # Cycle and self-loop immunity
    cyc = compute_cascade_metrics(1, [(1, 1), (1, 2), (2, 1), (2, 3), (3, 2)])
    assert cyc.total_scale == 3 and cyc.total_depth == 2


def test_normalized_cascade_rmse_and_readonly_extraction(tmp_path: Path):
    assert normalized_cascade_rmse([], []) is None
    assert normalized_cascade_rmse([1.0], [1.0, 2.0]) is None
    assert normalized_cascade_rmse([1.0, 2.0], [0.0, 0.0]) is None
    assert math.isclose(normalized_cascade_rmse([2.0, 4.0], [2.0, 4.0]), 0.0)
    assert math.isclose(normalized_cascade_rmse([1.0, 2.0], [2.0, 4.0]), math.sqrt((1 + 4) / 2) / 4.0)

    db_path = tmp_path / "casc.db"
    store = Store(str(db_path))
    aid = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A',30,'healthy',1)").lastrowid)
    e1 = store.log_event(1, "commons_post_created", {"author_agent_id": aid}, phase="COMMONS")
    r1 = int(store.execute(
        "INSERT INTO commons_entries(author_agent_id,entry_type,body_text,created_tick,created_event_id,status) VALUES(?,'post','root',1,?,'published')",
        (aid, e1),
    ).lastrowid)
    e2 = store.log_event(2, "commons_post_created", {"author_agent_id": aid}, phase="COMMONS")
    c1 = int(store.execute(
        "INSERT INTO commons_entries(author_agent_id,parent_entry_id,root_entry_id,entry_type,body_text,created_tick,created_event_id,status) "
        "VALUES(?,?,?,'repost','re',2,?,'published')",
        (aid, r1, r1, e2),
    ).lastrowid)
    e3 = store.log_event(3, "commons_post_created", {"author_agent_id": aid}, phase="COMMONS")
    store.execute(
        "INSERT INTO commons_entries(author_agent_id,parent_entry_id,root_entry_id,entry_type,body_text,created_tick,created_event_id,status) "
        "VALUES(?,?,?,'quote','qt',3,?,'published')",
        (aid, c1, r1, e3),
    )
    store.commit()
    store.close()

    cascades = extract_commons_cascades(db_path)
    assert len(cascades) == 1
    assert cascades[0].root_id == r1
    assert cascades[0].total_scale == 3
    assert cascades[0].total_depth == 2
