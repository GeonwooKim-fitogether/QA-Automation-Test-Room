#!/usr/bin/env python3
"""세션 도중 원장(.claude/rules/ledger.md)이 바뀌면, 세션을 다시 열지 않고 바뀐 부분을 세션에 넣어 주는 UserPromptSubmit 훅.

## 왜 이 훅이 필요한가

Claude Code 는 paths 칸이 없는 규칙 파일을 세션 시작 때 한 번만 읽는다. 열려 있는 세션은 그 뒤에
원장이 바뀌어도 옛 원장대로 일한다. session-start.sh 는 새 세션에서 바뀐 것을 알리고 파일을 옮길 뿐,
이미 열린 세션에는 닿지 못한다. 이 훅이 그 틈을 메운다 — 사용자가 말을 걸 때마다 원장이 바뀌었는지
싸게 확인하고, 바뀌었으면 바뀐 부분을 그 말과 함께 세션에 넣는다.

## 역할 분담

| 훅 | 시점 | 하는 일 |
|---|---|---|
| session-start.sh | 세션 시작 | 저장소 원장을 사용자 규칙 폴더로 옮김 · 옮기는 사이 바뀌었으면 알림 (이 훅은 그대로 둔다) |
| ledger-refresh.py (이 훅) | 사용자가 말을 걸 때마다 | 세션 도중 바뀐 것만 감지해 바뀐 부분을 넣음 · 이 세션의 첫 말에서는 기준만 적고 조용히 지나감 |

## 어떻게 보나 — 싼 비교가 먼저

1. 원장 위치: `$CLAUDE_PROJECT_DIR/.claude/rules/ledger.md`, 없으면 사용자 폴더의 `~/.claude/rules/ledger.md`.
2. 기준 저장: `~/.claude/state/ledger-refresh/<세션>.json` (크기 · 수정 시각 · 해시 · 버전)과 그 시점 원장 사본(`<세션>.md`).
3. 말마다: 크기·수정 시각만 비교한다. 같으면 파일을 읽지 않고 끝. 다르면 해시를 보고, 해시가 같으면(시각만
   바뀜) 기준만 갱신하고 조용히 끝. 해시까지 다르면 그때 처음 전체를 읽는다.
4. 바뀐 것이 확인되면 사본과의 차이(unified diff)를 세션에 넣고 기준을 새것으로 바꾼다. 차이가
   `MAX_DIFF` 글자를 넘으면(10,000자 넘는 훅 출력은 Claude Code 가 잘라 버린다) 차이 전체 대신 바뀐 곳의
   제목 줄과 "원장 파일을 처음부터 다시 읽으라"는 안내를 넣는다.

## 하지 않는 것

- 원장·설정·다른 파일을 쓰지 않는다. 쓰는 곳은 `~/.claude/state/ledger-refresh/` 뿐이다.
- 말을 막지 않는다. 어떤 오류든 아무것도 내지 않고 종료 코드 0 으로 끝난다 — 원장 새로고침이 실패한다고 사용자의
  말이 막히면 안 된다.
- 네트워크·외부 전송·권한 변경 없음.

## 한계

- 세션 시작 직후 첫 말 사이에 바뀐 것은 session-start.sh 가 맡는다. 이 훅은 첫 말의 원장을 기준으로 삼는다.
- 넣어 준 차이를 세션이 읽고 따르는지는 이 훅이 강제하지 못한다(알려 줄 뿐 막지 않는다).
- 훅 설정은 세션이 시작될 때 읽힌다. 이 훅을 처음 넣은 뒤에는 새 세션부터 돈다(원장 부록 C).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

MAX_DIFF = 8000
STALE_DAYS = 14


def home_dir() -> Path:
    home = os.environ.get("HOME") or os.environ.get("USERPROFILE")
    return Path(home) if home else Path.home()


def ledger_path() -> Path | None:
    root = os.environ.get("CLAUDE_PROJECT_DIR")
    if root:
        cand = Path(root) / ".claude" / "rules" / "ledger.md"
        if cand.is_file():
            return cand
    cand = home_dir() / ".claude" / "rules" / "ledger.md"
    return cand if cand.is_file() else None


def version_label(text: str) -> str:
    match = re.search(r"v\d+(?:\.\d+)*", text.splitlines()[0] if text else "")
    return match.group(0) if match else "v?"


def prune(state_dir: Path) -> None:
    cutoff = time.time() - STALE_DAYS * 86400
    for item in state_dir.glob("*"):
        try:
            if item.stat().st_mtime < cutoff:
                item.unlink()
        except OSError:
            pass


def save_state(state_dir: Path, sid: str, meta: dict, text: str | None) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    if text is not None:
        tmp = state_dir / (sid + ".md.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, state_dir / (sid + ".md"))
    tmp = state_dir / (sid + ".json.tmp")
    tmp.write_text(json.dumps(meta), encoding="utf-8")
    os.replace(tmp, state_dir / (sid + ".json"))


def build_context(old: str, new: str, path: Path) -> str:
    head = "원장이 세션 중 바뀌었습니다 (%s → %s). 아래 변경분을 지금부터 적용하세요." % (
        version_label(old), version_label(new))
    diff = "\n".join(difflib.unified_diff(
        old.splitlines(), new.splitlines(), "이전 원장", "새 원장", n=1, lineterm=""))
    if len(diff) <= MAX_DIFF:
        return head + "\n\n" + diff
    titles = [l[1:].strip() for l in diff.splitlines()
              if l[:1] in "+-" and re.match(r"^[+-](#{1,3} )", l)][:30]
    body = head + "\n변경이 커서 차이를 모두 싣지 못했습니다. 원장 파일을 처음부터 다시 읽고 따르세요: " + str(path)
    if titles:
        body += "\n바뀐 장 제목:\n" + "\n".join("- " + t for t in titles)
    return body


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    try:
        payload = json.load(sys.stdin)
        sid = re.sub(r"[^A-Za-z0-9_-]", "_", str(payload.get("session_id") or ""))
        if not sid:
            return 0
        path = ledger_path()
        if path is None:
            return 0
        st = path.stat()
        quick = [st.st_size, st.st_mtime_ns]
        state_dir = home_dir() / ".claude" / "state" / "ledger-refresh"
        meta_file = state_dir / (sid + ".json")
        snap_file = state_dir / (sid + ".md")
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = None

        if meta is None:  # 이 세션의 첫 말 — 기준만 적는다
            text = path.read_text(encoding="utf-8", errors="replace")
            state_dir.mkdir(parents=True, exist_ok=True)
            prune(state_dir)
            save_state(state_dir, sid, {"quick": quick, "sha": hashlib.sha256(text.encode("utf-8")).hexdigest()}, text)
            return 0
        if meta.get("quick") == quick:  # 크기·시각 같음 — 파일을 읽지 않는다
            return 0
        text = path.read_text(encoding="utf-8", errors="replace")
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if sha == meta.get("sha"):  # 내용은 같고 시각만 바뀜
            save_state(state_dir, sid, {"quick": quick, "sha": sha}, None)
            return 0
        try:
            old = snap_file.read_text(encoding="utf-8")
        except OSError:
            old = ""
        context = build_context(old, text, path)
        save_state(state_dir, sid, {"quick": quick, "sha": sha}, text)
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit", "additionalContext": context}}))
    except Exception:
        pass  # 원장 새로고침 실패가 사용자의 말을 막으면 안 된다
    return 0


if __name__ == "__main__":
    sys.exit(main())
