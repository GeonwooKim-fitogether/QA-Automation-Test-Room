"""이동 목록 운전(long + moves, 계획 시각표) — 장비 없이 돈다. 넣을 자리: cell-bench/tests/test_move_list.py (R&D 초안 2026-12-04).

가짜 드라이브(test_motion_m2_modes.FakeDrive)는 0x6081 · 0x6083 · 0x6084 를 보지 않고 늘 같은 빠르기로 간다 —
속도 · 가속 곡선은 이 시험이 증명하지 않는다. 이 시험이 증명하는 것: 승인 검사(계획 시각 · 묶음 정지), 계획 시각에 보냄(늦음),
계획 도착 시각의 위치 검사, 가속도는 서 있을 때만 쓰기, 되읽어 다르면 멈춤, 셀 잔량, 끝 순서.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from motionbench import m2, move_list, rail  # noqa: E402
from test_motion_long import LONG, rl  # noqa: E402,F401  (rl 은 fixture)
from test_motion_m2_modes import rm, run_move, wire  # noqa: E402,F401
from test_motion_rail import PLUS, _put, rr  # noqa: E402,F401


def _moves(rows, start=200, t1=1.0):
    """[(목표 mm, v, a, 앞 도착 뒤 쉼 초)] → 계획 시각을 채운 moves. 첫 이동은 t1."""
    out, here, t, arrive = [], start, t1, None
    for i, (to, v, a, rest) in enumerate(rows):
        if i:
            t = arrive + rest
        out.append({"to_from_left_mm": to, "v_mm_s": v, "a_mm_s2": a, "t_s": round(t, 4)})
        arrive = round(t, 4) + move_list.t_move(abs(to - here), v, a)
        here = to
    return out


# 1 · 2 같은 묶음(이어 감, 속도 바뀜) · 3 같은 묶음(0.3초 쉼, 속도 같음) · 4 새 묶음(가속도 바뀜, 0.6초 정지)
MOVES = _moves([(260, 1000, 8000, 0), (230, 500, 8000, 0.001), (250, 500, 8000, 0.3), (200, 1000, 2000, 0.6)])
MOVES[3]["note"] = "A 로 돌아옴"
GOOD = {**LONG, "vmax_mm_s": 1000, "amax_mm_s2": 8000, "qs_decel_mm_s2": 10000, "minutes": 1, "moves": MOVES,
        "speed_change_in_group": True}                                     # 1 → 2 묶음 안 속도 바뀜 — 그 코드 길을 시험한다
SAME = [dict(m) for m in MOVES]                                             # 묶음 안 속도가 같은 목록(Red A 원문 확인 전 첫 운전 모양)
SAME[0]["v_mm_s"] = 500
SAME = _moves([(m["to_from_left_mm"], m["v_mm_s"], m["a_mm_s2"], r) for m, r in zip(SAME, (0, 0.001, 0.3, 0.6))])
PLAIN = {k: v for k, v in GOOD.items() if k != "speed_change_in_group"}


def _x(pulse):
    return PLUS - pulse                                                      # + = 왼쪽 — 왼쪽 끝에서 mm 떨어진 자리


def _follow(delay_from=None, delay=0.0):
    """가짜 드라이브가 계획 궤적을 그대로 따라가게 하는 on_tick — 첫 이동 목표를 본 순간을 그 계획 시각으로 잡는다.
    delay_from(계획 초) 뒤로는 delay 초 늦게 따라간다. A 로 가는 시작 이동은 가짜 빠르기 그대로."""
    segs, here = [], 200
    for m in MOVES:
        segs.append((m["t_s"], _x(here * 1000), _x(m["to_from_left_mm"] * 1000), m["v_mm_s"] * 1000, m["a_mm_s2"] * 1000))
        here = m["to_from_left_mm"]
    st_ = {"t0": None}

    def on_tick(c, v):
        if st_["t0"] is None:
            if c.real.target != segs[0][2]:
                return
            st_["t0"] = time.perf_counter() - MOVES[0]["t_s"]
        tr = time.perf_counter() - st_["t0"]
        if delay_from is not None and tr >= delay_from:
            tr -= delay
        c.speed = 0
        c.pos = round(move_list.plan_pos(segs, tr))
    return on_tick


# ---------------------------------------------------------------- 승인 검사

def test_good_moves_pass_and_long_without_moves_is_unchanged():
    assert rail.long_approval_problem(GOOD) is None and move_list.moves_problem(GOOD) is None
    assert move_list.moves_problem(LONG) is None
    tl = move_list.timeline(GOOD)
    assert [t["group"] for t in tl] == [0, 0, 0, 1]
    assert tl[1]["t_s"] == pytest.approx(tl[0]["arrive_s"], abs=2e-3)


@pytest.mark.parametrize("change, word", [
    ({0: {"to_from_left_mm": 270}}, "A ~ B"),
    ({0: {"v_mm_s": 1001}}, "vmax_mm_s"),
    ({0: {"a_mm_s2": 8001}}, "amax_mm_s2"),
    ({0: {"a_mm_s2": float("nan")}}, "a_mm_s2"),
    ({0: {"t_s": 0.2}}, "0.5초 이상"),
    ({1: {"t_s": 1.05}}, "이르다"),
    ({3: {"t_s": None}}, "t_s"),
    ({1: {"dwell_s": 1}}, "칸은"),
    ({2: {"to_from_left_mm": 230}}, "1 mm"),
])
def test_bad_move_refused(change, word):
    mv = [dict(m) for m in MOVES]
    for i, upd in change.items():
        mv[i].update(upd)
    why = move_list.moves_problem({**GOOD, "moves": mv})
    assert why and word in why, why


def test_group_change_needs_gap():
    mv = [dict(m) for m in MOVES]
    mv[3]["t_s"] = round(move_list.timeline(GOOD)[2]["arrive_s"] + 0.2, 4)   # 가속도 바뀜인데 0.2초 뒤
    why = move_list.moves_problem({**GOOD, "moves": mv})
    assert why and "가속도 바꿈 정지" in why, why


def test_speed_change_inside_group_needs_flag():
    """QA 12-04 조건 ② — 움직이는 중 0x6081 쓰기는 speed_change_in_group: true 가 있을 때만."""
    why = move_list.moves_problem(PLAIN)
    assert why and "moves 2번" in why and "speed_change_in_group" in why and "124쪽" in why, why
    assert move_list.moves_problem({**PLAIN, "moves": SAME}) is None                       # 묶음 안 같음 · 묶음 사이 바뀜은 된다
    assert "true 만" in move_list.moves_problem({**PLAIN, "speed_change_in_group": "yes"})


def test_same_speed_group_never_writes_speed_while_moving(rl, monkeypatch):
    rm = rl
    _put(rm.APPROVAL_LONG, {**PLAIN, "moves": SAME})
    box = wire(rm, monkeypatch, speed=3000)
    _wire_readback(rm, monkeypatch, box)
    reason, info, *_ = run_move(rm, "long")
    assert reason == rm.DONE_LONG, reason
    assert not any("next_speed_written" in g for g in info["moves"]["legs"])
    sp = [w for w in box["writes"] if w["servo"] and w["index"] == move_list.SPEED]
    assert sp and all(w["reached"] and abs(w["pos"] - w["target"]) <= 1000 for w in sp)     # 속도도 서 있을 때만


def test_moves_with_dwell_speed_steps_empty_or_too_long_refused():
    assert "dwell_s" in move_list.moves_problem({**GOOD, "dwell_s": 1})
    assert "speeds_mm_s" in move_list.moves_problem({**GOOD, "speeds_mm_s": [10], "cycles_per_speed": 1})
    assert "목록" in move_list.moves_problem({**GOOD, "moves": []})
    assert "minutes" in move_list.moves_problem({**GOOD, "minutes": 0.01})


def test_moves_max_is_3000():
    """Red 12-04 ③ — 26분 시나리오(약 1,300 ~ 2,000 이동)가 들어가게 상한 400 → 3000."""
    rows = [(260 if i % 2 == 0 else 200, 1000, 8000, 0.01) for i in range(3000)]
    a = {**PLAIN, "moves": _moves(rows), "minutes": 60}
    assert move_list.MOVES_MAX == 3000 and move_list.moves_problem(a) is None
    a["moves"] = a["moves"] + [{"to_from_left_mm": 230, "v_mm_s": 1000, "a_mm_s2": 8000, "t_s": a["moves"][-1]["t_s"] + 1}]
    assert "1 ~ 3000" in move_list.moves_problem(a)


@pytest.mark.parametrize("sc", [{"file": "S30"}, {"file": "", "offset_s": 1}, {"file": "S30", "offset_s": -1},
                                {"file": "S30", "offset_s": "1"}, {"file": "S30", "offset_s": 1, "x": 1}, "S30"])
def test_bad_scene_refused(sc):
    assert "scene" in move_list.moves_problem({**PLAIN, "scene": sc})
    assert move_list.moves_problem({**PLAIN, "moves": SAME, "scene": {"file": "S30_Scn1", "offset_s": 480}}) is None


def test_move_time_trapezoid_and_triangle():
    assert move_list.t_move(100, 50, 250) == pytest.approx(100 / 50 + 50 / 250)
    assert move_list.t_move(4, 50, 250) == pytest.approx(2 * (4 / 250) ** 0.5)


# ---------------------------------------------------------------- 계획 궤적 · 시차

def test_plan_position_trapezoid_triangle_and_hold():
    pa = move_list.pos_at
    assert pa(0.9, 1.0, 0, 100, 50, 250) == 0 and pa(1.0 + move_list.t_move(100, 50, 250), 1.0, 0, 100, 50, 250) == 100
    assert pa(1.2, 1.0, 0, 100, 50, 250) == pytest.approx(0.5 * 250 * 0.2 ** 2)          # 가속 중
    assert pa(1.0 + 1.0, 1.0, 0, 100, 50, 250) == pytest.approx(5 + 50 * 0.8)            # 등속 중(가속 0.2초 · 5 mm)
    assert pa(1.0 + 0.2, 1.0, 50, 46, 50, 250) == pytest.approx(50 - 4 + 0.5 * 250 * (move_list.t_move(4, 50, 250) - 0.2) ** 2)   # 삼각 · 뒤로
    segs = [(1.0, 0, 60, 1000, 8000), (2.0, 60, 30, 500, 8000)]
    assert move_list.plan_pos(segs, 0.5) == 0 and move_list.plan_pos(segs, 1.9) == 60 and move_list.plan_pos(segs, 5) == 30


@pytest.mark.parametrize("lag", [0.0, 0.03, -0.04, 0.12])
def test_best_lag_finds_the_shift(lag):
    segs = [(1.0, 0, 60_000, 1_000_000, 8_000_000), (1.5, 60_000, 30_000, 500_000, 8_000_000), (2.5, 30_000, 80_000, 1_000_000, 2_000_000)]
    pts = [(t / 100, move_list.plan_pos(segs, t / 100 - lag) + (7 if t % 2 else -7)) for t in range(90, 330)]   # 10 ms 마다 · ±7 pulse 잡음
    tau, e = move_list.best_lag(pts, segs)
    assert tau == pytest.approx(lag, abs=0.003) and e < 50, (tau, e)
    assert move_list.best_lag(pts[:3], segs) is None


# ---------------------------------------------------------------- 운전 (가짜 드라이브)

def _wire_readback(rm, monkeypatch, box, bad=None):
    """sdo 가 0x6081 · 0x6083 · 0x6084 를 쓴 값 그대로 돌려주게(bad = {index: (쓴 값, 읽힐 값)}).
    쓸 때마다 그 순간 서보 · Target reached · 위치 · 목표를 적는다."""
    sdo0, put0 = rm.ecat.sdo, rm.ecat.sdo_put
    box["writes"] = []

    def sdo(s, index, sub, fmt, release_gil=False):
        if index in (move_list.SPEED, *move_list.ACCEL):
            vals = [v for i, j, v in s.puts if (i, j) == (index, sub)]
            last = vals[-1] if vals else 1234
            if bad and index in bad and last == bad[index][0]:
                return bad[index][1], None
            return last, None
        return sdo0(s, index, sub, fmt, release_gil)

    def sdo_put(s, index, sub, fmt, value, release_gil=False):
        c = box.get("cyc")
        ax = c.real if c is not None else None
        v = ax.last if ax is not None else None
        box["writes"].append({"index": index, "value": value, "servo": ax is not None and not ax.follow,
                              "reached": bool(v and v.sw & m2.REACHED), "pos": v.pos if v else None,
                              "target": ax.target if ax is not None else None})
        return put0(s, index, sub, fmt, value, release_gil)

    monkeypatch.setattr(rm.ecat, "sdo", sdo)
    monkeypatch.setattr(rm.ecat, "sdo_put", sdo_put)


def test_moves_follow_plan_times_and_accel_written_only_when_stopped(rl, monkeypatch):
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())             # A 까지는 빠르게, 이동은 계획 궤적 그대로
    _wire_readback(rm, monkeypatch, box)
    reason, info, *_ = run_move(rm, "long")
    assert reason == rm.DONE_LONG, reason
    lags = info["moves"]["lags"]
    assert [x["group"] for x in lags] == [0, 1] and info["moves"]["valid"], lags
    assert all(abs(x["lag_s"]) <= 0.015 for x in lags), lags                 # 계획 그대로 따라가면 시차 ≈ 0(가짜의 출발 시각 추정 오차 수 ms)
    assert info["start"]["target"] == _x(200_000)                            # A 로 먼저
    mv = info["moves"]
    assert mv["n"] == mv["done"] == 4 and "stopped" not in mv
    legs = mv["legs"]
    assert [g["to_from_left_mm"] for g in legs] == [260, 230, 250, 200] and [g["group"] for g in legs] == [0, 0, 0, 1]
    for g, m in zip(legs, MOVES):                                            # 계획 시각에 보냈다
        assert g["plan_s"] == m["t_s"] and 0 <= g["late_s"] <= move_list.LATE_S, g
        assert g["arrive_err_mm"] <= move_list.ARRIVE_MM
    assert mv["late_max_s"] <= move_list.LATE_S and mv["run_s"] >= MOVES[3]["t_s"]
    assert ["accel_written" in g for g in legs] == [True, False, False, True]
    assert ["speed_written" in g for g in legs] == [True, False, False, True]   # 1 · 4 는 서 있을 때
    assert "next_speed_written" in legs[0] and "next_speed_written" not in legs[1]   # 2 의 속도는 1 도중에 미리, 3 은 같은 값
    assert legs[3]["note"] == "A 로 돌아옴"
    accel = [w for w in box["writes"] if w["servo"] and w["index"] in move_list.ACCEL]
    assert len(accel) == 4 and all(w["reached"] and abs(w["pos"] - w["target"]) <= 1000 for w in accel)   # 가속도는 서 있을 때만
    assert info["final"]["pos"] == pytest.approx(_x(200_000), abs=1000)
    assert info["final"]["state"] == "SWITCH_ON_DISABLED"


def test_rail_behind_plan_is_time_invalid(rl, monkeypatch):
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    def slow(c, v):                                                          # A 로 가는 시작 이동은 빠르게, 이동 1 부터 0.1 m/s
        if c.real.target == _x(260_000):
            c.speed = 100                                                    # 60 mm 에 0.6초, 계획은 0.17초

    box = wire(rm, monkeypatch, speed=3000, on_tick=slow)
    _wire_readback(rm, monkeypatch, box)
    reason, info, *_ = run_move(rm, "long")
    assert reason.startswith(move_list.LATE) and "계획 도착 시각" in reason and "이동 1" in reason, reason
    assert info["moves"]["done"] == 0 and info["final"]["state"] == "SWITCH_ON_DISABLED"
    assert "interrupted_leg" in info                                         # 끝나지 못한 이동이 남는다


def test_lag_is_computed_only_after_servo_off_and_adapter_closed(rl, monkeypatch):
    """QA 12-04 조건 ① — Abort 뒤 Quick stop 이 시차 계산을 기다리지 않는다. run_moves 는 표본만 남기고,
    finish_lags 는 서보가 꺼지고(final) 어댑터가 닫힌(closed) 뒤에 불린다. 결과 파일에 표본이 남지 않는다.
    시차 계산을 일부러 느리게(묶음마다 0.5초) 해도 Abort 직후 Quick stop(0x02) · Shutdown(0x06) · Controlword 0 까지의 시간이 늘지 않는다."""
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    seen = {}
    fin0, run0, lag0 = move_list.finish_lags, move_list.run_moves, move_list.best_lag

    def slow_lag(*a, **k):                                                   # 정지 경로에 계산이 있으면 여기서 0.5초씩 늦어진다
        time.sleep(0.5)
        return lag0(*a, **k)

    monkeypatch.setattr(move_list, "best_lag", slow_lag)

    def fin(info, *a, **k):
        seen["at_call"] = {"final": (info.get("final") or {}).get("state"), "closed": "closed" in info}
        return fin0(info, *a, **k)

    def run(ax, info, *a, **k):
        try:
            return run0(ax, info, *a, **k)
        finally:
            seen["after_run"] = {"lags": "lags" in info["moves"], "lag_in": "_lag_in" in info["moves"]}
            seen["exit_ns"], seen["ax"] = time.perf_counter_ns(), ax

    monkeypatch.setattr(move_list, "finish_lags", fin)
    monkeypatch.setattr(move_list, "run_moves", run)

    def slow(c, v):
        if c.real.target == _x(260_000):
            c.speed = 100

    box = wire(rm, monkeypatch, speed=3000, on_tick=slow)
    _wire_readback(rm, monkeypatch, box)
    reason, info, *_ = run_move(rm, "long")
    assert reason.startswith(move_list.LATE), reason                       # Abort 로 끝난 운전
    assert seen["after_run"] == {"lags": False, "lag_in": True}            # run_moves 를 나올 때는 계산 전
    assert seen["at_call"] == {"final": "SWITCH_ON_DISABLED", "closed": True}, seen
    assert "lags" in info["moves"] and "_lag_in" not in info["moves"] and "서보 끈 뒤" in info["moves_lag"], info.get("moves_lag")
    rows = [r for r in seen["ax"].trace if r[0] >= seen["exit_ns"]]          # run_moves 를 나온 뒤(= Abort 직후) 보낸 Controlword
    ms = lambda cw: next((round((r[0] - seen["exit_ns"]) / 1e6, 1) for r in rows if r[1] == cw), None)   # noqa: E731
    qs, sd = ms(m2.QUICK_STOP), ms(m2.SHUTDOWN)
    off = next((round((r[0] - seen["exit_ns"]) / 1e6, 1) for i, r in enumerate(rows) if r[1] == 0 and any(x[1] == m2.SHUTDOWN for x in rows[:i])), None)
    print(f"Abort 직후 Quick stop {qs} ms · Shutdown {sd} ms · Controlword 0 {off} ms (시차 계산 묶음마다 0.5초로 늦춤)")
    assert qs is not None and qs < 50, (qs, sd, off)                         # 계산이 정지 경로에 있으면 0.5초 넘게 걸린다
    assert sd is not None and off is not None and off < 1000, (qs, sd, off)
    assert len(info["moves"]["lags"]) >= 1


def test_motor_lagging_plan_marks_run_invalid(rl, monkeypatch):
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow(MOVES[3]["t_s"] - 0.01, 0.06))   # 묶음 1 만 0.06초 늦게
    _wire_readback(rm, monkeypatch, box)
    reason, info, *_ = run_move(rm, "long")
    assert reason == rm.DONE_LONG, reason                                    # 도착 5 mm 안이라 운전은 끝까지 간다(a 2000 · 0.06초 = 3.6 mm)
    mv = info["moves"]
    lag = {x["group"]: x["lag_s"] for x in mv["lags"]}
    assert abs(lag[0]) <= 0.015 and lag[1] - lag[0] == pytest.approx(0.06, abs=0.01), mv["lags"]   # 가짜의 출발 시각 추정 오차(수 ms)는 두 묶음에 같이 든다
    assert mv["valid"] is False and mv["invalid"].startswith("묶음 1"), mv.get("invalid")
    line = next(x for x in rm._summary(info, "x.json") if "이동 목록" in x)        # QA 참고: 끝난 이유가 DONE_LONG 이어도 [DONE] 에 보인다
    assert "시각 무효 — 묶음 1" in line and line.count(move_list.LATE) == 1, line   # 총괄 12-04 참고: '시각 무효' 두 번 찍히지 않게


def test_late_send_is_time_invalid(rl, monkeypatch):
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000)
    _wire_readback(rm, monkeypatch, box)
    send0 = move_list._send

    def late_send(*args):                                                    # 이동 1 을 보내는 데 LATE_S + 0.03초 걸림(총괄 12-07: 허용 0.05 로 올림)
        time.sleep(move_list.LATE_S + 0.03)
        return send0(*args)

    monkeypatch.setattr(move_list, "_send", late_send)
    reason, info, *_ = run_move(rm, "long")
    assert reason.startswith(move_list.LATE) and "늦게 보냈다" in reason, reason
    assert info["final"]["state"] == "SWITCH_ON_DISABLED"
    mv = info["moves"]                                                       # Red A 12-04 — Abort 로 멈춘 운전은 valid False · [DONE] 시각 무효
    assert mv["valid"] is False and "멈춘 운전" in mv["invalid"] and "늦게 보냈다" in mv["invalid"], mv.get("invalid")
    line = next(x for x in rm._summary(info, "x.json") if "이동 목록" in x)
    assert "시각 무효 — " in line and "늦게 보냈다" in line and line.count(move_list.LATE) == 1, line


def test_readback_mismatch_stops_at_group_boundary(rl, monkeypatch):
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000)
    _wire_readback(rm, monkeypatch, box, bad={0x6083: (2_000_000, 999)})   # 4번 묶음의 가속도만 다르게 읽힘
    reason, info, *_ = run_move(rm, "long")
    assert "읽혔다" in reason and "0x6083" in reason, reason
    assert info["moves"]["done"] == 3 and info["final"]["state"] == "SWITCH_ON_DISABLED"


def test_move_outside_a_b_refused_before_adapter(rl, monkeypatch):
    rm = rl
    _put(rm.APPROVAL_LONG, {**GOOD, "moves": [{"to_from_left_mm": 300, "v_mm_s": 50, "a_mm_s2": 250, "t_s": 1}]})
    reason, info, m, *_ = run_move(rm, "long")
    assert "A ~ B" in reason and m.opens == [], reason


def test_low_battery_stops_at_group_boundary(rl, monkeypatch):
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000)
    _wire_readback(rm, monkeypatch, box)
    seq = iter([(80, 24, None), (10, 24, None)])                             # 시작 검사 · 묶음 0 뒤 → 낮음
    monkeypatch.setattr(rm, "BATT_LOW", lambda: next(seq, (10, 24, None)))
    reason, info, *_ = run_move(rm, "long")
    assert reason == rm.DONE_LOW_BATT, reason
    assert info["moves"]["done"] == 3 and "10%" in info["moves"]["stopped"]
    mv = info["moves"]                                                       # Red A 12-04 — 다 못 간 운전은 시각 유효가 아니다
    assert mv["valid"] is False and "멈춘 운전 — 이동 3/4 · 가장 낮은 셀 10%" in mv["invalid"], mv.get("invalid")


def test_aborted_run_is_never_time_valid(rl, monkeypatch):
    """Red A 12-04 조건 — Abort 로 멈춘 운전은 끝까지 간 묶음의 시차가 맞아도 valid False · [DONE] 줄 '시각 무효 — 멈춘 운전'."""
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())             # 계획 궤적 그대로 — 시차는 맞다
    _wire_readback(rm, monkeypatch, box, bad={0x6083: (2_000_000, 999)})   # 묶음 0 은 끝까지, 다음 묶음 가속도 되읽기에서 Abort
    reason, info, *_ = run_move(rm, "long")
    mv = info["moves"]
    assert "읽혔다" in reason and mv["done"] == 3, reason
    assert all(x["lag_s"] is None or abs(x["lag_s"]) <= move_list.LAG_S for x in mv["lags"]), mv["lags"]   # 시차는 맞다
    assert mv["valid"] is False and mv["invalid"].startswith("멈춘 운전 — 이동 3/") and "0x6083" in mv["invalid"], mv.get("invalid")
    assert "abort" in mv and "_lag_in" not in mv
    line = next(x for x in rm._summary(info, "x.json") if "이동 목록" in x)
    assert "시각 무효 — 멈춘 운전" in line, line


def test_ctrl_c_during_lag_calc_leaves_invalid_and_finishes(rl, monkeypatch):
    """총괄 12-04 참고 — 시차 계산 중 Ctrl+C: 서보는 이미 꺼짐, 끝 순서는 그대로, valid False · '시차 계산 중 Ctrl+C'."""
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)

    def boom(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(move_list, "best_lag", boom)
    reason, info, *_ = run_move(rm, "long")
    mv = info["moves"]
    assert reason == rm.DONE_LONG and info["final"]["state"] == "SWITCH_ON_DISABLED", reason
    assert mv["valid"] is False and "Ctrl+C" in mv["invalid"] and "_lag_in" not in mv, mv
    line = next(x for x in rm._summary(info, "x.json") if "이동 목록" in x)
    assert "시각 무효 — 시차 계산 중 Ctrl+C" in line, line


class _FakeLabSat:
    calls: list = []
    fail = None

    def play(self, name, from_s=None, for_s=None):
        if _FakeLabSat.fail:
            raise RuntimeError(_FakeLabSat.fail)
        t = time.time()
        _FakeLabSat.calls.append((name, t))
        return t


def test_scene_play_sets_rail_t0(rl, monkeypatch):
    """Red 12-04 시나리오 ② ④ — scene 이 있으면 묶음 0 준비 전에 LabSat 재생, 레일 t0 = 재생 명령 벽시계 + offset_s."""
    rm = rl
    _FakeLabSat.calls, _FakeLabSat.fail = [], None
    monkeypatch.setattr(rm.labsat, "LabSat", _FakeLabSat)
    _put(rm.APPROVAL_LONG, {**GOOD, "scene": {"file": "S30_Scn1", "offset_s": 0.4}})
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info, *_ = run_move(rm, "long")
    mv = info["moves"]
    assert reason == rm.DONE_LONG and mv["valid"], (reason, mv.get("invalid"))
    assert len(_FakeLabSat.calls) == 1 and _FakeLabSat.calls[0][0] == "S30_Scn1"
    sc = mv["scene"]
    assert sc["t0_wall"] == pytest.approx(_FakeLabSat.calls[0][1] + 0.4, abs=1e-5) and sc["offset_s"] == 0.4
    assert all(abs(g["late_s"]) <= move_list.LATE_S for g in mv["legs"]), mv["legs"]   # 계획 시각 = t0 기준


def test_scene_play_failure_stops_before_moving(rl, monkeypatch):
    rm = rl
    _FakeLabSat.calls, _FakeLabSat.fail = [], "LabSat 이 PLAY:FILE:S30 에 응답하지 않았다"
    monkeypatch.setattr(rm.labsat, "LabSat", _FakeLabSat)
    _put(rm.APPROVAL_LONG, {**GOOD, "scene": {"file": "S30", "offset_s": 0}})
    box = wire(rm, monkeypatch, speed=3000)
    _wire_readback(rm, monkeypatch, box)
    reason, info, *_ = run_move(rm, "long")
    mv = info["moves"]
    assert "LabSat 재생 실패" in reason and mv["done"] == 0 and info["final"]["state"] == "SWITCH_ON_DISABLED", reason
    assert mv["valid"] is False and "LabSat 재생 실패" in mv["invalid"], mv
    _FakeLabSat.fail = None


def test_send_times_not_stepped_by_coarse_monotonic(rl, monkeypatch):
    """Red A 12-07 조건 ① — Windows 의 time.monotonic 은 15.625 ms 계단이다. 그 시계로 보낸 시각을 재거나(clock)
    ax.pause 로 계획 시각을 기다리면 늦음이 0 ~ 15.6 ms 톱니가 된다(12-07 빈 운전 A, 이동 35 Quick stop).
    monotonic 을 계단으로 바꿔 끼워도 늦음이 10 ms 안이어야 한다 — 수정 전(monotonic · pause) 코드는 여기서 떨어진다."""
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: (real() // 0.015625) * 0.015625)
    rm = rl
    _put(rm.APPROVAL_LONG, GOOD)
    box = wire(rm, monkeypatch, speed=3000, on_tick=_follow())
    _wire_readback(rm, monkeypatch, box)
    reason, info, *_ = run_move(rm, "long")
    assert reason == rm.DONE_LONG, reason
    mv = info["moves"]
    assert mv["done"] == 4 and mv["late_max_s"] <= 0.010, [g["late_s"] for g in mv["legs"]]


def test_late_allowance_matches_lag_and_arrive_gate():
    """총괄 12-07 17:4x: LATE_S 0.02 → 0.05. 위치 진실은 ARRIVE_MM(계획 도착 시각) · 데이터 시차는 LAG_S 가 본다 — LATE_S 는 LAG_S 를 넘지 않는다."""
    assert move_list.LATE_S == 0.05 and move_list.LATE_S <= move_list.LAG_S and move_list.ARRIVE_MM == 5.0
