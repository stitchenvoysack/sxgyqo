# free signals: https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 07: sparse delta export & exact reconstruction."""
from __future__ import annotations

from pathlib import Path

from engine.migrations import registry as migration_registry
from engine.store import Store
from research.sparse_delta import export_sparse_deltas, reconstruct_presence_at_tick


def test_sparse_delta_export_reconstruction_and_privacy(tmp_path: Path):
    db_path = tmp_path / "sd.db"
    store = Store(str(db_path))
    a1 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A1',30,'healthy',1)").lastrowid)
    a2 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A2',30,'healthy',1)").lastrowid)
    p1 = int(store.execute("INSERT INTO places(place_key,name,kind,owner_type,x,y) VALUES('home-1','Home','residential_district','government',0.2,0.2)").lastrowid)
    p2 = int(store.execute("INSERT INTO places(place_key,name,kind,owner_type,x,y) VALUES('work-1','Work','firm_workplace','government',0.8,0.8)").lastrowid)
    # Seed effective_presence if table exists; check schema.
    has_ep = store.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='effective_presence'") is not None
    if has_ep:
        lease_id = int(store.execute(
            "INSERT INTO occupancy_leases(dedupe_key,agent_id,place_id,slot,start_tick,end_tick,priority,source_type,created_tick) "
            "VALUES(?, ?, ?, 'morning', 0, 12, 1, 'routine_home', 0)",
            ("a" * 64, a1, p1),
        ).lastrowid)
        for t in range(0, 12):
            work_place = p2 if t < 5 else p1
            store.execute("INSERT INTO effective_presence(tick,agent_id,slot,place_id,lease_id,priority,source_type) VALUES(?,?,'morning',?,?,1,'routine_home')", (t, a1, p1, lease_id))
            store.execute("INSERT INTO effective_presence(tick,agent_id,slot,place_id,lease_id,priority,source_type) VALUES(?,?,'business',?,?,1,'routine_work')", (t, a1, work_place, lease_id))
            store.execute("INSERT INTO effective_presence(tick,agent_id,slot,place_id,lease_id,priority,source_type) VALUES(?,?,'evening',?,?,1,'routine_home')", (t, a1, p1, lease_id))
            # a2 stays constant -> omitted in non-keyframe deltas!
            store.execute("INSERT INTO effective_presence(tick,agent_id,slot,place_id,lease_id,priority,source_type) VALUES(?,?,'morning',?,?,1,'routine_home')", (t, a2, p1, lease_id))
            store.execute("INSERT INTO effective_presence(tick,agent_id,slot,place_id,lease_id,priority,source_type) VALUES(?,?,'business',?,?,1,'routine_home')", (t, a2, p1, lease_id))
            store.execute("INSERT INTO effective_presence(tick,agent_id,slot,place_id,lease_id,priority,source_type) VALUES(?,?,'evening',?,?,1,'routine_home')", (t, a2, p1, lease_id))
    store.commit()
    store.close()

    out = tmp_path / "sparse_deltas.json"
    doc = export_sparse_deltas(db_path, out, keyframe_interval_ticks=5)
    assert doc["illustrative_routes"] is True
    assert doc["schema"] == "manyworld-sparse-delta-v1"
    if has_ep:
        assert doc["presence_available"] is True
        r3 = reconstruct_presence_at_tick(doc, 3)
        assert r3[str(a1)] == [p1, p2, p1]
        assert r3[str(a2)] == [p1, p1, p1]
        r6 = reconstruct_presence_at_tick(doc, 6)
        assert r6[str(a1)] == [p1, p1, p1]
        # Tick 2 had no change -> omitted from deltas.
        assert "2" not in doc["deltas"] or str(a2) not in doc["deltas"]["2"]["presence"]


def test_sparse_delta_missing_table_degrades_gracefully(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "tiny.db"
    import sqlite3
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE dummy(id INTEGER)")
    conn.commit()
    conn.close()
    doc = export_sparse_deltas(db_path, tmp_path / "out.json")
    assert doc["presence_available"] is False
    assert doc["keyframes"] == {}


def test_sparse_delta_encodes_agent_removals_and_fresh_keyframes(tmp_path: Path):
    db_path = tmp_path / "sd_remove.db"
    store = Store(str(db_path))
    a1 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A1',30,'healthy',1)").lastrowid)
    a2 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A2',30,'healthy',1)").lastrowid)
    p1 = int(store.execute("INSERT INTO places(place_key,name,kind,owner_type,x,y) VALUES('home-1','Home','residential_district','government',0.2,0.2)").lastrowid)
    lease_id = int(store.execute(
        "INSERT INTO occupancy_leases(dedupe_key,agent_id,place_id,slot,start_tick,end_tick,priority,source_type,created_tick) "
        "VALUES(?, ?, ?, 'morning', 0, 5, 1, 'routine_home', 0)",
        ("b" * 64, a1, p1),
    ).lastrowid)
    # Tick 0: both a1 and a2 are present.
    for aid in (a1, a2):
        store.execute("INSERT INTO effective_presence(tick,agent_id,slot,place_id,lease_id,priority,source_type) VALUES(0,?,'morning',?,?,1,'routine_home')", (aid, p1, lease_id))
    # Ticks 1..5: only a1 remains (a2 died / has no presence).
    for t in range(1, 6):
        store.execute("INSERT INTO effective_presence(tick,agent_id,slot,place_id,lease_id,priority,source_type) VALUES(?,?,'morning',?,?,1,'routine_home')", (t, a1, p1, lease_id))
    store.commit()
    store.close()

    doc = export_sparse_deltas(db_path, tmp_path / "out_remove.json", keyframe_interval_ticks=5)
    assert str(a2) in doc["keyframes"]["0"]["presence"]
    assert doc["deltas"]["1"]["presence"][str(a2)] is None
    assert str(a2) not in reconstruct_presence_at_tick(doc, 1)
    assert str(a2) not in reconstruct_presence_at_tick(doc, 3)
    # Keyframe at tick 5 must also reflect authoritative tick-5 presence (no dead a2 carried forward).
    assert str(a2) not in doc["keyframes"]["5"]["presence"]
    assert reconstruct_presence_at_tick(doc, 5) == {str(a1): [p1, None, None]}
