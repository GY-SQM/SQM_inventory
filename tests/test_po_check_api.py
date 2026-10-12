# -*- coding: utf-8 -*-
"""
POST /api/po/check 회귀 테스트 — [검증] 가상 데이터만 쓴다.

흐름: 임시 SQLite 엔진에 가상 출고 기록(sold_table) → VIRTUAL_PO 텍스트를 reportlab 로 PDF 로 만들어
      FastAPI TestClient 로 업로드 → 줄별 판정 확인.

검증:
  1. 배치 1126099999 출고 총중량 5,131kg  → 기대 금액 15,393 = PO 금액 → "일치"
  2. 배치 1126099999 출고 총중량 5,130kg  → 기대 금액 15,390, 차이 +3, 금액 기준 중량 5,131 과 1kg 안 → "표시 반올림"
  3. 출고 기록 없는 배치 → "출고 기록 없음" (LOT 미등록 / LOT 등록·미출고 둘 다)
  4. 중량이 크게 다르면(4,000kg) → "중량 불일치"
  5. sold_table 행이 없고 inventory_tonbag SOLD 톤백만 있으면 톤백 기준으로 같은 식으로 계산
  6. PDF 아님 / 빈 파일 / 10MB 초과 / 줄 없는 PDF → 400 + 한글 안내
  7. 엔진 계층(po_reconcile)은 화면·FastAPI 를 import 하지 않는다
"""
import io
import os
import sys
import tempfile
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from engine_modules.inventory_modular.engine import SQMInventoryEngineV3  # noqa: E402
from engine_modules.po_reconcile import (  # noqa: E402
    VERDICT_MATCH, VERDICT_NO_RECORD, VERDICT_ROUNDING, VERDICT_WEIGHT_MISMATCH,
    judge_line, reconcile_service_po,
)
from parsers.service_po_parser import parse_service_po_text  # noqa: E402
from test_service_po_parser import VIRTUAL_PO  # noqa: E402

BATCH = "1126099999"           # VIRTUAL_PO 의 배치
PO_AMOUNT = 15393              # VIRTUAL_PO 1줄 금액 (단가 3,000 × 5.131 MT)


def _make_po_pdf(text: str = VIRTUAL_PO) -> bytes:
    """VIRTUAL_PO 텍스트를 줄 단위로 Courier 로 찍은 PDF (실데이터 아님)."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    c.setFont("Courier", 7)
    y = 560
    for line in text.strip("\n").split("\n"):
        c.drawString(20, y, line)
        y -= 10
    c.save()
    return buf.getvalue()


# ── 임시 엔진 + TestClient ──────────────────────────────────────────
@pytest.fixture()
def env(tmp_path):
    import backend.api as backend_api
    from backend.main import app

    db_path = str(tmp_path / "po_check_test.db")
    eng = SQMInventoryEngineV3(db_path=db_path)
    orig_engine, orig_avail = backend_api.engine, backend_api.ENGINE_AVAILABLE
    backend_api.engine, backend_api.ENGINE_AVAILABLE = eng, True
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, eng.db
    finally:
        backend_api.engine, backend_api.ENGINE_AVAILABLE = orig_engine, orig_avail
        eng.close()


def _seed_lot(db, lot_no: str, gross_total: float, pallets: int = 5, status: str = "SOLD") -> None:
    """[검증] 가상 LOT 1건 — inventory.gross_weight 는 LOT 총중량, mxbg_pallet 는 톤백 수."""
    db.execute(
        "INSERT INTO inventory (lot_no, product, net_weight, gross_weight, initial_weight, current_weight,"
        " picked_weight, mxbg_pallet, status, sold_to) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (lot_no, "[검증] LIT MIC", 5000.0, gross_total, 5000.0,
         0.0 if status == "SOLD" else 5000.0, 0.0, pallets, status, "[검증] 고객"),
    )


def _seed_sold_rows(db, lot_no: str, gross_per_bag: list, sold_date: str = "2026-06-17 10:00:00",
                    customer: str = "[검증] 고객", status: str = "SOLD") -> None:
    """sold_table 에 톤백 1개당 1행 — 출고 확정(confirm_outbound)이 남기는 모양 그대로.
    sold_table.tonbag_id 는 inventory_tonbag(id) FK 라 톤백을 먼저 만든다."""
    inv_id = db.fetchone("SELECT id FROM inventory WHERE lot_no=?", (lot_no,))["id"]
    for i, gw in enumerate(gross_per_bag, 1):
        cur = db.execute(
            "INSERT INTO inventory_tonbag (inventory_id, lot_no, sub_lt, weight, is_sample, status, outbound_date)"
            " VALUES (?,?,?,?,0,?,?)",
            (inv_id, lot_no, i, 1000.0, status if status == "SOLD" else "AVAILABLE", sold_date),
        )
        db.execute(
            "INSERT INTO sold_table (lot_no, tonbag_id, sub_lt, tonbag_uid, sold_qty_kg, sold_qty_mt,"
            " gross_weight_kg, sold_date, customer, sales_order_no, status, created_by)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,'test')",
            (lot_no, cur.lastrowid, i, f"{lot_no}-{i}", 1000.0, 1.0, gw, sold_date, customer, "SO-[검증]", status),
        )
    db.commit()


def _upload(client, pdf_bytes: bytes, name: str = "[검증]PO.pdf"):
    return client.post("/api/po/check", files={"file": (name, pdf_bytes, "application/pdf")})


# ── 1. 5,131kg → 일치 ───────────────────────────────────────────────
def test_po_check_matches_when_our_gross_is_5131(env):
    client, db = env
    _seed_lot(db, BATCH, 5131.0)
    _seed_sold_rows(db, BATCH, [1026.2, 1026.2, 1026.2, 1026.2, 1026.2])   # 합 5,131.0

    r = _upload(client, _make_po_pdf())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    d = body["data"]
    assert d["po"]["po_number"] == "4600009999"
    assert d["check"]["ok"] is True
    assert len(d["lines"]) == 1
    ln = d["lines"][0]
    assert ln["batch"] == BATCH
    assert ln["po_amount"] == PO_AMOUNT and ln["price_each"] == 3000 and ln["po_quantity"] == 5.13
    assert ln["po_gross_kg"] == 5130.0
    assert ln["our_gross_kg"] == 5131.0 and ln["our_tonbags"] == 5 and ln["our_source"] == "sold_table"
    assert ln["expected_amount"] == PO_AMOUNT and ln["diff"] == 0
    assert ln["verdict"] == VERDICT_MATCH
    assert ln["weight_diff_kg"] == 1.0            # PO 표기 총중량 5,130 보다 1kg 많음
    assert d["summary"] == {"lines": 1, "matched": 1, "rounding": 0, "mismatch": 0, "missing": 0, "ok": True}
    assert ln["our_records"][0]["sold_date"] == "2026-06-17"
    assert ln["our_records"][0]["customer"] == "[검증] 고객"


# ── 2. 5,130kg → 표시 반올림 ────────────────────────────────────────
def test_po_check_display_rounding_when_our_gross_is_5130(env):
    client, db = env
    _seed_lot(db, BATCH, 5130.0)
    _seed_sold_rows(db, BATCH, [1026.0] * 5)                              # 합 5,130.0

    r = _upload(client, _make_po_pdf())
    assert r.status_code == 200, r.text
    ln = r.json()["data"]["lines"][0]
    assert ln["our_gross_kg"] == 5130.0
    assert ln["expected_amount"] == 15390 and ln["diff"] == 3
    assert ln["implied_kg"] == 5131.0
    assert ln["verdict"] == VERDICT_ROUNDING
    assert "반올림" in ln["note"]
    s = r.json()["data"]["summary"]
    assert s["rounding"] == 1 and s["ok"] is True


# ── 3. 출고 기록 없음 ───────────────────────────────────────────────
def test_po_check_no_record_when_lot_missing(env):
    client, db = env
    r = _upload(client, _make_po_pdf())
    assert r.status_code == 200, r.text
    ln = r.json()["data"]["lines"][0]
    assert ln["verdict"] == VERDICT_NO_RECORD
    assert ln["our_gross_kg"] == 0 and ln["our_tonbags"] == 0 and ln["our_records"] == []
    assert "DB 에 없음" in ln["note"]
    assert r.json()["data"]["summary"]["missing"] == 1
    assert r.json()["data"]["summary"]["ok"] is False


def test_po_check_no_record_when_lot_registered_but_not_sold(env):
    client, db = env
    _seed_lot(db, BATCH, 5130.0, status="AVAILABLE")
    db.commit()
    r = _upload(client, _make_po_pdf())
    assert r.status_code == 200, r.text
    ln = r.json()["data"]["lines"][0]
    assert ln["verdict"] == VERDICT_NO_RECORD
    assert "AVAILABLE" in ln["note"]


def test_po_check_ignores_returned_sold_rows(env):
    """반품(RETURNED) 처리된 sold_table 행은 출고 총중량에 넣지 않는다."""
    client, db = env
    _seed_lot(db, BATCH, 5130.0)
    _seed_sold_rows(db, BATCH, [1026.0] * 5, status="RETURNED")
    r = _upload(client, _make_po_pdf())
    assert r.json()["data"]["lines"][0]["verdict"] == VERDICT_NO_RECORD


# ── 4. 중량 불일치 ──────────────────────────────────────────────────
def test_po_check_weight_mismatch(env):
    client, db = env
    _seed_lot(db, BATCH, 4000.0, pallets=4)
    _seed_sold_rows(db, BATCH, [1000.0] * 4)                              # 합 4,000 → 기대 12,000
    r = _upload(client, _make_po_pdf())
    ln = r.json()["data"]["lines"][0]
    assert ln["expected_amount"] == 12000 and ln["diff"] == PO_AMOUNT - 12000
    assert ln["verdict"] == VERDICT_WEIGHT_MISMATCH
    assert "기대 금액 12,000원" in ln["note"]
    assert r.json()["data"]["summary"]["mismatch"] == 1


# ── 5. sold_table 없을 때 inventory_tonbag 대체 경로 ──────────────────
def test_reconcile_falls_back_to_tonbags_when_sold_table_empty(env):
    _, db = env
    _seed_lot(db, BATCH, 5131.0, pallets=5)   # 톤백 1개당 총중량 1,026.2
    inv_id = db.fetchone("SELECT id FROM inventory WHERE lot_no=?", (BATCH,))["id"]
    for s in range(1, 6):
        db.execute(
            "INSERT INTO inventory_tonbag (inventory_id, lot_no, sub_lt, weight, is_sample, status,"
            " outbound_date, picked_to) VALUES (?,?,?,?,0,'SOLD','2026-06-17','[검증] 고객')",
            (inv_id, BATCH, s, 1000.0),
        )
    db.commit()
    result = reconcile_service_po(db, parse_service_po_text(VIRTUAL_PO))
    ln = result["lines"][0]
    assert ln["our_source"] == "inventory_tonbag"
    assert ln["our_gross_kg"] == 5131.0 and ln["our_tonbags"] == 5
    assert ln["verdict"] == VERDICT_MATCH


# ── 6. 입력 검증 → 400 한글 안내 ───────────────────────────────────
def test_po_check_rejects_non_pdf(env):
    client, _ = env
    r = client.post("/api/po/check", files={"file": ("[검증]메모.txt", b"hello", "text/plain")})
    assert r.status_code == 400
    assert "PDF" in r.json()["detail"]

    r = client.post("/api/po/check", files={"file": ("[검증]가짜.pdf", b"not a pdf at all", "application/pdf")})
    assert r.status_code == 400
    assert "PDF 형식이 아닙니다" in r.json()["detail"]


def test_po_check_rejects_empty_and_oversized(env):
    client, _ = env
    r = _upload(client, b"")
    assert r.status_code == 400 and "빈 파일" in r.json()["detail"]

    big = b"%PDF-1.4\n" + b"0" * (10 * 1024 * 1024 + 1)
    r = _upload(client, big)
    assert r.status_code == 400 and "너무 큽니다" in r.json()["detail"]


def test_po_check_rejects_pdf_without_order_lines(env):
    client, _ = env
    r = _upload(client, _make_po_pdf("[검증] 주문 줄 없는 문서\n그냥 글자만 있음\n"))
    assert r.status_code == 400
    assert "주문 줄" in r.json()["detail"]


def test_po_check_leaves_no_temp_pdf_behind(env):
    client, db = env
    _seed_lot(db, BATCH, 5131.0)
    _seed_sold_rows(db, BATCH, [1026.2] * 5)
    tmp_dir = tempfile.gettempdir()
    before = {f for f in os.listdir(tmp_dir) if f.endswith(".pdf")}
    assert _upload(client, _make_po_pdf()).status_code == 200
    after = {f for f in os.listdir(tmp_dir) if f.endswith(".pdf")}
    assert after - before == set(), "업로드한 PO 임시 PDF 가 남아 있음"


# ── 7. 판정 함수 단위 + 계층 분리 ──────────────────────────────────
def test_judge_line_rules():
    assert judge_line(Decimal(15393), Decimal(3000), Decimal("5131"), True)["verdict"] == VERDICT_MATCH
    assert judge_line(Decimal(15393), Decimal(3000), Decimal("5130"), True)["verdict"] == VERDICT_ROUNDING
    assert judge_line(Decimal(15393), Decimal(3000), Decimal("5132"), True)["verdict"] == VERDICT_ROUNDING
    assert judge_line(Decimal(15393), Decimal(3000), Decimal("5133"), True)["verdict"] == VERDICT_WEIGHT_MISMATCH
    assert judge_line(Decimal(15393), Decimal(3000), Decimal("0"), False)["verdict"] == VERDICT_NO_RECORD
    # 단가 0 이면 금액 기준 중량을 못 구함 → 금액 차이로만 판정
    assert judge_line(Decimal(0), Decimal(0), Decimal("5130"), True)["verdict"] == VERDICT_MATCH


def test_po_reconcile_module_does_not_import_web_layers():
    path = os.path.join(ROOT, "engine_modules", "po_reconcile.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    for banned in ("fastapi", "backend.", "frontend", "starlette"):
        assert banned not in src, f"엔진 계층이 {banned} 를 import 하면 안 됨"
