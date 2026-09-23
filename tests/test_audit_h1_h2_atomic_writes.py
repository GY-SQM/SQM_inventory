# -*- coding: utf-8 -*-
"""코드 분석 감사 H1/H2 회귀 테스트 (격리 임시 DB + 실제 엔진).

H1: fix_lot_status_integrity 가 (STATUS_SOLD) 문자열 바인딩 오류로 매번 실패하던 버그.
H2: OneStop pick/complete 가 문장별 autocommit 이라 중간 실패 시 일부만 반영되던 버그.
"""
import os
import sys
import tempfile

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from engine_modules.inventory_modular.engine import SQMInventoryEngineV3


@pytest.fixture
def eng():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = SQMInventoryEngineV3(db_path=path)
    yield engine
    engine.close()
    for p in (path, path + "-wal", path + "-shm"):
        try:
            os.remove(p)
        except OSError:
            pass


def _seed(db, lot, lot_status, bag_statuses, bag_kg=500):
    total = bag_kg * len(bag_statuses)
    db.execute(
        "INSERT INTO inventory (lot_no, product, initial_weight, current_weight, picked_weight, "
        "mxbg_pallet, status) VALUES (?, 'P', ?, ?, 0, ?, ?)",
        (lot, total, total, len(bag_statuses), lot_status),
    )
    for i, st in enumerate(bag_statuses, 1):
        db.execute(
            "INSERT INTO inventory_tonbag (inventory_id, lot_no, sub_lt, weight, is_sample, status) "
            "SELECT id, ?, ?, ?, 0, ? FROM inventory WHERE lot_no=?",
            (lot, i, bag_kg, st, lot),
        )


def _bag_statuses(db, lot):
    rows = db.fetchall("SELECT status FROM inventory_tonbag WHERE lot_no=? ORDER BY sub_lt", (lot,))
    return [r["status"] if isinstance(r, dict) else r[0] for r in rows]


def _weights(db, lot):
    r = db.fetchone("SELECT initial_weight, current_weight, picked_weight FROM inventory WHERE lot_no=?", (lot,))
    r = dict(r) if not isinstance(r, dict) else r
    return float(r["initial_weight"]), float(r["current_weight"]), float(r["picked_weight"])


# ── H1 ──────────────────────────────────────────────────────────
def test_h1_fix_lot_status_integrity_runs_and_repairs(eng):
    _seed(eng.db, "LOT-H1", "SOLD", ["AVAILABLE", "SOLD"])
    result = eng.fix_lot_status_integrity()
    assert result["success"], result["errors"]
    assert result["fixed"] >= 1
    row = eng.db.fetchone("SELECT status FROM inventory WHERE lot_no='LOT-H1'")
    status = row["status"] if isinstance(row, dict) else row[0]
    assert status != "SOLD"


# ── H2 ──────────────────────────────────────────────────────────
@pytest.fixture
def api_engine(eng, monkeypatch):
    import backend.api as api
    monkeypatch.setattr(api, "engine", eng)
    monkeypatch.setattr(api, "ENGINE_AVAILABLE", True)
    return eng


def _pick_req(lot, subs):
    from backend.api.outbound_api import OneStopPickRequest
    return OneStopPickRequest(tonbags=[{"lot_no": lot, "sub_lt": str(s)} for s in subs], customer="C1")


def test_h2_onestop_pick_success_keeps_invariant(api_engine):
    from backend.api.outbound_api import onestop_pick
    _seed(api_engine.db, "LOT-H2A", "AVAILABLE", ["AVAILABLE", "AVAILABLE"])
    res = onestop_pick(_pick_req("LOT-H2A", [1, 2]))
    assert res["data"]["picked"] == 2
    assert _bag_statuses(api_engine.db, "LOT-H2A") == ["PICKED", "PICKED"]
    initial, current, picked = _weights(api_engine.db, "LOT-H2A")
    assert abs(initial - (current + picked)) <= 1.0


def test_h2_onestop_pick_failure_rolls_back_all(api_engine, monkeypatch):
    from backend.api.outbound_api import onestop_pick
    _seed(api_engine.db, "LOT-H2B", "AVAILABLE", ["AVAILABLE", "AVAILABLE"])

    def boom(*a, **k):
        raise RuntimeError("injected recalc failure (test)")

    monkeypatch.setattr(api_engine, "_recalc_current_weight", boom)
    with pytest.raises(HTTPException):
        onestop_pick(_pick_req("LOT-H2B", [1, 2]))
    # 무게 재계산 실패 → PICKED 전환도 전부 롤백되어야 함
    assert _bag_statuses(api_engine.db, "LOT-H2B") == ["AVAILABLE", "AVAILABLE"]


def test_h2_onestop_complete_failure_rolls_back_all(api_engine, monkeypatch):
    from backend.api.outbound_api import OneStopCompleteRequest, onestop_complete
    _seed(api_engine.db, "LOT-H2C", "PICKED", ["PICKED", "PICKED"])

    def boom(*a, **k):
        raise RuntimeError("injected recalc failure (test)")

    monkeypatch.setattr(api_engine, "_recalc_current_weight", boom)
    req = OneStopCompleteRequest(tonbags=[{"lot_no": "LOT-H2C", "sub_lt": "1"},
                                          {"lot_no": "LOT-H2C", "sub_lt": "2"}])
    with pytest.raises(HTTPException):
        onestop_complete(req)
    assert _bag_statuses(api_engine.db, "LOT-H2C") == ["PICKED", "PICKED"]
