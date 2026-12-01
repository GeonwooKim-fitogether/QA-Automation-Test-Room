"""GNSS-STATIC · GNSS 수신 시험 실행기 — 2026-11-11 확정 방식 한 회차. 모터 없음. 다른 시험과 함께 돌리지 않는다.
독은 1행 · 3행에만 셀을 꽂는다(배치 파일 columns 의 1 · 3번째 줄, 한 행 6칸). 꽉 찬 독보다 1행 +5 dB · 3행 +3.5 dB 로 신호가 세다(11-11 행 간격 시험).
판정 구간은 장면 321 ~ 346분(25분)이다 — 회차마다 같은 자리부터 틀어 모든 회차가 같은 위성 구성을 본다(장면 313 ~ 357분은 위성 12개로 일정, 11-11 실측).
판정 구간은 PC 시각이 아니라 장면 시각으로 정한다. 정지 장면은 판정 구간보다 약 20분 앞(장면 300분)부터 틀어 위치 잡을 시간을 둔다.
위치 잡기(2026-11-12): 감쇠 0 dB 에서 독에 꽂은 셀만 다 잡을 때까지 기다리고, 90초 뒤 못 잡은 독 셀만 원격 재부팅(그 뒤 4분마다 한 번 더, 12분까지),
다 잡은 뒤에 감쇠를 18 dB 로 낮춘다. 18 dB 는 '겨우 유지하는' 세기라 거기서 처음 잡기는 운에 갈리고(11-12 1 · 2회차 19 · 15/23),
같은 장면 자리를 되감으면 독 셀 12대 중 6대가 15분 넘게 못 잡았다 — 이 순서로 바꾼 11-12 3회차는 10초 만에 12/12.
순서: 수집 실행기 잠금 쥠(충전 유지가 플러그를 다시 켜지 않게) → 저장량 확인(120 MB 이상 · 앞에서 못 지운 셀은 받고 비움, 남으면 멈춤) → 플러그 끔 → 장면 300분부터 재생 → 감쇠 0 dB → 실시간 기록 50초(실시간 데이터가 들어오는 셀 · 배터리)
     → 들리는 셀 모두 다시 켜기 → 독 셀 위치 잡기(90초 뒤 못 잡은 독 셀만 재부팅) → 감쇠 18 dB → 장면 321분까지 기다림 → 346분까지 기록 → 감쇠 0
     → 1차 거르기(회차 신호 세기로 바로) → 셀 기록 받기(받으면서 비우기) → 두 기록 대조(읽기 불일치면 그 셀을 판정 불가로 고쳐 거르기를 다시 낸다).
1차 거르기(2026-11-12 사용자 결정 — 단계별 거르기): 판정 구간의 실시간 패킷으로 셀마다 신호 세기(C/N0) 중앙값과 위치 잡은 비율을 내 summary.json 의 cn0 에
적고, 꽂은 행의 셀마다 위치를 못 잡았거나 (세기 − 회차 효과 − 칸 기준값)이 −3 dB 보다 낮으면 '재측정', 두 번 걸리면 '불합격'으로
data/qc_gate_<세트>.json 에 누적한다. 칸 기준값이 없는 조건에서는 같은 행 다른 셀 중앙값을 '임시 기준'으로 쓴다. 위성 수는 살펴봄(기준 0.3).
기종 확인(2026-11-25): 기종 등록부 · 알려진 형식 표(motionbench/cell_models.py)에 없는 셀은 '판정 불가(기종 확인 필요)' — 시험은 같이 돌려 기록은 남기되
그 값을 다른 셀의 기준에 섞지 않고, 원격 재부팅(실시간 데이터가 들어오는 셀 다시 켜기 · 못 잡은 독 셀 재부팅)에서 뺀다(CLBY-2A 는 재부팅 뒤 측정으로 돌아오지 않는다, 11-24 실측).
두 기록 대조(2026-11-25): 셀 기록을 받은 뒤 같은 구간의 실시간 값과 셀 기록 값을 견줘(qc_gate.read_mismatch) 어긋난 셀은 '판정 불가(읽기 불일치)'로 고쳐 거르기를 다시 낸다.
규칙과 숫자는 motionbench/qc_gate.py · criteria/qc_tests.json. 재측정 셀은 다음 회차에 다른 칸에 꽂는다.
결과: data/GNSS-STATIC_<날짜>[꼬리표]/r<회차>/{summary.json(window = 판정 구간 PC 시각, cn0 · gate = 1차 거르기, read = 두 기록 대조), run.log, tap.log}, 받은 셀 기록 data/ftg_y_<시각>
판정: gnss_static_judge.py GNSS-STATIC_<날짜>[꼬리표] (회차마다 셀 · 칸 · 회차 효과로 나눈 신호 세기)
사용: python -X utf8 gnss_static_run.py <회차> [--layout Y] [--rows 1,3] [--from-min 300] [--rec-from 321] [--rec-to 346] [--attn 18] [--min-cells 10] [--tag 꼬리표] [--no-extract]"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_common as RC  # noqa: E402
from motionbench import cell_models, qc_gate  # noqa: E402

TEST = "GNSS-STATIC"
LOCK_MAX_S, FIRST_REBOOT_S, REBOOT_EVERY_S = 720, 90, 240     # 독 셀 위치 잡기: 12분까지, 90초 뒤 못 잡은 독 셀만 재부팅, 그 뒤 4분마다


def tested_cells(columns: list[list[int]], rows: list[int]) -> list[int]:
    """독에 꽂은 셀 — 배치 파일 columns 의 rows 번째 줄(1부터)."""
    return [x for row in rows if 1 <= row <= len(columns) for x in columns[row - 1] if x]


def dock_missing(dock: list[int], heard: list[int], unj) -> list[int]:
    """독 배치에 있는데 실시간 데이터가 안 들어오는 셀(판정 불가 셀 · 셀 번호 없는 셀은 뺌) — 있으면 실행기는 LabSat 전에 멈춘다."""
    return [x for x in dock if x not in heard and x not in unj and int(x) not in cell_models.NO_SERIAL]


def lock_dock(dock: list[int], tap, restart_tap, say) -> tuple[list[int], object, float]:
    """독에 꽂은 셀이 모두 위치를 잡을 때까지 기다린다(독 밖 셀은 기다리지 않는다). FIRST_REBOOT_S 뒤에도 못 잡은 독 셀만 원격 재부팅하고,
    그 뒤 REBOOT_EVERY_S 마다 한 번 더. 재부팅은 라이브 포트를 쓰므로 restart_tap(bad, tap) 이 tap 을 멈추고 재부팅하고 다시 켠 tap 을 돌려준다.
    실시간 파일에 없는 독 셀(실시간 데이터가 끊겼거나 실시간 화면 배치에 없는 셀)도 '못 잡음'으로 센다(2026-11-25 — 그 전에는 잡은 것으로 셌다).
    (못 잡은 독 셀, tap, 걸린 초) 를 돌려준다."""
    Q = RC.Q
    bad_now = lambda: [x for x in dock if x not in Q.locked()]
    t0, last = time.time(), None
    while time.time() - t0 < LOCK_MAX_S:
        time.sleep(10)
        bad = bad_now()
        if not bad:
            break
        if (last is None and time.time() - t0 >= FIRST_REBOOT_S) or (last is not None and time.time() - last >= REBOOT_EVERY_S):
            say(f"못 잡은 독 셀 {len(bad)}대 {bad} — 원격 재부팅")
            tap = restart_tap(bad, tap)
            last = time.time()
    return bad_now(), tap, time.time() - t0


def round_items(t0: float, t1: float) -> dict[int, dict]:
    """판정 구간의 실시간 패킷(data/live_raw) → 셀마다 {cn0_sim: 위치 잡은 패킷의 신호 세기 중앙값, gps_rx: 위치 잡은 패킷 %, n: 패킷 수}."""
    import protocol_v4 as P
    live = P.live(t0, t1, RC.Q.DATA)
    return {s: P.base_items(pk, t0, t1) | {"n": len(pk)} for s, pk in live.items()}


def unjudgeable_now(s: dict, models: dict | None = None) -> dict[int, str]:
    """독 셀 중 판정할 수 없는 셀 {셀: 이유} — 기종 등록부 · 알려진 형식 표(cell_models.unjudgeable)와,
    저장량 확인 때 받은 인사말이 등록부와 다른 셀(summary storage.model_mismatch)."""
    dock = tested_cells(s["columns"], s["rows"])
    unj = cell_models.unjudgeable(dock, models)
    for k, w in ((s.get("storage") or {}).get("model_mismatch") or {}).items():
        if int(k) in dock and int(k) not in unj:
            unj[int(k)] = f"{cell_models.NEED_MODEL} — {w}"
    return unj


def gate_input(s: dict, models: dict | None = None) -> tuple[dict[int, dict], str, dict[int, str]]:
    """회차 summary(layout · columns · rows · attn_db · cn0) → (거르기에 넣을 독 셀, 조건, 판정 불가 셀 {셀: 이유}).
    실시간 패킷이 하나도 없는 독 셀은 값 없음(수신 없음 → 걸림 · 재측정)으로 넣는다. 판정 불가는 기종 확인(cell_models)만 — 읽기 불일치는 read_gate 가 더한다."""
    cols = s["columns"]
    slot = {x: f"{c + 1}-{r + 1}" for c, col in enumerate(cols) for r, x in enumerate(col)}
    tested = tested_cells(cols, s["rows"])
    live = s.get("cn0") or {}
    cells = {x: {"slot": slot[x], "cn0": (live.get(str(x)) or {}).get("cn0"), "gps_rx": (live.get(str(x)) or {}).get("gps_rx"),
                 "sats": (live.get(str(x)) or {}).get("sats"), "kind": s["layout"].split("-")[0]} for x in tested}
    cond = f"감쇠{s['attn_db']}_행{','.join(map(str, s['rows']))}"
    return cells, cond, unjudgeable_now(s, models)


def apply_gate(s: dict, source: str, doc: dict, say, extra: dict[int, str] | None = None, read: dict[int, dict] | None = None,
               models: dict | None = None) -> dict[int, dict]:
    """summary 의 회차를 거르기 doc 에 적고(같은 source 면 바꿔 씀) summary 의 gate 를 채운다. 실행 기록에 셀마다 한 줄."""
    cells, cond, unj = gate_input(s, models)
    unj |= {int(k): v for k, v in (extra or {}).items()}
    res = qc_gate.gnss_static_round(doc, cells, cond, source, unjudged=unj, read=read)
    s["gate"] = {str(x): r for x, r in res.items()}
    say(f"1차 거르기(조건 {cond}) — 꽂은 행 셀 {len(cells)}대" + (f" · 판정 불가 {sorted(unj)}" if unj else "") + ":")
    for x, r in sorted(res.items()):
        say(f"  {x} 칸 {cells[x]['slot']}: {r['status']}{' · 이번 회차 걸림' if r['hit'] else ''} — {r['why']}")
    n = {k: sum(1 for r in res.values() if r["status"] == k) for k in qc_gate.STATUSES}
    say(f"1차 거르기 끝 — 합격 {n[qc_gate.PASS]} · 재측정 {n[qc_gate.RETEST]}(다음 회차에 다른 칸) · 불합격 {n[qc_gate.FAIL]}"
        f" · 판정 불가 {n[qc_gate.UNJUDGED]}(뒤 시험에 오르지 않는다)")
    return res


def first_gate(s: dict, out: Path, say, a) -> None:
    """GNSS-STATIC 1차 거르기 — 회차 신호 세기를 summary(cn0)에 적고, 꽂은 행의 셀을 거르기 파일에 누적한다(qc_gate.gnss_static_round)."""
    t0 = time.mktime(time.strptime(s["window"]["from"], "%Y-%m-%d %H:%M:%S"))
    t1 = time.mktime(time.strptime(s["window"]["to"], "%Y-%m-%d %H:%M:%S"))
    cols = s["columns"]
    slot = {x: f"{c + 1}-{r + 1}" for c, col in enumerate(cols) for r, x in enumerate(col)}
    tested = tested_cells(cols, s["rows"])
    items = round_items(t0, t1)
    rnd = lambda v: None if v is None else round(v, 1)
    s["cn0"] = {str(x): {"slot": slot.get(x), "cn0": rnd(v.get("cn0_sim")), "gps_rx": rnd(v.get("gps_rx")), "sats": v.get("sats"), "packets": v.get("n"),
                         "tested": x in tested} for x, v in sorted(items.items())}
    gp = qc_gate.path(a.layout.split("-")[0], RC.Q.DATA)
    doc = qc_gate.load(gp)
    apply_gate(s, f"{out.parent.name}/{out.name}", doc, say)
    qc_gate.save(gp, doc)
    s["gate_file"] = gp.name


def round_ftg(s: dict, ftg_dir: Path, data: Path | None = None) -> dict[int, dict]:
    """받은 셀 기록에서 이 회차 판정 구간의 셀마다 {sats, cn0, fix_pct, n} — 두 기록 대조(read_gate)의 셀 기록 쪽.
    판정 도구(gnss_static_judge.window_items)와 같은 방법으로 고른다. 위치 있는 기록이 30개 아래면 세기 · 위성 수는 None(견주지 않는다).
    pandas 와 해석 도구(ohcoach-cell-tools)가 있는 파이썬에서만 돈다."""
    import gnss_static_judge as J
    from datetime import datetime
    w = s["window"]
    t0 = datetime.strptime(w["from"], "%Y-%m-%d %H:%M:%S").timestamp()
    t1 = datetime.strptime(w["to"], "%Y-%m-%d %H:%M:%S").timestamp()
    off = J.P.clock_offset(J.P.live(t0, t1, Path(data or RC.Q.DATA)))
    if off is None:
        raise ValueError("판정 구간의 실시간 패킷으로 셀 시계 차를 잴 수 없다 — 셀 기록에서 같은 구간을 고를 수 없다")
    out = {}
    for f in sorted(Path(ftg_dir).glob("ftg_*.bin")):
        try:
            serial = int(f.name.split("_")[1])
        except ValueError:
            continue
        r = J.gps_frame(f)
        if r is None:
            continue
        it = J.window_items(r, t0, t1, off)
        few = (it.get("cn0"), it.get("sats")) == (0.0, 0.0)
        out[serial] = {"sats": None if few else it.get("sats"), "cn0": None if few else it.get("cn0"), "fix_pct": it.get("fix_pct"), "n": it.get("n")}
    return out


def read_gate(s: dict, out: Path, say) -> None:
    """두 기록 대조(2026-11-25) — 셀 기록을 받은 뒤 독 셀마다 실시간 값과 셀 기록 값을 견준다(qc_gate.read_mismatch).
    셀 기록을 읽으려면 pandas 와 해석 도구가 든 판정용 파이썬(qc_round.PY310)이 필요해, 다른 판정처럼 하위 프로세스로
    gnss_static_regate.py <회차 폴더> --ftg --apply 를 부른다. 그 도구가 어긋난 셀을 '판정 불가(읽기 불일치)'로 더해 이 회차의 거르기를
    다시 내 거르기 파일에 적고, 회차 폴더에 read_check.json(gate · read)을 남긴다. 여기서는 그것을 summary 에 옮긴다."""
    say("두 기록 대조(실시간 값 대 셀 기록 값) — 판정용 파이썬으로 gnss_static_regate.py --apply")
    rc = RC.Q.judge(["cell-bench/tools/qc_tests/gnss_static_regate.py", str(out), "--ftg", "--apply"], say)
    p = out / "read_check.json"
    if rc != 0 or not p.exists():
        raise RuntimeError(f"대조 도구가 코드 {rc} 로 끝났다" + ("" if p.exists() else " · read_check.json 없음"))
    r = json.loads(p.read_text(encoding="utf-8"))
    s["read"], s["gate"] = r.get("read"), r.get("gate") or s.get("gate")


def main(argv=None) -> int:
    Q = RC.Q
    from motionbench.labsat import clean
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("round", type=int, help="회차 번호 — 폴더 r<회차>")
    ap.add_argument("--layout", default="Y", help="독 배치 이름(기본 Y). 꽂은 셀이 그 배치의 1 · 3행 자리에 있어야 한다")
    ap.add_argument("--rows", default="1,3", help="셀을 꽂은 행(배치 파일 columns 의 몇 번째 줄), 기록에만 남긴다(기본 1,3)")
    ap.add_argument("--from-min", type=float, default=300.0, help="정지 장면을 다시 트는 자리, 장면 분(기본 300 — 판정 구간보다 약 20분 앞, 위치 잡을 시간)")
    ap.add_argument("--rec-from", type=float, default=321.0, help="판정 구간 시작, 장면 분(기본 321)")
    ap.add_argument("--rec-to", type=float, default=346.0, help="판정 구간 끝, 장면 분(기본 346)")
    ap.add_argument("--attn", type=int, default=18, help="LabSat 출력 감쇠 dB(기본 18)")
    ap.add_argument("--min-cells", type=int, default=10, help="들려야 하고 위치를 잡아야 하는 셀 수(기본 10 — 1 · 3행은 12칸)")
    ap.add_argument("--tag", default="", help="기록 폴더 이름 꼬리")
    ap.add_argument("--no-extract", action="store_true", help="셀 기록을 받지 않고 끝낸다")
    a = ap.parse_args(argv)
    rows = [int(x) for x in a.rows.split(",") if x.strip()]
    out = Q.record_dir(TEST, a.tag) / f"r{a.round:02d}"
    out.mkdir(parents=True, exist_ok=True)
    say = Q.Log(out / "run.log")
    s = {"test": TEST, "round": a.round, "layout": a.layout, "rows": rows, "columns": Q.layout_columns(a.layout), "scene": Q.STATIC,
         "scene_from_min": a.from_min, "rec_scene_min": [a.rec_from, a.rec_to], "attn_db": a.attn, "started": RC.now(),
         **RC.qc_ids.conditions(run="RUN-STILL", src="SRC-LABSAT",
                                sat=f"{Q.STATIC} {a.from_min:g}분부터 틀고 {a.rec_from:g} ~ {a.rec_to:g}분 기록"
                                    + (" (위성 12개 구간 313 ~ 357분 안 — SAT-12)" if 313 <= a.rec_from and a.rec_to <= 357 else " (위성 12개 구간 313 ~ 357분 밖)"),
                                gps="GPS-STILL", att=f"ATT-{a.attn:g}" if f"ATT-{a.attn:g}" in RC.qc_ids.MODULES["att"] else f"감쇠 {a.attn:g} dB",
                                dock="DOCK-12" if rows == [1, 3] else f"독 {','.join(map(str, rows))}행")}

    def save():
        (out / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")

    say(f"── {TEST} {a.round}회차 · 배치 {a.layout} · {' · '.join(map(str, rows))}행 · 장면 {a.from_min:g}분부터 · 판정 구간 장면 {a.rec_from:g} ~ {a.rec_to:g}분 · 감쇠 {a.attn} dB")
    Q.TAP_LAYOUT = RC.tap_layout(a.layout)
    _lock = Q.hold_loop_lock()          # 회차가 끝나면(프로그램이 끝나면) 저절로 풀린다
    # 저장량 확인 — 플러그 · 장면 · 실시간 기록 전에(2026-11-23). 장면은 이 뒤에 틀어야 판정 구간까지의 시간이 받기에 먹히지 않는다
    s["storage"] = Q.storage_ready(a.layout, say)
    save()
    s["plug_off"] = Q.charge.plug_set(False, say)     # 배터리로 — 레일 운전이 끝나면 플러그가 켜져 있다(11-11 충전 중 회차 사고)
    ls = None
    dock = tested_cells(s["columns"], rows)
    # 기종 확인(2026-11-25) — 등록부 · 형식 표에 없거나 인사말이 등록부와 다른 셀은 판정 불가. 기록은 남기되 재부팅 · 위치 잡기 기다림에서 뺀다
    unj = unjudgeable_now(s)
    s["model_check"] = {str(x): w for x, w in sorted(unj.items())}
    if unj:
        say(f"판정 불가(기종 확인 필요) {len(unj)}대 — 시험은 같이 돌리고 기록은 남기되 판정 · 원격 재부팅 · 위치 잡기 기다림에서 뺀다: "
            + " · ".join(f"{x}({w})" for x, w in sorted(unj.items())))
    try:
        tap = Q.start_tap(TEST, 2, out / "tap.log")
        time.sleep(50)
        cells = Q.qc_now().get("cells") or {}
        heard = sorted(int(k) for k, x in cells.items() if x.get("age_s") is not None and x["age_s"] < 10)
        s["heard"] = heard
        s["battery"] = {int(k): x.get("battery") for k, x in cells.items() if int(k) in heard}
        say(f"들리는 셀 {len(heard)}대 · 가장 낮은 배터리 {min((b for b in s['battery'].values() if b is not None), default=None)}%")
        Q.stop_tap(tap)
        save()
        if len(heard) < a.min_cells:
            raise SystemExit(f"들리는 셀이 {len(heard)}대뿐(필요 {a.min_cells})")
        # 독 배치 셀이 다 들어오는지 — LabSat 을 틀기 전에(2026-12-01 QA 반려: 실시간 데이터가 들어오는 셀에 기준 셀 R1 ~ R4 가 섞여 독 셀 2대가 끊겨도
        # min_cells 를 넘겼다). 저장이 가득 찬 셀은 실시간 데이터가 끊겨 heard 에 없다. 판정 불가 셀은 기다리지 않으므로 묻지 않는다
        if (miss := dock_missing(dock, heard, unj)):
            s["dock_missing"] = miss
            save()
            Q.charge.plug_set(True, say)
            raise SystemExit(f"독 배치 셀 {miss} 의 실시간 데이터가 없다 — LabSat 을 틀기 전에 멈춘다. 꺼졌거나 독 밖이거나 저장이 가득 찼다. "
                             "가득 참이면 tools/qc_tests/full_cells_clear.py <주소> --targets <셀> 로 받고 비운 뒤 다시 띄운다")
        ls = Q.LabSat()
        ls.stop()
        time.sleep(2)
        t_play = ls.play(Q.STATIC, from_s=int(a.from_min * 60))
        s["t_play"] = t_play
        say(f"장면 {Q.STATIC} {a.from_min:g}분부터 재생 · {ls.status()}")
        say(f"위치 잡기는 감쇠 0 dB 에서 → {clean(ls._one('ATTN:00'))}")
        scene_at = lambda m: t_play + (m - a.from_min) * 60          # 장면 m 분이 되는 PC 시각
        Q.reboot([x for x in heard if x not in unj], say, expect=a.min_cells)     # 저장량 · 돌아온 대수 확인(2026-11-30)
        say("다시 켬")
        tap_min = (a.rec_to - a.from_min) + 15
        tap = Q.start_tap(TEST, tap_min, out / "tap.log")
        time.sleep(8)

        def restart_tap(bad, old):
            Q.stop_tap(old)
            Q.reboot(bad, say, expect=None, storage_check=False)     # 못 잡은 셀만 — 대수는 lock_dock 이 본다
            new = Q.start_tap(TEST, tap_min, out / "tap.log")
            time.sleep(8)
            return new

        wait_for = [x for x in dock if x not in unj]
        bad, tap, took = lock_dock(wait_for, tap, restart_tap, say)
        s["dock_unlocked"] = bad
        say(f"독 셀 위치 잡기 {len(wait_for) - len(bad)}/{len(wait_for)} ({took:.0f}초) · 못 잡은 셀 {bad}")
        if len(wait_for) - len(bad) < a.min_cells:
            Q.stop_tap(tap)
            raise SystemExit(f"위치를 못 잡는 독 셀이 많다 {bad} — 멈춘다")
        r = clean(ls._one(f"ATTN:{a.attn:02d}"))
        say(f"위치를 잡은 뒤 감쇠 {a.attn} dB → {r}")
        if "ERR" in r.upper():
            Q.stop_tap(tap)
            raise SystemExit("감쇠 설정 실패")
        s["attn_after_lock"] = True
        save()
        wait = scene_at(a.rec_from) - time.time()
        if wait < 0:
            Q.stop_tap(tap)
            raise SystemExit(f"위치 잡기가 늦어 장면 {a.rec_from:g}분을 {-wait:.0f}초 넘겼다 — --rec-from 을 늦춰 다시")
        say(f"장면 {a.rec_from:g}분까지 {wait:.0f}초 기다림")
        time.sleep(wait)
        t0 = time.time()
        say(f"기록 시작(장면 {a.rec_from:g}분)")
        time.sleep(max(0.0, scene_at(a.rec_to) - time.time()))
        s["window"] = {"from": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0)), "to": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time()))}
        say(f"기록 끝(장면 {a.rec_to:g}분)")
        Q.stop_tap(tap)
    finally:
        if ls is not None:
            say(f"감쇠 0 → {clean(ls._one('ATTN:00'))}")
        save()
    try:
        first_gate(s, out, say, a)
    except Exception as e:                       # 거르기가 실패해도 회차 기록과 셀 기록 받기는 잃지 않는다
        s["gate_error"] = repr(e)
        say(f"1차 거르기 실패 — {e!r}. 셀 기록은 받는다. 거르기는 이 회차 폴더로 다시 낼 수 있다")
    save()
    if not a.no_extract:
        time.sleep(5)
        ftg = Q.extract(a.layout, say)
        s["ftg"] = str(ftg)
        save()
        if "gate" in s:
            try:
                read_gate(s, out, say)
            except Exception as e:               # 대조가 실패해도 회차는 끝낸다 — gnss_static_regate.py 로 이 회차 폴더에서 다시 낼 수 있다
                s["read_error"] = repr(e)
                say(f"두 기록 대조 실패 — {e!r}. 1차 거르기는 대조 없이 남는다. tools/qc_tests/gnss_static_regate.py 로 다시 낼 수 있다")
    s["ended"] = RC.now()
    save()
    say(f"── {TEST} {a.round}회차 끝 · 셀 기록 {s.get('ftg') or '받지 않음'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
