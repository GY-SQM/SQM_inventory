# -*- coding: utf-8 -*-
"""
SQM 재고관리 시스템 - SQM Service Purchase Order(서비스 구매 주문서) 파서
=========================================================================

SQM(Soquimich LLC)이 GY LOGIS 에 보내는 "SERVICE PURCHASE ORDER" PDF 에서
금액·배치·중량을 뽑고, 수량 × 단가 = 금액 이 맞는지 점검한다.

쓰는 곳:
    >>> from parsers.service_po_parser import parse_service_po
    >>> po = parse_service_po("4600004352.pdf")
    >>> po.po_number, po.total, po.check_amounts()

    명령줄:  python -m parsers.service_po_parser 주문서.pdf [--json]

설계 메모:
    - 양식이 SAP 표준 PO 한 가지라 라벨(Purchase Order, Price Each …) 기준 정규식으로 뽑는다.
      글자 좌표는 쓰지 않으므로 PyMuPDF 가 없어도(pdfplumber) 동작한다.
    - 텍스트만 받는 parse_service_po_text() 를 따로 두어 PDF 없이 테스트한다.
    - 반올림 점검: PO 는 수량을 소수 둘째 자리까지만 보여 주므로
      표시 수량 × 단가 와 금액이 몇 원 어긋날 수 있다. check_amounts() 가 "표시 반올림" 인지
      "진짜 불일치" 인지 가려 준다.

작성자: Ruby (남기동)
버전: v9.1
"""
from __future__ import annotations

import json
import logging
import re
import sys
import traceback
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_NUM = r"-?[\d,]+(?:\.\d+)?"


def _to_decimal(s: Optional[str]) -> Decimal:
    """'15,393' / '5.13' / '' → Decimal. 숫자가 아니면 0."""
    if not s:
        return Decimal(0)
    try:
        return Decimal(s.replace(",", "").strip())
    except Exception:
        return Decimal(0)


def _to_date(s: str) -> Optional[date]:
    """'17.06.2026' (SAP dd.mm.yyyy) → date. 실패하면 None."""
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


@dataclass
class ServicePOLine:
    """주문 줄 한 개 (서비스 항목)"""
    material: str = ""               # 70010022
    description: str = ""            # Outbound FOT Charge (LC)
    delivery_date: Optional[date] = None
    quantity: Decimal = Decimal(0)   # 5.13 (표시값)
    unit: str = ""                   # PC
    price_each: Decimal = Decimal(0) # 3000
    discount: Decimal = Decimal(0)
    discount_pct: Decimal = Decimal(0)
    amount: Decimal = Decimal(0)     # 15393
    currency: str = "KRW"
    vat_pct: Decimal = Decimal(0)    # 10

    # 하위 품목 (실제 화물)
    item_material: str = ""          # 30000008
    item_description: str = ""       # LIT MIC 9000.00 CL-500/CL-P1000PL
    item_quantity: Decimal = Decimal(0)   # 5
    item_unit: str = ""              # MT
    plant: str = ""                  # GY logistics
    batch: str = ""                  # 1126022204
    storage_location: str = ""       # GY logistics
    batch_quantity: Decimal = Decimal(0)  # 5

    # 포장·중량
    packing: List[Dict[str, object]] = field(default_factory=list)  # [{"type": "Big bag 500 kg net", "qty": 10}, …]
    net_weight_kg: Decimal = Decimal(0)
    gross_weight_kg: Decimal = Decimal(0)


@dataclass
class ServicePOData:
    """SERVICE PURCHASE ORDER 한 장"""
    po_number: str = ""              # 4600004352
    reference_id: str = ""           # 80010017
    po_date: Optional[date] = None   # 2026-06-17
    supplier_name: str = ""          # GY LOGIS CO LTD
    supplier_vat: str = ""           # 4238103155
    mode_of_delivery: str = ""       # N/A(EXW)
    payment_terms: str = ""          # 30 days after invoice date
    contact_person: str = ""
    contact_email: str = ""
    lines: List[ServicePOLine] = field(default_factory=list)

    subtotal: Decimal = Decimal(0)   # 15393
    total_discount: Decimal = Decimal(0)
    charges: Decimal = Decimal(0)
    vat: Decimal = Decimal(0)        # 1539
    total: Decimal = Decimal(0)      # 16932
    currency: str = "KRW"

    warnings: List[str] = field(default_factory=list)

    # ── 점검 ───────────────────────────────────────────────
    def check_amounts(self) -> Dict[str, object]:
        """수량 × 단가 ↔ 금액, 소계 ↔ 줄 합, 부가세, 합계를 점검한다.

        Returns:
            {"ok": bool, "issues": [문구…], "lines": [{…줄별 계산…}]}
            줄별 "implied_quantity" 는 금액 ÷ 단가 — PO 가 소수 둘째 자리로 반올림해 보여 준
            수량의 '진짜 값' 추정치. 이 값이 표시 수량과 0.005 안이면 "표시 반올림" 으로 본다.
        """
        issues: List[str] = []
        out_lines: List[Dict[str, object]] = []
        line_sum = Decimal(0)
        for i, ln in enumerate(self.lines, 1):
            shown = (ln.quantity * ln.price_each).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            diff = ln.amount - shown
            implied_qty = (ln.amount / ln.price_each) if ln.price_each else Decimal(0)
            rounding_only = abs(implied_qty - ln.quantity) <= Decimal("0.005")
            entry = {
                "line": i,
                "description": ln.description,
                "quantity_shown": str(ln.quantity),
                "price_each": str(ln.price_each),
                "quantity_x_price": str(shown),
                "amount": str(ln.amount),
                "diff": str(diff),
                "implied_quantity": str(implied_qty.quantize(Decimal("0.0001"))) if ln.price_each else "",
                "gross_weight_kg": str(ln.gross_weight_kg),
                "verdict": "일치" if diff == 0 else ("표시 반올림(수량 소수 셋째 자리 이하)" if rounding_only else "불일치"),
            }
            if diff != 0 and not rounding_only:
                issues.append(f"{i}줄 {ln.description}: 수량 {ln.quantity} × 단가 {ln.price_each} = {shown} 인데 금액은 {ln.amount} ({diff:+})")
            # 단가 기준이 총중량 톤이면 implied_qty × 1000 ≈ gross_weight_kg
            if ln.gross_weight_kg and ln.price_each:
                kg_from_amount = (implied_qty * 1000).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
                entry["kg_implied_by_amount"] = str(kg_from_amount)
                if abs(kg_from_amount - ln.gross_weight_kg) > 1:
                    issues.append(f"{i}줄: 금액이 뜻하는 중량 {kg_from_amount}kg 과 총중량 {ln.gross_weight_kg}kg 이 1kg 넘게 다름")
                elif kg_from_amount != ln.gross_weight_kg:
                    entry["note"] = f"금액 기준 중량 {kg_from_amount}kg vs 총중량 {ln.gross_weight_kg}kg (1kg 차이 — 송장 발행 전 어느 쪽인지 확인)"
            out_lines.append(entry)
            line_sum += ln.amount
        if self.lines and line_sum != self.subtotal:
            issues.append(f"줄 합 {line_sum} ≠ 소계 {self.subtotal}")
        if self.lines:
            vat_pct = self.lines[0].vat_pct
            expect_vat = (self.subtotal * vat_pct / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            if expect_vat != self.vat:
                issues.append(f"부가세 {vat_pct}% 기대 {expect_vat} ≠ 표기 {self.vat}")
        if self.subtotal - self.total_discount + self.charges + self.vat != self.total:
            issues.append(f"소계 {self.subtotal} - 할인 {self.total_discount} + 추가 {self.charges} + 부가세 {self.vat} ≠ 합계 {self.total}")
        return {"ok": not issues, "issues": issues, "lines": out_lines}

    def to_dict(self) -> Dict[str, object]:
        def conv(o):
            if isinstance(o, Decimal):
                return str(o)
            if isinstance(o, date):
                return o.isoformat()
            if isinstance(o, dict):
                return {k: conv(v) for k, v in o.items()}
            if isinstance(o, list):
                return [conv(v) for v in o]
            return o
        d = conv(asdict(self))
        d["check"] = self.check_amounts()
        return d


# ── 텍스트 → 데이터 ─────────────────────────────────────────
_LABELS = {
    "po_number":        r"Purchase\s*Order\s*[:\s]\s*(\d{6,})",
    "reference_id":     r"Reference\s*ID\s*[:\s]\s*(\d+)",
    "po_date":          r"\bDate\s*[:\s]\s*(\d{2}\.\d{2}\.\d{4})",
    "supplier_vat":     r"VAT\s*Number\s*[:\s]\s*(\d+)",
    "mode_of_delivery": r"Mode\s*of\s*Delivery\s*[:\s]\s*(\S.*?)(?:\n|  )",
    "payment_terms":    r"Terms\s*of\s*payment\s*[:\s]\s*(\S.*?)(?:\n|  )",
    "contact_person":   r"Contact\s*Person\s*[:\s]\s*(\S.*?)(?:\n|  )",
    "contact_email":    r"E-?mail\s*[:\s]\s*(\S+@\S+)",
}

# 주문 줄: 자재번호(8자리) 설명 납기 수량 단위 단가 할인 할인% 금액 통화 부가세%
_LINE_RE = re.compile(
    rf"^\s*(?P<material>\d{{8}})\s+(?P<desc>.+?)\s+(?P<date>\d{{2}}\.\d{{2}}\.\d{{4}})\s+"
    rf"(?P<qty>{_NUM})\s+(?P<unit>[A-Z]{{1,4}})\s+(?P<price>{_NUM})\s+(?P<disc>{_NUM})\s+(?P<discpct>{_NUM})\s+"
    rf"(?P<amount>{_NUM})\s+(?P<cur>[A-Z]{{3}})\s+(?P<vat>{_NUM})\s*$",
    re.M,
)
# 하위 품목: 자재번호 설명 수량 단위  (예: 30000008 LIT MIC 9000.00 CL-500/CL-P1000PL 5 MT)
_ITEM_RE = re.compile(rf"^\s*(?P<material>\d{{8}})\s+(?P<desc>.+?)\s+(?P<qty>{_NUM})\s+(?P<unit>MT|KG|PC|EA)\s*$", re.M)
# 배치 줄: Plant Batch Sto.Loc Quantity 값 줄 (예: GY logistics 1126022204 GY logistics 5)
_BATCH_RE = re.compile(rf"^\s*(?P<plant>[A-Za-z][\w ]*?)\s+(?P<batch>\d{{8,12}})\s+(?P<sloc>[A-Za-z][\w ]*?)\s+(?P<qty>{_NUM})\s*$", re.M)
# 포장 줄은 옆 칸(Weight Information)과 한 줄로 뽑힐 수 있어, 수량 뒤는 "2칸 이상 공백 또는 줄 끝" 으로 끊는다
# 공백이 한 칸으로 합쳐진 추출(pymupdf, pdfplumber layout 없음)도 받도록 "Net/Gross weight" 앞에서도 끊는다
_PACK_RE = re.compile(r"^\s*(?P<type>(?:Big bag|Plastic pallet|Pallet|Bag|Box|Drum|Container)[^\n]*?)\s+(?P<qty>\d+)(?=\s{2,}|\s*$|\s+(?:Net|Gross)\s+weight)", re.M | re.I)
_NET_RE = re.compile(rf"Net\s*weight\s*[:\s]\s*({_NUM})\s*KG", re.I)
_GROSS_RE = re.compile(rf"Gross\s*weight\s*[:\s]\s*({_NUM})\s*KG", re.I)
# 합계 줄: 소계 할인 추가비용 부가세 합계 통화
_TOTALS_RE = re.compile(rf"^\s*({_NUM})\s+({_NUM})\s+({_NUM})\s+({_NUM})\s+({_NUM})\s+([A-Z]{{3}})\s*$", re.M)


def parse_service_po_text(text: str) -> ServicePOData:
    """PDF 에서 뽑은 텍스트(페이지 합친 것)로 ServicePOData 를 만든다. 못 찾은 항목은 warnings 에 남긴다."""
    po = ServicePOData()
    for key, pat in _LABELS.items():
        m = re.search(pat, text, re.I)
        if not m:
            po.warnings.append(f"{key} 를 못 찾음")
            continue
        val = m.group(1).strip()
        if key == "po_date":
            po.po_date = _to_date(val)
        else:
            setattr(po, key, val)
    m = re.search(r"Supplier\s*name\s*[:\s]\s*(\S.*?)(?:\n|  )", text, re.I)
    if m:
        po.supplier_name = m.group(1).strip()

    for lm in _LINE_RE.finditer(text):
        ln = ServicePOLine(
            material=lm["material"], description=lm["desc"].strip(), delivery_date=_to_date(lm["date"]),
            quantity=_to_decimal(lm["qty"]), unit=lm["unit"], price_each=_to_decimal(lm["price"]),
            discount=_to_decimal(lm["disc"]), discount_pct=_to_decimal(lm["discpct"]),
            amount=_to_decimal(lm["amount"]), currency=lm["cur"], vat_pct=_to_decimal(lm["vat"]),
        )
        # 이 줄 뒤 ~ 다음 주문 줄(또는 합계) 사이가 하위 정보 구역
        rest = text[lm.end():]
        nxt = _LINE_RE.search(rest)
        block = rest[: nxt.start()] if nxt else rest
        im = _ITEM_RE.search(block)
        if im and im["material"] != ln.material:
            ln.item_material, ln.item_description = im["material"], im["desc"].strip()
            ln.item_quantity, ln.item_unit = _to_decimal(im["qty"]), im["unit"]
        bm = _BATCH_RE.search(block)
        if bm:
            ln.plant, ln.batch, ln.storage_location = bm["plant"].strip(), bm["batch"], bm["sloc"].strip()
            ln.batch_quantity = _to_decimal(bm["qty"])
        ln.packing = [{"type": pm["type"].strip(), "qty": int(pm["qty"])} for pm in _PACK_RE.finditer(block)]
        nm, gm = _NET_RE.search(block), _GROSS_RE.search(block)
        if nm:
            ln.net_weight_kg = _to_decimal(nm.group(1))
        if gm:
            ln.gross_weight_kg = _to_decimal(gm.group(1))
        po.lines.append(ln)
    if not po.lines:
        po.warnings.append("주문 줄을 못 찾음 (양식이 바뀌었거나 글자가 그림으로 된 PDF)")

    tm = None
    for tm in _TOTALS_RE.finditer(text):      # 마지막 합계 줄이 문서 합계
        pass
    if tm:
        po.subtotal, po.total_discount, po.charges, po.vat, po.total = (_to_decimal(tm.group(i)) for i in range(1, 6))
        po.currency = tm.group(6)
    else:
        po.warnings.append("합계 줄을 못 찾음")
    return po


def parse_service_po(pdf_path: str) -> ServicePOData:
    """PDF 파일 → ServicePOData. 텍스트 추출은 core.pdf_engine(pymupdf/pdfplumber) → pdfplumber 순으로 시도."""
    pages: List[str] = []
    try:                                     # 1순위: pdfplumber layout=True (칸 사이 공백을 지켜 포장 줄까지 잘 읽힘)
        import pdfplumber
        with pdfplumber.open(pdf_path) as pdf:
            pages = [(p.extract_text(layout=True) or "") for p in pdf.pages]
    except ImportError:
        pass
    except Exception:
        logger.warning("[PO 파서] pdfplumber 실패, core.pdf_engine 으로 재시도\n%s", traceback.format_exc())
    if not any(p.strip() for p in pages):    # 2순위: 프로그램 공용 엔진 (pymupdf)
        from core.pdf_engine import pdf_to_text
        pages = pdf_to_text(pdf_path)
    text = "\n".join(pages)
    if not text.strip():
        po = ServicePOData()
        po.warnings.append("PDF 에 글자가 없음 (스캔본) — OCR 필요")
        return po
    return parse_service_po_text(text)


def _main(argv: List[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print("사용: python -m parsers.service_po_parser 주문서.pdf [--json]")
        return 1
    try:
        po = parse_service_po(argv[0])
    except Exception as e:
        print(f"[오류] {e}")
        logger.error("PO 파싱 실패\n%s", traceback.format_exc())
        return 2
    if "--json" in argv:
        print(json.dumps(po.to_dict(), ensure_ascii=False, indent=2))
        return 0
    chk = po.check_amounts()
    print(f"PO {po.po_number}  날짜 {po.po_date}  공급자 {po.supplier_name}  VAT {po.supplier_vat}")
    for e in chk["lines"]:
        print(f"  {e['line']}줄 {e['description']}: 수량 {e['quantity_shown']} × {e['price_each']} = {e['quantity_x_price']} | 금액 {e['amount']} | {e['verdict']}")
        if e.get("note"):
            print(f"     ※ {e['note']}")
    print(f"  소계 {po.subtotal}  부가세 {po.vat}  합계 {po.total} {po.currency}")
    for ln in po.lines:
        print(f"  배치 {ln.batch}  {ln.item_description}  {ln.item_quantity}{ln.item_unit}  순중량 {ln.net_weight_kg}kg  총중량 {ln.gross_weight_kg}kg")
    print("  점검:", "이상 없음" if chk["ok"] else " / ".join(chk["issues"]))
    for w in po.warnings:
        print("  경고:", w)
    return 0 if chk["ok"] else 3


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
