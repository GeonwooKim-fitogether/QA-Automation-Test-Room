"""이동 목록 운전 — 계획 시각표를 따른다 (R&D 초안 2026-12-04, fw_scenario_plan.md 266678ff 2-1절).

넣을 자리: cell-bench/motionbench/move_list.py. run_motion.py 는 run_motion_moves.patch 로 long 모드에서만 부른다.
아직 dynamic-bench 에 들어가지 않았다 — QA · Red A · 사용자 승인 뒤에 넣는다. 장비로 돌린 적 없다.

승인 파일(dev/long-approval.json)에 moves 를 더한다. 나머지 칸(a_from_left_mm · b_from_left_mm · vmax_mm_s · amax_mm_s2 · minutes
· qs_decel_mm_s2)은 long 그대로이고, 사전 검사(레일 한계 · 창 · 급정지 거리)도 long 그대로 A · B 와 vmax 로 한다.
  "moves": [{"to_from_left_mm": 1450, "v_mm_s": 2000, "a_mm_s2": 8000, "t_s": 0.0}, ...]
  t_s = 운전 시작(A 에 선 뒤 run_moves 를 부른 순간)부터 그 이동을 보낼 계획 시각(초).
  같은 a_mm_s2 가 이어지는 이동들이 한 묶음이다.

운전 (드라이브 사양서 SX-DSV03242 쪽 번호):
  - 묶음 안: 다음 목표를 계획 시각에 bit5(change set immediately) 핸드셰이크로 보낸다. 도착 확인을 기다리지 않는다(116 · 124쪽).
    m2.PP_RUN = 0x2F 는 이미 bit5 = 1 이다. 속도가 바뀌면 0x6081 을 계획 시각 PREWRITE_S 전에 쓴다(124쪽 주: 0x6081 은 새 목표와 함께 바뀐다).
    묶음 안에서 속도를 바꾸는 것(움직이는 중 0x6081 쓰기)은 승인에 "speed_change_in_group": true 가 있을 때만 받는다(QA 12-04 조건 ②).
    그 칸은 Red A 가 124쪽 원문(Example 2 의 Note)으로 '0x6081 은 핸드셰이크 때 바뀐다'를 확인한 뒤에만 넣는다. 그 전 운전은 묶음 안 속도가 같다.
  - 묶음 사이: 앞 묶음 끝 목표에 도착 확인(±1 mm) 뒤 0x6083 · 0x6084 를 쓰고 되읽는다(117쪽: 움직이는 동안 바꾸지 말 것).
    다음 묶음의 계획 시각까지 기다렸다가 출발한다. 셀 잔량 검사도 이때만 한다.
  - 바로 서는 문턱(셋 중 하나면 Quick stop 으로 서고 '시각 무효'로 끝낸다):
      ① 보낸 시각 − 계획 시각 > LATE_S  ② 계획 도착 시각의 위치 − 목표 > ARRIVE_MM  ③ 묶음 사이 준비가 다음 계획 시각을 넘김.
    운전 시간이 minutes 를 넘어도 멈춘다.
  - 늦음 판정(Red 12-04 ④): 묶음마다 모터 위치 기록과 계획 궤적(사다리꼴)이 가장 잘 겹치는 시차(초)를 찾아, |시차| > LAG_S 면
    그 운전은 '시각 무효'다. 운전은 멈추지 않고 끝난 뒤 기록(info["moves"]["valid"] · lags)에 남긴다. 위치는 계획 시각을 기다리는 동안
    약 10 ms 마다 모은다. 시차 계산은 run_moves 안에서 하지 않는다 — run_moves 는 표본만 남기고(info["moves"]["_lag_in"]),
    run_motion 이 서보를 끄고 어댑터를 닫은 뒤(_after) finish_lags 를 부른다(QA 12-04 조건 ①: Abort 뒤 Quick stop 이 계산을 기다리지 않게).
  - 멈춘 운전(Red A 12-04 조건): 목록을 다 가지 못한 운전(Abort · 잔량 낮음 멈춤)은 시차가 맞아도 valid False 다.
    invalid 에 '멈춘 운전 — 이동 done/n · 까닭' 을 적는다. 끝까지 간 묶음의 시차(lags)는 그대로 남긴다. 시차 계산 중 Ctrl+C 가 와도
    valid False · '시차 계산 중 Ctrl+C' 로 남기고 끝 순서를 막지 않는다(서보는 이미 꺼짐). invalid 문구는 '시각 무효' 를 붙이지 않는다
    ([DONE] 줄이 '시각 무효 — ' 를 붙인다).
  - 장면과 묶기(Red 12-04 시나리오 ② 조건 ④): 승인에 "scene": {"file": LabSat 파일 이름, "offset_s": 레일 t=0 인 장면 초} 가 있으면
    run_moves 가 묶음 0 준비 전에 LabSat 재생을 시작하고, 레일 t0 = 재생 명령을 보낸 벽시계 + offset_s 로 둔다. 기록 info["moves"]["scene"].
    재생이 거부되거나 응답이 없으면 Abort(움직이기 전).
  - 이동마다 계획 시각 · 보낸 시각 · 늦음 · 계획 도착 시각의 위치 − 목표 · 쓴 값을 info["moves"] 에 남긴다.
  - 멈춤 파일(총괄 12-08 ②): stop_fn() 이 이유를 돌려주면, 다음 이동을 보내기 전(앞 이동은 계획 도착 · 도착 확인을 마치고 서 있다)이나
    장면 t0 · 출발 전 확인을 기다리는 동안에만 멈추고 STOPPED 를 돌려준다. 움직이는 도중에는 보지 않는다 — 앞 이동이 자기 감속으로 선 뒤
    멈추므로 Quick stop 으로 서지 않는다. 0.25초마다 한 번 본다(파일 하나 있나). 묶음 안 이동은 도착 확인 없이 다음으로 넘어가는 구조라,
    멈추기 전에 마지막으로 보낸 목표의 도착 확인(REACHED · ±1 mm, REACH_S)을 한 번 기다린다(QA 12-08 조건 6).
  - 출발 전 확인(총괄 12-08 ① · QA 12-08 조건 1): depart_fn 이 있으면 장면 t0 − depart_lead_s 에 depart_fn() 으로 자식 프로세스를 띄운다
    (motionbench/depart.Check — poll() · stop()). 실행기 안에서는 live_raw 를 읽지 않는다 — 서보가 켜진 동안 같은 프로세스가 수백 MB 를
    읽으면 2 ms 주기 스레드가 밀릴 수 있다. 기다리는 동안 50 ms 마다 자식 끝을 보고, 계획 시각 기다림 · 멈춤 파일 보기를 그대로 돈다.
    돌려준 code 가 0 이 아니면 움직이기 전에 Abort('출발 전 확인 실패 — …'). 결과는 info["moves"]["depart"](nofix · sky · scene · expect
    — night_step 이 읽는다). t0 − DEPART_DONE_S 까지 끝나지 않으면 자식을 끝내고 Abort. 어떤 까닭으로 나가도 자식은 끝낸다.
  - 장면 늦음(펌웨어 기준선 Red B 12-08 · 총괄 채택 scene_lag_fix_1208.md 0ac85aaf): LabSat 은 재생 명령 뒤 약 2.6 ~ 2.8초 늦게 장면 0초를
    낸다(12-07 · 12-08 운전 넷). 레일 t0 를 재생 명령 시각에만 묶으면 셀 안에서 IMU(레일)가 GNSS(장면)보다 그만큼 앞선다. 그래서 출발 전 확인
    자식(depart_fn(장면 기록))이 같은 라이브 기록으로 늦음을 재고, 통과(code 0)한 뒤 그 값이 SCENE_LAG_MIN_S ~ SCENE_LAG_MAX_S 이고 셀 사이
    흩어짐이 SCENE_LAG_SPREAD_S 이하이며 잰 셀이 기대 대수의 절반 이상이면 t0 에 늦음을 더한다. 늦추는 쪽이라 레일은 그동안 서 있고, 첫 이동
    계획 시각까지의 기다림은 지금처럼 멈춤 파일을 보며(until(..., stoppable=True)) ax.wait 의 자동 Quick stop 규칙도 그대로 돈다. 하나라도
    아니면 움직이기 전에 Abort('장면 늦음 …'). 기록: info["moves"]["scene"] 에 lag_s · lag_n · lag_lo_s · lag_hi_s · lag_spread_s ·
    scene_zero_wall(= 재생 명령 + 늦음) · t0_wall_cmd(늦추기 전) · t0_wall(늦춘 뒤). 결과 계산의 shift 는 장면 시작 − scene_zero_wall 이다.
"""
from __future__ import annotations

import sys
import time

from . import m2, rail, safety
from .cia402 import state  # noqa: F401  (시험이 가져다 쓴다)

MOVES_MAX = 3000         # 한 운전의 이동 수 상한 — 26분 시나리오(이동 약 0.6초 · 묶음 사이 정지)가 약 1,300 ~ 2,000개(Red 12-04 ③, 400 에서 올림)
GROUP_GAP_S = 0.5        # 가속도가 바뀌는 곳의 최소 계획 정지 — 도착 확인 + 0x6083 · 0x6084 쓰기 · 되읽기
LATE_S = 0.05            # 보낸 시각 − 계획 시각 허용 (25주기) · 총괄 12-07: 시계는 perf_counter(monotonic 은 Windows 에서 15.6 ms 계단 — 늦음이 0~15.6 ms 톱니로 허용을 먹었다)
                         # 총괄 12-07 17:4x: 0.02 → 0.05(= LAG_S). 평소 늦음 4.5 ~ 13 ms(명령 대기 4 ms 간격 + 응답 2 ms + 알아챔 4 ms)라 여유 7 ms 뿐 —
                         # PC 전체 약 20 ms 멈춤 한 번에 Quick stop(17:35:29 이동 133, 드라이브 응답은 정상). 위치는 ARRIVE_MM 이 계획 도착 시각에 직접 본다.
ARRIVE_MM = 5.0          # 계획 도착 시각의 위치 − 목표 허용 (제안값 · 첫 짧은 운전에서 다시 정한다)
PREWRITE_S = 0.05        # 속도(0x6081)를 계획 시각보다 이만큼 먼저 쓴다
REACH_S = 3.0            # 묶음 끝 도착 확인 대기 상한
LAG_S = 0.05             # 묶음마다 모터 기록 ↔ 계획 궤적 시차 허용 (Red 12-04 ④)
LAG_SPAN = 0.3           # 시차 찾는 범위 ±(초)
LAG_POINTS = 600         # 시차 계산에 쓰는 위치 표본 상한(묶음마다 고르게 솎음)
DONE = "이동 목록 다 됨"
LOW = "충전 기준으로 멈춤"
STOPPED = "멈춤 파일로 멈춤"
STOP_EVERY_S = 0.25      # 멈춤 파일을 보는 간격
DEPART_LEAD_S = 45.0     # 출발 전 확인을 장면 t0 이만큼 전에 시작 — 12-07 밤 실험 세션이 재생 + 300 · 420초(t0 − 50초)에 돌린 것과 같은 자리
DEPART_DONE_S = 2.0      # 출발 전 확인이 t0 이만큼 전까지 끝나야 한다
DEPART_POLL_S = 0.05     # 출발 전 확인 자식이 끝났나 보는 간격
SCENE_LAG_MIN_S = 2.3    # 장면 늦음 아래 끝 — 12-07 · 12-08 운전 넷 2.615 ~ 2.822초(live_lag_1208.json) 둘레(QA 12-08 조건 3 · Red A B4)
SCENE_LAG_MAX_S = 3.2    # 장면 늦음 위 끝 — 셀 시각이 정수 초로 어긋난 값(1.7 · 3.7초 같은)을 받지 않게 좁혔다
SCENE_LAG_SPREAD_S = 0.10   # 셀 중앙 사이 흩어짐 상한 — 운전 넷 0.012 ~ 0.025초
CLOCK_STEP_MAX_S = 0.05     # 재생 때와 확인 때의 (벽시계 − perf_counter) 차이 상한 — 넘으면 늦음(벽시계)을 t0(perf_counter)로 옮길 수 없다(Red A B5)
WALL = time.time            # 벽시계 — 시험이 시계 뜀을 흉내 낼 때 바꿔 끼운다
LATE = "시각 무효"
ACCEL = (0x6083, 0x6084)   # 가속 · 감속 (감속 = 가속)
SPEED = 0x6081


def t_move(d_mm: float, v: float, a: float) -> float:
    """사다리꼴(또는 삼각) 이동 시간 — 거리 d, 최고 속도 v, 가감속 a."""
    if d_mm <= v * v / a:                      # 최고 속도에 못 닿는다
        return 2 * (d_mm / a) ** 0.5
    return d_mm / v + v / a


def timeline(a: dict) -> list[dict]:
    """이동마다 (출발 mm, 목표 mm, 계획 시각, 계획 도착 시각, 묶음 번호)."""
    here, out, g, prev_a = a["a_from_left_mm"], [], 0, None
    for m in a["moves"]:
        if prev_a is not None and m["a_mm_s2"] != prev_a:
            g += 1
        T = t_move(abs(m["to_from_left_mm"] - here), m["v_mm_s"], m["a_mm_s2"])
        out.append({"from_mm": here, "to_mm": m["to_from_left_mm"], "t_s": m["t_s"], "arrive_s": m["t_s"] + T, "group": g})
        here, prev_a = m["to_from_left_mm"], m["a_mm_s2"]
    return out


def moves_problem(a: dict) -> str | None:
    """long 승인 검사(rail.long_approval_problem)를 통과한 뒤에 부른다. moves 가 없으면 None."""
    if "moves" not in a:
        return None
    mv = a["moves"]
    if "speeds_mm_s" in a:
        return "moves 와 speeds_mm_s 를 함께 쓰지 않는다"
    if "dwell_s" in a:
        return "moves 를 쓰면 dwell_s 는 쓰이지 않는다 — 멈춤은 moves 의 t_s 간격으로 적는다"
    if not isinstance(mv, list) or not 1 <= len(mv) <= MOVES_MAX:
        return f"moves — 1 ~ {MOVES_MAX}개 목록이어야 한다"
    lo, hi = sorted((a["a_from_left_mm"], a["b_from_left_mm"]))
    here = a["a_from_left_mm"]
    for i, m in enumerate(mv, 1):
        if not isinstance(m, dict) or set(m) - {"to_from_left_mm", "v_mm_s", "a_mm_s2", "t_s", "note"}:
            return f"moves {i}번 — 칸은 to_from_left_mm · v_mm_s · a_mm_s2 · t_s · note 만"
        for k in ("to_from_left_mm", "v_mm_s", "a_mm_s2", "t_s"):
            if k not in m or not rail._num(m[k]):
                return f"moves {i}번 {k} = {m.get(k)!r} — 숫자여야 한다"
        if not lo <= m["to_from_left_mm"] <= hi:
            return f"moves {i}번 목표 {m['to_from_left_mm']} mm 가 A ~ B({lo} ~ {hi} mm) 밖이다"
        if abs(m["to_from_left_mm"] - here) <= 1:
            return f"moves {i}번 목표 {m['to_from_left_mm']} mm 가 앞 자리 {here} mm 와 1 mm 넘게 떨어져 있지 않다"
        if not 0 < m["v_mm_s"] <= a["vmax_mm_s"]:
            return f"moves {i}번 v_mm_s {m['v_mm_s']} — 0 보다 크고 vmax_mm_s {a['vmax_mm_s']} 이하"
        if not 0 < m["a_mm_s2"] <= a["amax_mm_s2"]:
            return f"moves {i}번 a_mm_s2 {m['a_mm_s2']} — 0 보다 크고 amax_mm_s2 {a['amax_mm_s2']} 이하"
        here = m["to_from_left_mm"]
    if "scene" in a:
        sc = a["scene"]
        if not isinstance(sc, dict) or set(sc) != {"file", "offset_s"} or not isinstance(sc["file"], str) or not sc["file"].strip()                 or not rail._num(sc["offset_s"]) or sc["offset_s"] < 0:
            return "scene — {\"file\": LabSat 파일 이름, \"offset_s\": 0 이상 숫자(레일 t=0 인 장면 초)} 만"
    if "speed_change_in_group" in a and a["speed_change_in_group"] is not True:
        return "speed_change_in_group 은 true 만 — 없으면 묶음 안 속도가 같아야 한다"
    tl = timeline(a)
    if a.get("speed_change_in_group") is not True:
        for i in range(1, len(mv)):
            if tl[i]["group"] == tl[i - 1]["group"] and mv[i]["v_mm_s"] != mv[i - 1]["v_mm_s"]:
                return (f"moves {i + 1}번 v_mm_s {mv[i]['v_mm_s']} 가 같은 묶음 앞 이동 {mv[i - 1]['v_mm_s']} 와 다르다 — 움직이는 중 0x6081 쓰기는 "
                        f"Red A 가 사양서 124쪽 원문을 확인하고 승인에 \"speed_change_in_group\": true 를 넣은 뒤에만(QA 12-04 조건 ②)")
    if tl[0]["t_s"] < GROUP_GAP_S:
        return f"moves 1번 t_s {tl[0]['t_s']} — {GROUP_GAP_S}초 이상(첫 묶음 준비: 가속도 · 속도 쓰기)"
    for i in range(1, len(tl)):
        need = tl[i - 1]["arrive_s"] + (GROUP_GAP_S if tl[i]["group"] != tl[i - 1]["group"] else 0)
        if tl[i]["t_s"] < need - 1e-9:
            why = f" + 가속도 바꿈 정지 {GROUP_GAP_S}초" if tl[i]["group"] != tl[i - 1]["group"] else ""
            return (f"moves {i + 1}번 t_s {tl[i]['t_s']} 가 앞 이동 계획 도착 {tl[i - 1]['arrive_s']:.3f}초{why} 보다 이르다 "
                    f"(bit5 는 앞 목표에 닿기 전에 끊는다)")
    if tl[-1]["arrive_s"] > a["minutes"] * 60:
        return f"moves 마지막 계획 도착 {tl[-1]['arrive_s'] / 60:.1f}분 이 minutes {a['minutes']}분 을 넘는다"
    return None


def pos_at(t: float, t_s: float, x0: float, x1: float, v: float, a: float) -> float:
    """한 이동의 계획 위치 — t_s 에 x0 에서 출발, 최고 속도 v · 가감속 a 사다리꼴(또는 삼각)로 x1 에 선다."""
    d = abs(x1 - x0)
    if t <= t_s or d == 0:
        return x0
    sgn = 1 if x1 > x0 else -1
    T = t_move(d, v, a)
    u = t - t_s
    if u >= T:
        return x1
    if d <= v * v / a:                                   # 삼각
        h = T / 2
        s = 0.5 * a * u * u if u <= h else d - 0.5 * a * (T - u) ** 2
    else:
        ta = v / a
        s = 0.5 * a * u * u if u <= ta else (0.5 * a * ta * ta + v * (u - ta) if u <= T - ta else d - 0.5 * a * (T - u) ** 2)
    return x0 + sgn * s


def plan_pos(segs: list[tuple], t: float) -> float:
    """segs = [(t_s, x0, x1, v, a)] 시각 차례 → 시각 t 의 계획 위치(이동 사이에는 앞 목표에 서 있다)."""
    x = segs[0][1]
    for t_s, x0, x1, v, a in segs:
        if t < t_s:
            break
        x = pos_at(t, t_s, x0, x1, v, a)
    return x


def best_lag(samples: list[tuple[float, float]], segs: list[tuple], span: float = LAG_SPAN, step: float = 0.002) -> tuple[float, float] | None:
    """[(t, 위치)] 와 계획 궤적 → (시차 초, 그때 RMS). 시차 τ > 0 = 모터가 계획보다 늦다(pos(t) ≈ plan(t − τ)).
    거친 걸음(0.01초)으로 찾고 그 둘레를 step 으로 다시 찾는다. 표본은 LAG_POINTS 개로 솎는다."""
    if len(samples) < 5:
        return None
    pts = samples[:: max(1, len(samples) // LAG_POINTS)]

    def rms(tau: float) -> float:
        return (sum((x - plan_pos(segs, t - tau)) ** 2 for t, x in pts) / len(pts)) ** 0.5
    n = round(span / 0.01)
    coarse = min((rms(k * 0.01), k * 0.01) for k in range(-n, n + 1))[1]
    m = round(0.01 / step)
    e, tau = min((rms(coarse + k * step), coarse + k * step) for k in range(-m, m + 1))
    return round(tau, 4), round(e, 1)


def estimate_s(a: dict) -> float:
    return timeline(a)[-1]["arrive_s"]


def plan(a: dict, rdoc: dict, plus_is_left: bool) -> list[dict]:
    """승인 moves → 이동마다 pulse 단위 (target · V · A) 와 계획 시각."""
    k = safety.PULSE_PER_MM
    return [{"i": i, "to_from_left_mm": m["to_from_left_mm"], "target": rail.from_left(rdoc, m["to_from_left_mm"], plus_is_left),
             "V": round(m["v_mm_s"] * k), "A": round(m["a_mm_s2"] * k), "t_s": t["t_s"], "arrive_s": t["arrive_s"],
             "group": t["group"], "note": m.get("note")}
            for i, (m, t) in enumerate(zip(a["moves"], timeline(a)), 1)]


def _send(ax, target: int, marker, V: int, a_qs, clock=time.perf_counter) -> float:
    """bit5 새 목표 하나 — 도착을 기다리지 않는다. m2.move 의 표지 · 창 검사와 핸드셰이크를 그대로 쓴다.
    돌려주는 값: 드라이브가 새 목표를 받은 시각(set-point acknowledge 가 올라온 때)."""
    why, deadline = safety.check_marker(marker, time.time())
    if why:
        ax.qs = f"입회 표지 무효: {why}"
        raise m2.Abort(ax.qs)
    ax.deadline = deadline
    why = safety.target_problem(ax.p0, target, ax.window, V, a_qs)
    if why:
        raise m2.Abort(f"전송 없이 거부 — {why}")
    ax.wait(lambda v: not v.sw & m2.ACK, 0.5, "set-point acknowledge 가 0 이 아니다")
    ax.target = target
    ax.cw = m2.PP_RUN | m2.NEW_SETPOINT          # PP_RUN = 0x2F — bit5(change set immediately) = 1
    ax.wait(lambda v: v.sw & m2.ACK, 0.5, "set-point acknowledge(bit12) 가 안 온다")
    t_ack = clock()
    ax.cw = m2.PP_RUN
    ax.wait(lambda v: not v.sw & m2.ACK, 0.5, "bit4 를 내렸는데 bit12 가 안 내려간다")
    return t_ack


def scene_t0(sc: dict, play, clock=time.perf_counter, wall=None) -> tuple[float, dict]:
    """LabSat 재생을 시작하고 레일 t0(clock 기준)를 돌려준다 — t0 = 재생 명령을 보낸 벽시계 + offset_s. play(file) → 보낸 시각(epoch)."""
    try:
        t_sent = play(sc["file"])
    except Exception as e:                                   # 거부 · 응답 없음 — 움직이기 전에 멈춘다
        raise m2.Abort(f"LabSat 재생 실패 — {e}") from e
    now_c, now_w = clock(), (wall or WALL)()
    rec = {"file": sc["file"], "offset_s": sc["offset_s"], "play_sent_wall": round(t_sent, 6), "t0_wall": round(t_sent + sc["offset_s"], 6),
           "wall_minus_clock_play": round(now_w - now_c, 6)}
    return now_c - (now_w - t_sent) + sc["offset_s"], rec


def clock_step(sc: dict, at: str, clock) -> None:
    """재생 때와 지금의 (벽시계 − clock) 차이를 sc["clock_step_s"][at] 에 남긴다. CLOCK_STEP_MAX_S 를 넘으면 Abort(Red A 12-08 B5)."""
    if "wall_minus_clock_play" not in sc:
        return
    d = round(WALL() - clock() - sc["wall_minus_clock_play"], 6)
    sc.setdefault("clock_step_s", {})[at] = d
    if abs(d) > CLOCK_STEP_MAX_S:
        raise m2.Abort(f"PC 시계 뜀 {d:+.3f}초({at}, 재생 때와 견줌) — 상한 {CLOCK_STEP_MAX_S}초. 벽시계로 잰 늦음을 레일 t0 로 옮길 수 없다")


class _Stop(Exception):
    """멈춤 파일 — 서 있을 때만 올린다."""


def lag_problem(lag: dict | None, expect) -> str | None:
    """출발 전 확인이 잰 장면 늦음을 받을 수 있나 — 받을 수 없으면 까닭."""
    if not lag:
        return "줄이 없다(확인 도구가 재지 않음)"
    if lag.get("error"):
        return f"재지 못함 — {lag['error']}"
    if not SCENE_LAG_MIN_S <= lag["lag_s"] <= SCENE_LAG_MAX_S:
        return f"{lag['lag_s']:.3f}초 — 받는 범위 {SCENE_LAG_MIN_S} ~ {SCENE_LAG_MAX_S}초 밖"
    if lag["spread"] > SCENE_LAG_SPREAD_S:
        return f"셀 사이 흩어짐 {lag['spread']:.3f}초 — 상한 {SCENE_LAG_SPREAD_S}초 넘음"
    need = (int(expect) + 1) // 2 if expect else 1
    if lag["n"] < need:
        return f"잰 셀 {lag['n']}대 — 기대 {expect}대의 절반({need}대) 아래"
    return None


def _depart(depart_fn, t0: float, ax, clock, look) -> dict:
    """출발 전 확인 자식을 띄우고 끝날 때까지 기다린다 — 계획 시각 기다림처럼 ax.wait 로 쉬며, 멈춤 파일은 look() 이 본다.
    t0 − DEPART_DONE_S 를 넘기면 Abort. 어떤 까닭으로 나가도(Abort · _Stop · Ctrl+C) 자식은 끝낸다."""
    t_d = clock()
    try:
        chk = depart_fn()
    except Exception as e:                               # 자식을 못 띄움 — 실패로 남긴다
        return {"code": None, "error": f"확인 자식을 띄우지 못함 {type(e).__name__}: {e}", "s": round(clock() - t_d, 2)}
    try:
        while True:
            res = chk.poll()
            if res is not None:
                res = dict(res)
                break
            look()
            if clock() > t0 - DEPART_DONE_S:
                raise m2.Abort(f"출발 전 확인이 t0 {DEPART_DONE_S}초 전까지 끝나지 않음 — 자식을 끝냄")
            end = clock() + DEPART_POLL_S
            ax.wait(lambda v: clock() >= end, 1.0, "출발 전 확인 기다림")
    finally:
        chk.stop()
    res.setdefault("code", None)
    res["s"] = round(clock() - t_d, 2)
    return res


def run_moves(ax, info: dict, steps: list[dict], put, get, a_qs, marker, minutes: float, stop_check=None, ts=None,
              say=print, clock=time.perf_counter, t0_fn=None, stop_fn=None, depart_fn=None, depart_lead_s: float = DEPART_LEAD_S) -> str:
    """steps 를 계획 시각표대로 간다. put(index, value) 는 SDO 쓰기, get(index) 는 읽기.
    돌려주는 값: DONE · LOW(충전 기준, 묶음 사이에서 멈춤). 늦음이면 m2.Abort('시각 무효 — …').
    t0_fn: 장면과 묶을 때 () → (t0, 기록) — scene_t0. 없으면 지금이 t0."""
    ts = ts or (lambda: time.strftime("%H:%M:%S"))
    k = safety.PULSE_PER_MM
    out = info["moves"] = {"n": len(steps), "done": 0, "from": ts(), "legs": [], "late_max_s": 0.0, "arrive_err_max_mm": 0.0}
    t0 = clock()
    limit = minutes * 60
    samples: list[tuple[float, float, int]] = []      # (t − t0, 위치 pulse, 묶음)
    segs: list[tuple[int, tuple]] = []                # (묶음, (계획 시각, 출발, 목표, V, A)) — 보낸 이동만
    here = ax.last.pos if ax.last else None
    gnow = [steps[0]["group"] if steps else 0]
    seen = [-1e9]

    def look() -> None:                            # 서 있을 때만 부른다 — 멈춤 파일이 있으면 _Stop
        if stop_fn is not None and clock() - seen[0] >= STOP_EVERY_S:
            seen[0] = clock()
            why = stop_fn()
            if why:
                raise _Stop(why)

    def until(t_rel: float, stoppable: bool = False) -> None:   # 계획 시각까지 기다린다 — 자동 Quick stop 규칙은 그대로 돈다
        while True:                                # stoppable: 서 있을 때만(다음 이동을 보내기 전 · t0 기다림) 멈춤 파일을 본다
            if stoppable:
                look()
            if ax.last is not None:
                samples.append((clock() - t0, ax.last.pos, gnow[0]))
            left = t0 + t_rel - clock()
            if left <= 0:
                return
            if clock() - t0 > limit:
                raise m2.Abort(f"{LATE} — 운전 시간이 minutes {minutes}분 을 넘었다")
            end = clock() + min(0.01, left)              # 총괄 12-07: ax.pause 는 time.monotonic(Windows 15.6 ms 계단)으로 끝을 재
            ax.wait(lambda v: clock() >= end, 1.0, "계획 시각 기다림")   # 최대 약 16 ms 넘겨 쉬었다 — 이 clock 으로 끝을 잰다(4 ms 간격)

    def write(idx: int, val: int) -> dict:
        t_w = clock()
        put(idx, val)
        got = get(idx)
        if got != val:
            raise m2.Abort(f"0x{idx:04X} 를 {val} 로 썼는데 {got} 로 읽혔다")
        return {f"0x{idx:04X}:00": val, "ms": round((clock() - t_w) * 1000, 1)}

    def arrive_check(st: dict, row: dict) -> None:   # 계획 도착 시각의 위치 − 목표
        until(st["arrive_s"])
        err = abs(ax.last.pos - st["target"]) / k
        row["arrive_err_mm"] = round(err, 3)
        out["arrive_err_max_mm"] = max(out["arrive_err_max_mm"], row["arrive_err_mm"])
        if err > ARRIVE_MM:
            raise m2.Abort(f"{LATE} — 이동 {st['i']} 계획 도착 시각에 목표에서 {err:.1f} mm(허용 {ARRIVE_MM} mm)")

    speed = accel = None
    try:
        if t0_fn is not None:
            t0, out["scene"] = t0_fn()
            limit = minutes * 60 + max(0.0, t0 - clock())        # 재생 뒤 레일 t0 까지 기다리는 시간은 minutes 밖
            say(f"{ts()} [MOVES] 장면 {out['scene']['file']} 재생 · 레일 t0 = 재생 + {out['scene']['offset_s']}초")
        if depart_fn is not None and t0_fn is None:
            raise m2.Abort("출발 전 확인은 장면과 묶은 운전(scene)에서만 — t0 앞 기다림이 없다")
        if depart_fn is not None:                                # 출발 전 확인 — 장면 t0 − depart_lead_s 에, 별도 프로세스로
            until(-depart_lead_s, stoppable=True)
            clock_step(out["scene"], "확인 시작", clock)          # 움직이기 전 — 레일은 서 있다
            res = out["depart"] = _depart(lambda: depart_fn(out["scene"]), t0, ax, clock, look)
            say(f"{ts()} [MOVES] 출발 전 확인 — 끝 코드 {res['code']} · {res.get('head', '')}")
            if res["code"] != 0:
                raise m2.Abort(f"출발 전 확인 실패 — {res.get('why') or res.get('error') or '까닭 없음'}")
            clock_step(out["scene"], "확인 끝", clock)
            lag = res.get("scene_lag")
            why = lag_problem(lag, res.get("expect"))
            if why:                                              # 움직이기 전 — 레일은 서 있다
                say(f"{ts()} [MOVES] 장면 늦음 {why} — 움직이지 않고 멈춘다")
                raise m2.Abort(f"장면 늦음 {why}")
            d = lag["lag_s"]
            t0 += d                                              # 늦추는 쪽 — 첫 이동까지 서서 기다리는 시간이 d 만큼 는다
            samples[:] = [(t - d, p, g) for t, p, g in samples]  # 이미 모은 서 있는 표본도 새 t0 기준으로
            sc = out["scene"]
            sc.update({"lag_s": d, "lag_n": lag["n"], "lag_lo_s": lag["lo"], "lag_hi_s": lag["hi"], "lag_spread_s": lag["spread"],
                       "scene_zero_wall": round(sc["play_sent_wall"] + d, 6), "t0_wall_cmd": sc["t0_wall"],
                       "t0_wall": round(sc["t0_wall"] + d, 6)})
            say(f"{ts()} [MOVES] 장면 늦음 {d:.3f}초(셀 {lag['n']} · 셀 중앙 {lag['lo']:.3f} ~ {lag['hi']:.3f} · 흩어짐 {lag['spread']:.3f}초)"
                f" — 레일 t0 를 그만큼 늦춘다")
        for j, st in enumerate(steps):
            row = {"i": st["i"], "to_from_left_mm": st["to_from_left_mm"], "v_mm_s": st["V"] / k, "a_mm_s2": st["A"] / k,
                   "group": st["group"], "plan_s": st["t_s"], "plan_arrive_s": round(st["arrive_s"], 4)}
            if st.get("note"):
                row["note"] = st["note"]
            first_in_group = j == 0 or steps[j - 1]["group"] != st["group"]
            if first_in_group:                                   # 서 있다 — 가속도 · 문턱 · 잔량
                if j:
                    prev = steps[j - 1]
                    ax.wait(lambda v: v.sw & m2.REACHED and abs(v.pos - prev["target"]) <= 1000, REACH_S,
                            f"이동 {prev['i']} 도착 확인이 안 온다")
                    why = stop_check() if stop_check else None
                    if why:
                        out["stopped"] = why
                        say(f"{ts()} [MOVES] {why} — 묶음 {prev['group']} 뒤 멈춘다")
                        return LOW
                grp = [s for s in steps if s["group"] == st["group"]]
                ax.ferr_max = safety.ferr_limit(max(s["V"] for s in grp) / k)   # 서 있을 때 — 묶음 안 가장 빠른 속도로
                if st["A"] != accel:
                    row["accel_written"] = [write(i, st["A"]) for i in ACCEL]
                    accel = st["A"]
                if st["V"] != speed:                             # 묶음 첫 이동의 속도도 서 있을 때 쓴다
                    row["speed_written"] = write(SPEED, st["V"])
                    speed = st["V"]
                ax.pause(0.05)                                   # SDO 동안 걸린 Quick stop 이 있으면 여기서 드러난다
                if clock() - t0 > st["t_s"] + LATE_S:
                    raise m2.Abort(f"{LATE} — 묶음 {st['group']} 준비가 계획 시각 {st['t_s']}초를 {clock() - t0 - st['t_s']:.3f}초 넘겼다")
            elif st["V"] != speed:                               # 앞 이동 도중에 못 썼다면(앞 반복에서 씀 — 여기 오면 안 됨)
                raise m2.Abort(f"이동 {st['i']} 속도를 미리 쓰지 못했다")
            gnow[0] = st["group"]
            until(st["t_s"], stoppable=True)                     # 앞 이동은 도착 확인까지 마쳤다 — 서 있다
            segs.append((st["group"], (st["t_s"], here if here is not None else st["target"], st["target"], st["V"], st["A"])))
            here = st["target"]
            info["leg_now"] = {"name": f"이동 {st['i']} → {st['to_from_left_mm']} mm", "start": ax.last.pos if ax.last else None,
                               "target": st["target"]}
            t_send = _send(ax, st["target"], marker, st["V"], a_qs, clock)   # 드라이브가 새 목표를 받은 시각
            late = t_send - t0 - st["t_s"]
            row["sent_s"], row["late_s"] = round(t_send - t0, 4), round(late, 4)
            out["late_max_s"] = max(out["late_max_s"], row["late_s"])
            if late > LATE_S:
                raise m2.Abort(f"{LATE} — 이동 {st['i']} 을 계획보다 {late:.3f}초 늦게 보냈다(허용 {LATE_S}초)")
            nxt = steps[j + 1] if j + 1 < len(steps) else None
            if nxt is not None and nxt["group"] == st["group"] and nxt["V"] != speed:
                until(min(nxt["t_s"] - PREWRITE_S, st["arrive_s"]))   # 같은 묶음의 다음 속도 — 다음 계획 시각보다 먼저 쓴다
                row["next_speed_written"] = write(SPEED, nxt["V"])
                speed = nxt["V"]
            arrive_check(st, row)                                # 다음 이동을 보내기 전에(같은 묶음이면 그 계획 시각 = 도착 이후)
            del info["leg_now"]
            out["legs"].append(row)
            out["done"] += 1
            info["legs"].append({"cycle": st["i"], "start": None, "target": st["target"], "err_um": round(row["arrive_err_mm"] * k)})
            if nxt is None:
                ax.wait(lambda v: v.sw & m2.REACHED and abs(v.pos - st["target"]) <= 1000, REACH_S, f"이동 {st['i']} 도착 확인이 안 온다")
                ax.pause(0.3)
        return DONE
    except _Stop as e:                                   # 서 있을 때만 — 앞 이동은 자기 감속으로 섰다
        out["stopped"] = str(e)
        if out["done"]:                                  # 묶음 안 이동은 도착 확인 없이 넘어간다 — 멈추기 전에 한 번 기다린다(QA 12-08 조건 6)
            last = steps[out["done"] - 1]
            ax.wait(lambda v: v.sw & m2.REACHED and abs(v.pos - last["target"]) <= 1000, REACH_S,
                    f"멈춤 전 이동 {last['i']} 도착 확인이 안 온다")
        say(f"{ts()} [MOVES] {e} — 이동 {out['done']}/{out['n']} 뒤 서 있는 자리에서 멈춘다")
        return STOPPED
    finally:                                             # 표본만 남긴다 — 계산은 서보를 끈 뒤 finish_lags(QA 12-04 조건 ①)
        out["to"] = ts()
        out["run_s"] = round(clock() - t0, 3)
        out["_lag_in"] = (samples, segs)
        exc = sys.exc_info()[1]
        if exc is not None:                              # Abort 등으로 나옴 — finish_lags 가 '멈춘 운전'으로 적는다
            out["abort"] = str(exc)[:200]


def finish_lags(info: dict, say=print, ts=None) -> str:
    """서보를 끄고 어댑터를 닫은 뒤 부른다 — 묶음마다 시차 · valid · invalid 를 info["moves"] 에 적고 표본은 지운다."""
    ts = ts or (lambda: time.strftime("%H:%M:%S"))
    out = info.get("moves")
    if not out or "_lag_in" not in out:
        return "시차 계산할 표본 없음"
    samples, segs = out.pop("_lag_in")                   # 먼저 꺼낸다 — 아래에서 무엇이 어긋나도 결과 파일에 표본 수천 개가 남지 않게
    out["valid"], out["invalid"] = False, "시차 계산이 끝나지 않음"   # 계산 중 무엇이 나도 유효로 남지 않게
    try:
        return _lags(out, samples, segs, say, ts)
    except KeyboardInterrupt:                            # 서보는 이미 꺼졌다 — 끝 순서를 막지 않고 무효로 남긴다
        out["invalid"] = "시차 계산 중 Ctrl+C — 시차 못 셈"
        say(f"{ts()} [MOVES] {out['invalid']}")
        return out["invalid"]


def _lags(out: dict, samples, segs, say, ts) -> str:
    t_c = time.monotonic()
    lags = []
    for g in sorted({g for g, _ in segs}):
        sg = [x for gg, x in segs if gg == g]
        pts = [(t, x) for t, x, gg in samples if gg == g and t >= sg[0][0] - 0.1]
        r = best_lag(pts, sg)
        lags.append({"group": g, "lag_s": None if r is None else r[0], "rms_pulse": None if r is None else r[1], "n": len(pts)})
    out["lags"] = lags
    bad = [x for x in lags if x["lag_s"] is not None and abs(x["lag_s"]) > LAG_S]
    out["lag_max_s"] = max((abs(x["lag_s"]) for x in lags if x["lag_s"] is not None), default=None)
    short = out.get("done", 0) < out.get("n", 0) or "abort" in out
    why = []
    if bad:
        why.append(f"묶음 {bad[0]['group']} 모터 기록이 계획 궤적보다 {bad[0]['lag_s']:+.3f}초 어긋남(허용 ±{LAG_S}초)")
    if short:
        cause = (out.get("abort") or out.get("stopped") or "까닭 기록 없음").removeprefix(f"{LATE} — ")
        why.append(f"멈춘 운전 — 이동 {out.get('done', 0)}/{out.get('n', 0)} · {cause}")
    out["valid"] = not why
    if why:
        out["invalid"] = " · ".join(why)
        say(f"{ts()} [MOVES] {LATE} — {out['invalid']}")
    else:
        out.pop("invalid", None)
    return f"묶음 {len(lags)}개 · 표본 {len(samples)}개 · {time.monotonic() - t_c:.2f}초(서보 끈 뒤)"
