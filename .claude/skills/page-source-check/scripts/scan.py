#!/usr/bin/env python3
"""page-source-check scanner.

사용:
  python3 scan.py https://example.com          # 누구나 볼 수 있는 소스만 점검
  python3 scan.py https://example.com --own    # 내 사이트: 설정 파일 노출, Supabase 읽기 권한까지 확인
  python3 scan.py ./dist                       # 배포 전 빌드 폴더 점검
  python3 scan.py ./내-프로젝트                 # 프로젝트 폴더: 키 파일·DB 규칙·결제·사용량 제한·서버 로그까지

표준 라이브러리만 쓴다. 결과는 마크다운 표로 출력하고, 비밀키는 앞 4자리만 보여 준다.
"""
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

UA = "Mozilla/5.0 (page-source-check)"
MAX_PAGES = 20
MAX_ASSETS = 40
TIMEOUT = 15

# ---------- 찾을 것 ----------
SECRET_PATTERNS = [
    ("OpenAI 키", re.compile(r"(?<![A-Za-z0-9_\-])sk-(?:proj|svcacct|admin)-[A-Za-z0-9_\-]{40,}|(?<![A-Za-z0-9_\-])sk-[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20}")),
    ("Anthropic 키", re.compile(r"(?<![A-Za-z0-9_\-])sk-ant-(?:api|admin)\d\d-[A-Za-z0-9_\-]{60,}")),
    ("Stripe 비밀키", re.compile(r"(?:sk|rk)_live_[A-Za-z0-9]{16,}")),
    ("AWS 키", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub 토큰", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}")),
    ("Slack 토큰", re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("SendGrid 키", re.compile(r"SG\.[A-Za-z0-9_\-]{22}\.[A-Za-z0-9_\-]{43}")),
    ("Resend 메일 키", re.compile(r"(?<![A-Za-z0-9_])re_[A-Za-z0-9]{8}_[A-Za-z0-9]{20,}")),
    ("Brevo 메일 키", re.compile(r"xkeysib-[a-f0-9]{64}-[A-Za-z0-9]{16}")),
    ("Mailgun 키", re.compile(r"(?<![A-Za-z0-9])key-[0-9a-f]{32}(?![0-9a-f])")),
    ("토스페이먼츠 시크릿 키", re.compile(r"live_sk_[A-Za-z0-9]{20,}")),
    ("개인 키(PRIVATE KEY)", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]
PASSWORD = re.compile(r"""(?i)\b(?:password|passwd|pwd|비번|비밀번호)\s*[:=]\s*["']([^"'\s]{6,})["']""")
PASSWORD_FAKE = re.compile(r"(?i)^(password|passwd|pwd|\*+|x+|placeholder|current-password|new-password|text|string|hidden|required|.*\$\{.*)$")
GOOGLE_KEY = re.compile(r"AIza[0-9A-Za-z_\-]{35}")
JWT = re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")
SUPABASE_URL = re.compile(r"https://[a-z0-9]{10,40}\.supabase\.co")
SUPABASE_NEWKEY = re.compile(r"sb_(secret|publishable)_[A-Za-z0-9_\-]{10,}")

PHONE = re.compile(r"(?<![\d\-.])(?:\+82[-.\s]?|0)1[016789]([-.\s])\d{3,4}\1\d{4}(?![\d\-.])")
PHONE_FAKE = re.compile(r"(0000|1234[-.\s]5678|1111|9999|xxxx)")
RRN = re.compile(r"\b\d{6}-[1-4]\d{6}\b")
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@(?:gmail|naver|daum|hanmail|kakao|nate|hotmail|outlook|icloud|yahoo)\.[a-z.]+")

FIREBASE_DB = re.compile(r"https://([a-z0-9\-]+)(?:-default-rtdb)?\.(?:firebaseio\.com|[a-z0-9\-]+\.firebasedatabase\.app)")
OLD_LIBS = [
    ("jQuery", re.compile(r"jquery[.\-/@]?v?(\d+\.\d+\.\d+)", re.I), (3, 5, 0), "3.5 미만은 알려진 XSS 취약점이 있어요(CVE-2020-11022). 최신 버전으로 올리세요"),
    ("Bootstrap", re.compile(r"bootstrap[.\-/@]?v?(\d+\.\d+\.\d+)", re.I), (3, 4, 1), "3.4.1 미만은 알려진 XSS 취약점이 있어요. 최신 버전으로 올리세요"),
    ("AngularJS", re.compile(r"angular(?:js)?[.\-/@]v?(1\.\d+\.\d+)", re.I), (2, 0, 0), "AngularJS 1.x는 2022년에 지원이 끝나 보안 패치가 없어요"),
    ("Lodash", re.compile(r"lodash[.\-/@]v?(\d+\.\d+\.\d+)", re.I), (4, 17, 21), "4.17.21 미만은 알려진 취약점이 있어요"),
]
THIRD_PARTY = {
    "googletagmanager.com": "구글 태그 관리자/애널리틱스", "google-analytics.com": "구글 애널리틱스",
    "connect.facebook.net": "메타 픽셀", "t1.kakaocdn.net": "카카오", "developers.kakao.com": "카카오",
    "cdn.channel.io": "채널톡", "wcs.naver.net": "네이버 애널리틱스", "static.hotjar.com": "핫자",
    "clarity.ms": "마이크로소프트 클래리티", "js.stripe.com": "스트라이프", "cdn.iamport.kr": "아임포트(포트원)",
    "js.tosspayments.com": "토스페이먼츠", "cdn.amplitude.com": "앰플리튜드", "cdn.mxpnl.com": "믹스패널",
    "browser.sentry-cdn.com": "센트리(오류 수집)", "ingest.sentry.io": "센트리(오류 수집)", "cdn.logrocket.io": "로그로켓(화면 녹화)",
    "cdn.lr-ingest.io": "로그로켓(화면 녹화)", "fullstory.com": "풀스토리(화면 녹화)", "smartlook.com": "스마트룩(화면 녹화)",
    "mouseflow.com": "마우스플로(화면 녹화)",
}
RECORDERS = ("센트리", "로그로켓", "풀스토리", "스마트룩", "마우스플로", "핫자", "마이크로소프트 클래리티")
INTERNAL = re.compile(r"(?:/Users/[A-Za-z0-9._\-]+|[A-Z]:\\\\Users\\\\|localhost:\d{2,5}|127\.0\.0\.1:\d{2,5}|staging\.[a-z0-9.\-]+|\.vercel\.app/preview)")
SOURCEMAP = re.compile(r"sourceMappingURL=([^\s'\"*]+\.map)")
# 확인용 출력 코드에 입력값·개인정보가 들어간 것
CONSOLE_PII = re.compile(r"console\.(?:log|info|debug|table|dir)\(([^;\n()]{0,120}?\b(?:formData|form\.\w+|values|payload|req\.body|event\.body|request\.body|body|email|phone|tel|password|passwd|customer|userData|userInfo)\b[^;\n()]{0,60}|[^;\n()]{0,120}?(?:연락처|전화번호|이메일|비밀번호)[^;\n()]{0,60})\)", re.I)
# 서버 코드가 받은 요청을 통째로 기록
SERVER_LOG_BODY = re.compile(r"console\.(?:log|info|error|warn)\([^;\n]{0,80}(?:req\.body|event\.body|request\.body|await\s+req(?:uest)?\.json\(\)|JSON\.stringify\(\s*(?:req|event|request|body|data|payload)\b)", re.I)
# 브라우저에서 AI 회사 API를 바로 부르는 코드
AI_DIRECT = re.compile(r"https://(api\.openai\.com|api\.anthropic\.com|generativelanguage\.googleapis\.com|api\.groq\.com|api\.mistral\.ai|api\.perplexity\.ai)")
PUBLIC_ENV_SECRET = re.compile(r"\b((?:NEXT_PUBLIC|VITE|EXPO_PUBLIC|REACT_APP|PUBLIC|NUXT_PUBLIC)_[A-Z0-9_]*(?:SECRET|SERVICE_ROLE|PRIVATE|OPENAI|ANTHROPIC|CLAUDE|GEMINI|STRIPE_SK|SK_LIVE|ADMIN)[A-Z0-9_]*)\b")
TABLE_FROM = re.compile(r"""\.from\(\s*["'`]([A-Za-z_][A-Za-z0-9_]{1,60})["'`]\s*\)""")
# 화면 코드에서 명단을 불러오는 표 (.from("x").select)
TABLE_SELECT = re.compile(r"""\.from\(\s*["'`]([A-Za-z_][A-Za-z0-9_]{1,60})["'`]\s*\)\s*\.select""")
# 고객 신청·문의·예약처럼 보이는 표 이름
FORM_TABLE_WORDS = re.compile(r"consult|inquir|contact|lead|appl(?:y|ica)|reserv|booking|regist|request|submission|quote|customer|order|signup|문의|상담|신청|예약|견적|고객", re.I)
# 관리자 로그인 비밀번호를 화면 코드에 글자로 박아 비교 (weak_password 등 라이브러리 잡음 제외)
ADMIN_PW_CLIENT = re.compile(r"""(?<![a-z_])(?:admin_?pw|admin_?pass(?:word)?|adminPassword|passcode|관리자\s*비밀번호)\s*(?:===|==)\s*["'`][^"'`\n]{3,40}["'`]""", re.I)
# 비밀번호 확인을 브라우저에서 (=== row.password 형태)
PW_CLIENT_CMP = re.compile(r"""(?:===|==)\s*\w{1,20}\.(?:password|passwd|pw)\b""")
# 압축된 코드: const a="admin",b="1234"; … r===a&&s===b (아이디·비밀번호 상수 비교)
MIN_CRED_CMP = re.compile(r"""\b\w{1,3}\s*===\s*([A-Za-z_$][\w$]{0,30})\s*&&\s*\w{1,3}\s*===\s*([A-Za-z_$][\w$]{0,30})""")
LOGIN_WORDS = re.compile(r"(?i)비밀번호|password|passwd|로그인|login|admin")
# 화면 코드가 고객 표를 불러와 그대로 console에 찍는 경우
SELECT_THEN_LOG = re.compile(r"""\.from\(\s*["'`]([A-Za-z0-9_]+)["'`]\s*\)\s*\.select\([^)]*\)(?:(?!\.from\(|\bfunction\b).){0,260}?console\.(?:log|info|debug)\(""", re.S)
FIREBASE_BUCKET = re.compile(r"""storageBucket["']?\s*:\s*["']([a-z0-9.\-]+\.(?:appspot\.com|firebasestorage\.app))["']""")

COMMENT_HTML = re.compile(r"<!--(.*?)-->", re.S)
COMMENT_BLOCK = re.compile(r"/\*(?![!*])\s(.*?)\s\*/", re.S)          # /*! 라이선스 주석은 뺌
COMMENT_LINE = re.compile(r"(?<![:\"'=\\])//(?!/)\s*([^\n]{3,})")  # https:// 등은 뺌

MEMO_WORDS = re.compile(
    r"(?i)(\btodo\b|fixme|임시|테스트|지울 것|삭제할|나중에|대표님|사장님|실장|고객이|고객 요청|신청자|견적|단가|마진|원가 대비|비번|비밀번호|password|관리자 페이지|"
    r"요청하신|요청으로|프롬프트|chatgpt|claude|수정본|시안|\d차 수정|20\d\d-\d\d-\d\d)"
)
# 사람이 쓴 문장으로 보이는 HTML 주석: 한글이 있거나, 영어 단어가 세 개 이상
HTML_COMMENT_TEXT = re.compile(r"[가-힣]|(?:\b[A-Za-z]{2,}\b.*){3}")
NORMAL_COMMENT = re.compile(r"(?i)^\s*(\[if |<!\[endif|google tag manager|end |/?(header|footer|nav|section|main)\b|#?\s*$)|litespeed|@license|copyright|generated by|page cached|minified|webflow|wordpress|wix|cafe24|imweb|framer")

# (주소, 이름, 진짜 그 파일인지 가려내는 내용). 없는 주소에도 첫 화면을 돌려주는 사이트(SPA)의 오탐을 막는다.
_ENV = r"(?m)^\s*(?:export\s+)?[A-Z][A-Z0-9_]*\s*=\s*\S"
_SQL = r"(?i)CREATE TABLE|INSERT INTO|PostgreSQL database dump|MySQL dump"
CONFIG_PATHS = [
    ("/.env", "환경 변수 파일", _ENV), ("/.env.local", "환경 변수 파일", _ENV), ("/.env.production", "환경 변수 파일", _ENV),
    ("/.env.development", "환경 변수 파일", _ENV), ("/.env.backup", "환경 변수 파일", _ENV),
    ("/.git/HEAD", "깃 저장소", r"^\s*ref: refs/"), ("/.git/config", "깃 저장소 설정", r"\[core\]"),
    ("/.npmrc", "npm 설정(토큰이 있을 수 있음)", r"_authToken|//registry"), ("/docker-compose.yml", "도커 설정", r"(?m)^services:\s*$"),
    ("/backup.sql", "DB 백업 파일", _SQL), ("/dump.sql", "DB 백업 파일", _SQL), ("/db.sql", "DB 백업 파일", _SQL),
    ("/wp-config.php.bak", "워드프레스 설정 백업", r"DB_PASSWORD"), ("/.DS_Store", "맥 폴더 정보 파일", r"Bud1"),
]
# 테스트·관리자·문서 주소. 첫 화면과 다른 내용이 로그인 없이 열리면 알린다.
FORGOTTEN_PATHS = ["/admin", "/admin/", "/test", "/test/", "/dev", "/staging", "/old", "/backup", "/dashboard",
                   "/preview", "/demo", "/tmp", "/manager", "/관리자"]
DEBUG_PATHS = [("/docs", "API 문서 화면(Swagger)", r"(?i)swagger-ui"), ("/openapi.json", "API 명세 파일", r'"(openapi|swagger)"\s*:\s*"\d'),
               ("/swagger.json", "API 명세 파일", r'"(openapi|swagger)"\s*:\s*"\d'), ("/graphql", "GraphQL 시험 화면", r"(?i)graphiql|graphql-playground|apollo sandbox"),
               ("/phpinfo.php", "PHP 서버 정보", r"(?i)<title>phpinfo\(\)|PHP Version \d"), ("/server-status", "서버 상태 화면", r"(?i)Apache Server Status")]
LISTING_DIRS = ["/uploads/", "/files/", "/backup/", "/backups/", "/images/", "/static/", "/tmp/"]
ERROR_SIGS = [("Node.js 오류 내용", r"at \S+ \((?:/|[A-Za-z]:\\)[^)]*:\d+:\d+\)"), ("파이썬 오류 내용", r"Traceback \(most recent call last\)"),
              ("SQL 오류", r"(?i)SQLSTATE\[|syntax error at or near|You have an error in your SQL syntax"),
              ("서버 파일 경로", r"(?:/home/|/var/www/|/usr/src/app/|/opt/app/)[\w./-]+\.(?:js|ts|py|php)\b")]


def mask(s, keep=4):
    s = s.strip()
    return s[:keep] + "…" + "*" * 6 if len(s) > keep else "****"


def mask_phone(s):
    d = re.sub(r"\D", "", s)
    return f"{d[:3]}-{d[3:-4][:2]}**-****"


def jwt_role(token):
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        return data.get("role") or data.get("type") or ""
    except Exception:
        return ""


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.assets = [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "script" and a.get("src"):
            self.assets.append(a["src"])
        elif tag == "link" and a.get("href") and ("stylesheet" in (a.get("rel") or "") or "modulepreload" in (a.get("rel") or "")):
            self.assets.append(a["href"])


LAST = {"headers": None, "url": None}


def fetch(url, method="GET", headers=None):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            body = r.read(5_000_000) if method == "GET" else b""
            LAST["headers"], LAST["url"] = r.headers, r.geturl()
            return r.status, r.headers.get("Content-Type", ""), body.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, "", ""
    except Exception as e:
        return 0, "", str(e)


def same_site(base, url):
    return urllib.parse.urlparse(base).netloc == urllib.parse.urlparse(url).netloc


# ---------- 점검 ----------
findings = []  # (등급, 위치, 무엇, 내용, 이유)
supabase = {"url": None, "keys": []}
firebase = set()
pages_html = {}


def add(level, where, what, content, why):
    key = (level, where, what, content)
    if key not in {(f[0], f[1], f[2], f[3]) for f in findings}:
        findings.append((level, where, what, content, why))


def line_of(text, idx):
    return text.count("\n", 0, idx) + 1


CONSOLE_SEEN = set()


def scan_text(name, text):
    is_js = name.split("?")[0].endswith((".js", ".mjs", ".ts", ".tsx", ".jsx"))
    for label, pat in SECRET_PATTERNS:
        for m in pat.finditer(text):
            add("높음", f"{name}:{line_of(text, m.start())}", label, mask(m.group()),
                "누구나 복사해 쓸 수 있어요. 지우고, 발급한 곳에서 새 키로 바꿔야 해요")
    for m in PASSWORD.finditer(text):
        if not PASSWORD_FAKE.match(m.group(1)):
            add("확인", f"{name}:{line_of(text, m.start())}", "비밀번호처럼 보이는 값", mask(m.group(1), 2),
                "실제 비밀번호면 바로 바꾸고 코드에서 빼세요. 입력 칸 기본값이면 무시해도 돼요")
    for m in GOOGLE_KEY.finditer(text):
        add("확인", f"{name}:{line_of(text, m.start())}", "구글 API 키", mask(m.group()),
            "지도용 공개 키일 수 있어요. 구글 콘솔에서 웹사이트 제한(리퍼러)이 걸려 있는지 확인하세요")
    for m in SUPABASE_URL.finditer(text):
        supabase["url"] = m.group()
    for m in SUPABASE_NEWKEY.finditer(text):
        if m.group(1) == "secret":
            add("높음", f"{name}:{line_of(text, m.start())}", "Supabase secret 키", mask(m.group(), 10),
                "DB 잠금(RLS)을 무시하는 키예요. 바로 새로 발급하고 서버로 옮기세요")
        else:
            supabase["keys"].append(m.group())
    for m in JWT.finditer(text):
        role = jwt_role(m.group())
        if role == "service_role":
            add("높음", f"{name}:{line_of(text, m.start())}", "Supabase service_role 키", mask(m.group(), 8),
                "DB 잠금(RLS)을 무시하고 모든 데이터를 읽고 지울 수 있는 키예요. 바로 새로 발급하세요")
        elif role == "anon":
            supabase["keys"].append(m.group())
    for m in FIREBASE_DB.finditer(text):
        firebase.add(m.group(1))
    for lib, pat, bad, why in OLD_LIBS:
        for m in pat.finditer(text):
            v = tuple(int(x) for x in re.findall(r"\d+", m.group(1))[:3])
            if v and v < bad:
                add("중간", f"{name}:{line_of(text, m.start())}", "오래된 라이브러리", f"{lib} {m.group(1)}", why)
    for m in RRN.finditer(text):
        add("높음", f"{name}:{line_of(text, m.start())}", "주민번호 형식", m.group()[:6] + "-*******", "개인정보예요")
    spans = [(m.start(), m.end()) for p in (COMMENT_HTML, COMMENT_BLOCK) for m in p.finditer(text)]
    for m in PHONE.finditer(text):
        if PHONE_FAKE.search(m.group()):
            continue
        in_comment = any(s <= m.start() < e for s, e in spans)
        ctx = text[max(0, m.start() - 60):m.start()]
        if in_comment:
            add("높음", f"{name}:{line_of(text, m.start())}", "주석 속 휴대폰 번호", mask_phone(m.group()),
                "화면엔 안 보이는 메모에 남은 번호예요. 직원·고객 번호면 개인정보예요")
        elif is_js:
            add("중간", f"{name}:{line_of(text, m.start())}", "스크립트 속 휴대폰 번호", mask_phone(m.group()),
                "코드 안에 들어간 번호예요. 테스트·고객 데이터인지 확인하세요")
        elif re.search(r"(?i)tel:|telephone|\"phone\"\s*:|대표\s*번호|고객\s*센터|대표\s*전화|\b(tel|t|m|h\.?p)\s*[.:)]\s*$", ctx):
            add("확인", f"{name}:{line_of(text, m.start())}", "공개 연락처로 쓴 휴대폰", mask_phone(m.group()),
                "일부러 공개한 번호면 괜찮아요. 대표 개인 번호라면 회사 번호로 바꾸는 걸 권해요")
        else:
            add("확인", f"{name}:{line_of(text, m.start())}", "화면에 보이는 휴대폰 번호", mask_phone(m.group()),
                "공개용 연락처가 아니면 개인정보예요")
    for m in EMAIL.finditer(text):
        add("확인", f"{name}:{line_of(text, m.start())}", "개인 이메일", mask(m.group(), 3),
            "공개해도 되는 주소인지 확인하세요")
    for m in INTERNAL.finditer(text):
        add("낮음", f"{name}:{line_of(text, m.start())}", "내부 경로", m.group()[:40], "작업 컴퓨터·테스트 서버 흔적이에요")
    server = bool(re.search(r"(?i)(netlify/functions|supabase/functions|(^|/)api/|app/api/|server|functions/|route\.(js|ts)|\.py$)", name))
    for m in CONSOLE_PII.finditer(text):
        if server or m.group(1) in CONSOLE_SEEN:
            continue  # 여러 페이지에 같은 코드가 반복되면 한 번만
        CONSOLE_SEEN.add(m.group(1))
        add("중간", f"{name}:{line_of(text, m.start())}", "확인용 출력에 입력값", m.group(1)[:60],
            "AI가 확인용으로 넣은 console 출력이 남아 있어요. 브라우저 콘솔은 입력한 본인 화면에만 보이지만, 오류 수집·화면 녹화 도구를 붙였다면 그 업체 서버로도 가요. 지우세요")
    for m in SERVER_LOG_BODY.finditer(text):
        if server:
            add("높음", f"{name}:{line_of(text, m.start())}", "서버 로그에 요청 통째 기록", m.group()[:60],
                "문의폼에 들어온 이름·연락처가 호스팅 로그에 쌓여요. 관리 화면에 들어올 수 있는 사람(외주 포함)이 다 봐요. 개인정보를 빼고 기록하세요")
    for m in AI_DIRECT.finditer(text):
        if not server and is_js:
            add("높음", f"{name}:{line_of(text, m.start())}", "브라우저에서 AI API 직접 호출", m.group(1),
                "AI 회사 주소를 화면 코드에서 바로 불러요. 보통 API 키가 브라우저에 들어 있다는 뜻이라 누구나 내 키로 요금을 쓸 수 있어요. 서버 함수로 옮기고 사용 한도를 거세요")
    for m in PUBLIC_ENV_SECRET.finditer(text):
        add("높음", f"{name}:{line_of(text, m.start())}", "공개용 변수에 비밀값", m.group(1),
            "이 접두어(VITE_, NEXT_PUBLIC_ 등)가 붙은 값은 화면 코드에 그대로 실려 누구나 봐요. 비밀키는 접두어 없는 서버 변수로 옮기고 키를 새로 발급하세요")
    for m in TABLE_FROM.finditer(text):
        supabase.setdefault("tables", set()).add(m.group(1))
    for m in TABLE_SELECT.finditer(text):
        if FORM_TABLE_WORDS.search(m.group(1)):
            supabase.setdefault("form_reads", set()).add(m.group(1))
    if is_js:
        for m in MIN_CRED_CMP.finditer(text):
            ctx = text[max(0, m.start() - 600): m.end() + 300]
            if not LOGIN_WORDS.search(ctx):
                continue
            ids = []
            for ident in (m.group(1), m.group(2)):
                d = re.search(r"(?<![\w$.])" + re.escape(ident) + r"""\s*=\s*["'`]([^"'`\n]{3,40})["'`]""", text)
                if d:
                    ids.append(d.group(1))
            if len(ids) == 2:
                add("높음", f"{name}:{line_of(text, m.start())}", "관리자 아이디·비밀번호가 화면 코드에 박힘", f"{mask(ids[0], 1)} / {mask(ids[1], 1)}",
                    "관리자 로그인 아이디·비밀번호가 화면 코드에 글자로 들어 있고 브라우저에서 비교해요. 누구나 소스에서 읽을 수 있어요. 이런 화면은 보통 공개 키로 명단을 불러오니, 비밀번호를 바꾸고 로그인을 서버 인증(예: Supabase 로그인 + 관리자 역할)으로 옮기세요")
                supabase["client_gate"] = True
        for m in SELECT_THEN_LOG.finditer(text):
            if FORM_TABLE_WORDS.search(m.group(1)):
                add("높음", f"{name}:{line_of(text, m.start())}", "고객 표 내용을 콘솔에 출력", m.group(1),
                    "페이지가 고객 표를 불러와 console에 그대로 찍어요. 이 코드가 방문자 화면에서 돌면 다른 고객 정보가 누구 브라우저에든 찍혀요. 테스트용 출력이니 지우고, 그 표가 공개 키에 열려 있는지 잠금(RLS)을 확인하세요")
        for m in ADMIN_PW_CLIENT.finditer(text):
            add("높음", f"{name}:{line_of(text, m.start())}", "관리자 비밀번호가 화면 코드에 박힘", m.group()[:40],
                "관리자 로그인 비밀번호가 화면 코드에 글자로 들어 있어요. 페이지 소스 보기만 하면 누구나 봐요. 로그인은 서버(예: Supabase 인증)로 처리하세요")
        for m in PW_CLIENT_CMP.finditer(text):
            add("중간", f"{name}:{line_of(text, m.start())}", "비밀번호 확인을 브라우저에서 함", m.group()[:40],
                "비밀번호를 화면 코드에서 비교해요. 비밀번호가 브라우저로 내려온다는 뜻이라, 서버 인증으로 바꾸는 게 안전해요 (확인 필요)")
    for m in FIREBASE_BUCKET.finditer(text):
        supabase.setdefault("fb_buckets", set()).add(m.group(1))
    # 주석
    minified = any(len(l) > 500 for l in text.splitlines()[:50])
    pats = [COMMENT_HTML, COMMENT_BLOCK] + ([COMMENT_LINE] if not minified and (is_js or name.endswith((".html", ".htm", "/", ".ts", ".tsx", ".jsx"))) else [])
    for pat in pats:
        for m in pat.finditer(text):
            body = " ".join(m.group(1).split())
            if not body or NORMAL_COMMENT.search(body) or body.startswith(("{", "[", '"')):
                continue
            hit = MEMO_WORDS.search(body)
            shown = PHONE.sub(lambda x: mask_phone(x.group()), body)
            shown = shown[:70] + ("…" if len(shown) > 70 else "")
            if hit:
                add("중간", f"{name}:{line_of(text, m.start())}", "작업 메모", shown,
                    f"'{hit.group()}' 같은 내부 내용이 소스에 보여요")
            elif pat is COMMENT_HTML and HTML_COMMENT_TEXT.search(body):
                # 키워드가 없어도 HTML 주석은 '소스 보기'로 누구나 읽는다. 사람이 쓴 문장이면 모두 확인 대상으로 올린다.
                add("확인", f"{name}:{line_of(text, m.start())}", "HTML 주석", shown,
                    "방문자가 '페이지 소스 보기'로 읽을 수 있는 주석이에요. 공개해도 되는 내용인지 확인하고, 작업 메모면 지우세요")
    for m in SOURCEMAP.finditer(text):
        supabase.setdefault("maps", []).append((name, m.group(1)))


def scan_url(start, own):
    pages, assets, seen = [start], [], set()
    for extra in ("/privacy", "/privacy-policy", "/policy/privacy"):
        pages.append(urllib.parse.urljoin(start, extra))
    s, _, sm = fetch(urllib.parse.urljoin(start, "/sitemap.xml"))
    if s == 200:
        for u in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sm):
            if same_site(start, u) and u not in pages and not u.endswith(".xml"):
                pages.append(u)
    i = 0
    while i < len(pages) and i < MAX_PAGES:
        url = pages[i]; i += 1
        if url in seen:
            continue
        seen.add(url)
        status, ctype, body = fetch(url)
        if status != 200:
            if i == 1:
                print(f"첫 페이지를 못 받았어요 (상태 {status}). 주소를 확인해 주세요."); sys.exit(1)
            continue
        scan_text(urllib.parse.urlparse(url).path or "/", body)
        pages_html[urllib.parse.urlparse(url).path or "/"] = body
        if i == 1:
            first_headers, first_final = LAST["headers"], LAST["url"]
        p = LinkParser()
        try:
            p.feed(body)
        except Exception:
            pass
        for h in p.links:
            u = urllib.parse.urljoin(url, h).split("#")[0]
            if same_site(start, u) and u not in pages and not re.search(r"\.(png|jpe?g|gif|svg|webp|pdf|zip|mp4)$", u, re.I):
                pages.append(u)
        for h in p.assets:
            u = urllib.parse.urljoin(url, h)
            if same_site(start, u) and u not in assets:
                assets.append(u)
    for u in assets[:MAX_ASSETS]:
        status, _, body = fetch(u)
        if status == 200:
            scan_text(urllib.parse.urlparse(u).path, body)
    # 소스맵: JS가 가리키는 .map 파일이 열리면 원본 코드 전체가 공개된 것
    for name, mp in supabase.get("maps", []):
        base = urllib.parse.urljoin(start, name)
        mu = urllib.parse.urljoin(base, mp)
        status, _, body = fetch(mu)
        if status == 200 and '"sources"' in body:
            add("중간", name, "소스맵 공개", mp, "압축 전 원본 코드와 주석이 통째로 보여요. 배포 설정에서 소스맵을 끄세요")
            try:
                data = json.loads(body)
                for src, content in zip(data.get("sources", []), data.get("sourcesContent") or []):
                    if content:
                        scan_text(f"{mp} → {src}", content)
            except Exception:
                scan_text(mp, body)
    check_site(start, first_headers, first_final, assets)
    if own:
        check_own(start)
    return len(seen), min(len(assets), MAX_ASSETS)


def check_site(start, headers, final_url, assets):
    """누구나 받을 수 있는 응답 헤더와 HTML만으로 보는 항목."""
    h = {k.lower(): v for k, v in (headers.items() if headers else [])}
    https = (final_url or start).startswith("https://")
    if not https:
        add("높음", "/", "HTTPS 아님", final_url or start, "입력한 이름·번호가 암호화 없이 전송돼요. 호스팅에서 HTTPS를 켜세요")
    elif start.startswith("https://"):
        s, _, _ = fetch("http://" + start[len("https://"):])
        if s == 200 and LAST["url"] and LAST["url"].startswith("http://"):
            add("중간", "/", "HTTP로도 열림", "http:// 주소가 https로 넘어가지 않아요", "호스팅에서 HTTPS 강제 이동을 켜세요")
    need = [
        ("strict-transport-security", "HSTS 헤더 없음", "브라우저가 항상 HTTPS로만 접속하게 하는 설정이에요"),
        ("content-security-policy", "CSP 헤더 없음", "남의 스크립트가 끼어드는 공격(XSS)을 줄이는 설정이에요"),
        ("x-content-type-options", "X-Content-Type-Options 없음", "파일 종류를 속이는 공격을 막는 한 줄 설정이에요"),
        ("referrer-policy", "Referrer-Policy 없음", "다른 사이트로 넘어갈 때 주소에 든 정보가 따라가지 않게 해요"),
    ]
    if https:
        for k, what, why in need:
            if k not in h:
                add("낮음", "응답 헤더", what, "-", why)
        csp = h.get("content-security-policy", "")
        if "x-frame-options" not in h and "frame-ancestors" not in csp:
            add("낮음", "응답 헤더", "화면 끼워넣기 방지 없음", "X-Frame-Options / frame-ancestors", "내 사이트를 남의 사이트 안에 몰래 띄워 클릭을 유도하는 공격(클릭재킹)을 막아요")
    cookies = headers.get_all("Set-Cookie") if headers and hasattr(headers, "get_all") else []
    for c in cookies or []:
        name = c.split("=", 1)[0]
        low = c.lower()
        miss = [x for x, k in (("Secure", "secure"), ("HttpOnly", "httponly"), ("SameSite", "samesite")) if k not in low]
        if miss and re.search(r"(?i)sess|auth|token|login", name):
            add("중간", "쿠키", "로그인 쿠키 설정 부족", f"{name}: {', '.join(miss)} 없음", "쿠키를 가로채거나 스크립트로 읽을 수 있어요")
    # 페이지별: 혼합 콘텐츠, 폼 동의, 처리방침, 외부 스크립트
    has_policy = False
    collects_any = False
    for path, html in pages_html.items():
        low = html.lower()
        if https:
            for m in re.finditer(r"""(?:src|action)=["'](http://[^"']+)""", html):
                add("중간", f"{path}:{line_of(html, m.start())}", "혼합 콘텐츠", m.group(1)[:60], "HTTPS 페이지에서 암호화 안 된 주소를 불러요")
        if re.search(r"개인정보\s*처리\s*방침|privacy", low):
            has_policy = True
        korean = len(re.findall(r"[가-힣]", html)) > 50
        for fm in re.finditer(r"<form\b.*?</form>", html, re.S | re.I):
            f = fm.group(0) + html[fm.end():fm.end() + 800]
            auth_page = re.search(r"(?i)login|signin|sign-in|find-id|find-pw|reset|password|join|signup|register|회원가입|로그인", path)
            collects = korean and not auth_page and re.search(r"""(?i)(type=["']tel|name=["'][^"']*(phone|mobile|연락처|전화|휴대))""", fm.group(0))
            collects_any = collects_any or bool(collects)
            if collects and not re.search(r"개인정보.{0,40}(동의|수집)|(수집|이용).{0,20}동의|privacy|consent", f, re.I | re.S):
                add("높음", f"{path}:{line_of(html, fm.start())}", "동의 없는 개인정보 수집", "이름·연락처를 받는 폼에 수집·이용 동의 문구가 없어요",
                    "개인정보보호법 제15조: 수집 항목, 목적, 보유 기간, 거부 권리를 알리고 동의를 받아야 해요")
    if collects_any and not has_policy:
        add("중간", "전체 페이지", "개인정보 처리방침 링크 없음", "-", "개인정보보호법 제30조: 개인정보를 받는 사이트는 처리방침을 공개해야 해요")
    found = {}
    for u in assets + [m for html in pages_html.values() for m in re.findall(r"""src=["'](https?://[^"']+)""", html)]:
        host = urllib.parse.urlparse(u).netloc
        for dom, label in THIRD_PARTY.items():
            if host.endswith(dom):
                found[label] = dom
    for html in pages_html.values():
        for dom, label in THIRD_PARTY.items():
            if dom in html:
                found[label] = dom
    VENDOR = {"구글": r"google|구글", "메타": r"meta|facebook|메타|페이스북", "카카오": r"kakao|카카오", "채널톡": r"channel|채널톡|조이코퍼레이션",
              "네이버": r"naver|네이버", "핫자": r"hotjar|핫자", "마이크로소프트": r"microsoft|clarity|마이크로소프트", "스트라이프": r"stripe",
              "아임포트": r"portone|iamport|포트원|아임포트", "토스": r"toss|토스", "앰플리튜드": r"amplitude", "믹스패널": r"mixpanel"}
    policy_text = " ".join(re.sub(r"<[^>]+>", " ", h) for p, h in pages_html.items() if re.search(r"(?i)privacy|개인정보", p))
    missing = []
    for label in sorted(found):
        key = next((k for k in VENDOR if label.startswith(k)), None)
        if not policy_text or (key and not re.search(VENDOR[key], policy_text, re.I)):
            missing.append(label)
    if missing:
        add("중간" if collects_any else "참고", "처리방침", "처리방침에 없는 외부 서비스", ", ".join(missing),
            "방문자 정보를 받는 업체예요. 처리방침의 위탁·국외 이전 항목에 업체명·국가·항목을 적으세요")
    rec = [l for l in found if l.startswith(RECORDERS)]
    if rec:
        add("참고", "외부 서비스", "오류 수집·화면 녹화 도구", ", ".join(sorted(rec)),
            "방문자 화면·입력·콘솔 기록을 그 업체로 보내는 도구예요. 입력칸 가리기(마스킹) 설정이 켜져 있는지 확인하고 처리방침에 적으세요")
    # CORS: 다른 사이트가 이 응답을 읽을 수 있게 열어 뒀는지 (일반 요청 하나)
    s, _, _ = fetch(start, headers={"Origin": "https://evil.example"})
    hh = {k.lower(): v for k, v in (LAST["headers"].items() if s == 200 and LAST["headers"] else [])}
    acao = hh.get("access-control-allow-origin", "").strip()
    if acao == "https://evil.example":
        add("중간" if hh.get("access-control-allow-credentials", "").lower() != "true" else "높음", "응답 헤더", "아무 사이트에나 응답 공유(CORS)",
            "요청한 사이트 주소를 그대로 허용", "다른 사이트가 방문자 브라우저를 통해 이 응답을 읽을 수 있어요. 허용할 내 도메인만 적으세요")
    # 없는 주소를 열었을 때 서버 내부 정보가 보이는지
    s, _, body = fetch(urllib.parse.urljoin(start, "/__page-source-check-404__"))
    for label, sig in ERROR_SIGS:
        if body and re.search(sig, body):
            add("중간", "없는 주소 응답", "오류 화면에 내부 정보", label, "오류 화면에 서버 파일 경로·코드가 보여요. 운영 모드로 배포하고 오류 화면을 기본 문구로 바꾸세요")
            break
    for path in pages_html:
        if re.search(r"(?i)^/(test|dev|staging|old|backup|tmp|admin)(/|$|[-_.])|^/[^/]*(테스트|임시)", path):
            add("낮음", path, "테스트·관리용으로 보이는 페이지가 공개", path, "다 쓴 페이지면 지우고, 쓰는 거면 로그인으로 막으세요")
    # robots.txt는 누구나 보는 파일
    s, _, body = fetch(urllib.parse.urljoin(start, "/robots.txt"))
    if s == 200:
        for m in re.finditer(r"(?im)^disallow:\s*(\S*(admin|manage|관리|dashboard|backup|private|internal)\S*)", body):
            if re.fullmatch(r"/?(wp-admin|admin|dashboard|manage|private)/?\*?", m.group(1), re.I):
                continue
            add("낮음", "/robots.txt", "숨기려는 주소가 공개됨", m.group(1), "robots.txt는 누구나 봐요. 관리자 주소는 여기 적지 말고 로그인으로 막으세요")
    for t in sorted(supabase.get("form_reads", [])):
        if supabase.get("client_gate"):
            add("높음", f"Supabase 표 {t}", "로그인 없이 명단을 불러오게 짜임", t,
                "관리자 확인을 브라우저에서만 하고 이 표의 명단은 공개 키로 불러와요. 이 화면이 작동하려면 명단이 공개 키에 열려 있어야 해서, 주소와 공개 키만 있으면 누구나 같은 요청으로 읽을 수 있는 구조예요. 서버 인증과 '관리자만 읽기' 잠금(RLS)으로 바꾸세요 (코드 구조로 판단, 실제 열림은 --own으로 확인)")
            continue
        add("참고", f"Supabase 표 {t}", "신청 명단을 화면 코드에서 불러옴", t,
            "관리자 화면이 이 표의 명단을 화면 코드에서 공개 키로 불러와요. 로그인한 관리자만 읽게 잠금(RLS)이 걸려 있지 않으면, 주소와 공개 키만으로 명단이 통째로 열려요. 그 표의 정책이 '관리자만 읽기'인지 꼭 확인하세요 (확인 필요)")


def check_own(start):
    root = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(start))
    for p, label, sig in CONFIG_PATHS:
        status, ctype, body = fetch(root + p)
        if status == 200 and body and re.search(sig, body):
            add("높음", p, "숨은 파일 공개", f"{label} 열림", "누구나 내려받을 수 있어요. 배포 폴더에서 빼고 다시 배포하세요. 키가 들어 있었다면 새로 발급하세요")
    # 없는 주소에 돌아오는 내용(SPA는 첫 화면을 돌려줌)과 비교해 진짜 열린 페이지만 본다
    _, _, fallback = fetch(root + "/__page-source-check-none__")
    _, _, home = fetch(root + "/")
    def norm(b):
        return re.sub(r"\s+", " ", re.sub(r"<script.*?</script>", "", b or "", flags=re.S))[:4000]
    seen_final = set()
    for p in FORGOTTEN_PATHS:
        status, ctype, body = fetch(root + p)
        final = LAST["url"] or ""
        if status != 200 or not body or norm(body) in (norm(fallback), norm(home)) or final.rstrip("/") in seen_final:
            continue
        seen_final.add(final.rstrip("/"))
        if re.search(r"(?i)login|signin|sign-in|로그인|password|비밀번호", final + body[:20000]):
            add("참고", p, "관리·테스트 주소가 있음(로그인 화면)", p, "로그인으로 막혀 있어요. 비밀번호가 기본값이 아닌지, 2단계 인증이 켜져 있는지 확인하세요")
        else:
            add("높음", p, "관리·테스트 주소가 로그인 없이 열림", p, "주소만 알면 누구나 들어와요. 다 쓴 페이지면 지우고, 쓰는 거면 로그인으로 막으세요")
    for p, label, sig in DEBUG_PATHS:
        status, ctype, body = fetch(root + p)
        if status == 200 and body and re.search(sig, body):
            add("중간", p, "개발용 화면 공개", label, "서버 구조와 주소 목록이 보여요. 운영 사이트에서는 끄세요")
    for p in LISTING_DIRS:
        status, ctype, body = fetch(root + p)
        if status == 200 and re.search(r"(?i)<title>\s*(index of|directory listing for)|<ListBucketResult", body or ""):
            add("높음", p, "폴더 목록이 열림", p, "올린 파일 목록이 통째로 보여요. 호스팅 설정에서 폴더 목록 보기를 끄세요")
    for b in sorted(supabase.get("fb_buckets", [])):
        s, _, body = fetch(f"https://firebasestorage.googleapis.com/v0/b/{b}/o?maxResults=3")
        if s == 200 and '"items"' in body:
            add("높음", f"Firebase 저장소 {b}", "파일 저장소 목록이 로그인 없이 보임", "파일 이름 목록 열림",
                "누구나 올린 파일(사진, 신분증 등)을 내려받을 수 있어요. Storage 규칙을 로그인한 본인만 읽게 바꾸세요")
    for proj in sorted(firebase):
        for base in (f"https://{proj}.firebaseio.com", f"https://{proj}-default-rtdb.firebaseio.com"):
            s, _, b = fetch(base + "/.json?shallow=true")
            if s == 200 and b.strip() not in ("null", ""):
                add("높음", base, "Firebase DB 로그인 없이 읽힘", "최상위 항목: " + ", ".join(list(json.loads(b))[:6]),
                    "Realtime Database 규칙이 공개로 열려 있어요. 규칙을 auth != null 이상으로 바꾸세요")
                break
    # Supabase: 공개 키(anon)로 로그인 없이 표가 읽히는지 (읽기만, 1줄만)
    if supabase["url"] and supabase["keys"]:
        key = supabase["keys"][0]
        h = {"apikey": key, "Authorization": f"Bearer {key}"}
        status, _, body = fetch(supabase["url"] + "/rest/v1/", headers=h)
        tables = []
        if status == 200:
            try:
                tables = [k.strip("/") for k in json.loads(body).get("paths", {}) if k.count("/") == 1 and k != "/"]
            except Exception:
                pass
        if not tables:
            tables = sorted(supabase.get("tables", []))  # 표 목록을 못 받으면 코드에 보이는 표 이름으로
        sb, _, bbody = fetch(supabase["url"] + "/storage/v1/bucket", headers=h)
        if sb == 200:
            try:
                names = [x.get("name", "") + ("(공개)" if x.get("public") else "") for x in json.loads(bbody)]
            except Exception:
                names = []
            if names:
                add("중간", "Supabase Storage", "파일 저장소 목록이 로그인 없이 보임", ", ".join(names[:6]),
                    "'(공개)' 버킷은 주소만 알면 누구나 파일을 받아요. 고객 파일이면 비공개로 바꾸고 정책을 만드세요")
        for t in tables[:30]:
            s, _, b = fetch(f"{supabase['url']}/rest/v1/{t}?select=*&limit=1", headers=h)
            if s == 200 and b.strip() not in ("", "[]"):
                try:
                    cols = ", ".join(list(json.loads(b)[0].keys())[:6])
                except Exception:
                    cols = ""
                add("높음", f"Supabase 표 '{t}'", "로그인 없이 읽힘", f"열: {cols}",
                    "누구나 이 표를 내려받을 수 있어요. 이 표에 RLS를 켜고 정책을 만드세요")


CODE_EXT = (".html", ".htm", ".css", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".astro",
            ".map", ".json", ".py", ".sql", ".toml", ".yml", ".yaml", ".rules")
SKIP_DIRS = ("node_modules", ".git", "원본-백업", ".next", ".vercel", ".netlify", "__pycache__", ".venv", "venv")


def git(folder, *args):
    import subprocess
    try:
        r = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, timeout=60)
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


# 이 스킬 폴더 자체(탐지 규칙이 든 scan.py 등)는 점검 대상에서 뺀다. 프로젝트 안에 스킬을 설치해도 자기 규칙을 '비밀값'으로 잡지 않게.
SELF_DIR = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def scan_folder(folder):
    n = 0
    texts = {}
    for dp, dn, fn in os.walk(folder):
        dn[:] = [d for d in dn if d not in SKIP_DIRS and os.path.realpath(os.path.join(dp, d)) != SELF_DIR]
        for f in fn:
            path = os.path.join(dp, f)
            rel = os.path.relpath(path, folder)
            if f.startswith(".env"):
                # 키 파일은 값을 읽지 않고, 공개용 변수에 비밀값을 넣었는지만 본다
                with open(path, encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh, 1):
                        m = PUBLIC_ENV_SECRET.search(line.split("=", 1)[0])
                        if m:
                            add("높음", f"{rel}:{i}", "공개용 변수에 비밀값", m.group(1),
                                "이 접두어가 붙은 값은 배포할 때 화면 코드에 그대로 실려요. 접두어 없는 서버 변수로 옮기고 키를 새로 발급하세요")
                continue
            if f.endswith(CODE_EXT) or f in ("firestore.rules", "storage.rules", "database.rules.json"):
                if os.path.getsize(path) > 3_000_000:
                    continue
                with open(path, encoding="utf-8", errors="replace") as fh:
                    t = fh.read()
                texts[rel] = t
                scan_text(rel, t)
                n += 1
    check_folder(folder, texts)
    return n


def check_folder(folder, texts):
    """프로젝트 폴더가 있을 때만 보는 것: 키 파일 관리, DB 규칙, 결제, 사용량 제한."""
    # 1) 키 파일(.env)이 깃에 올라가는지
    if os.path.isdir(os.path.join(folder, ".git")):
        tracked = [x for x in git(folder, "ls-files").splitlines() if re.search(r"(^|/)\.env(\.|$)", x) and not x.endswith((".example", ".sample", ".template"))]
        for x in tracked:
            add("높음", x, "키 파일이 깃에 올라감", x, "깃허브에 올리면 누구나(비공개 저장소면 팀원·외주가) 키를 봐요. 깃에서 빼고(.gitignore) 안에 있던 키는 모두 새로 발급하세요")
        hist = git(folder, "log", "--all", "--name-only", "--pretty=format:", "--", ".env", ".env.*", "**/.env", "**/.env.*")
        old = sorted({x for x in hist.splitlines() if x.strip() and not x.endswith((".example", ".sample", ".template"))} - set(tracked))
        if old:
            add("높음", ", ".join(old[:3]), "예전 커밋에 키 파일이 남아 있음", "지금은 지웠어도 기록에 남아요",
                "깃허브에 올린 적이 있으면 그 키는 노출된 걸로 보고 새로 발급하세요")
        gi = os.path.join(folder, ".gitignore")
        if any(os.path.exists(os.path.join(folder, e)) for e in (".env", ".env.local")) and not (os.path.exists(gi) and re.search(r"(?m)^\s*\.env", open(gi, encoding="utf-8", errors="replace").read())):
            add("중간", ".gitignore", "키 파일이 깃 제외 목록에 없음", ".env", ".gitignore에 .env와 .env.*를 넣으세요")
    allcode = "\n".join(texts.values())
    # 2) Supabase 마이그레이션: RLS 없이 만든 표, '전부 허용' 규칙, 권한 통째로 열기
    sql = {k: v for k, v in texts.items() if k.endswith(".sql")}
    if sql:
        joined = "\n".join(sql.values())
        created = {}
        for k, v in sql.items():
            for m in re.finditer(r"(?i)create\s+table\s+(?:if\s+not\s+exists\s+)?(?:public\.)?\"?([a-z_][a-z0-9_]*)\"?", v):
                created.setdefault(m.group(1).lower(), f"{k}:{line_of(v, m.start())}")
        for t, where in sorted(created.items()):
            if not re.search(rf"(?i)alter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?(?:public\.)?\"?{t}\"?\s+enable\s+row\s+level\s+security", joined):
                add("높음", where, "잠금(RLS) 없이 만든 표", t, "이 표는 공개 키 하나로 누구나 읽고 쓸 수 있어요. 'enable row level security'를 넣고 필요한 정책만 만드세요")
        for k, v in sql.items():
            for m in re.finditer(r"(?is)create\s+policy\s+\"?([^\"\n]{0,60})\"?\s+on\s+(?:public\.)?(\w+)\s+(?:as\s+\w+\s+)?for\s+(select|update|delete|all)\b[^;]*?using\s*\(\s*true\s*\)", v):
                add("중간", f"{k}:{line_of(v, m.start())}", "'전부 허용' 규칙", f"{m.group(2)} {m.group(3)}",
                    "잠금을 켰어도 이 규칙이면 누구나 읽거나 고칠 수 있어요. 고객 정보가 든 표면 본인 것만 보게 바꾸세요")
            for m in re.finditer(r"(?i)grant\s+(?:all|select)[^;]*on\s+all\s+tables\s+in\s+schema\s+public\s+to\s+[^;]*\banon\b", v):
                add("높음", f"{k}:{line_of(v, m.start())}", "모든 표를 방문자에게 열어 줌", m.group()[:60],
                    "권한 오류(42501)를 없애려고 흔히 넣는 줄인데, 잠금이 꺼진 표까지 통째로 열려요. 필요한 표에만 따로 권한을 주세요")
            for m in re.finditer(r"(?i)insert\s+into\s+storage\.buckets[^;]*\btrue\b", v):
                add("중간", f"{k}:{line_of(v, m.start())}", "공개 파일 저장소", m.group()[:60], "주소만 알면 누구나 파일을 받아요. 고객 파일이면 비공개로 바꾸세요")
    # 3) Firebase 규칙 파일
    for k, v in texts.items():
        if k.endswith(("firestore.rules", "storage.rules")) and re.search(r"allow\s+(?:read|write|read\s*,\s*write)\s*:\s*if\s+true", v):
            add("높음", k, "Firebase 규칙이 전부 허용", "allow ... if true", "누구나 읽고 쓸 수 있어요. 로그인한 본인 것만 허용하세요")
        if k.endswith("database.rules.json") and re.search(r'"\.(read|write)"\s*:\s*true', v):
            add("높음", k, "Firebase DB 규칙이 전부 허용", '".read": true', "누구나 읽고 쓸 수 있어요. auth != null 이상으로 바꾸세요")
    # 4) 결제: 웹훅 서명 확인, 화면에서 보낸 금액 그대로 쓰기
    for k, v in texts.items():
        if re.search(r"(?i)webhook", k + v[:3000]) and re.search(r"(?i)stripe", v) and re.search(r"checkout\.session\.completed|payment_intent\.succeeded|invoice\.paid", v) and "constructEvent" not in v:
            add("높음", k, "결제 알림 확인 없음(확인 필요)", "Stripe 웹훅 서명 검사(constructEvent)가 안 보여요",
                "누구나 '결제 완료' 알림을 꾸며 보내 공짜로 주문을 통과시킬 수 있어요. 서명 검사를 넣으세요")
        for m in re.finditer(r"(?:unit_amount|amount)\s*:\s*(?:req|request|event)?\.?body\.\w+|(?:unit_amount|amount)\s*:\s*(?:body|data|payload)\.(?:price|amount)", v):
            add("높음", f"{k}:{line_of(v, m.start())}", "화면에서 보낸 금액으로 결제(확인 필요)", m.group()[:50],
                "방문자가 금액을 바꿔 보낼 수 있어요. 금액은 서버에서 상품 번호로 찾아 쓰세요")
    # 5) AI·문자·메일 호출에 사용량 제한
    calls = [k for k, v in texts.items() if re.search(r"(?i)(netlify/functions|supabase/functions|(^|/)api/|app/api/|server)", k)
             and re.search(r"(?i)openai|anthropic|generativelanguage|@google/genai|resend|sendgrid|twilio|solapi|aligo", v)]
    if calls and not re.search(r"(?i)rate.?limit|ratelimit|limiter|upstash|throttle|quota|사용\s*한도", allcode):
        add("중간", ", ".join(calls[:3]), "사용량 제한이 안 보임(확인 필요)", "AI·문자·메일을 부르는 서버 코드",
            "누가 반복해서 부르면 요금이 계속 나가요. 방문자별 횟수 제한을 넣고, AI 회사 관리 화면에서 월 사용 한도도 거세요")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    own = "--own" in sys.argv
    if not args:
        print(__doc__); sys.exit(1)
    target = args[0]
    if re.match(r"https?://", target) or "." in target and not os.path.exists(target):
        if not target.startswith("http"):
            target = "https://" + target
        pages, assets = scan_url(target, own)
        scope = f"페이지 {pages}, 에셋 {assets}"
    else:
        scope = f"파일 {scan_folder(target)}"
    order = {"높음": 0, "중간": 1, "확인": 2, "낮음": 3, "참고": 4}
    def loc(w):
        m = re.match(r"(.*):(\d+)$", w)
        return (m.group(1), int(m.group(2))) if m else (w, 0)
    findings.sort(key=lambda f: (order[f[0]], loc(f[1])))
    high = sum(f[0] == "높음" for f in findings)
    mid = sum(f[0] in ("중간", "확인") for f in findings)
    print(f"점검 대상: {target} ({scope}{', --own 포함' if own else ''})")
    print(f"높음 {high} · 중간 {mid} · 낮음·참고 {len(findings) - high - mid}\n")
    if not findings:
        print("페이지 소스에서 찾은 게 없어요. DB 권한은 소스만으로 알 수 없으니 --own 점검이나 개발자 확인을 따로 하세요.")
        return
    print("| 심각도 | 위치 | 항목 | 증거 | 영향·조치 |\n|---|---|---|---|---|")
    for lv, where, what, content, why in findings:
        print(f"| {lv} | {where} | {what} | {content.replace('|', '/')} | {why} |")
    if supabase["keys"] and not own:
        print("\nSupabase 공개 키(anon)가 보여요. 이 키 자체는 공개해도 되는 키지만, 표마다 RLS가 꺼져 있으면 이 키로 고객 데이터를 누구나 읽어요. 내 사이트면 --own 으로 다시 돌려 확인하세요.")


if __name__ == "__main__":
    main()
