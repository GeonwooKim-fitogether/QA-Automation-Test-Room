"""밤 레일 자동 처리 넷(총괄 12-08) — 장비 없이 돈다. 넣을 자리: cell-bench/tests/test_night_auto.py (R&D 초안 2026-12-08).

① 출발 전 확인 실패 → 실행기가 움직이기 전에 멈추고 '위치 없음' 셀 목록을 남긴다 · night_step 이 그 셀만 재부팅하고 다시 띄울지 판정한다.
② 멈춤 파일 → 서 있을 때만 멈추고 정상 끝(서보 끄기 · 기록) · 파일이 남아 있으면 시작하지 않는다.
③ 충전 안 되는 자리(data/no_charge.json) → 잔량 관문에서 뺀다 · 실행 기록에 남는다.
④ 끝 표지(data/motion_end.json) → 결과 JSON 뒤에 쓰인다 · night_step 은 파일 변화가 아니라 내용(t)을 짧은 주기로 읽는다.
⑤ 장면 늦음(총괄 12-08 채택 scene_lag_fix_1208.md) → 출발 전 확인이 LabSat 시작 늦음을 재고 실행기가 t0 를 늦춘다 · 못 재면 움직이기 전에 멈춘다.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "tools"))
from motionbench import charge, depart, move_list  # noqa: E402
from test_motion_long import rl  # noqa: E402,F401  (fixture)
from test_motion_m2_modes import FakeMaster, rm, wire  # noqa: E402,F401  (rm 은 fixture)
from test_motion_rail import _put, rr  # noqa: E402,F401  (rr 은 fixture)
from test_move_list import GOOD, _follow, _wire_readback, _FakeLabSat  # noqa: E402

import night_step  # noqa: E402


def _move(rm, depart_arg=None):
    m, info = FakeMaster(), {}
    try:
        reason = rm.move(m, info, "long", 5.0, 2.0, depart_arg)
    except KeyboardInterrupt:
        pytest.fail("KeyboardInterrupt 가 move() 밖으로 샜다")
    return reason, info


# ---------------------------------------------------------------- ③ 충전 안 되는 자리

def test_no_charge_file_and_lowest_skips_it(tmp_path):
    f = tmp_path / "no_charge.json"
    f.write_text(json.dumps({"seats": [{"seat": "2행 6열", "cell": 10690, "why": "포고 휨"}]}, ensure_ascii=False), encoding="utf-8")
    nc = charge.no_charge(f)
    assert nc == {10690: "2행 6열 포고 휨"}
    now = 1000.0
    doc = {"t": now, "cells": {"10690": {"battery": 3, "t": now}, "10677": {"battery": 80, "t": now}}}
    assert charge.lowest(doc, {10690, 10677}, now)[0] == 3                 # 빼지 않으면 3 % 로 시작 거부
    assert charge.lowest(doc, {10690, 10677}, now, set(nc))[:2] == (80, 1)  # 빼면 80 % · 1대
    assert charge.no_charge(tmp_path / "없음.json") == {}                  # 파일이 없으면 옛 동작
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert charge.no_charge(tmp_path / "bad.json") == {}


def test_snapshot_keeps_address():
    class C:
        battery, t, ip = 77, 5.0, "192.168.1.175"
    assert charge.snapshot({10781: C()}, 6.0)["cells"]["10781"] == {"battery": 77, "t": 5.0, "ip": "192.168.1.175"}


def test_run_records_no_charge_seat(rl, monkeypatch, tmp_path):
    rm = rl
    f = tmp_path / "no_charge.json"
    f.write_text(json.dumps({"seats": [{"seat": "2행 6열", "cell": 10690, "why": "포고 휨"}]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(charge, "NO_CHARGE_FILE", f)
    monkeypatch.setattr(charge.no_charge, "__defaults__", (f,))
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm)
    assert reason == rm.DONE_LONG, reason
    assert info["batt_start"]["no_charge"] == {"10690": "2행 6열 포고 휨"}


# ---------------------------------------------------------------- ② 멈춤 파일

def test_stop_file_before_start_refuses_without_adapter(rl, monkeypatch, tmp_path):
    rm = rl
    stop = tmp_path / "motion_stop"
    stop.write_text("", encoding="utf-8")
    monkeypatch.setattr(rm, "STOP_FILE", stop)
    _put(rm.APPROVAL_LONG, GOOD)
    wire(rm, monkeypatch, speed=3000)
    reason, info = _move(rm)
    assert reason.startswith("거부 — 멈춤 파일") and "final" not in info, reason
    assert stop.exists()                                                   # 실행기는 지우지 않는다


def test_stop_file_during_run_stops_while_standing(rl, monkeypatch, tmp_path):
    """첫 이동을 보낸 뒤 멈춤 파일 — 다음 이동을 보내기 전(서 있을 때) 멈추고, 서보를 끄고, Quick stop 걸쇠 없이 정상 끝."""
    rm = rl
    stop = tmp_path / "motion_stop"
    monkeypatch.setattr(rm, "STOP_FILE", stop)
    _put(rm.APPROVAL_LONG, GOOD)
    follow = _follow()

    def on_tick(c, v):
        if stop.exists() and c.real.target is not None:                    # 멈춤 뒤에는 다음 이동이 안 나간다 — 가짜 드라이브는 계획을
            c.speed, c.pos = 0, c.real.target                              # 더 따라가지 않고 마지막 목표에 서 있다(도착 확인이 와야 멈춘다, QA 6)
            return
        follow(c, v)
        if c.real.target is not None and not stop.exists() and getattr(c, "_sent_first", False):
            stop.write_text("", encoding="utf-8")
        c._sent_first = getattr(c, "_sent_first", False) or c.real.target == _first_target(rm)
    box = wire(rm, monkeypatch, speed=3000, on_tick=on_tick)
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm)
    mv = info["moves"]
    assert reason == rm.DONE_STOP_FILE, (reason, mv)
    assert 1 <= mv["done"] < mv["n"] and "멈춤 파일" in mv["stopped"]
    assert "leg_now" not in info and "interrupted_leg" not in info         # 움직이는 도중이 아니었다
    assert info["final"]["state"] == "SWITCH_ON_DISABLED" and not info["alarms"], info.get("alarms")
    assert mv["valid"] is False and "멈춘 운전" in mv["invalid"]


def test_stop_file_waits_target_reached_before_stopping(rl, monkeypatch, tmp_path):
    """멈춤 파일 — 마지막 이동의 도착 확인(±1 mm)이 안 오면 정상 멈춤으로 끝내지 않는다(QA 12-08 조건 6)."""
    rm = rl
    stop = tmp_path / "motion_stop"
    monkeypatch.setattr(rm, "STOP_FILE", stop)
    _put(rm.APPROVAL_LONG, GOOD)
    follow = _follow()
    first = _first_target(rm)

    def on_tick(c, v):
        if stop.exists():
            c.speed, c.pos = 0, first + 3000                                # 목표에서 3 mm — 계획 도착(5 mm)은 넘지만 도착 확인은 아님
            return
        follow(c, v)
        if c.real.target == first:
            stop.write_text("", encoding="utf-8")
    box = wire(rm, monkeypatch, speed=3000, on_tick=on_tick)
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm)
    assert "멈춤 전 이동 1 도착 확인이 안 온다" in reason, reason
    assert info["final"]["state"] == "SWITCH_ON_DISABLED"


def _first_target(rm):
    from test_motion_rail import PLUS
    return PLUS - GOOD["moves"][0]["to_from_left_mm"] * 1000


# ---------------------------------------------------------------- ① 출발 전 확인 (별도 프로세스, QA 12-08 조건 1)

class FakeCheck:
    """depart.Check 대신 — polls 번째 poll 에 결과를 낸다. stop() 이 불렸는지 남긴다."""
    made: list = []

    def __init__(self, expect, skip, result=None, polls=3, on_poll=None, given=None):
        self.expect, self.skip, self.result, self.left, self.on_poll = expect, skip, result, polls, on_poll
        self.given = given or {}                                            # play_wall · scene_start
        self.stopped = 0
        FakeCheck.made.append(self)

    def poll(self):
        if self.on_poll:
            self.on_poll()
        self.left -= 1
        return dict(self.result) if self.result is not None and self.left <= 0 else None

    def stop(self):
        self.stopped += 1


def _check(monkeypatch, rm, **kw):
    FakeCheck.made = []
    monkeypatch.setattr(rm.depart_mod, "Check", lambda expect, skip, sec=60.0, **given: FakeCheck(expect, skip, given=given, **kw))


@pytest.fixture
def scene(rl, monkeypatch, tmp_path):
    rm = rl
    _FakeLabSat.calls, _FakeLabSat.fail = [], None
    monkeypatch.setattr(rm.labsat, "LabSat", _FakeLabSat)
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    monkeypatch.setattr(move_list, "DEPART_DONE_S", 0.2)
    monkeypatch.setattr(rm.depart_mod, "scene_start", lambda name, scenes=None: S22_START)
    _put(rm.APPROVAL_LONG, {**GOOD, "scene": {"file": "S22_Scen1B", "offset_s": 1.5}})
    return rm


S22_START = 1796132520.0                                                    # 2026-12-01T13:42:00Z
LAG_OK = {"lag_s": 2.4, "n": 23, "lo": 2.39, "hi": 2.41, "spread": 0.02}  # 시험이 빨리 끝나게 받는 범위 아래 끝 가까이
PASS = {"code": 0, "head": "장면 23", "nofix": [], "sky": [], "scene": list(range(23)), "expect": 23, "scene_lag": LAG_OK}


FAIL3 = {"code": 2, "head": "장면 20 · 위치 없음 3", "why": "통과 아님 — 위치 없음 10694 · 10781 · 11619",
         "nofix": [10694, 10781, 11619], "sky": [], "scene": list(range(20)), "expect": 23}


def test_depart_fail_stops_before_moving_and_lists_cells(scene, monkeypatch):
    rm = scene
    _check(monkeypatch, rm, result=FAIL3)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": {10686, 10690}, "lead_s": 1.0})
    mv = info["moves"]
    assert reason.startswith("출발 전 확인 실패") and mv["done"] == 0, reason
    assert mv["depart"]["nofix"] == [10694, 10781, 11619] and mv["depart"]["expect"] == 23
    (c,) = FakeCheck.made
    assert (c.expect, c.skip) == (23, {10686, 10690}) and c.stopped == 1      # 자식은 늘 끝낸다
    assert info["final"]["state"] == "SWITCH_ON_DISABLED"


def test_depart_pass_runs_whole_list(scene, monkeypatch):
    rm = scene
    _check(monkeypatch, rm, result=PASS)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    assert reason == rm.DONE_LONG and info["moves"]["depart"]["code"] == 0, reason


def test_depart_spawn_error_is_failure_not_crash(scene, monkeypatch):
    rm = scene

    def boom(e, s, sec=60.0, **given):
        raise OSError("python.exe 없음")
    monkeypatch.setattr(rm.depart_mod, "Check", boom)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    assert reason.startswith("출발 전 확인 실패") and "python.exe 없음" in reason and info["moves"]["done"] == 0, reason


def test_depart_too_slow_kills_child_and_aborts(scene, monkeypatch):
    rm = scene
    _check(monkeypatch, rm, result=None)                                 # 끝나지 않는 자식
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    assert "끝나지 않음" in reason and info["moves"]["done"] == 0, reason
    assert FakeCheck.made[0].stopped == 1 and info["final"]["state"] == "SWITCH_ON_DISABLED"


def test_stop_file_during_depart_wait_stops_and_kills_child(scene, monkeypatch, tmp_path):
    rm = scene
    stop = tmp_path / "motion_stop"
    _check(monkeypatch, rm, result=None, on_poll=lambda: stop.write_text("", encoding="utf-8"))
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    assert reason == rm.DONE_STOP_FILE and info["moves"]["done"] == 0, reason
    assert FakeCheck.made[0].stopped == 1 and not info["alarms"]


def test_depart_check_parses_tool_output():
    out = ("21:42:33 끝 코드 2\n21:41:33 ~ 21:42:33 · 셀 23대 · 장면 21 · 실제 하늘 0 · 위치 없음 2 · 기대 23\n"
           "통과 아님 — 위치 없음 10694 · 10781\n10677  셀 GPS 시각 − PC 시각 중앙 -5.10일 · 실제 하늘 표본 0/118  장면\n"
           "10694  위치 없음\n10781  위치 없음\n")
    r = depart.parse(out, 2, 23)
    assert (r["code"], r["nofix"], r["scene"], r["sky"], r["expect"]) == (2, [10694, 10781], [10677], [], 23)
    assert r["head"].startswith("21:41:33") and r["why"].startswith("통과 아님")
    crash = depart.parse("Traceback (most recent call last):\n  ...\nMemoryError\n", 1, 23)
    assert crash["code"] is None and "MemoryError" in crash["error"]   # 파이썬 오류의 끝 코드 1 을 '실제 하늘'로 읽지 않는다


def test_depart_check_runs_real_child_low_priority(monkeypatch, tmp_path):
    """진짜 자식 프로세스 — 확인 도구 자리에 작은 대역 스크립트. 낮은 우선순위 · 새 프로세스 묶음 · 출력은 임시 파일."""
    tool = tmp_path / "gps_source_check.py"
    tool.write_text("import sys\nprint('12:00:00 끝 코드 2')\nprint('머리줄')\nprint('통과 아님 — 위치 없음 10694')\n"
                    "print('10694  위치 없음')\nprint(' '.join(sys.argv[1:]))\nsys.exit(2)\n", encoding="utf-8")
    monkeypatch.setattr(depart, "TOOL", tool)
    seen = {}
    real = depart.subprocess.Popen

    def spy(cmd, **kw):
        seen.update(kw, cmd=cmd)
        return real(cmd, **kw)
    c = depart.Check(23, {10690, 10686}, popen=spy)
    r = None
    for _ in range(200):
        r = c.poll()
        if r is not None:
            break
        time.sleep(0.05)
    assert r["code"] == 2 and r["nofix"] == [10694] and "--skip 10686,10690" in r["lines"][-1]
    assert seen["creationflags"] == depart.LOW_PRIO | depart.OWN_GROUP and seen["stdin"] == depart.subprocess.DEVNULL
    c.stop()                                                             # 끝난 뒤 불러도 문제없다


def test_depart_check_stop_kills_running_child(tmp_path, monkeypatch):
    tool = tmp_path / "gps_source_check.py"
    tool.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    monkeypatch.setattr(depart, "TOOL", tool)
    c = depart.Check(23, set())
    assert c.poll() is None
    t = time.time()
    c.stop()
    assert c.p.poll() is not None and time.time() - t < 6


def test_scene_without_moves_refused(rl, monkeypatch, tmp_path):
    """moves 없는 scene 승인은 받지 않는다 — _long_run 으로 빠지면 출발 전 확인 · 멈춤 파일이 소리 없이 꺼진다(Red A 12-08 조건 3)."""
    from test_motion_long import LONG
    rm = rl
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    _put(rm.APPROVAL_LONG, {**LONG, "scene": {"file": "S22_Scen1B", "offset_s": 1.5}})
    wire(rm, monkeypatch, speed=3000)
    for dep in (None, {"expect": 23, "skip": set()}):
        reason, info = _move(rm, dep)
        assert reason.startswith("거부 — 장면(scene)은 이동 목록(moves)과 함께만") and "final" not in info, reason


def test_depart_with_moves_but_no_scene_refused(rl, monkeypatch, tmp_path):
    rm = rl
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    _put(rm.APPROVAL_LONG, GOOD)
    wire(rm, monkeypatch, speed=3000)
    reason, info = _move(rm, {"expect": 23, "skip": set()})
    assert reason.startswith("거부 — 출발 전 확인") and "scene + moves" in reason and "final" not in info, reason


def test_depart_scene_json_missing_refused_before_servo_on(rl, monkeypatch, tmp_path):
    """scene.json 이 없는 장면이면 진짜 scene_start 가 None 을 내고, 서보 온 · 플러그 · LabSat 전에 거부한다(QA 12-08 조건 4)."""
    rm = rl
    _FakeLabSat.calls, _FakeLabSat.fail = [], None
    monkeypatch.setattr(rm.labsat, "LabSat", _FakeLabSat)
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    monkeypatch.setattr(depart, "SCENES", tmp_path / "scenes")                  # 빈 장면 폴더 — 함수는 바꿔 끼우지 않는다
    assert rm.depart_mod.scene_start is depart.scene_start and depart.scene_start.__module__ == "motionbench.depart"
    _put(rm.APPROVAL_LONG, {**GOOD, "scene": {"file": "S99_없는장면", "offset_s": 1.5}})
    wire(rm, monkeypatch, speed=3000)
    reason, info = _move(rm, {"expect": 23, "skip": set()})
    assert reason.startswith("거부 — 출발 전 확인은 장면 시작 시각이 있어야") and "S99_없는장면/scene.json" in reason, reason
    assert "final" not in info and "plug_start" not in info and not _FakeLabSat.calls, info


def _scene_json(root: Path, name: str, start_utc: str = "2026-12-01T13:42:00Z") -> Path:
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / "scene.json").write_text(json.dumps({"start_utc": start_utc}), encoding="utf-8")
    return root


def test_scene_with_start_time_needs_depart(rl, monkeypatch, tmp_path):
    """장면 시작 시각이 있는 장면 + 이동 목록 운전은 --depart-expect 가 없으면 서보 온 · 플러그 · LabSat 전에 거부(Red A 12-08 B2)."""
    rm = rl
    _FakeLabSat.calls, _FakeLabSat.fail = [], None
    monkeypatch.setattr(rm.labsat, "LabSat", _FakeLabSat)
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    monkeypatch.setattr(depart, "SCENES", _scene_json(tmp_path / "scenes", "S22_Scen1B"))
    assert depart.scene_start("S22_Scen1B") == S22_START
    _put(rm.APPROVAL_LONG, {**GOOD, "scene": {"file": "S22_Scen1B", "offset_s": 1.5}})
    wire(rm, monkeypatch, speed=3000)
    reason, info = _move(rm, None)
    assert reason.startswith("거부 — 장면 시작 시각이 있는 장면(S22_Scen1B)") and "--depart-expect" in reason, reason
    assert "final" not in info and "plug_start" not in info and not _FakeLabSat.calls, info


def test_scene_without_start_time_runs_and_says_not_measured(rl, monkeypatch, tmp_path):
    """scene.json 없는 장면(S09 같은)은 출발 전 확인 없이 돌고, 끝 줄에 '장면 늦음 재지 않음'을 찍는다(Red A 12-08 B2 · 조건 7)."""
    rm = rl
    _FakeLabSat.calls, _FakeLabSat.fail = [], None
    monkeypatch.setattr(rm.labsat, "LabSat", _FakeLabSat)
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    monkeypatch.setattr(depart, "SCENES", tmp_path / "scenes")
    _put(rm.APPROVAL_LONG, {**GOOD, "scene": {"file": "S30_Scn1", "offset_s": 0.4}})
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, None)
    assert reason == rm.DONE_LONG and len(_FakeLabSat.calls) == 1, reason
    lines = rm._summary(info, "x")
    assert any(x.startswith("[DONE] 장면 늦음 재지 않음 — 레일 t0 = 재생 명령 + 0.4초") for x in lines), lines
    assert "lag_s" not in info["moves"]["scene"] and "clock_step_s" not in info["moves"]["scene"]


def test_clock_step_before_depart_stops_before_moving(scene, monkeypatch):
    """재생 때와 확인 시작 때의 (벽시계 − perf_counter) 가 0.05초 넘게 다르면 확인을 띄우지 않고 움직이기 전에 멈춘다(Red A 12-08 B5)."""
    rm = scene
    _check(monkeypatch, rm, result=PASS)
    calls = [0]

    def wall():
        calls[0] += 1
        return time.time() + (0.0 if calls[0] == 1 else 0.2)                    # 재생 뒤 시계가 0.2초 뜀
    monkeypatch.setattr(move_list, "WALL", wall)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    assert reason.startswith("PC 시계 뜀 +0.2") and "확인 시작" in reason, reason
    assert info["moves"]["done"] == 0 and not FakeCheck.made and info["final"]["state"] == "SWITCH_ON_DISABLED"
    assert info["moves"]["scene"]["clock_step_s"]["확인 시작"] == pytest.approx(0.2, abs=0.01)


def test_clock_step_small_is_recorded_and_passes():
    sc = {"wall_minus_clock_play": time.time() - time.perf_counter()}
    move_list.clock_step(sc, "확인 시작", time.perf_counter)
    assert abs(sc["clock_step_s"]["확인 시작"]) <= 0.01
    move_list.clock_step({}, "확인 시작", time.perf_counter)                    # 재생 기록이 없으면(옛 운전) 아무것도 안 한다


# ---------------------------------------------------------------- 출발 전 확인 자식의 꼬리 읽기 (Red A 12-08 조건 1)

def _raw_file(path: Path, t_start: float, n: int, every_s: float = 0.001, size: int = 90) -> list[float]:
    """live_raw 모양 파일 — '<QH' + 데이터그램. 길이를 조금씩 바꿔 경계 찾기를 시험한다. 레코드 시각 목록을 돌려준다."""
    import struct
    rec = struct.Struct("<QH")
    ts, parts = [], []
    for i in range(n):
        t = t_start + i * every_s
        body = bytes([i % 251]) * (size + i % 17)
        parts.append(rec.pack(int(t * 1e6), len(body)) + body)
        ts.append(t)
    path.write_bytes(b"".join(parts) + b"\x01\x02\x03")                   # 쓰다 끊긴 꼬리
    return ts


def test_depart_check_reads_only_tail(tmp_path, monkeypatch):
    """20 MB 파일 — 끝 60초만 덮을 만큼(처음 8 MB)만 읽고, 경계를 맞게 찾아 구간 레코드를 빠짐없이 돌려준다."""
    import depart_check as DC
    monkeypatch.setattr(DC, "READ", {"files": 0, "bytes": 0, "short": []})
    f = tmp_path / "20261207-213657.bin"
    t_start = 1_765_000_000.0
    ts = _raw_file(f, t_start, 200_000)                                     # 약 20 MB · 200초
    assert f.stat().st_size > 2 * DC.TAIL_START
    t1 = ts[-1]
    got = DC.read_tail(f, t1 - 60, t1, t_start)
    want = [t for t in ts if t >= got[0][0]]
    assert [round(x, 6) for x, _ in got] == [round(t, 6) for t in want]    # 경계부터 끝까지 하나도 빠지지 않음
    assert got[0][0] <= t1 - 60 and DC.READ["bytes"] == DC.TAIL_START     # 한 번에 덮음 — 통째로 읽지 않음
    assert DC.READ["short"] == []


def test_depart_check_widens_then_caps(tmp_path, monkeypatch):
    import depart_check as DC
    monkeypatch.setattr(DC, "READ", {"files": 0, "bytes": 0, "short": []})
    monkeypatch.setattr(DC, "TAIL_START", 1 << 20)
    monkeypatch.setattr(DC, "TAIL_MAX", 4 << 20)
    f = tmp_path / "20261207-213657.bin"
    ts = _raw_file(f, 1_765_000_000.0, 100_000)                             # 약 10 MB · 100초
    got = DC.read_tail(f, ts[-1] - 90, ts[-1], ts[0])                       # 90초는 4 MB 로 못 덮는다
    assert DC.READ["bytes"] == (1 + 2 + 4) << 20 and DC.READ["short"] == [f.name] and got[0][0] > ts[-1] - 90


def test_depart_check_main_prints_tool_lines_and_tail_line(tmp_path, capsys):
    import depart_check as DC
    f = tmp_path / "20261207-213657.bin"
    _raw_file(f, time.time() - 30, 1000, every_s=0.01)                      # GPS 패킷이 아닌 데이터 — 셀 0대
    rc = DC.main(["--expect", "23", "--data", str(tmp_path)])
    lines = capsys.readouterr().out.splitlines()
    assert rc == 2 and lines[0].endswith("끝 코드 2") and lines[-1].startswith("꼬리 읽기 — 파일 1개")
    r = depart.parse("\n".join(lines), 2, 23)
    assert r["code"] == 2 and r["read"].startswith("꼬리 읽기")


def test_depart_without_scene_refused(rl, monkeypatch, tmp_path):
    rm = rl
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    _put(rm.APPROVAL_LONG, GOOD)
    wire(rm, monkeypatch, speed=3000)
    reason, info = _move(rm, {"expect": 23, "skip": set()})
    assert reason.startswith("거부 — 출발 전 확인") and "final" not in info, reason


def test_depart_cells_from_check_lines():
    lines = ["21:41:33 ~ 21:42:33 · 셀 23대 · 장면 20 · 실제 하늘 0 · 위치 없음 3", "통과 아님 — 위치 없음 10694 · 10781 · 11619",
             "10677  셀 GPS 시각 − PC 시각 중앙 -5.10일 · 실제 하늘 표본 0/118  장면", "10694  위치 없음", "10781  위치 없음",
             "10699  셀 GPS 시각 − PC 시각 중앙 +0.00일 · 실제 하늘 표본 3/100  실제 하늘"]
    assert depart.cells_with(lines, "위치 없음") == [10694, 10781]
    assert depart.cells_with(lines, "실제 하늘") == [10699]


# ---------------------------------------------------------------- ⑤ 장면 늦음 (총괄 12-08 채택 scene_lag_fix_1208.md)

def _pk(serial, play, start, lag, scene_s, fix="A", sky=False, jitter=0.0):
    """(수신 PC 시각, 가짜 Gps) — 장면 scene_s 초의 패킷이 재생 명령 + lag + scene_s 에 닿는다. sky 면 실제 하늘(수신 ≈ GPS 시각)."""
    from types import SimpleNamespace
    utc = start + scene_s
    x = (play + lag + scene_s + jitter) if not sky else (utc + 0.2)
    return x, SimpleNamespace(serial=serial, utc=utc, fix=fix, lat_deg=37.5, lon_deg=127.0)


def test_scene_lag_from_packets_skips_sky_nofix_and_skip_cells():
    import depart_check as DC
    play, start = 1796697055.001686, S22_START
    cells = {s: [_pk(s, play, start, 2.70 + i * 0.002, 300 + k * 0.5, jitter=(k % 3 - 1) * 0.01) for k in range(120)]
             for i, s in enumerate((10677, 10679, 10680))}
    cells[10699] = [_pk(10699, play, start, 2.7, 300 + k * 0.5, sky=True) for k in range(120)]          # 실제 하늘 — 빠진다
    cells[10694] = [_pk(10694, play, start, 2.7, 300 + k * 0.5, fix="N") for k in range(120)]          # 위치 없음 — 빠진다
    cells[10690] = [_pk(10690, play, start, 9.0, 300 + k * 0.5) for k in range(120)]                  # --skip — 빠진다
    cells[10781] = [_pk(10781, play, start, 2.7, 300 + k * 0.5) for k in range(3)]                     # 패킷 3개 — 모자라 빠진다
    r = DC.scene_lag(cells, play, start, {10690})
    assert r["n"] == 3 and abs(r["lag_s"] - 2.702) <= 0.002 and r["lo"] == 2.7 and r["hi"] == 2.704 and r["spread"] == 0.004, r
    assert DC.lag_line(r) == "장면 늦음 2.702초 · 셀 3 · 셀 중앙 2.700 ~ 2.704"
    old = [_pk(10677, play - 400, start, 2.7, 300 + k * 0.5) for k in range(120)]                      # 앞 재생 — 재생 명령 앞 패킷
    assert DC.scene_lag({10677: [p for p in old if p[0] < play] + cells[10677]}, play, start)["lo"] == 2.7   # x < play_wall 은 쓰지 않는다(Red A B6)
    pre = {10679: [(play - 1.0 - k * 0.01, g) for k, (x, g) in enumerate(cells[10679][:20])]}            # 재생 명령 앞에만 있는 셀 — 못 잼
    assert "error" in DC.scene_lag(pre, play, start)
    bad = DC.scene_lag({10699: cells[10699]}, play, start)
    assert "error" in bad and DC.lag_line(bad).startswith("장면 늦음 못 잼 — 장면으로 위치 잡은 셀 없음")


def test_parse_reads_lag_line_and_command_passes_times():
    base = ["10:00:00 끝 코드 0", "머리", "까닭", "10677  … 장면"]
    r = depart.parse("\n".join(base + ["장면 늦음 2.615초 · 셀 23 · 셀 중앙 2.607 ~ 2.618", "꼬리 읽기 — 파일 1개"]), 0, 23)
    assert r["scene_lag"] == {"lag_s": 2.615, "n": 23, "lo": 2.607, "hi": 2.618, "spread": 0.011} and r["scene"] == [10677]
    assert "scene_lag" not in depart.parse("\n".join(base), 0, 23)                                 # 줄이 없으면 칸이 없다
    assert depart.parse("\n".join(base + ["장면 늦음 못 잼 — 장면으로 위치 잡은 셀 없음"]), 0, 23)["scene_lag"]["error"].startswith("장면 늦음 못 잼")
    cmd = depart.command(23, {10690}, play_wall=1796697055.001686, scene_start=S22_START)
    assert cmd[cmd.index("--play-wall") + 1] == "1796697055.001686" and cmd[cmd.index("--scene-start") + 1] == "1796132520.000"
    assert "--play-wall" not in depart.command(23, set())                                            # 옛 부름은 그대로


def test_scene_start_reads_scene_json(tmp_path):
    (tmp_path / "S22_Scen1B").mkdir()
    (tmp_path / "S22_Scen1B" / "scene.json").write_text(json.dumps({"start_utc": "2026-12-01T13:42:00+00:00"}), encoding="utf-8")
    assert depart.scene_start("S22_Scen1B", tmp_path) == S22_START
    assert depart.scene_start("S09_Move1000", tmp_path) is None                                      # scene.json 없음


def test_depart_check_main_prints_lag_line(tmp_path, capsys):
    import depart_check as DC
    f = tmp_path / "20261207-213657.bin"
    _raw_file(f, time.time() - 30, 1000, every_s=0.01)
    DC.main(["--expect", "23", "--data", str(tmp_path), "--play-wall", "1796697055.0", "--scene-start", str(S22_START)])
    lines = capsys.readouterr().out.splitlines()
    assert lines[-2].startswith("장면 늦음 못 잼 — 장면으로 위치 잡은 셀 없음") and lines[-1].startswith("꼬리 읽기")
    assert depart.parse("\n".join(lines), 2, 23)["scene_lag"]["error"]


@pytest.mark.parametrize("lag,why", [
    (None, "줄이 없다"), ({"error": "장면으로 위치 잡은 셀 없음"}, "재지 못함"),
    ({**LAG_OK, "lag_s": 2.29}, "받는 범위"), ({**LAG_OK, "lag_s": 3.21}, "받는 범위"),
    ({**LAG_OK, "lag_s": 1.7}, "받는 범위"), ({**LAG_OK, "lag_s": 3.7}, "받는 범위"),
    ({**LAG_OK, "spread": 0.11}, "흩어짐"), ({**LAG_OK, "n": 11}, "절반"),
])
def test_lag_problem_limits(lag, why):
    assert why in move_list.lag_problem(lag, 23)
    assert move_list.lag_problem({**LAG_OK, "lag_s": 2.3}, 23) is None and move_list.lag_problem({**LAG_OK, "lag_s": 3.2, "n": 12}, 23) is None


def test_depart_lag_delays_t0_and_records(scene, monkeypatch):
    """잰 늦음만큼 첫 이동이 늦게 나간다 · 자식에 재생 명령 시각과 장면 시작을 넘긴다 · 실행 기록과 끝 줄에 남는다."""
    rm = scene
    _check(monkeypatch, rm, result=PASS)
    first, seen = _first_target(rm), {}
    follow = _follow()

    def on_tick(c, v):
        if c.real.target == first and "wall" not in seen:
            seen["wall"] = time.time()
        follow(c, v)
    box = wire(rm, monkeypatch, speed=3000, on_tick=on_tick)
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    sc = info["moves"]["scene"]
    assert reason == rm.DONE_LONG, reason
    (c,) = FakeCheck.made
    assert c.given == {"play_wall": sc["play_sent_wall"], "scene_start": S22_START}
    assert sc["lag_s"] == 2.4 and sc["lag_n"] == 23 and sc["lag_spread_s"] == 0.02
    assert abs(sc["t0_wall"] - sc["t0_wall_cmd"] - 2.4) < 1e-6 and abs(sc["scene_zero_wall"] - sc["play_sent_wall"] - 2.4) < 1e-6
    assert set(sc["clock_step_s"]) == {"확인 시작", "확인 끝"} and all(abs(v) <= move_list.CLOCK_STEP_MAX_S for v in sc["clock_step_s"].values())
    assert any(x.startswith("[DONE] 장면 늦음 2.4초") for x in rm._summary(info, "x")), rm._summary(info, "x")
    t_first = GOOD["moves"][0]["t_s"]
    assert seen["wall"] >= sc["t0_wall"] + t_first - 0.06, (seen["wall"] - sc["t0_wall_cmd"])       # 늦추기 전 t0 가 아니라 늦춘 t0 에 나감
    assert info["moves"]["valid"] is True, info["moves"].get("invalid")                             # 시차 판정도 새 t0 로 맞다
    assert info["depart_args"]["scene_start"] == S22_START


def test_depart_lag_out_of_range_stops_before_moving(scene, monkeypatch):
    rm = scene
    _check(monkeypatch, rm, result={**PASS, "scene_lag": {**LAG_OK, "lag_s": 4.5}})
    first, sent = _first_target(rm), []
    follow = _follow()

    def on_tick(c, v):
        if c.real.target == first:
            sent.append(1)
        follow(c, v)
    box = wire(rm, monkeypatch, speed=3000, on_tick=on_tick)
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    assert reason.startswith("장면 늦음 4.500초 — 받는 범위") and info["moves"]["done"] == 0 and not sent, reason
    assert "lag_s" not in info["moves"]["scene"] and info["final"]["state"] == "SWITCH_ON_DISABLED"


def test_depart_lag_line_missing_stops_before_moving(scene, monkeypatch):
    rm = scene
    _check(monkeypatch, rm, result={k: v for k, v in PASS.items() if k != "scene_lag"})
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    assert reason.startswith("장면 늦음 줄이 없다") and info["moves"]["done"] == 0, reason


def test_stop_file_during_lag_wait_still_stops(scene, monkeypatch, tmp_path):
    """늦춘 뒤 첫 이동까지 서서 기다리는 동안에도 멈춤 파일을 본다 — 움직이지 않고 정상 멈춤."""
    rm = scene
    stop = tmp_path / "motion_stop"
    got = {}
    _check(monkeypatch, rm, result={**PASS, "scene_lag": {**LAG_OK, "lag_s": 3.0}}, polls=1,
           on_poll=lambda: got.setdefault("t", time.time()))
    follow = _follow()

    def on_tick(c, v):
        if "t" in got and time.time() - got["t"] > 0.5 and not stop.exists():
            stop.write_text("", encoding="utf-8")                                   # 늦춘 기다림 한가운데
        follow(c, v)
    box = wire(rm, monkeypatch, speed=3000, on_tick=on_tick)
    _wire_readback(rm, monkeypatch, box)
    reason, info = _move(rm, {"expect": 23, "skip": set(), "lead_s": 1.0})
    mv = info["moves"]
    assert reason == rm.DONE_STOP_FILE and mv["done"] == 0 and mv["scene"]["lag_s"] == 3.0, reason
    assert "멈춤 파일" in mv["stopped"] and not info["alarms"] and info["final"]["state"] == "SWITCH_ON_DISABLED"


LIVE_RAW = [p for p in (HERE.parent / "data" / "live_raw", Path("C:/Dev/dynamic-bench/cell-bench/data/live_raw")) if p.is_dir()]
RUNS_1207_1208 = [   # (운전, 재생 명령 PC 시각, 장면 시작 UTC, 볼 구간(재생 뒤 초), 라이브로 잰 늦음 — live_lag_1208.json, 받나)
    ("12-07 순서 3 S09", 1796642403.282, 1793376000.0, (50, 110), 2.758, True),    # S09 는 122.6초마다 되풀이 — 첫 되풀이만
    ("12-07 시나리오 ② S21", 1796643180.849368, S22_START, (470 - 105, 470 - 45), 2.615, True),
    # 첫 운전은 t0 − 45초 자리에서 위치 잡은 셀이 3대뿐(20대를 11:11:42 ~ 11:13:13 재부팅) — 값은 맞지만 '절반 아래'로 멈춘다
    ("12-08 시나리오 ① 첫 운전 S22", 1796695594.208697, S22_START, (350 - 105, 350 - 45), 2.812, False),
    ("12-08 시나리오 ① 둘째 운전 S22", 1796697055.001686, S22_START, (350 - 105, 350 - 45), 2.822, True),
]


@pytest.mark.skipif(not LIVE_RAW, reason="live_raw 기록이 없는 곳")
@pytest.mark.parametrize("name,play,start,win,want,ok", RUNS_1207_1208, ids=[r[0] for r in RUNS_1207_1208])
def test_scene_lag_on_recorded_runs(name, play, start, win, want, ok):
    """12-07 · 12-08 운전 넷의 라이브 기록 — 출발 전 확인이 보는 자리(t0 − 105 ~ t0 − 45초)에서 재면 2.6 ~ 2.83초다.
    셀이 다 위치를 잡은 운전은 받고, 3대만 잡은 12-08 첫 운전은 '절반 아래'로 멈춘다(그 운전은 실제로 출발 전 확인이 실패해 재부팅했다)."""
    import mmap
    import struct
    import depart_check as DC
    from cellbench.protocol import parse_gps
    rec = struct.Struct("<QH")
    t0, t1 = play + win[0], play + win[1]
    cells = {}
    for f in sorted(LIVE_RAW[0].glob("2026120[78]-*.bin")):
        if f.stat().st_size == 0 or f.stat().st_mtime < t0:
            continue
        with open(f, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as b:
            i = 0
            while i + rec.size <= len(b):
                us, n = rec.unpack_from(b, i)
                i += rec.size
                x = us / 1e6
                if x > t1 or i + n > len(b):
                    break
                if x >= t0:
                    g = parse_gps(bytes(b[i:i + n]))
                    if g:
                        cells.setdefault(g.serial, []).append((x, g))
                i += n
    r = DC.scene_lag(cells, play, start)
    assert "error" not in r, r
    assert 2.60 <= r["lag_s"] <= 2.83 and abs(r["lag_s"] - want) <= 0.02 and r["spread"] <= 0.05, r
    if ok:
        assert r["n"] >= 20 and move_list.lag_problem(r, 23) is None, r
    else:
        assert r["n"] == 3 and "절반" in move_list.lag_problem(r, 23), r


# ---------------------------------------------------------------- night_step 판정 (① · ④)

OK_OV = {"reads": {"0x603F:00 error code": "0 (0x0000)  (raw 0000)"}, "exit": 0}


def test_decide():
    d = {"code": 2, "nofix": [10694], "sky": [], "scene": list(range(22)), "expect": 23}
    assert night_step.decide("오래 왕복 다 됨", None, OK_OV, 0, 2) == ("done", [])
    assert night_step.decide("멈춤 파일로 멈춤", None, OK_OV, 0, 2) == ("stop", [])
    assert night_step.decide("출발 전 확인 실패 — 위치 없음 10694", d, OK_OV, 0, 2) == ("retry", [10694])
    assert night_step.decide("출발 전 확인 실패 — 위치 없음 10694", d, OK_OV, 2, 2) == ("fail", [])       # 다시 돌리기 다 씀
    assert night_step.decide("출발 전 확인 실패 — …", {**d, "sky": [10699]}, OK_OV, 0, 2)[0] == "fail"  # 실제 하늘은 재부팅으로 안 풀림
    assert night_step.decide("출발 전 확인 실패 — …", {**d, "code": 1}, OK_OV, 0, 2)[0] == "fail"
    assert night_step.decide("출발 전 확인 실패 — …", {**d, "code": None}, OK_OV, 0, 2)[0] == "fail"  # 확인 도구 오류
    warn = {"reads": {"0x603F:00 error code": "65360 (0xFF50)  (raw 50ff)"}}
    assert night_step.decide("출발 전 확인 실패 — …", d, warn, 0, 2)[0] == "fail"                        # 경고 뒤 운전 안 함
    assert night_step.decide("시각 무효 — 이동 133", None, OK_OV, 0, 2)[0] == "fail"


def test_decide_warn_even_when_run_ended_well():
    """정상 끝이어도 0x603F ≠ 0 이면 'warn' — 끝 코드 1 로 드러낸다(QA 12-08 조건 4, wait-end 와 같음)."""
    warn = {"reads": {"0x603F:00 error code": "65360 (0xFF50)  (raw 50ff)"}}
    for text in ("오래 왕복 다 됨", "충전 기준으로 멈춤", "멈춤 파일로 멈춤"):
        assert night_step.decide(text, None, warn, 0, 2) == ("warn", []), text


def test_retry_only_when_missing_cells_are_heard_as_nofix():
    """장면 셀 + 위치 없음 셀 = 기대일 때만 — 실시간 기록이 없는 셀이 모자라면 재부팅이 못 고친다(QA 12-08 조건 5)."""
    d = {"code": 2, "nofix": [10694], "sky": [], "scene": list(range(22)), "expect": 23}
    assert night_step.retryable(d)
    assert not night_step.retryable({**d, "scene": list(range(20))})     # 2대는 실시간 기록이 아예 없음
    assert not night_step.retryable({k: v for k, v in d.items() if k != "scene"})   # 칸이 없으면 다시 돌지 않는다
    assert not night_step.retryable({**d, "nofix": []})
    assert not night_step.retryable(None)


def test_no_retry_when_no_cell_has_scene():
    """장면 0 · 위치 없음 23(LabSat 정지 · 감쇠기 빠짐, 12-08 12:34 실측 출력) — 개수는 맞아도 재부팅하지 않는다(Red A 12-08 R1)."""
    d = {"code": 2, "nofix": list(range(10677, 10700)), "sky": [], "scene": [], "expect": 23}
    assert len(d["scene"]) + len(d["nofix"]) == d["expect"]
    assert not night_step.retryable(d)
    assert night_step.decide("출발 전 확인 실패 — 위치 없음 23", d, OK_OV, 0, 2) == ("fail", [])


def test_warned_reads_overload_text():
    assert not night_step.warned(OK_OV)
    assert night_step.warned({"reads": {"0x603F:00 error code": "65440 (0xFFA0)  (raw a0ff)"}})
    assert night_step.warned({"reads": {"0x603F:00 error code": "읽기 실패 SdoError: x"}})
    assert night_step.warned({"exit": 1, "why": "잠금"})                     # 못 읽었으면 경고로 본다


def test_wait_end_reads_content_not_change():
    docs = iter([None, {"t": 90.0}, {"t": 90.0}, {"t": 101.0, "exit": "오래 왕복 다 됨"}])
    now = [0.0]
    got = night_step.wait_end(100.0, 10.0, 1.0, read=lambda: next(docs), sleep=lambda s: now.__setitem__(0, now[0] + s),
                              clock=lambda: now[0])
    assert got["exit"] == "오래 왕복 다 됨" and now[0] == 3.0             # 1초마다 · 앞 실행의 끝(t 90)은 넘김
    assert night_step.wait_end(100.0, 2.0, 1.0, read=lambda: {"t": 1.0}, sleep=lambda s: now.__setitem__(0, now[0] + s),
                               clock=lambda: now[0]) is None


def test_address_refuses_moved_ip():
    doc = {"cells": {"10781": {"ip": "192.168.1.175", "t": 10.0}, "10694": {"ip": "192.168.1.175", "t": 20.0},
                     "10677": {"ip": "192.168.1.150", "t": 20.0}, "11619": {"t": 20.0}}}
    assert night_step.address(doc, 10677) == ("192.168.1.150", None)
    assert night_step.address(doc, 10781)[0] is None and "넘어갔을" in night_step.address(doc, 10781)[1]
    assert night_step.address(doc, 11619)[0] is None


def test_stale():
    doc = {"cells": {"10781": {"t": 50.0}, "10677": {"t": 99.0}}}
    assert night_step.stale(doc, {10781, 10677, 10690}, 100.0) == [10690, 10781]


class _FakeHeld:
    def __init__(self, log):
        self.log = log

    def release(self):
        self.log.append("release")


def test_reboot_holds_locks_through_all_sends_and_waits_return(monkeypatch):
    """잠금을 쥔 채 모든 셀을 보내고 끝에 놓는다 — 못 쥐면 아무것도 안 보낸다(Red A 12-08 조건 4)."""
    monkeypatch.setattr(night_step, "RETURN_S", 5.0)
    state = {"t": 10.0}
    log = []

    def read():
        return {"cells": {"10694": {"ip": "192.168.1.160", "t": state["t"]}, "10781": {"ip": "192.168.1.175", "t": state["t"]}}}

    def send(ip, want):
        log.append(("send", want))
        state["t"] = time.time() + 1                                       # 보낸 뒤 실시간이 다시 들어온다
        return {"sent_0x26": time.time()}
    r = night_step.reboot([10694, 10781], 2, read=read, send=send, sleep=lambda s: None,
                          hold=lambda: (log.append("hold") or _FakeHeld(log), None))
    assert r["10694"]["ok"] and r["10781"]["ok"]
    assert log == ["hold", ("send", 10694), ("send", 10781), "release"]
    log.clear()
    got = night_step.reboot([10694], 2, read=read, send=send, hold=lambda: (None, "드라이브 잠금 바쁨 — x"))
    assert got == {"refused": "드라이브 잠금 바쁨 — x — 보내지 않음"} and log == []


def test_reboot_releases_locks_on_error():
    log = []

    def send(ip, want):
        raise OSError("소켓")
    with pytest.raises(OSError):
        night_step.reboot([10694], 2, read=lambda: {"cells": {"10694": {"ip": "1.2.3.4", "t": 1.0}}}, send=send,
                          hold=lambda: (_FakeHeld(log), None))
    assert log == ["release"]


def test_reboot_retries_then_gives_up(monkeypatch):
    monkeypatch.setattr(night_step, "RETURN_S", 0.05)
    calls = []

    def send(ip, want):
        calls.append(ip)
        return {"sent_0x26": time.time()}
    r = night_step.reboot([10781], 2, read=lambda: {"cells": {"10781": {"ip": "192.168.1.175", "t": 1.0}}}, send=send,
                          sleep=lambda s: time.sleep(0.01), hold=lambda: (_FakeHeld([]), None))
    assert not r["10781"]["ok"] and len(calls) == 2


def test_reboot_does_not_retry_serial_mismatch():
    calls = []

    def send(ip, want):
        calls.append(ip)
        return {"serial_mismatch": 10999, "why": "시리얼 다름"}
    r = night_step.reboot([10781], 2, read=lambda: {"cells": {"10781": {"ip": "192.168.1.175", "t": 1.0}}}, send=send,
                          hold=lambda: (_FakeHeld([]), None))
    assert not r["10781"]["ok"] and len(calls) == 1


def test_night_step_has_no_delete_or_upload_frames():
    src = (HERE.parent / "tools" / "night_step.py").read_text(encoding="utf-8")
    assert "MSG_DELETE" not in src and "MSG_UPLOAD" not in src and "MSG_STATUS" not in src


# ---------------------------------------------------------------- ④ 끝 표지를 쓰는 줄 (QA 12-08 조건 10 가)

def test_main_long_writes_end_file_after_result(rl, monkeypatch, tmp_path):
    rm = rl
    monkeypatch.setattr(rm, "STOP_FILE", tmp_path / "motion_stop")
    monkeypatch.setattr(rm, "END_FILE", rm.DATA / "motion_end.json")
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    monkeypatch.setattr(rm.proc, "safe_stdio", lambda: None)
    monkeypatch.setattr(sys, "argv", ["run_motion.py", "long"])
    t = time.time()
    assert rm.main() == 0
    end = json.loads(rm.END_FILE.read_text(encoding="utf-8"))
    res = Path(end["path"])
    assert end["exit"] == rm.DONE_LONG and end["t"] >= t and res.name.startswith("motion_long_")
    assert json.loads(res.read_text(encoding="utf-8"))["exit"] == rm.DONE_LONG
    assert rm.END_FILE.stat().st_mtime >= res.stat().st_mtime                # 결과 JSON 뒤에 쓴다


def test_main_long_refused_still_writes_end_file(rl, monkeypatch, tmp_path):
    rm = rl
    stop = tmp_path / "motion_stop"
    stop.write_text("", encoding="utf-8")
    monkeypatch.setattr(rm, "STOP_FILE", stop)
    monkeypatch.setattr(rm, "END_FILE", rm.DATA / "motion_end.json")
    _put(rm.APPROVAL_LONG, GOOD)
    wire(rm, monkeypatch, speed=3000)
    monkeypatch.setattr(rm.proc, "safe_stdio", lambda: None)
    monkeypatch.setattr(sys, "argv", ["run_motion.py", "long"])
    assert rm.main() == 1
    assert json.loads(rm.END_FILE.read_text(encoding="utf-8"))["exit"].startswith("거부 — 멈춤 파일")


# ---------------------------------------------------------------- night_step 프로세스 경계 (QA 12-08 조건 2 · 3)

class _Sig:
    SIGINT, SIG_IGN = 2, "ign"

    def __init__(self, order):
        self.h, self.order = "default", order

    def signal(self, n, h):
        self.order.append(("signal", h))
        old, self.h = self.h, h
        return old


def test_run_child_ignores_ctrl_c_and_never_kills_child():
    """자식이 도는 동안 Ctrl+C 가 와도 자식을 죽이지 않고 끝까지 기다린다 — 무시는 자식을 띄운 뒤에 걸고, 끝나면 되돌린다."""
    order = []

    class P:
        def __init__(self, cmd, cwd):
            order.append("popen")
            self.waits = 0

        def wait(self):
            self.waits += 1
            if self.waits == 1:
                raise KeyboardInterrupt                                  # 실행기가 정리하는 동안 부모에 온 Ctrl+C
            return 0

        def kill(self):
            raise AssertionError("자식을 죽였다")
        terminate = kill
    sig = _Sig(order)
    assert night_step.run_child(["x"], ".", popen=P, sig=sig) == 0
    assert order[0] == "popen" and order[1] == ("signal", "ign") and sig.h == "default"


def _hello(serial: int) -> bytes:
    """셀 인사말 46바이트 — cellbench.protocol.parse_hello 가 받는 모양(머리 · 0x10 · 39 · 셀 번호 큰 끝 · 기종 · 펌웨어 · 체크섬)."""
    from cellbench import protocol as P
    d = bytearray(P.HELLO_LEN)
    d[0:4] = P.HEADER
    d[4], d[5] = P.MSG_WAKE, 39
    d[6:8] = serial.to_bytes(2, "big")
    d[10:16] = b"CLBY4B"
    d[16], d[17] = 0, 99
    d[P.HELLO_LEN - 1] = sum(d[:P.HELLO_LEN - 1]) % 256
    return bytes(d)


def _fake_cell(monkeypatch, serial: int):
    """이 PC 안 소켓의 가짜 셀 — 깨우기를 받으면 접속해 인사말을 보내고, 0x26 을 받은 뒤 응답을 보내고 닫힘을 본다."""
    import socket
    import threading
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("127.0.0.1", 0))                                          # 깨우기를 받을 가짜 셀 자리
    monkeypatch.setattr(night_step, "WAKE_PORT", udp.getsockname()[1])
    monkeypatch.setattr(night_step, "ACCEPT_S", 5.0)
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    seen = {}

    def cell():
        udp.settimeout(5)
        udp.recvfrom(64)
        c = socket.create_connection(("127.0.0.1", port), 5)
        c.sendall(_hello(serial))
        seen["got"] = c.recv(64)
        time.sleep(0.2)
        c.sendall(b"\x26\x00")                                          # 셀의 응답
        try:
            seen["tail"] = c.recv(64)                                   # 정상 닫힘이면 b""
        except OSError as e:
            seen["tail"] = e
        c.close()
        udp.close()
    th = threading.Thread(target=cell, daemon=True)
    th.start()
    return port, seen, th


def test_send_reset_reads_reply_before_close(monkeypatch):
    """0x26 을 보낸 뒤 셀의 응답을 읽고 닫는다 — 셀 쪽은 RST 가 아니라 정상 닫힘을 본다(cells._send_back 과 같음)."""
    from cellbench import protocol as P
    port, seen, th = _fake_cell(monkeypatch, 10694)
    out = night_step.send_reset("127.0.0.1", 10694, "127.0.0.1", port)
    th.join(6)
    assert "sent_0x26" in out and out["hello"]["serial"] == 10694 and seen["got"] == P.frame(P.MSG_RESET_NORMAL)
    assert seen["tail"] == b"", seen["tail"]


def test_send_reset_other_serial_not_counted(monkeypatch):
    """인사말 시리얼이 다르면 재부팅으로 세지 않는다 — 그 셀은 측정으로만 돌려보낸다(Red A 12-08 조건 5)."""
    from cellbench import protocol as P
    port, seen, th = _fake_cell(monkeypatch, 10999)
    out = night_step.send_reset("127.0.0.1", 10694, "127.0.0.1", port)
    th.join(6)
    assert "sent_0x26" not in out and out["serial_mismatch"] == 10999 and "세지 않음" in out["why"]
    assert seen["got"] == P.frame(P.MSG_RESET_NORMAL) and seen["tail"] == b""     # 그냥 끊으면 TCP 대기로 남는다(FMEA 6.3)


def test_send_reset_port_busy_is_refused_and_sends_nothing(monkeypatch):
    """셀 기록 뽑기(cells.py, SO_REUSEADDR)가 포트를 쥐고 있으면 혼자 묶지 못한다 — 깨우기도 보내지 않고 refused 로 남긴다.
    예외로 새지 않는다(QA 12-08 셋째 나 · Red A R2)."""
    import socket
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("127.0.0.1", 0))
    udp.settimeout(0.5)
    monkeypatch.setattr(night_step, "WAKE_PORT", udp.getsockname()[1])
    holder = socket.socket()
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)          # cells._run_group 과 같은 설정
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    port = holder.getsockname()[1]
    try:
        out = night_step.send_reset("127.0.0.1", 10694, "127.0.0.1", port)
    finally:
        holder.close()
    assert "refused" in out and "sent_0x26" not in out and "wake_at" not in out
    with pytest.raises(socket.timeout):
        udp.recvfrom(64)                                                    # 깨우기도 가지 않았다
    udp.close()


def test_reboot_refused_cell_is_not_tried_again():
    """포트를 못 묶은 셀은 다시 보내지 않는다."""
    sent = []
    doc = {"cells": {"10694": {"ip": "192.168.1.50", "t": 1.0}}}
    res = night_step._reboot([10694], 3, lambda: doc, lambda ip, want: sent.append(ip) or {"refused": "바쁨", "why": "바쁨"},
                             lambda s: None)
    assert sent == ["192.168.1.50"] and res["10694"]["ok"] is False and len(res["10694"]["tries"]) == 1


# ---------------------------------------------------------------- cmd_run 반복 (QA 12-08 조건 10 나 · 4 · 5 · 7)

BAD_OV = {"reads": {"0x603F:00 error code": "65360 (0xFF50)  (raw 50ff)"}}
RETRY_DEP = {"code": 2, "nofix": [10694], "sky": [], "scene": list(range(22)), "expect": 23}


@pytest.fixture
def chain(monkeypatch, tmp_path):
    """cmd_run 의 바깥 일을 모두 가짜로 — 실행 순서대로 끝(exit) · 출발 전 확인 · 과부하를 꺼낸다."""
    st = {"runs": [], "plan": [], "reboots": [], "labsat": 0, "reboot_ok": True, "on_run": None, "nc": {}, "info": {}, "plug_again": 0}
    monkeypatch.setattr(night_step, "DATA", tmp_path)
    monkeypatch.setattr(night_step, "STOP_FILE", tmp_path / "motion_stop")
    monkeypatch.setattr(charge, "no_charge", lambda *a: st["nc"])
    monkeypatch.setattr(night_step, "plug_on_again", lambda: st.__setitem__("plug_again", st["plug_again"] + 1) or {"on": True})

    def run_child(cmd, cwd):
        st["runs"].append(cmd)
        if st["on_run"]:
            st["on_run"](len(st["runs"]))
        return 0
    monkeypatch.setattr(night_step, "run_child", run_child)
    monkeypatch.setattr(night_step, "wait_end", lambda since, lim: {"t": since + 1, "exit": st["plan"][len(st["runs"]) - 1][0],
                                                                     "path": str(len(st["runs"]))})
    monkeypatch.setattr(night_step, "_json", lambda p: {**st["info"], "moves": {"depart": st["plan"][int(Path(p).name) - 1][1]}})
    monkeypatch.setattr(night_step, "overload", lambda: st["plan"][len(st["runs"]) - 1][2])

    def reboot(cells, retries):
        st["reboots"].append(cells)
        return {str(c): {"ok": st["reboot_ok"], "tries": []} for c in cells}
    monkeypatch.setattr(night_step, "reboot", reboot)
    monkeypatch.setattr(night_step, "labsat_stop", lambda: st.__setitem__("labsat", st["labsat"] + 1) or "OK")
    st["rail"] = {10677, 10694, 10781}
    monkeypatch.setattr(night_step, "night_cells", lambda name, add="": st["rail"])
    return st


def _run(retries=2):
    return night_step.main(["run", "--depart-expect", "23", "--depart-skip", "10690", "--retries", str(retries), "--rail-set", "Y"])


def test_cmd_run_reboots_only_rail_cells(chain):
    """위치 없음 가운데 이번 밤 레일 셀만 재부팅한다 — 같은 PC 의 다른 시험 셀은 건드리지 않는다(Red A 12-08 R2 B2)."""
    chain["plan"] = [("출발 전 확인 실패 — …", {**RETRY_DEP, "nofix": [10694, 34349], "scene": list(range(21))}, OK_OV),
                     ("오래 왕복 다 됨", None, OK_OV)]
    assert _run() == 0 and chain["reboots"] == [[10694]]
    (log,) = list(night_step.DATA.glob("night_step_*.json"))
    doc = json.loads(log.read_text(encoding="utf-8"))
    assert doc["attempts"][0]["not_rail"] == [34349] and doc["rail_cells"] == [10677, 10694, 10781]


def test_cmd_run_no_rail_cell_to_reboot_does_not_run_again(chain):
    chain["plan"] = [("출발 전 확인 실패 — …", {**RETRY_DEP, "nofix": [34349]}, OK_OV)] * 3
    assert _run() == 2 and len(chain["runs"]) == 1 and chain["reboots"] == [] and chain["labsat"] == 0


def test_night_cells_reads_one_set_plus_add(tmp_path):
    p = tmp_path / "dock_layout.json"
    p.write_text(json.dumps({"_note": "x", "Y": {"columns": [[1, 2], [3]]}, "X": {"columns": [[9]]}}), encoding="utf-8")
    assert night_step.night_cells("Y", "10781", p) == {1, 2, 3, 10781}
    with pytest.raises(SystemExit):
        night_step.night_cells("Z", "", p)
    with pytest.raises(SystemExit):
        night_step.night_cells("_note", "", p)


def test_cmd_run_reboots_then_runs_again_until_done(chain):
    chain["plan"] = [("출발 전 확인 실패 — 위치 없음 10694", RETRY_DEP, OK_OV), ("오래 왕복 다 됨", None, OK_OV)]
    assert _run() == 0
    assert len(chain["runs"]) == 2 and chain["reboots"] == [[10694]] and chain["labsat"] == 1


def test_cmd_run_gives_up_after_retries(chain):
    chain["plan"] = [("출발 전 확인 실패 — 위치 없음 10694", RETRY_DEP, OK_OV)] * 3
    assert _run() == 2
    assert len(chain["runs"]) == 3 and len(chain["reboots"]) == 2 and chain["labsat"] == 2


def test_cmd_run_stop_file_before_start(chain):
    night_step.STOP_FILE.write_text("", encoding="utf-8")
    assert _run() == 5 and chain["runs"] == []


def test_cmd_run_stop_file_before_reboot(chain):
    """실행이 끝난 뒤 멈춤 파일이 생겼으면 재부팅도 하지 않는다(QA 12-08 조건 7)."""
    chain["plan"] = [("출발 전 확인 실패 — 위치 없음 10694", RETRY_DEP, OK_OV)] * 3
    chain["on_run"] = lambda n: night_step.STOP_FILE.write_text("", encoding="utf-8")
    assert _run() == 5 and len(chain["runs"]) == 1 and chain["reboots"] == [] and chain["labsat"] == 0


def test_cmd_run_no_cell_returned_does_not_run_again(chain):
    chain["plan"] = [("출발 전 확인 실패 — 위치 없음 10694", RETRY_DEP, OK_OV)] * 3
    chain["reboot_ok"] = False
    assert _run() == 2 and len(chain["runs"]) == 1 and chain["reboots"] == [[10694]]


def test_cmd_run_unheard_cells_do_not_retry(chain):
    chain["plan"] = [("출발 전 확인 실패 — …", {**RETRY_DEP, "scene": list(range(20))}, OK_OV)] * 3
    assert _run() == 2 and len(chain["runs"]) == 1 and chain["reboots"] == []


def test_cmd_run_good_end_with_warning_is_exit_3(chain):
    """정상 끝 · 멈춤 파일 끝이어도 0x603F ≠ 0 이면 끝 코드 3 (QA 4 · Red A 2)."""
    chain["plan"] = [("오래 왕복 다 됨", None, BAD_OV)]
    assert _run() == night_step.RC_WARN == 3 and len(chain["runs"]) == 1


def test_cmd_run_stop_file_end_with_warning_is_exit_3(chain):
    chain["plan"] = [("멈춤 파일로 멈춤", None, BAD_OV)]
    assert _run() == 3


def test_cmd_run_records_scene_lag_and_still_warns(chain, monkeypatch):
    """장면 늦음은 끝 기록에도 남고, 늦춘 운전이어도 0x603F ≠ 0 이면 끝 코드 3 이다(경고 확인은 그대로)."""
    lag = {"lag_s": 2.62, "lag_n": 23, "lag_spread_s": 0.01, "scene_zero_wall": 1796643183.469}
    monkeypatch.setattr(night_step, "_json", lambda p: {"moves": {"depart": None, "scene": {"file": "S21_Scen2", **lag, "t0_wall": 1.0}}})
    chain["plan"] = [("오래 왕복 다 됨", None, BAD_OV)]
    assert _run() == 3
    (log,) = list(night_step.DATA.glob("night_step_*.json"))
    assert json.loads(log.read_text(encoding="utf-8"))["attempts"][0]["scene_lag"] == lag


def test_cmd_run_adds_no_charge_cells_to_depart_skip_and_notes_them(chain):
    """no_charge.json 의 셀을 --depart-skip 에 스스로 더하고 끝 기록에 '꺼질 수 있음'을 남긴다(Red A 9 · 10)."""
    chain["nc"] = {10690: "2행 6열 포고 휨"}
    chain["plan"] = [("오래 왕복 다 됨", None, OK_OV)]
    assert night_step.main(["run", "--depart-expect", "23", "--depart-skip", "10686", "--rail-set", "Y"]) == 0
    cmd = chain["runs"][0]
    assert cmd[cmd.index("--depart-skip") + 1] == "10686,10690"
    (log,) = list(night_step.DATA.glob("night_step_*.json"))
    doc = json.loads(log.read_text(encoding="utf-8"))
    assert "뺀 셀 10690" in doc["no_charge_note"] and "꺼질 수 있음" in doc["no_charge_note"]


def test_cmd_run_plug_not_on_at_end_retries_plug_and_stops(chain):
    """끝에 플러그가 켜지지 않았으면 한 번 더 켜고 끝 코드 4 · 다시 띄우지 않는다(Red A 7)."""
    chain["info"] = {"plug_start": {"want": "off"}, "plug_end": {"want": "on", "error": "TimeoutError: 지그비 응답 없음"}}
    chain["plan"] = [("출발 전 확인 실패 — 위치 없음 10694", RETRY_DEP, OK_OV)] * 3
    assert _run() == night_step.RC_PLUG == 4
    assert chain["plug_again"] == 1 and len(chain["runs"]) == 1 and chain["reboots"] == []


def test_plug_problem_cases():
    pp = night_step.plug_problem
    assert pp(None) is None and pp({}) is None
    assert pp({"plug_start": {"want": "off"}, "plug_end": {"on": True}}) is None
    assert pp({"plug_start": {"want": "off"}, "plug_end": {"skipped": True}}) is None      # 사람이 손으로 다루는 날
    assert "켜지지 않음" in pp({"plug_start": {"want": "off"}, "plug_end": {"on": False, "w": 0.0}})
    assert pp({"plug_start": {"want": "off"}}) == "plug_end 기록 없음"
    assert pp({"plug_start": {"want": "on"}}) is None                                     # 시험 중 끄지 않았다


def test_retries_only_0_to_3():
    with pytest.raises(SystemExit):
        night_step.main(["run", "--depart-expect", "23", "--retries", "4", "--rail-set", "Y"])
    with pytest.raises(SystemExit):
        night_step.main(["run", "--depart-expect", "23", "--retries", "-1", "--rail-set", "Y"])


def test_overload_retries_while_lock_busy():
    """과부하 읽기가 잠금 바쁨(끝 코드 1 · 읽은 값 없음)이면 1초마다 10초까지 다시 부른다(Red A 6)."""
    class R:
        def __init__(self, rc, out):
            self.returncode, self.stdout = rc, out
    busy = R(1, '{"exit": 1, "why": "드라이브 잠금 바쁨"}')
    ok = R(0, '{"reads": {"0x603F:00 error code": "0 (0x0000)  (raw 0000)"}, "exit": 0}')
    seq = iter([busy, busy, ok])
    now = [0.0]
    out = night_step.overload(run=lambda *a, **k: next(seq), sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert out["tries"] == 3 and not night_step.warned(out)
    now[0] = 0.0
    out = night_step.overload(run=lambda *a, **k: busy, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert out["tries"] == 11 and night_step.warned(out)                                 # 10초 뒤 포기 — 못 읽음은 경고


def test_cmd_run_writes_log(chain):
    chain["plan"] = [("오래 왕복 다 됨", None, OK_OV)]
    assert _run() == 0
    (log,) = list(night_step.DATA.glob("night_step_*.json"))
    doc = json.loads(log.read_text(encoding="utf-8"))
    assert doc["rc"] == 0 and doc["attempts"][0]["verdict"] == "done"


# ---------------------------------------------------------------- cmd_wake 제외 (QA 12-08 조건 10 다)

def test_cmd_wake_skips_no_charge_and_skip_list(monkeypatch, tmp_path):
    monkeypatch.setattr(night_step, "DATA", tmp_path)
    monkeypatch.setattr(charge, "no_charge", lambda *a: {10690: "2행 6열 포고 휨"})
    monkeypatch.setattr(charge, "rail_serials", lambda: {10690, 10686, 10781, 10677, 34349})   # 72대 합집합 — 쓰지 않아야 한다
    seen = []
    monkeypatch.setattr(night_step, "night_cells", lambda name, add="": seen.append((name, add)) or {10690, 10686, 10677} | {int(add)})
    monkeypatch.setattr(charge, "read_batt", lambda: {"cells": {}})        # 모두 실시간 기록 없음
    got = []
    monkeypatch.setattr(night_step, "reboot", lambda cells, retries: got.append(cells) or {str(c): {"ok": True} for c in cells})
    assert night_step.main(["wake", "--skip", "10686", "--rail-set", "Y", "--rail-add", "10781"]) == 0
    assert got == [[10677, 10781]] and seen == [("Y", "10781")]           # 34349(다른 배치)는 깨우지 않는다(Red A 12-08 R2 B3)


def test_cmd_wake_needs_rail_set_or_cells(monkeypatch):
    monkeypatch.setattr(night_step, "reboot", lambda cells, retries: pytest.fail("보내면 안 됨"))
    with pytest.raises(SystemExit):
        night_step.main(["wake"])
