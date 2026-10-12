# -*- coding: utf-8 -*-
"""
SQM Service Purchase Order 파서 회귀 테스트 — [검증] 가상 데이터만 쓴다.

검증:
  1. 머리 정보(PO 번호·날짜·공급자·VAT·지급 조건)와 주문 줄·하위 품목·배치·중량 추출
  2. 합계 줄(소계·부가세·합계) 추출
  3. check_amounts: 표시 수량 반올림(5.13 × 3,000 = 15,390 vs 15,393)을 "불일치" 가 아닌 "표시 반올림" 으로 판정
  4. 진짜 불일치(금액이 수량×단가와 크게 다름)와 부가세 오류는 issues 로 잡힘
  5. 글자 없는 텍스트 → warnings, 줄 0개
"""
import os
import sys
from decimal import Decimal


sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from parsers.service_po_parser import parse_service_po_text, ServicePOData  # noqa: E402

# 실제 양식과 같은 배치이되 숫자·이름은 가상([검증])
VIRTUAL_PO = """
SERVICE PURCHASE ORDER                                   Page 1 of 1
Purchase Order        4600009999              Supplier name   [검증] GY LOGIS CO LTD
Reference ID          80019999                               174, Hangman 3-ro Gwangyang-si
Date                  17.06.2026
Supplier reference
Supplier name         [검증] GY LOGIS CO LTD    VAT Number      1234567890
Delivery terms
Mode of Delivery      N/A(EXW)
Terms of payment      30 days after invoice date
Contact Person        Test Person
Phone
E-mail                test.person@example.com

Material  Description                 Delivery     Quantity Unit   Price Each  Disc.  Disc %   Amount Currency VAT %
70010022  Outbound FOT Charge (LC)    17.06.2026   5.13 PC         3,000       0      0        15,393 KRW      10
Material  Description                              Quantity  Unit
30000008  LIT MIC 9000.00 CL-500/CL-P1000PL                5  MT
                                   Plant          Batch        Sto. Loc       Quantity
                                   GY logistics   1126099999   GY logistics   5
Packing Information                Weight Information
Packing                    Qty     Net weight      5,000 KG
Big bag 500 kg net         10      Gross weight    5,130 KG
Plastic pallet 1000 kgs    5
Purchase Subtotal Amount   Total Discount   Charges   VAT    Total  Currency
15,393   0   0   1,539   16,932   KRW
"""


def test_header_and_line_extraction():
    po = parse_service_po_text(VIRTUAL_PO)
    assert po.po_number == "4600009999"
    assert po.reference_id == "80019999"
    assert str(po.po_date) == "2026-06-17"
    assert po.supplier_vat == "1234567890"
    assert po.payment_terms == "30 days after invoice date"
    assert po.contact_email == "test.person@example.com"
    assert len(po.lines) == 1
    ln = po.lines[0]
    assert ln.material == "70010022" and ln.description == "Outbound FOT Charge (LC)"
    assert ln.quantity == Decimal("5.13") and ln.unit == "PC"
    assert ln.price_each == Decimal("3000") and ln.amount == Decimal("15393")
    assert ln.currency == "KRW" and ln.vat_pct == Decimal("10")
    assert ln.item_material == "30000008" and ln.item_description.startswith("LIT MIC 9000.00")
    assert ln.item_quantity == Decimal("5") and ln.item_unit == "MT"
    assert ln.batch == "1126099999" and ln.plant == "GY logistics"
    assert ln.net_weight_kg == Decimal("5000") and ln.gross_weight_kg == Decimal("5130")
    assert {p["type"]: p["qty"] for p in ln.packing} == {"Big bag 500 kg net": 10, "Plastic pallet 1000 kgs": 5}
    assert not [w for w in po.warnings if "줄" in w or "합계" in w]


def test_totals_extraction():
    po = parse_service_po_text(VIRTUAL_PO)
    assert (po.subtotal, po.total_discount, po.charges, po.vat, po.total, po.currency) == (
        Decimal("15393"), Decimal("0"), Decimal("0"), Decimal("1539"), Decimal("16932"), "KRW")


def test_check_amounts_display_rounding_is_not_a_mismatch():
    chk = parse_service_po_text(VIRTUAL_PO).check_amounts()
    assert chk["ok"], chk["issues"]
    line = chk["lines"][0]
    assert line["quantity_x_price"] == "15390" and line["diff"] == "3"
    assert line["verdict"].startswith("표시 반올림")
    assert line["implied_quantity"] == "5.1310"
    assert line["kg_implied_by_amount"] == "5131"      # 총중량 5,130 과 1kg 차이 → note 만
    assert "1kg 차이" in line["note"]


def test_check_amounts_real_mismatch_and_vat():
    bad = VIRTUAL_PO.replace("15,393 KRW      10", "16,393 KRW      10").replace("15,393   0   0   1,539   16,932", "16,393   0   0   1,539   17,932")
    chk = parse_service_po_text(bad).check_amounts()
    assert not chk["ok"]
    assert any("불일치" in e["verdict"] for e in chk["lines"])
    assert any("부가세" in s for s in chk["issues"])           # 16,393 × 10% = 1,639 ≠ 1,539
    assert any("1kg 넘게" in s for s in chk["issues"])


def test_empty_text_gives_warnings_not_crash():
    po = parse_service_po_text("")
    assert isinstance(po, ServicePOData)
    assert po.lines == [] and any("주문 줄" in w for w in po.warnings) and any("합계" in w for w in po.warnings)
    chk = po.check_amounts()
    assert chk["ok"] is True and chk["lines"] == []


def test_to_dict_is_json_safe():
    import json
    d = parse_service_po_text(VIRTUAL_PO).to_dict()
    json.dumps(d, ensure_ascii=False)
    assert d["po_number"] == "4600009999" and d["check"]["ok"] is True
