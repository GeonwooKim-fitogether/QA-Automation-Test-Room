#!/usr/bin/env python3
"""ledger-refresh 훅이 세션 도중 바뀐 원장만 알리는지 확인하는 시험.

실행: python3 .claude/hooks/ledger-refresh.test.py

네 방향을 본다. 세션의 첫 말에서는 조용해야 하고(session-start 가 이미 읽었다), 안 바뀌었으면 계속
조용해야 하고(매 말마다 끼어들면 사람이 훅을 끈다), 바뀌었으면 바뀐 부분이 세션에 들어가야 하고(안 들어가면
옛 원장대로 일한다), 어떤 오류에서도 조용히 0 으로 물러나야 한다(사용자의 말을 막지 않는다).

진짜 저장소와 진짜 홈 폴더는 건드리지 않는다. 임시 폴더를 저장소·홈으로 꾸며 돌린다.
"""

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
HOOK = HERE / "ledger-refresh.py"

# 한국어 Windows 와 같은 조건 — 파이프의 기본 인코딩이 cp949 다.
CP949_ENV = {**os.environ, "PYTHONIOENCODING": "cp949", "PYTHONUTF8": "0"}

LEDGER_V1 = "# 업무 지침 원장 (v1.0 · 2026-12-15)\n\n## 1. 원칙\n- 하나\n- 둘\n"
LEDGER_V2 = "# 업무 지침 원장 (v1.1 · 2026-12-15)\n\n## 1. 원칙\n- 하나\n- 둘\n- 새로 생긴 규칙 셋\n"


def setup(tmp, ledger=LEDGER_V1):
    root = pathlib.Path(tmp) / "repo"
    home = pathlib.Path(tmp) / "home"
    (root / ".claude" / "rules").mkdir(parents=True)
    home.mkdir()
    if ledger is not None:
        (root / ".claude" / "rules" / "ledger.md").write_text(ledger, encoding="utf-8")
    return root, home


def run(root, home, payload=None, stdin=None):
    env = {**CP949_ENV, "CLAUDE_PROJECT_DIR": str(root), "HOME": str(home), "USERPROFILE": str(home)}
    data = stdin if stdin is not None else json.dumps(payload or {"session_id": "s1"}).encode("utf-8")
    proc = subprocess.run([sys.executable, str(HOOK)], input=data,
                          capture_output=True, env=env, timeout=30)
    out = proc.stdout.decode("utf-8").strip()
    if not out:
        return proc.returncode, None
    data = json.loads(out)
    assert data["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    return proc.returncode, data["hookSpecificOutput"]["additionalContext"]


def write_ledger(root, text):
    path = root / ".claude" / "rules" / "ledger.md"
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # 시각이 확실히 달라지게


def main() -> int:
    failures = 0

    def fail(msg):
        nonlocal failures
        print(f"  [실패] {msg}")
        failures += 1

    print("[첫 말] 세션의 첫 말에서는 기준만 적고 조용하다")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp)
        code, ctx = run(root, home)
        if code != 0 or ctx is not None:
            fail(f"첫 말에 냈다 (코드 {code}): {ctx!r}")
        if not (home / ".claude" / "state" / "ledger-refresh" / "s1.json").is_file():
            fail("기준 파일을 적지 않았다")

    print("[안 바뀜] 원장이 그대로면 계속 조용하다")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp)
        run(root, home)
        for _ in range(3):
            code, ctx = run(root, home)
            if code != 0 or ctx is not None:
                fail(f"안 바뀌었는데 냈다 (코드 {code}): {ctx!r}")

    print("[시각만 바뀜] 내용이 같으면 조용하다")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp)
        run(root, home)
        write_ledger(root, LEDGER_V1)
        code, ctx = run(root, home)
        if code != 0 or ctx is not None:
            fail(f"내용이 같은데 냈다 (코드 {code}): {ctx!r}")

    print("[바뀜] 바뀌면 바뀐 부분을 넣고, 같은 변경을 두 번 넣지 않는다 (cp949 조건)")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp)
        run(root, home)
        write_ledger(root, LEDGER_V2)
        code, ctx = run(root, home)
        if code != 0 or not ctx:
            fail(f"바뀌었는데 안 냈다 (코드 {code})")
        else:
            if "v1.0 → v1.1" not in ctx or "지금부터 적용" not in ctx:
                fail(f"머리 안내(버전·적용 문구)가 없다: {ctx!r}")
            if "+- 새로 생긴 규칙 셋" not in ctx:
                fail(f"바뀐 줄이 차이에 없다: {ctx!r}")
            if "+- 하나" in ctx:
                fail(f"안 바뀐 줄을 바뀐 것으로 냈다: {ctx!r}")
        code, ctx = run(root, home)
        if code != 0 or ctx is not None:
            fail(f"같은 변경을 두 번 냈다: {ctx!r}")
        write_ledger(root, LEDGER_V2 + "- 넷\n")
        code, ctx = run(root, home)
        if not ctx or "+- 넷" not in ctx or "+- 새로 생긴 규칙 셋" in ctx:
            fail(f"두 번째 변경은 그 사이 차이만 넣어야 한다: {ctx!r}")

    print("[세션 분리] 다른 세션은 자기 첫 말을 기준으로 삼는다")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp)
        run(root, home, {"session_id": "a"})
        write_ledger(root, LEDGER_V2)
        code, ctx = run(root, home, {"session_id": "b"})
        if code != 0 or ctx is not None:
            fail(f"새 세션 첫 말에 냈다: {ctx!r}")

    print("[큰 변경] 차이가 크면 차이 대신 다시 읽으라는 안내와 바뀐 장 제목을 넣는다")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp)
        run(root, home)
        big = LEDGER_V2 + "## 2. 새 장\n" + "".join(f"- 규칙 {i} " + "가" * 40 + "\n" for i in range(400))
        write_ledger(root, big)
        code, ctx = run(root, home)
        if code != 0 or not ctx:
            fail(f"큰 변경에 안 냈다 (코드 {code})")
        elif len(ctx) > 9000 or "처음부터 다시 읽고" not in ctx or "## 2. 새 장" not in ctx:
            fail(f"큰 변경 안내가 틀렸다 (길이 {len(ctx)}): {ctx[:300]!r}")

    print("[대체 위치] 저장소에 원장이 없으면 홈의 원장을 본다")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp, ledger=None)
        (home / ".claude" / "rules").mkdir(parents=True)
        hp = home / ".claude" / "rules" / "ledger.md"
        hp.write_text(LEDGER_V1, encoding="utf-8")
        run(root, home)
        hp.write_text(LEDGER_V2, encoding="utf-8")
        os.utime(hp, ns=(0, hp.stat().st_mtime_ns + 5_000_000_000))
        code, ctx = run(root, home)
        if code != 0 or not ctx or "v1.0 → v1.1" not in ctx:
            fail(f"홈 원장 변경을 못 알렸다 (코드 {code}): {ctx!r}")

    print("[오류] 어떤 오류에서도 조용히 0 으로 물러난다")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp, ledger=None)
        cases = [("원장 없음", {"stdin": None}), ("입력이 JSON 아님", {"stdin": b"not json"}),
                 ("입력 비어 있음", {"stdin": b""}), ("session_id 없음", {"payload": {"cwd": "x"}})]
        for why, kw in cases:
            code, ctx = run(root, home, payload=kw.get("payload"), stdin=kw.get("stdin"))
            if code != 0 or ctx is not None:
                fail(f"{why}: 조용히 0 이어야 한다 (코드 {code}): {ctx!r}")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp)
        state = home / ".claude" / "state" / "ledger-refresh"
        state.mkdir(parents=True)
        (state / "s1.json").write_text("{깨짐", encoding="utf-8")  # 깨진 기준 파일은 첫 말처럼 다시 적는다
        code, ctx = run(root, home)
        if code != 0 or ctx is not None:
            fail(f"깨진 기준 파일: 조용히 0 이어야 한다 (코드 {code}): {ctx!r}")
    with tempfile.TemporaryDirectory() as tmp:
        root, home = setup(tmp)
        (home / ".claude").write_text("파일이라 폴더를 못 만든다", encoding="utf-8")
        code, ctx = run(root, home)
        if code != 0 or ctx is not None:
            fail(f"기준을 못 적는 환경: 조용히 0 이어야 한다 (코드 {code}): {ctx!r}")

    print()
    if failures:
        print(f"실패 {failures}건")
        return 1
    print("모두 통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
