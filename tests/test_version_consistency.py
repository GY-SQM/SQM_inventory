# -*- coding: utf-8 -*-
"""버전 통일 원칙 회귀 테스트.

version.py 의 VERSION 과 다른 9.x.x.x 버전 문자열이
출시 스택(backend / frontend / main_webview)에 하드코딩되어 있으면 실패한다.
"""
import re
from pathlib import Path

from version import VERSION

ROOT = Path(__file__).resolve().parents[1]
SCAN_TARGETS = [
    ROOT / "main_webview.py",
    ROOT / "frontend" / "index.html",
    *sorted((ROOT / "backend").rglob("*.py")),
    *sorted(p for p in (ROOT / "frontend" / "js").rglob("*.js") if "_archive" not in p.parts),
]
# 화면/응답에 "표시되는" 버전만 대상.
# 변경이력 주석("v9.0.0 부터")·모듈 docstring 헤더("SQM v8.6.6 — ...")는 제외.
VERSION_PATTERNS = [
    re.compile(r"""["']?version["']?\s*[:=]\s*["'](\d+\.\d+\.\d+(?:\.\d+)?)["']""", re.I),
    re.compile(r"(?:SQM|S\.I\.M\.S)[^\n]{0,80}?\bv(\d+\.\d+\.\d+(?:\.\d+)?)\b"),
]


def test_no_stale_hardcoded_version():
    stale = []
    for path in SCAN_TARGETS:
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith(("#", "//")):
                continue
            found_all = VERSION_PATTERNS[0].findall(line)
            if any(mark in line for mark in ('"', "'", "<", "&nbsp;")):
                found_all += VERSION_PATTERNS[1].findall(line)
            for found in found_all:
                if found != VERSION:
                    stale.append(f"{path.relative_to(ROOT)}:{lineno}: {found}")
    assert not stale, f"version.py({VERSION})와 다른 버전 문자열:\n" + "\n".join(stale)


def test_api_reports_version_py():
    from backend.api import APP_VERSION, app

    assert APP_VERSION == VERSION
    assert app.version == VERSION
