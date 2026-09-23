# -*- coding: utf-8 -*-
"""업로드/AI 파싱 결과를 innerHTML 로 그릴 때 escapeHtml 누락 회귀 방지 (정적 검사)."""
import re
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "frontend" / "js"

# 파일/AI 에서 온 값이 escape 없이 문자열 연결되는 패턴
RAW_PATTERNS = [
    re.compile(r"\+\s*\(it\.(lot_no|tonbag_uid|note|actual_location|current_status|sub_lt|qty_kg)\s*\|\|"),
    re.compile(r"'\s*\+\s*item\.(lot_no|reason_code|reason_text)\s*\+\s*'"),
    re.compile(r"'<div>'\s*\+\s*it\.w\s*\+"),
]


def test_upload_and_adjust_results_are_escaped():
    offenders = []
    for name in ("sqm-upload-modals.js", "sqm-inline.js", "sqm-tonbag.js"):
        for lineno, line in enumerate((JS / name).read_text(encoding="utf-8").splitlines(), 1):
            if any(rx.search(line) for rx in RAW_PATTERNS):
                offenders.append(f"{name}:{lineno}: {line.strip()[:100]}")
    assert not offenders, "escapeHtml 누락:\n" + "\n".join(offenders)


def test_adjust_execute_checks_response_status():
    for name in ("sqm-inline.js", "sqm-tonbag.js"):
        src = (JS / name).read_text(encoding="utf-8")
        block = src[src.index("async function executeAdjustment"):]
        block = block[:1500]  # executeAdjustment 함수 본문 범위
        assert "!res.ok" in block, f"{name}: 조정 실행 응답 상태 검증 누락"
