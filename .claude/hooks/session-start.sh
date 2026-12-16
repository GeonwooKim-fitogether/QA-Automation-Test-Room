#!/bin/bash
# SessionStart hook — provisions the environment that bundled QA skills need.
#
# This repo is a GitHub template ("Use this template"). Every repo copied from
# it inherits this hook, so new repos get the same environment automatically.
#
# Job: install the Python `playwright` package that the `webapp-testing` skill
# uses. The managed web environment ships Chromium browser binaries in
# /opt/pw-browsers but NOT the pip package, and the package version must match
# the bundled Chromium build or the default launch() fails.
set -euo pipefail

# --- 폐기 목록 안내 (past-decisions 규칙) -----------------------------------
# 규칙(.claude/rules/)은 세션 시작 시 자동으로 읽히는데 결정 기록은 읽히지
# 않는다. 그래서 새 세션은 "어떻게 일할 것인가"는 알고 들어오면서 "무엇을 하지
# 않기로 정했나"는 모른 채 들어온다. 이 한 줄이 그 구멍을 메운다.
#
# .claude/retired.json 이 없는 저장소에서는 아무것도 출력하지 않는다.
# 이 안내는 환경과 무관하게 항상 돌아야 하므로 아래 원격 전용 구간보다 앞에 둔다.
if [ -f "$(dirname "$0")/retired-guard.py" ]; then
  python3 "$(dirname "$0")/retired-guard.py" --announce 2>/dev/null || true
fi

# 규칙 파일은 이 훅보다 먼저 읽힌다. 금지어를 한 줄로 보여주고, 저장소 원장을
# 사용자 규칙 폴더(~/.claude/rules/ledger.md)로 옮긴 뒤 그 사이에 내용이 바뀌면
# 알린다. 더 옛 원장으로 덮지는 않는다. 오류가 나도 세션은 그대로 이어간다.
session_notice() {
  set +e
  set +u
  root="${CLAUDE_PROJECT_DIR:-}"
  if [ -z "$root" ]; then
    root="$(cd "$(dirname "$0")/../.." && pwd)" || return 0
  fi
  home="${HOME:-}"
  if [ -z "$home" ]; then
    home="${USERPROFILE:-}"
  fi
  python3 - "$root" "$home" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

for stream in (sys.stdin, sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

def version_tuple(text):
    import re
    match = re.search(r"v(\d+(?:\.\d+)*)", text)
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))

def version_label(text):
    import re
    match = re.search(r"v\d+(?:\.\d+)*", text)
    return match.group(0) if match else "v?"

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

try:
    root = Path(sys.argv[1])
    home = sys.argv[2] if len(sys.argv) > 2 else ""
    terms = root / ".claude" / "terms.json"
    try:
        data = json.loads(terms.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    words = []
    if isinstance(data, dict) and isinstance(data.get("banned"), list):
        for entry in data["banned"]:
            if isinstance(entry, dict):
                word = entry.get("word")
                if isinstance(word, str) and word.strip():
                    words.append(word.strip())
    if words:
        print("금지어: " + " · ".join(words), flush=True)

    src_path = root / ".claude" / "rules" / "ledger.md"
    if not home or not src_path.is_file():
        raise SystemExit(0)
    src = src_path.read_bytes()
    dest = Path(home) / ".claude" / "rules" / "ledger.md"
    old = dest.read_bytes() if dest.is_file() else None
    if old == src:
        raise SystemExit(0)
    src_text = src.decode("utf-8", errors="replace")
    src_ver = version_tuple(src_text)
    if not src_ver:
        raise SystemExit(0)
    if old is not None:
        old_text = old.decode("utf-8", errors="replace")
        old_ver = version_tuple(old_text)
        if old_ver and src_ver < old_ver:
            raise SystemExit(0)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(src)
    written = dest.read_bytes()
    if old is None or digest(written) == digest(old):
        raise SystemExit(0)
    old_text = old.decode("utf-8", errors="replace")
    print(
        "원장이 방금 바뀌었습니다(%s → %s). 이 세션은 옛 원장을 읽었으니 새 세션을 여세요."
        % (version_label(old_text), version_label(src_text)),
        flush=True,
    )
    print("새로 받아 둔 원장 파일이 정본이다. 이 세션이 처음에 읽은 원장보다 그 파일을 따른다.", flush=True)
except SystemExit:
    pass
except Exception:
    pass
PY
  return 0
}
( session_notice ) 2>/dev/null || true

# Only run in the remote (Claude Code on the web) environment. Locally, leave
# the user's own Python setup untouched.
if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

# Skip if there's no managed browser bundle (nothing to match against).
if [ ! -d /opt/pw-browsers ]; then
  echo "[session-start] /opt/pw-browsers not found; skipping playwright setup."
  exit 0
fi

# Pin the playwright version that matches the bundled Chromium build.
# Default 1.56.0 == Chromium build 1194 (this environment).
PLAYWRIGHT_VERSION="1.56.0"

# If a different Chromium build is present, surface it so the pin can be updated.
DETECTED_BUILD="$(ls -d /opt/pw-browsers/chromium-* 2>/dev/null | grep -oE '[0-9]+$' | head -1 || true)"
if [ -n "$DETECTED_BUILD" ] && [ "$DETECTED_BUILD" != "1194" ]; then
  echo "[session-start] WARNING: Chromium build $DETECTED_BUILD detected, but the"
  echo "[session-start]          hook pins playwright==$PLAYWRIGHT_VERSION (build 1194)."
  echo "[session-start]          If webapp-testing fails to launch, update PLAYWRIGHT_VERSION"
  echo "[session-start]          in .claude/hooks/session-start.sh to the matching version."
fi

# Idempotent: pip is a no-op if the exact version is already satisfied.
echo "[session-start] Installing playwright==$PLAYWRIGHT_VERSION (Python package)..."
pip install --quiet "playwright==$PLAYWRIGHT_VERSION"

echo "[session-start] Done. webapp-testing skill is ready."
