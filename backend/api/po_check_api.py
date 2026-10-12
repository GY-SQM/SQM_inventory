# -*- coding: utf-8 -*-
"""
SQM v9.1 — SQM PO 대조 API
POST /api/po/check : SQM SERVICE PURCHASE ORDER PDF 업로드 → 파싱 → 배치별 출고 총중량·금액 대조

흐름: PDF(multipart) → parsers.service_po_parser.parse_service_po
      → engine_modules.po_reconcile.reconcile_service_po(engine.db, po)
업로드 파일은 임시 폴더에 잠깐 저장했다가 응답 전에 지운다(실데이터를 저장소에 남기지 않음).
"""
import logging
import os
import tempfile
import traceback

from fastapi import APIRouter, File, HTTPException, UploadFile

from core.error_helpers import safe_internal_error

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/po", tags=["po"])

MAX_PO_PDF_BYTES = 10 * 1024 * 1024   # PO 한 장은 수백 KB — 10MB 면 충분


def _read_pdf_upload(file: UploadFile) -> bytes:
    """업로드 검증(파일명·크기·PDF 매직). 문제면 400 + 한글 안내."""
    name = (file.filename or "").strip()
    if not name:
        raise HTTPException(400, "파일명이 없습니다. PO PDF 파일을 선택해 주세요.")
    if not name.lower().endswith(".pdf"):
        raise HTTPException(400, f"PDF 파일만 올릴 수 있습니다. (받은 파일: {name})")
    content = file.file.read(MAX_PO_PDF_BYTES + 1)
    if not content:
        raise HTTPException(400, "빈 파일입니다. PO PDF 를 다시 선택해 주세요.")
    if len(content) > MAX_PO_PDF_BYTES:
        raise HTTPException(400, f"파일이 너무 큽니다 (최대 {MAX_PO_PDF_BYTES // (1024 * 1024)}MB). PO 한 장짜리 PDF 를 올려 주세요.")
    if content[:5] != b"%PDF-":
        raise HTTPException(400, "PDF 형식이 아닙니다. SQM 구매 주문서(PO) PDF 를 올려 주세요.")
    return content


@router.post("/check", summary="🧾 SQM PO 대조 — PO PDF ↔ 출고 기록(배치별 총중량·금액)")
def po_check(file: UploadFile = File(...)):
    """PO PDF 를 읽어 줄마다 배치(LOT)의 우리 출고 총중량과 금액을 맞춰 본다.

    응답 data:
        po      : 머리 정보(PO 번호·날짜·공급자·합계) + 파서 경고
        check   : 파서의 수량×단가 점검(check_amounts) 결과
        lines   : 줄별 PO 수량·단가·금액·총중량, 우리 출고 총중량, 기대 금액, 차이, 판정
        summary : 판정 집계
    """
    content = _read_pdf_upload(file)

    try:
        from backend.api import engine, ENGINE_AVAILABLE
    except Exception as e:
        raise safe_internal_error(e, op="PO 대조 엔진 로드")
    if not ENGINE_AVAILABLE or engine is None or getattr(engine, "db", None) is None:
        raise HTTPException(500, "재고 엔진을 쓸 수 없어 출고 기록을 조회하지 못합니다.")

    from parsers.service_po_parser import parse_service_po
    from engine_modules.po_reconcile import reconcile_service_po

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        logger.info("[po-check] 수신: %s (%d bytes)", file.filename, len(content))

        try:
            po = parse_service_po(tmp_path)
        except Exception:
            logger.error("[po-check] PO PDF 파싱 실패: %s\n%s", file.filename, traceback.format_exc())
            raise HTTPException(400, "PO PDF 를 읽지 못했습니다. 글자가 있는(스캔본 아닌) SQM 구매 주문서인지 확인해 주세요.")
        if not po.lines:
            raise HTTPException(400, "PO 에서 주문 줄을 찾지 못했습니다. " + " / ".join(po.warnings or ["양식을 확인해 주세요."]))

        try:
            result = reconcile_service_po(engine.db, po)
        except Exception as e:
            raise safe_internal_error(e, op="PO 출고 기록 대조")

        head = po.to_dict()
        check = head.pop("check")
        head.pop("lines", None)
        summary = result["summary"]
        msg = (f"PO {po.po_number}: {summary['lines']}줄 — 일치 {summary['matched']} · 표시 반올림 {summary['rounding']}"
               f" · 중량 불일치 {summary['mismatch']} · 출고 기록 없음 {summary['missing']}")
        logger.info("[po-check] %s", msg)
        return {
            "ok": True,
            "data": {
                "filename": file.filename,
                "po": head,
                "check": check,
                "lines": result["lines"],
                "summary": summary,
            },
            "message": msg,
        }
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError as e:
                logger.warning("[po-check] 임시 파일 삭제 실패: %s (%s)", tmp_path, e)
