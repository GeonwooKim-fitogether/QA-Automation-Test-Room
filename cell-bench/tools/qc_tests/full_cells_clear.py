"""가득 찬 셀 비우기 — 실시간 데이터가 끊긴 셀을 주소로 깨워 기록을 받고, 셀이 맞을 때만 같은 TCP 접속에서 지운다(0x13).

셀 저장이 차면 실시간 데이터(0x09)가 끊겨 cells.py 처럼 '라이브로 주소 ↔ 셀 번호를 확인한 뒤 깨우는' 길이 막힌다. 그래도 주소로 깨우면
TCP 로 붙어 온다(2026-11-24 · 11-30 실측). 이 도구는 그 길을 저장소 도구로 둔다 — 2026-11-24 · 11-30 총괄 임시 스크립트
full_cells_by_ip.py(받고 지움) · delete_full_by_ip.py(받지 않고 지움)를 합쳤다.

셀 확인(지우기 전에 꼭): 접속 인사말(46바이트, protocol.parse_hello)의 셀 번호 → 받은 파일 속 기기 이름(CLBY4B-<번호>, 체크섬 맞는 프레임만).
  · 받는 모드(기본): 끝 표지 · 오류 블록 0 · 받은 바이트 ≥ 상태 크기 · 파일 속 기기 이름이 한 가지 · 인사말 번호가 있으면 그것과 같음 · 대상 목록 안
    — 모두 맞을 때만 지운다(cells.extract_problem 과 같은 조건).
  · 받지 않는 모드(--no-extract): 인사말 셀 번호가 대상 목록 안일 때만 지운다. 기록이 사라지므로 사용자 승인 문구(--approved)를 꼭 적고 결과에 남긴다.
남기는 것: 주소마다 인사말 원본(hex)과 받은 바이트 수 · 상태 크기 · 받은 파일 · 지우기 응답 · 그 뒤 실시간 복귀를, 한 주소가 끝날 때마다
<out>/result.json 에 바로 쓴다 — 중간에 멈춰도 원본이 남는다(11-30 19:08 실행은 끝에 한 번만 써 인사말 원본이 남지 않았다).
실시간 포트(60222)를 쓰므로 실시간 기록(live_tap)이나 실행기가 돌면 열지 못하고 멈춘다. 장비(레일 · LabSat)는 건드리지 않는다.

쓰기:
  python -X utf8 cell-bench/tools/qc_tests/full_cells_clear.py 192.168.1.113 192.168.1.149 --targets 10679,10681
  python -X utf8 cell-bench/tools/qc_tests/full_cells_clear.py 192.168.1.113 --targets 10679 --no-extract --approved "사용자 11-30 '지워도 돼'"
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cellbench import protocol as P  # noqa: E402

PC, PORT, WAKE = "192.168.1.100", 60222, 9999
NAME = re.compile(rb"CLB[XY][0-9A-Z]*-(\d{1,6})")
LOG_FRAME = b"FITO\x07"
LOCK = threading.Lock()


def say(m: str) -> None:
    with LOCK:
        print(time.strftime("%H:%M:%S"), m, flush=True)


def names_in(data: bytes) -> collections.Counter:
    """체크섬(XOR)이 맞는 로그 프레임 안의 기기 이름만 센다 — 센서 자료 속 우연한 글자는 세지 않는다."""
    c = collections.Counter()
    for m in NAME.finditer(data):
        i = data.rfind(LOG_FRAME, max(0, m.start() - 40), m.start())
        if i < 0 or i + 6 > len(data):
            continue
        p1 = i + 6 + data[i + 5]
        if p1 >= len(data) or m.end() > p1:
            continue
        x = 0
        for b in data[i + 4:p1]:
            x ^= b
        if x == data[p1]:
            c[int(m.group(1))] += 1
    return c


def recv_until(conn, sec: float, done) -> bytes:
    conn.settimeout(0.5)
    buf, t = b"", time.time()
    while time.time() - t < sec:
        try:
            x = conn.recv(65536)
            if not x:
                break
            buf += x
            if done(buf):
                break
        except socket.timeout:
            pass
    return buf


def delete_ok(r: dict, targets: set[int], extract: bool) -> tuple[int | None, str | None]:
    """(지울 셀 번호, 안 지우는 이유). 이유가 None 이면 지운다 — 판단만 하고 셀에는 닿지 않는다(시험이 이 함수를 본다)."""
    hs = (r.get("hello") or {}).get("serial")
    if not extract:
        if hs is None:
            return None, "인사말에서 셀 번호를 못 읽음 — 받지 않는 모드는 인사말 번호로만 지운다"
        return (hs, None) if hs in targets else (hs, f"셀 {hs} 은 대상이 아님")
    why = (r.get("error") or (None if r.get("ended") else "끝 표지 없음") or (f"오류 블록 {r['bad']}" if r.get("bad") else None)
           or (f"받은 크기 모자람 {r.get('got')} < {r.get('size')}" if (r.get("got") or 0) < (r.get("size") or 0) else None))
    names = r.get("names") or {}
    fs = int(next(iter(names))) if len(names) == 1 else None
    serial = hs if hs is not None else fs
    if why:
        return serial, why
    if len(names) != 1:
        return serial, f"파일 속 기기 이름이 한 가지가 아님 {names}"
    if hs is not None and hs != fs:
        return serial, f"인사말 셀 {hs} 과 파일 속 셀 {fs} 이 다름"
    return (serial, None) if serial in targets else (serial, f"셀 {serial} 은 대상이 아님")


class Book:
    """결과 장부 — 주소 하나가 끝날 때마다 result.json 에 바로 쓴다."""
    def __init__(self, out: Path, meta: dict):
        self.out, self.meta, self.res = out, meta, {}

    def put(self, ip: str, r: dict) -> None:
        with LOCK:
            self.res[ip] = r
            (self.out / "result.json").write_text(json.dumps({**self.meta, "cells": self.res}, ensure_ascii=False, indent=1,
                                                             default=str), encoding="utf-8")


def serve(conn, ip: str, a, book: Book) -> None:
    r: dict = {"ip": ip}
    try:
        raw = recv_until(conn, 6, lambda b: len(b) >= P.HELLO_LEN)
        r["hello_len"], r["hello_hex"] = len(raw), raw[:64].hex()
        r["hello"] = P.parse_hello(raw) or {}
        if not r["hello"]:
            r["hello_problem"] = ("6초 안에 인사말이 안 옴" if not raw else f"{len(raw)}바이트가 인사말 형식(FITO 10 27 · 체크섬)에 안 맞음")
        conn.sendall(P.frame(P.MSG_STATUS))
        st = P.parse_status(recv_until(conn, 6, lambda b: len(b) >= P.STATUS_LEN))
        if not st:
            r["error"] = "상태 응답 없음"
            return
        r["battery"], r["size"] = st.battery, st.size
        say(f"[{ip}] 인사말 {r['hello'] or r['hello_problem']} · 배터리 {st.battery}% · 저장 {st.size / 1048576:.1f} MB")
        if a.extract and st.size > 0:
            path = a.out / f"ftg_ip{ip.split('.')[-1]}_{time.strftime('%Y%m%d_%H%M%S')}.bin"
            conn.sendall(P.upload_frame(0))
            conn.settimeout(30)
            buf, expect, got, bad, ended, last = bytearray(), 0, 0, 0, False, time.time()
            with open(path, "wb") as fo:
                while True:
                    try:
                        x = conn.recv(262144)
                    except socket.timeout:
                        r["error"] = "30초 무응답"
                        break
                    if not x:
                        r["error"] = "연결 끊김"
                        break
                    buf += x
                    while len(buf) >= P.BLOCK_LEN and buf[:len(P.MARK)] != P.MARK:
                        pos, data, ok = P.check_block(bytes(buf[:P.BLOCK_LEN]), expect)
                        del buf[:P.BLOCK_LEN]
                        bad += 0 if ok else 1
                        expect = pos + P.BLOCK_DATA
                        fo.write(data)
                        got += P.BLOCK_DATA
                    if P.MARK in buf:
                        ended = True
                        break
                    if time.time() - last > 60:
                        last = time.time()
                        say(f"[{ip}] 받는 중 {got / 1048576:.0f}/{st.size / 1048576:.0f} MB")
            r.update(file=str(path), got=got, bad=bad, ended=ended, names={str(k): v for k, v in names_in(path.read_bytes()).items()})
        serial, why = delete_ok(r, a.targets, a.extract)
        r["serial"] = serial
        if why:
            r["delete"] = f"안 지움 — {why}"
            say(f"[{ip}] {r['delete']}")
            return
        conn.sendall(P.frame(P.MSG_DELETE))
        t = time.time()
        ack = recv_until(conn, 20, lambda b: len(b) >= 6)
        r["deleted"] = len(ack) >= 6 and ack[4] == P.MSG_DELETE
        r["delete"] = ("지움" if r["deleted"] else f"응답 없음 {ack[:16].hex() or '없음'}") + f" · {time.time() - t:.1f}초"
        say(f"[{ip}] 셀 {serial} 지우기 → {r['delete']}")
    except OSError as e:
        r["error"] = f"소켓 오류 {e}"
    finally:
        try:
            conn.sendall(P.frame(P.MSG_RESET_NORMAL))
            conn.settimeout(3)
            conn.recv(64)
        except OSError:
            pass
        conn.close()
        r["reset_t"] = time.time()
        book.put(ip, r)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="가득 찬 셀을 주소로 깨워 받고, 셀이 맞을 때만 지운다")
    ap.add_argument("ips", nargs="+")
    ap.add_argument("--targets", required=True, help="지울 수 있는 셀 번호(쉼표) — 기본값 없음")
    ap.add_argument("--no-extract", dest="extract", action="store_false", help="받지 않고 지운다(기록이 사라진다 — --approved 필수)")
    ap.add_argument("--approved", help="받지 않고 지우는 사용자 승인 문구(결과에 남긴다)")
    ap.add_argument("--watch", type=float, default=120, help="지운 뒤 실시간 복귀를 볼 초(기본 120)")
    ap.add_argument("--out", help="결과 폴더(기본 cell-bench/data/ftg_full_<시각>)")
    a = ap.parse_args(argv)
    a.targets = {int(x) for x in a.targets.split(",") if x.strip()}
    if not a.extract and not a.approved:
        raise SystemExit("--no-extract 는 기록을 받지 않고 지운다 — 사용자 승인 문구를 --approved 로 적는다")
    a.out = Path(a.out) if a.out else ROOT / "data" / ("ftg_full_" + time.strftime("%Y%m%d-%H%M%S"))
    a.out.mkdir(parents=True, exist_ok=True)
    book = Book(a.out, {"mode": "받고 지움" if a.extract else "받지 않고 지움", "approved": a.approved,
                        "targets": sorted(a.targets), "ips": a.ips, "started": time.strftime("%Y-%m-%d %H:%M:%S")})
    live: dict[str, tuple[int, float]] = {}
    try:
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind((PC, PORT))
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((PC, PORT))
    except OSError as e:
        raise SystemExit(f"실시간 포트 {PORT} 를 열지 못함 — 실시간 기록(live_tap)이나 실행기가 도는지 본다 ({e})")
    stop = threading.Event()

    def listen() -> None:
        udp.settimeout(0.5)
        while not stop.is_set():
            try:
                d, ad = udp.recvfrom(4096)
            except (socket.timeout, OSError):
                continue
            lv = P.parse_live(d)
            if lv:
                live[ad[0]] = (lv.serial, time.time())
    threading.Thread(target=listen, daemon=True).start()
    srv.listen(len(a.ips) + 2)
    srv.settimeout(25)
    snd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    snd.bind((PC, 0))
    for ip in a.ips:
        snd.sendto(P.wake_frame(), (ip, WAKE))
    snd.close()
    say(f"깨우기 보냄 {a.ips} · 대상 {sorted(a.targets)} · {'받고 지움' if a.extract else '받지 않고 지움 — ' + a.approved}")
    threads, pending = [], set(a.ips)
    while pending:
        try:
            conn, addr = srv.accept()
        except socket.timeout:
            break
        if addr[0] not in pending:
            say(f"모르는 접속 {addr[0]} — 아무것도 묻지 않고 측정으로 돌려보낸다")
            try:
                conn.settimeout(6)
                conn.recv(64)
                conn.sendall(P.frame(P.MSG_RESET_NORMAL))
            except OSError:
                pass
            conn.close()
            continue
        pending.discard(addr[0])
        th = threading.Thread(target=serve, args=(conn, addr[0], a, book), daemon=True)
        th.start()
        threads.append(th)
    srv.close()
    for ip in sorted(pending):
        book.put(ip, {"ip": ip, "error": "25초 안에 TCP 접속 없음"})
        say(f"[{ip}] 25초 안에 접속 없음")
    for th in threads:
        th.join()
    say(f"실시간 복귀를 {a.watch:.0f}초 본다")
    time.sleep(a.watch)
    stop.set()
    udp.close()
    for ip, r in list(book.res.items()):
        lv = live.get(ip)
        book.put(ip, {**r, "live_after": None if not lv else {"serial": lv[0], "ago_s": round(time.time() - lv[1])}})
        say(f"  {ip}: 셀 {r.get('serial')} · {(r.get('size') or 0) / 1048576:.1f} MB · {r.get('delete') or r.get('error')} · 뒤 실시간 {book.res[ip]['live_after']}")
    say(f"결과 {a.out / 'result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
