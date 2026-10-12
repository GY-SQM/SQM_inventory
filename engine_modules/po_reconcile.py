# -*- coding: utf-8 -*-
"""
SQM 재고관리 시스템 - SQM PO(서비스 구매 주문서) ↔ 우리 출고 기록 대조
=====================================================================

SQM 이 보낸 SERVICE PURCHASE ORDER 의 줄(배치·단가·금액·총중량)을
우리 DB 의 출고 기록(배치 = inventory.lot_no)과 맞춰 본다.

우리 출고 총중량은 어디서 읽나
    - 1순위 `sold_table` : 출고 확정(confirm_outbound) 때 톤백 1개당 1행씩 쌓이며
      `gross_weight_kg` 열에 톤백 총중량(= inventory.gross_weight ÷ mxbg_pallet,
      샘플은 weight × 1.025)이 들어 있다. status='SOLD' 행만 합산(반품 RETURNED 제외).
    - 2순위 `inventory_tonbag` : 구 DB 등으로 sold_table 행이 없을 때,
      status='SOLD' 톤백 수 × (inventory.gross_weight ÷ mxbg_pallet) 로 같은 식으로 계산.

판정
    일치         : PO 금액 == round(우리kg ÷ 1000 × 단가)
    표시 반올림  : 금액이 뜻하는 중량(금액 ÷ 단가 × 1000)과 우리 중량이 1kg 안 — PO 가
                   수량을 소수 둘째 자리(MT)까지만 보여 줘 생기는 몇 원 차이
    중량 불일치  : 그 밖의 차이
    출고 기록 없음 : 그 배치의 출고 기록이 DB 에 없음

쓰는 곳:
    >>> from engine_modules.po_reconcile import reconcile_service_po
    >>> result = reconcile_service_po(engine.db, po)   # po = parse_service_po(...)

이 모듈은 화면(web/)·FastAPI 를 import 하지 않는다 (엔진 계층).

작성자: Ruby (남기동)
버전: v9.1
"""
from __future__ import annotations

import logging
import sqlite3
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

VERDICT_MATCH = "일치"
VERDICT_ROUNDING = "표시 반올림"
VERDICT_WEIGHT_MISMATCH = "중량 불일치"
VERDICT_NO_RECORD = "출고 기록 없음"

# 표시 반올림으로 봐 주는 중량 차이(kg) — PO 수량이 소수 둘째 자리 MT(=10kg 단위)까지라
# 금액 ÷ 단가 로 역산한 중량과 실제 중량은 1kg 안에서만 어긋난다.
ROUNDING_TOLERANCE_KG = Decimal("1")


def _dec(v: Any) -> Decimal:
    try:
        return Decimal(str(v if v is not None else 0))
    except Exception:
        return Decimal(0)


def _won(v: Decimal) -> int:
    return int(v.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _kg(v: Decimal) -> float:
    return float(v.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _sold_table_records(db, batch: str) -> Optional[List[Dict[str, Any]]]:
    """sold_table 의 SOLD 행을 출고일·고객·판매주문별로 묶어 돌려준다. 표가 없으면 None."""
    try:
        rows = db.fetchall(
            """
            SELECT substr(COALESCE(sold_date, ''), 1, 10)  AS sold_date,
                   COALESCE(customer, '')                  AS customer,
                   COALESCE(sales_order_no, '')            AS sales_order_no,
                   COALESCE(picking_no, '')                AS picking_no,
                   COUNT(*)                                AS tonbags,
                   SUM(COALESCE(gross_weight_kg, 0))       AS gross_kg,
                   SUM(COALESCE(sold_qty_kg, 0))           AS net_kg
            FROM sold_table
            WHERE lot_no = ? AND status = 'SOLD'
            GROUP BY substr(COALESCE(sold_date, ''), 1, 10), customer, sales_order_no, picking_no
            ORDER BY sold_date, id
            """,
            (batch,),
        )
    except sqlite3.OperationalError as e:
        if "no such table" in str(e).lower():
            logger.warning("[PO 대조] sold_table 없음(구 스키마) — inventory_tonbag 으로 대체: %s", e)
            return None
        raise
    return [
        {
            "source": "sold_table",
            "sold_date": r.get("sold_date") or "",
            "customer": r.get("customer") or "",
            "sales_order_no": r.get("sales_order_no") or "",
            "picking_no": r.get("picking_no") or "",
            "tonbags": int(r.get("tonbags") or 0),
            "gross_kg": _kg(_dec(r.get("gross_kg"))),
            "net_kg": _kg(_dec(r.get("net_kg"))),
        }
        for r in (rows or [])
    ]


def _tonbag_records(db, batch: str, inv: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """sold_table 행이 없을 때 inventory_tonbag 의 SOLD 톤백으로 총중량을 같은 식으로 계산."""
    rows = db.fetchall(
        """
        SELECT substr(COALESCE(outbound_date, ''), 1, 10) AS sold_date,
               COALESCE(picked_to, '')                    AS customer,
               COALESCE(sale_ref, '')                     AS sales_order_no,
               COALESCE(pick_ref, '')                     AS picking_no,
               COALESCE(is_sample, 0)                     AS is_sample,
               COUNT(*)                                   AS tonbags,
               SUM(COALESCE(weight, 0))                   AS net_kg
        FROM inventory_tonbag
        WHERE lot_no = ? AND status = 'SOLD'
        GROUP BY substr(COALESCE(outbound_date, ''), 1, 10), picked_to, sale_ref, pick_ref, is_sample
        ORDER BY sold_date
        """,
        (batch,),
    )
    per_bag_gross = Decimal(0)
    if inv and inv.get("mxbg_pallet") and inv.get("gross_weight"):
        per_bag_gross = _dec(inv["gross_weight"]) / _dec(inv["mxbg_pallet"])
    out: List[Dict[str, Any]] = []
    for r in rows or []:
        net = _dec(r.get("net_kg"))
        cnt = int(r.get("tonbags") or 0)
        gross = net * Decimal("1.025") if int(r.get("is_sample") or 0) else per_bag_gross * cnt
        out.append({
            "source": "inventory_tonbag",
            "sold_date": r.get("sold_date") or "",
            "customer": r.get("customer") or "",
            "sales_order_no": r.get("sales_order_no") or "",
            "picking_no": r.get("picking_no") or "",
            "tonbags": cnt,
            "gross_kg": _kg(gross),
            "net_kg": _kg(net),
        })
    return out


def find_outbound_records(db, batch: str) -> Dict[str, Any]:
    """배치(LOT 번호) 하나의 우리 출고 기록을 모은다.

    Returns:
        {"batch", "found": bool, "lot_registered": bool, "lot_status", "lot_gross_kg",
         "records": [...], "tonbags", "gross_kg", "net_kg", "source"}
    """
    batch = (batch or "").strip()
    inv = None
    if batch:
        inv = db.fetchone(
            "SELECT lot_no, status, gross_weight, net_weight, mxbg_pallet, sold_to, sale_ref "
            "FROM inventory WHERE lot_no = ?",
            (batch,),
        )
    records: List[Dict[str, Any]] = []
    if batch:
        records = _sold_table_records(db, batch) or []
        if not records:
            records = _tonbag_records(db, batch, inv)
    gross = sum((_dec(r["gross_kg"]) for r in records), Decimal(0))
    net = sum((_dec(r["net_kg"]) for r in records), Decimal(0))
    return {
        "batch": batch,
        "found": bool(records),
        "lot_registered": inv is not None,
        "lot_status": (inv or {}).get("status") or "",
        "lot_gross_kg": _kg(_dec((inv or {}).get("gross_weight"))),
        "records": records,
        "tonbags": sum(int(r["tonbags"]) for r in records),
        "gross_kg": _kg(gross),
        "net_kg": _kg(net),
        "source": records[0]["source"] if records else "",
    }


def judge_line(po_amount: Decimal, price_each: Decimal, our_gross_kg: Decimal, found: bool) -> Dict[str, Any]:
    """PO 금액 ↔ 우리 중량 기준 기대 금액을 비교해 판정한다."""
    if not found:
        return {"expected_amount": 0, "diff": 0, "implied_kg": None, "verdict": VERDICT_NO_RECORD}
    expected = (our_gross_kg / Decimal(1000) * price_each).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    diff = po_amount - expected
    implied_kg = (po_amount / price_each * 1000) if price_each else None
    if diff == 0:
        verdict = VERDICT_MATCH
    elif implied_kg is not None and abs(implied_kg - our_gross_kg) <= ROUNDING_TOLERANCE_KG:
        verdict = VERDICT_ROUNDING
    else:
        verdict = VERDICT_WEIGHT_MISMATCH
    return {
        "expected_amount": _won(expected),
        "diff": _won(diff),
        "implied_kg": _kg(implied_kg) if implied_kg is not None else None,
        "verdict": verdict,
    }


def reconcile_service_po(db, po) -> Dict[str, Any]:
    """ServicePOData ↔ DB 출고 기록 대조 결과(JSON 직렬화 가능)를 만든다.

    Args:
        db: fetchone/fetchall 을 가진 DB 객체 (engine.db)
        po: parsers.service_po_parser.ServicePOData
    """
    lines: List[Dict[str, Any]] = []
    counts = {VERDICT_MATCH: 0, VERDICT_ROUNDING: 0, VERDICT_WEIGHT_MISMATCH: 0, VERDICT_NO_RECORD: 0}
    for i, ln in enumerate(po.lines, 1):
        ours = find_outbound_records(db, ln.batch)
        judged = judge_line(_dec(ln.amount), _dec(ln.price_each), _dec(ours["gross_kg"]), ours["found"])
        counts[judged["verdict"]] += 1
        note = ""
        if not ours["found"]:
            note = ("배치 번호를 PO 에서 못 읽음" if not ln.batch
                    else (f"LOT 등록됨(상태 {ours['lot_status']}) — 출고 확정 기록 없음" if ours["lot_registered"]
                          else "LOT 자체가 DB 에 없음"))
        elif judged["verdict"] == VERDICT_ROUNDING:
            note = (f"PO 수량 {ln.quantity}{ln.unit} 는 반올림 표시 — 금액 기준 중량 {judged['implied_kg']}kg "
                    f"vs 우리 {ours['gross_kg']}kg ({judged['diff']:+}원)")
        elif judged["verdict"] == VERDICT_WEIGHT_MISMATCH:
            note = f"우리 총중량 {ours['gross_kg']}kg 기준 기대 금액 {judged['expected_amount']:,}원 ({judged['diff']:+}원)"
        lines.append({
            "line": i,
            "material": ln.material,
            "description": ln.description,
            "item_description": ln.item_description,
            "batch": ln.batch,
            "po_quantity": float(_dec(ln.quantity)),
            "unit": ln.unit,
            "price_each": float(_dec(ln.price_each)),
            "po_amount": _won(_dec(ln.amount)),
            "currency": ln.currency,
            "po_net_kg": _kg(_dec(ln.net_weight_kg)),
            "po_gross_kg": _kg(_dec(ln.gross_weight_kg)),
            "our_gross_kg": ours["gross_kg"],
            "our_net_kg": ours["net_kg"],
            "our_tonbags": ours["tonbags"],
            "our_source": ours["source"],
            "our_records": ours["records"],
            "weight_diff_kg": _kg(_dec(ours["gross_kg"]) - _dec(ln.gross_weight_kg)) if ours["found"] else None,
            "expected_amount": judged["expected_amount"],
            "diff": judged["diff"],
            "implied_kg": judged["implied_kg"],
            "verdict": judged["verdict"],
            "note": note,
        })
    summary = {
        "lines": len(lines),
        "matched": counts[VERDICT_MATCH],
        "rounding": counts[VERDICT_ROUNDING],
        "mismatch": counts[VERDICT_WEIGHT_MISMATCH],
        "missing": counts[VERDICT_NO_RECORD],
        "ok": bool(lines) and counts[VERDICT_WEIGHT_MISMATCH] == 0 and counts[VERDICT_NO_RECORD] == 0,
    }
    return {"lines": lines, "summary": summary}
