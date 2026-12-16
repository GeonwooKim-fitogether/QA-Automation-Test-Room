#!/usr/bin/env python3
"""승인 지연 시 먼저 알림. 원장 v2.6.

개발 브랜치 묶음이 끝났는데 승인이 늦으면 기다리지 않고 「지금 승인해 주세요」를
먼저 낸다. 묶음은 한 단계가 끝났거나(stage) 시험이 한 번 깨끗이 통과했을 때
(test-pass) 끝난다. 시간으로 끊는 값은 받지 않는다.

알림을 낸 줄은 대기 파일에 적고, 승인될 때까지 한 시간이 지나면 다시 알린다.
대기 파일 줄은 기존과 같다.

    - [업무] 할 일 | 추천 | MM/DD HH:MM | 상태

머리 줄은 `#` 으로 시작한다. 시각은 한국 시간(Asia/Seoul)이다.
다시 알린 시각은 상태 칸 끝에 ` · 마지막 알림 MM/DD HH:MM` 으로 붙인다.
그 꼬리가 없는 옛 줄은 올린 시각을 마지막 알림으로 본다.

    python3 .claude/workflows/approval_nudge.py batch-done --work 업무 --item 할일 --kind stage
    python3 .claude/workflows/approval_nudge.py due
    python3 .claude/workflows/approval_nudge.py approve --item 할일

대기 파일은 `--file`, 없으면 환경 변수 `APPROVAL_NUDGE_FILE`, 그것도 없으면
현재 폴더의 `건우님-대기.md` 이다. `--now` 는 ISO 시각이고, 시간대가 없으면 한국 시간이다.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
ENV_FILE = "APPROVAL_NUDGE_FILE"
VALID_KINDS = {"stage", "test-pass"}
NUDGE_PREFIX = "「지금 승인해 주세요」"
# ponytail: 올린 시각에 해가 없다. 지금보다 하루 넘게 앞이면 작년으로 본다.
# 한 시간 알림에는 충분하고, 해를 칸에 넣으면 기존 줄과 어긋난다.
MARK_RE = re.compile(r" · 마지막 알림 (\d{1,2}/\d{1,2} \d{1,2}:\d{2})\s*$")
STAMP_RE = re.compile(r"(\d{1,2})/(\d{1,2}) (\d{1,2}):(\d{2})")
HEAD_RE = re.compile(r"\[([^\]]*)\] (.*)\Z")


class Item:
    def __init__(self, index: int, work: str, item: str, recommend: str, stamp: str, status: str):
        self.index = index
        self.work = work
        self.item = item
        self.recommend = recommend
        self.stamp = stamp
        self.status = status

    def base(self) -> str:
        mark = MARK_RE.search(self.status)
        raw = self.status[: mark.start()] if mark else self.status
        return raw.rstrip()

    def waiting(self) -> bool:
        return self.base().startswith("대기")

    def done(self) -> bool:
        return self.base().startswith("끝")


def parse_line(line: str) -> Item | None:
    if not line.startswith("- "):
        return None
    parts = line[2:].split(" | ")
    if len(parts) < 4:
        return None
    head, recommend, stamp = parts[0], parts[1], parts[2]
    status = " | ".join(parts[3:])
    found = HEAD_RE.fullmatch(head)
    if not found or not STAMP_RE.fullmatch(stamp.strip()):
        return None
    return Item(-1, found.group(1), found.group(2), recommend, stamp.strip(), status)


def parse_items(lines: list[str]) -> list[Item]:
    items = []
    for index, line in enumerate(lines):
        item = parse_line(line)
        if item is None:
            continue
        item.index = index
        items.append(item)
    return items


def render(work: str, item: str, recommend: str, stamp: str, status: str) -> str:
    return f"- [{work}] {item} | {recommend} | {stamp} | {status}"


def nudge_message(work: str, item: str) -> str:
    return f"{NUDGE_PREFIX} [{work}] {item}"


def fmt(moment: datetime) -> str:
    return moment.strftime("%m/%d %H:%M")


def parse_now(value: str | None) -> datetime:
    if not value:
        return datetime.now(KST)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("시각을 읽지 못했습니다.") from exc
    if moment.tzinfo is None:
        return moment.replace(tzinfo=KST)
    return moment.astimezone(KST)


def parse_stamp(stamp: str, now: datetime) -> datetime | None:
    found = STAMP_RE.fullmatch(stamp.strip())
    if not found:
        return None
    month, day, hour, minute = (int(part) for part in found.groups())
    try:
        moment = datetime(now.year, month, day, hour, minute, tzinfo=KST)
    except ValueError:
        return None
    if moment - now > timedelta(days=1):
        try:
            moment = moment.replace(year=now.year - 1)
        except ValueError:
            return None
    return moment


def last_nudge(item: Item, now: datetime) -> datetime | None:
    mark = MARK_RE.search(item.status)
    stamp = mark.group(1) if mark else item.stamp
    return parse_stamp(stamp, now)


def with_mark(status: str, stamp: str) -> str:
    base = Item(0, "", "", "", "", status).base() or "대기"
    return f"{base} · 마지막 알림 {stamp}"


def resolve_path(file_arg: str | None) -> Path:
    if file_arg:
        return Path(file_arg)
    env = os.environ.get(ENV_FILE)
    if env:
        return Path(env)
    return Path("건우님-대기.md")


def read_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8").splitlines()


def write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(lines)
    if lines:
        body += "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, path)


def same_item(item: Item, name: str) -> bool:
    return item.item.strip() == name


def cmd_batch_done(args) -> int:
    kind = args.kind.strip()
    if kind not in VALID_KINDS:
        print("묶음은 stage 또는 test-pass 만 받습니다. 시간 기준은 받지 않습니다.", file=sys.stderr)
        return 1
    work = args.work.strip()
    name = args.item.strip()
    if not work or not name or "|" in work or "|" in name:
        print("업무와 할 일을 확인해 주세요.", file=sys.stderr)
        return 1
    now = parse_now(args.now)
    path = resolve_path(args.file)
    lines = read_lines(path)
    items = parse_items(lines)
    waiting = [item for item in items if same_item(item, name) and item.waiting()]
    done = [item for item in items if same_item(item, name) and item.done()]
    if not waiting and done:
        return 0
    stamp = fmt(now)
    if waiting:
        current = waiting[0]
        lines[current.index] = render(
            current.work, current.item, current.recommend, current.stamp, with_mark(current.status, stamp)
        )
    else:
        recommend = (args.recommend or "").strip() or "승인"
        if not lines:
            lines = ["# 건우님 대기"]
        lines.append(render(work, name, recommend, stamp, "대기"))
    write_lines(path, lines)
    print(nudge_message(work, name))
    return 0


def cmd_due(args) -> int:
    now = parse_now(args.now)
    path = resolve_path(args.file)
    lines = read_lines(path)
    messages = []
    changed = False
    for item in parse_items(lines):
        if not item.waiting():
            continue
        last = last_nudge(item, now)
        if last is None or now - last < timedelta(minutes=60):
            continue
        messages.append(nudge_message(item.work, item.item))
        lines[item.index] = render(
            item.work, item.item, item.recommend, item.stamp, with_mark(item.status, fmt(now))
        )
        changed = True
    if changed:
        write_lines(path, lines)
    if messages:
        print("\n".join(messages))
    return 0


def cmd_approve(args) -> int:
    name = args.item.strip()
    if not name:
        print("할 일을 확인해 주세요.", file=sys.stderr)
        return 1
    now = parse_now(args.now)
    path = resolve_path(args.file)
    lines = read_lines(path)
    items = [item for item in parse_items(lines) if same_item(item, name)]
    if not items:
        print("대기 줄이 없습니다.", file=sys.stderr)
        return 1
    open_items = [item for item in items if not item.done()]
    if not open_items:
        return 0
    done_status = f"끝({fmt(now)} 승인)"
    for item in open_items:
        lines[item.index] = render(item.work, item.item, item.recommend, item.stamp, done_status)
    write_lines(path, lines)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="approval_nudge", description="승인 지연 시 먼저 알림")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_common(command: argparse.ArgumentParser) -> None:
        command.add_argument("--file", help="대기 파일. 없으면 APPROVAL_NUDGE_FILE, 그것도 없으면 ./건우님-대기.md")
        command.add_argument("--now", help="기준 시각(ISO). 시간대가 없으면 한국 시간")

    batch = sub.add_parser("batch-done", help="묶음이 끝나면 알리고 대기 줄을 남긴다")
    batch.add_argument("--work", required=True)
    batch.add_argument("--item", required=True)
    batch.add_argument("--kind", required=True, help="stage 또는 test-pass")
    batch.add_argument("--recommend", default="")
    add_common(batch)

    due = sub.add_parser("due", help="한 시간이 지난 대기 줄을 다시 알린다")
    add_common(due)

    approve = sub.add_parser("approve", help="할 일을 승인으로 표시해 다시 알리지 않는다")
    approve.add_argument("--item", required=True)
    add_common(approve)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "batch-done":
            return cmd_batch_done(args)
        if args.cmd == "due":
            return cmd_due(args)
        if args.cmd == "approve":
            return cmd_approve(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
