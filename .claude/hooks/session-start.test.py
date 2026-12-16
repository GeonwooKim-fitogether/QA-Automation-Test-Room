#!/usr/bin/env python3
"""session-start 훅이 금지어를 읽고, 원장이 바뀌었을 때만 알리는지 확인한다.

실행: python3 .claude/hooks/session-start.test.py
"""

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = pathlib.Path(__file__).parent
HOOK = HERE / "session-start.sh"
REPO = HERE.parent.parent

NOTICE = "원장이 방금 바뀌었습니다(v1.0 → v1.7). 이 세션은 옛 원장을 읽었으니 새 세션을 여세요."
AUTHORITY = "새로 받아 둔 원장 파일이 정본이다. 이 세션이 처음에 읽은 원장보다 그 파일을 따른다."


def run_hook(root: pathlib.Path, home: pathlib.Path):
    env = os.environ.copy()
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env.pop("CLAUDE_CODE_REMOTE", None)
    proc = subprocess.run(
        ["bash", str(HOOK)],
        capture_output=True,
        env=env,
        timeout=20,
    )
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    err = proc.stderr.decode("utf-8", errors="replace").strip()
    return proc.returncode, out, err


def write_repo(root: pathlib.Path, terms, ledger: str):
    claude = root / ".claude"
    (claude / "rules").mkdir(parents=True)
    (claude / "terms.json").write_text(json.dumps(terms, ensure_ascii=False), encoding="utf-8")
    (claude / "rules" / "ledger.md").write_text(ledger, encoding="utf-8")


def check_notice() -> int:
    failures = 0
    print("[1] 금지어 한 줄, 원장 갱신 안내, 더 옛 원장은 덮지 않음")
    terms = {"banned": [{"word": "가짜말"}, {"word": "다른말"}]}
    new_ledger = "# 업무 지침 원장 (v1.7 · 2026-12-14)\n새 본문\n"
    old_ledger = "# 업무 지침 원장 (v1.0 · 2026-01-01)\n옛 본문\n"
    newer_ledger = "# 업무 지침 원장 (v9.9 · 2026-12-14)\n더 새 본문\n"

    with tempfile.TemporaryDirectory() as raw:
        base = pathlib.Path(raw)

        root = base / "changed"
        home = base / "home-changed"
        write_repo(root, terms, new_ledger)
        dest = home / ".claude" / "rules"
        dest.mkdir(parents=True)
        (dest / "ledger.md").write_text(old_ledger, encoding="utf-8")
        code, out, err = run_hook(root, home)
        lines = out.splitlines()
        if code != 0 or err:
            print(f"  [실패] 종료 {code}, 오류: {err!r}")
            failures += 1
        if "금지어: 가짜말 · 다른말" not in lines:
            print(f"  [실패] 금지어 줄이 없다: {out!r}")
            failures += 1
        if NOTICE not in lines or AUTHORITY not in lines:
            print(f"  [실패] 갱신 안내가 없다: {out!r}")
            failures += 1
        if (dest / "ledger.md").read_text(encoding="utf-8") != new_ledger:
            print("  [실패] 사용자 원장이 새 내용으로 바뀌지 않았다")
            failures += 1

        root = base / "same"
        home = base / "home-same"
        write_repo(root, terms, new_ledger)
        dest = home / ".claude" / "rules"
        dest.mkdir(parents=True)
        (dest / "ledger.md").write_text(new_ledger, encoding="utf-8")
        code, out, _ = run_hook(root, home)
        if code != 0 or "바뀌었습니다" in out:
            print(f"  [실패] 같은 원장인데 안내가 나왔다: {out!r}")
            failures += 1

        root = base / "newer"
        home = base / "home-newer"
        write_repo(root, terms, old_ledger)
        dest = home / ".claude" / "rules"
        dest.mkdir(parents=True)
        (dest / "ledger.md").write_text(newer_ledger, encoding="utf-8")
        code, out, _ = run_hook(root, home)
        kept = (dest / "ledger.md").read_text(encoding="utf-8")
        if code != 0 or "바뀌었습니다" in out or kept != newer_ledger:
            print(f"  [실패] 더 새 원장을 덮었다: {out!r} / {kept!r}")
            failures += 1

        root = base / "fresh"
        home = base / "home-fresh"
        write_repo(root, {"banned": []}, new_ledger)
        code, out, _ = run_hook(root, home)
        created = home / ".claude" / "rules" / "ledger.md"
        if code != 0 or not created.is_file() or "바뀌었습니다" in out or "금지어:" in out:
            print(f"  [실패] 처음 복사: {out!r} exists={created.is_file()}")
            failures += 1

        root = base / "broken"
        home = base / "home-broken"
        write_repo(root, terms, new_ledger)
        (root / ".claude" / "terms.json").write_text("{ 깨진", encoding="utf-8")
        (home / ".claude" / "rules").mkdir(parents=True)
        (home / ".claude" / "rules" / "ledger.md").write_text(old_ledger, encoding="utf-8")
        code, out, err = run_hook(root, home)
        if code != 0 or err or "금지어:" in out or NOTICE not in out:
            print(f"  [실패] 깨진 용어표: code={code} out={out!r} err={err!r}")
            failures += 1
    return failures


def check_words_not_in_sources() -> int:
    """훅 파일과 원장에 용어표 금지어가 글자로 들어 있지 않은지 본다."""
    print("[2] 훅 파일과 원장에 금지어가 없다")
    spec = importlib.util.spec_from_file_location("terms_guard", HERE / "terms-guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    data = mod.load_terms(str(REPO))
    entries = mod.banned_entries(data)
    failures = 0
    for rel in (".claude/hooks/session-start.sh", ".claude/rules/ledger.md"):
        text = (REPO / rel).read_text(encoding="utf-8")
        hits = mod.find_hits(text, entries)
        if hits:
            print(f"  [실패] {rel}: {hits}")
            failures += 1
    return failures


if __name__ == "__main__":
    total = check_notice() + check_words_not_in_sources()
    if total:
        print(f"\n실패 {total}건")
        sys.exit(1)
    print("통과: 금지어는 파일에서 읽어 한 줄로 냈고, 원장이 바뀐 경우에만 안내했으며, "
          "더 옛 원장은 덮지 않았고, 훅 파일과 원장에 금지어가 없습니다.")
