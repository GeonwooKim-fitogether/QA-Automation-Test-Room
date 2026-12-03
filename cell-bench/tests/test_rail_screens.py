"""동적 벤치 시험 화면 — 결과판 첫 화면에서 클릭만으로 ① 목록 · ② 세트 한 장 · 셀 서랍 · ③ 회차 결과에 닿는지(진입점),
세트 결정(합격 · 불합격 · 재시험)이 서버 파일에 남는지, 클라우드판이 표 rail_run 에서 읽는지, 그리고 화면 어댑터가 v1 · v4 판정 파일을 qc-protocol-v4.md
7-2 · 7-6 대로 옮기는지 본다. 목록은 시험 기록이 아니라 세트(셀 구성이 같은 기록 묶음) 한 줄씩이고, 세트로 묶지 못한 기록(읽지
못함 · 모르는 판 · 형식 오류)은 그 아래 따로 싣는다.

브라우저 검사는 헤드리스 Chrome 을 한 번만 띄운다(test_board_trend_set 과 같은 --dump-dom 방식). 클릭은 시험 서버가 내보내는
시험 페이지(/__e2e.html)가 같은 출처의 iframe 안 결과판을 눌러 가며 하고, 본 것을 JSON 으로 남긴다 — 새 의존성 없이 진입점에서
출발하는 흐름을 그대로 밟는다. 실시간 화면은 시험 서버가 /__mode 로 qc_now 응답을 바꿔 가며(정상 · 갱신 멈춤 · NaN · 끊김)
상태 표시와 기록 유지를 본다. Chrome/Edge 가 없으면 그 검사만 건너뛰고, 소스 검사(아래쪽)는 늘 돈다.
"""
import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pytest

import serve_board as sb
from cellbench.control import PinGuard

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).resolve().parent / "fixtures" / "rail"
SRC = (ROOT / "board" / "index.html").read_text(encoding="utf-8")
LIVE = (ROOT / "board" / "rail-live.html").read_text(encoding="utf-8")
CHROMES = [shutil.which("chrome"), shutil.which("msedge"),
           r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
CHROME = next((c for c in CHROMES if c and Path(c).exists()), None)

V1 = "protocol_20261029-155408.json"         # 실제 v1 시험(한글 키 verdict.판정)
SIM = "protocol_20261029-172000.json"        # v4 시뮬레이터 A · C, sog_band 등급 경계 4개
VOID = "protocol_20261029-193000.json"       # v4 장비 무효
V5 = "protocol_20261029-210000.json"         # 결과판이 모르는 판
FAC = "protocol_20261030-090000.json"        # v4 공장, sog_band 등급 경계 없음, gate_* 갈래 보류
REP = "protocol_20261030-140000.json"        # v4 중계기, gps_rx 정보용
BROKEN = "protocol_20261028-000000.json"     # 이 검사가 만드는 깨진 파일 — 서버가 읽지 못함(목록에 '읽지 못함')
NAN = "protocol_20261028-120000.json"        # 이 검사가 만드는 NaN 이 든 파일 — 서버는 넘기지만 브라우저가 JSON 으로 읽지 못함
FMT_ERR = "파일 형식 오류 · 쓰는 프로그램 확인"
# 화면에 두지 않는 글 — 설명문 · 질문형 제목 · 번호 이야기 단계(승인 시안 2026-11-04 의 문장 금지 원칙, 시안 tool/scan.sh 와 같은 목록)
RENDER_BAN = (r"이 화면이 답하는 질문", r"어디서 틀렸나", r"왜 틀렸나", r"결론", r"읽는 법", r"세는 법", r"하는 법", r"질문",
              r"(^|\n)\s*[1-4]\s*(결론|어디서|왜|결정)", r"—", r"(?<!dB-)Hz", r"셀 코드", r"잰다|재는|재서")


def _load(path):
    spec = importlib.util.spec_from_file_location(Path(path).stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


demo = _load(ROOT / "board" / "demo_qc_now.py")


def rail_block() -> str:
    m = re.search(r"// <rail-adapt>.*?// </rail-adapt>", SRC, re.S)
    assert m, "<rail-adapt> 블록이 없다"
    return m.group(0)


# 시험 페이지 — ① 클라우드판(/cloud/#rail)에 레일 메뉴가 없는지 ② 첫 화면(/)에서 클릭으로 목록 → 결과 ③ 어댑터 규칙.
# 결과는 <pre id=o> 에 @@JSON@@ 으로 남긴다. 기다림은 setTimeout 이라 --virtual-time-budget 으로 빨리 감긴다
HARNESS = """<!doctype html><meta charset="utf-8"><pre id="o"></pre><div id="box"></div>
<script>
const out={}, sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,ms=30000){const t0=Date.now();while(Date.now()-t0<ms){try{const v=fn();if(v)return v;}catch(e){}await sleep(100);}return null;}
function frame(src){const f=document.createElement('iframe');f.style.cssText='width:1440px;height:900px';f.src=src;document.getElementById('box').appendChild(f);
  return new Promise(r=>f.onload=()=>r(f));}
const ST=d=>[...d.querySelectorAll('#railV .stats .stat')].map(x=>[x.querySelector('.l').textContent.trim(),x.querySelector('.n').textContent.trim(),x.querySelector('.foot').textContent.trim()]);
const TX=d=>(d.getElementById('railV')||{}).innerText+'\\n'+((d.getElementById('rqHelp')||{}).innerText||'');
const RAIL=(function(){ /*BLOCK*/
  return {adaptRun,listModel,verOf};})();
(async()=>{
 try{
  // ① 클라우드판 — 제어 PC2 가 올린 표 rail_run(시험 서버의 가짜 /rest/v1)에서 목록을 읽고, 세트 한 장에서 회차 번호를 누르면 회차 결과를 그린다
  const cf=await frame('/cloud/#rail');const cd=()=>cf.contentDocument;
  await until(()=>cd().querySelector('#railV tr[data-set="세트 1"]')&&cd().querySelector('#loose tr[data-run]')&&cd().getElementById('rqLive'));
  out.cloud={railNav:!!cd().querySelector('#nav button[data-v="rail"]'),perfNav:!!cd().querySelector('#nav button[data-v="perf"]'),
    navN:cd().querySelectorAll('#nav button').length,h1:cd().querySelector('#view h1').textContent,hash:cf.contentWindow.location.hash,liveHidden:cd().getElementById('railLive').hidden,
    sets:[...cd().querySelectorAll('#railV tr[data-set]')].map(r=>r.dataset.set),loose:[...cd().querySelectorAll('#loose tr[data-run]')].map(r=>r.dataset.run),
    sub:cd().getElementById('rqSrc').textContent,rqLive:!!cd().getElementById('rqLive')};
  cd().querySelector('#railV tr[data-set="세트 1"]').click();
  (await until(()=>cd().querySelector('#cs .vc button[data-run="__SIM__"]'))).click();
  await until(()=>cd().querySelectorAll('#rDock .cell').length===24&&cd().querySelectorAll('#rCk tbody tr').length===24);
  out.cloudRun={hash:cf.contentWindow.location.hash,tiles:cd().querySelectorAll('#rDock .cell').length,rows:cd().querySelectorAll('#rCk tbody tr').length,
    stats:ST(cd()),liveHidden:cd().getElementById('railLive').hidden};
  cd().getElementById('railLive').click();
  const cfl=()=>{const fr=cd().getElementById('railLiveF');return fr&&fr.contentDocument;};
  await until(()=>{const x=cfl();const t=x&&x.getElementById('topLz');return t&&t.textContent.includes('시험 중');});
  out.cloudLive={hash:cf.contentWindow.location.hash,crumb:cd().getElementById('crumb').textContent,src:cd().getElementById('railLiveF').getAttribute('src'),
    top:cfl().getElementById('topLz').textContent,embed:cfl().documentElement.classList.contains('embed'),
    toBoard:getComputedStyle(cfl().getElementById('toBoard')).display,btnHidden:cd().getElementById('railLive').hidden};
  cf.remove();
  localStorage.clear();   // 두 결과판이 이 시험 서버에서는 같은 출처라 '마지막 화면' 기억을 나눠 쓴다 — 실제로는 출처가 달라 나누지 않는다
  // ② 제어 PC 결과판 — 첫 화면에서 출발. 첫 화면 → 내비 '동적 벤치 시험' → 세트 줄 → 세트 한 장 → 셀 서랍 → 회차 번호 → 회차 결과
  const f=await frame('/');const d=()=>f.contentDocument;
  const nav=await until(()=>d().querySelector('#nav button[data-v="rail"]'));
  await until(()=>d().querySelector('#view h1'));
  out.first={h1:d().querySelector('#view h1').textContent,liveHidden:d().getElementById('railLive').hidden};
  nav.click();
  await until(()=>d().querySelector('#railV tr[data-set="세트 1"]')&&d().querySelector('#loose tr[data-run="__NAN__"]')&&d().querySelector('#loose tr[data-run="__BROKEN__"]'));
  const a=d().getElementById('railLive'), row1=()=>d().querySelector('#railV tr[data-set="세트 1"]');
  out.list={hash:f.contentWindow.location.hash,sets:[...d().querySelectorAll('#railV tr[data-set]')].map(r=>r.dataset.set),
    loose:[...d().querySelectorAll('#loose tr[data-run]')].map(r=>r.dataset.run),
    navCurrent:(d().querySelector('#nav button[aria-current="page"]')||{}).dataset.v,
    unsup:(d().querySelector('#loose tr[data-run="__V5__"]')||{}).textContent||'',
    broken:{ver:d().querySelector('#loose tr[data-run="__BROKEN__"] td:nth-child(2)').textContent,text:d().querySelector('#loose tr[data-run="__BROKEN__"]').textContent},
    live:{hidden:a.hidden,href:a.getAttribute('href'),target:a.target,rel:a.getAttribute('rel')},sub:d().getElementById('rqSrc').textContent,
    dec:row1().querySelector('.dec').textContent,rqLive:!!d().getElementById('rqLive'),stats:ST(d()),text:TX(d())};
  // 세트 한 장 — 세트 줄을 누른다. 단계 표시 · 지표 카드 · 불량 파레토도 · 층별 체크시트 · 히스토그램 · QC 판정
  row1().click();
  await until(()=>d().querySelectorAll('#cs button.rl').length===24&&d().getElementById('qcSave')&&d().querySelector('#par svg')&&d().querySelector('#hist svg'));
  const stp=()=>[...d().querySelectorAll('#stp li')].map(li=>li.className);
  out.set={hash:f.contentWindow.location.hash,h1:d().querySelector('#view h1').textContent,cells:d().querySelectorAll('#cs button.rl').length,
    steps:[...d().querySelectorAll('#stp li .t')].map(x=>x.textContent),stp:stp(),badge:d().getElementById('setBadge').textContent,stats:ST(d()),
    cards:[...d().querySelectorAll('#railV .card-h h2')].map(x=>x.textContent),par:d().querySelectorAll('#par svg .bbad').length,hist:d().querySelectorAll('#hist svg').length,
    decs:[...d().querySelectorAll('#qcBody [data-dec]')].map(b=>b.textContent),qc:d().getElementById('qcBody').textContent,crumb:d().getElementById('crumb').textContent,text:TX(d())};
  // 셀 서랍 — 층별 체크시트의 셀 줄(둘째 줄)을 누른다. 화면은 떠나지 않는다
  const rows=[...d().querySelectorAll('#cs button.rl[data-cell]')], ser=rows[1].dataset.cell, ser2=rows[2].dataset.cell;
  rows[1].click();
  await until(()=>(d().querySelector('#insp .ih b')||{}).textContent==='셀 '+ser&&d().querySelector('#insp svg'));
  out.drawer={ser,hash:f.contentWindow.location.hash,title:d().querySelector('#insp .ih b').textContent,charts:d().querySelectorAll('#insp svg').length,
    open:d().getElementById('insp').classList.contains('open'),sel:d().querySelector(`#cs button.rl[data-cell="${ser}"]`).getAttribute('aria-selected'),text:TX(d())};
  d().getElementById('inspX').click();
  out.drawer.closed=!d().querySelector('#insp.open');
  // 옛 셀 상세 주소 — 세트 한 장 + 그 셀 서랍으로 이어진다
  f.contentWindow.location.hash='#rail/cell/1/'+ser2;
  await until(()=>(d().querySelector('#insp.open .ih b')||{}).textContent==='셀 '+ser2&&d().querySelectorAll('#cs button.rl').length===24);
  out.oldCell={ser:ser2,hash:f.contentWindow.location.hash,h1:d().querySelector('#view h1').textContent,title:d().querySelector('#insp .ih b').textContent};
  d().getElementById('inspX').click();
  // QC 판정 저장 — 재시험 · 첫 불합격 셀은 칸 바꿔 재시험 → 서버의 rail_disposition.json. 고르면 단계 표시 · 알약이 바뀌고, 저장하면 잠긴다
  d().querySelector('[data-dec="retest"]').click();
  const sel=d().querySelector('select[data-act]');sel.value='retest';sel.dispatchEvent(new Event('change'));
  const pre={stp:stp(),badge:d().getElementById('setBadge').textContent,act:d().querySelector('#stp li:nth-child(6) .s').textContent};
  d().getElementById('qcSave').click();
  await until(()=>d().getElementById('qcEdit'));
  const disp=await (await fetch('/api/rail/dispositions')).json();
  out.qc={pre,stamp:d().querySelector('#railV .qstamp').textContent,keys:Object.keys(disp).map(k=>k.split(',').length),rec:Object.values(disp)[0]||null,act:sel.dataset.act,
    locked:[...d().querySelectorAll('#qcBody [data-dec],#qcBody select')].every(x=>x.disabled),stp:stp()};
  d().querySelector('#crumb button[data-v="rail"]').click();
  await until(()=>row1()&&row1().querySelector('.dec').textContent==='재시험');
  out.qc.row=row1().textContent;out.qc.dec=row1().querySelector('.dec').textContent;
  // 회차 결과 — 세트 한 장의 층별 체크시트에서 회차 번호를 누른다
  row1().click();
  (await until(()=>d().querySelector('#cs .vc button[data-run="__SIM__"]'))).click();
  await until(()=>d().querySelectorAll('#rDock .cell').length===24&&d().querySelectorAll('#rCk tbody tr').length===24);
  out.run={hash:f.contentWindow.location.hash,h1:d().querySelector('#view h1').textContent,tiles:d().querySelectorAll('#rDock .cell').length,
    rows:d().querySelectorAll('#rCk tbody tr').length,bad:d().querySelectorAll('#rDock .cell.s-bad').length,stats:ST(d()),
    critNull:/\\bnull\\b/.test(d().querySelector('#rCk thead').textContent),crumb:d().getElementById('crumb').textContent,
    liveHidden:d().getElementById('railLive').hidden,text:TX(d())};
  // 위치 표시(crumb)로 목록에 돌아간다
  d().querySelector('#crumb button[data-v="rail"]').click();
  await until(()=>row1());
  out.back=f.contentWindow.location.hash;
  d().getElementById('railLive').click();
  await until(()=>{const fr=d().getElementById('railLiveF');return fr&&fr.contentDocument&&fr.contentDocument.getElementById('topLz');});
  out.localLive={hash:f.contentWindow.location.hash,src:d().getElementById('railLiveF').getAttribute('src'),
    embed:d().getElementById('railLiveF').contentDocument.documentElement.classList.contains('embed')};
  d().querySelector('#crumb button[data-v="rail"]').click();
  await until(()=>row1());
  // NaN 이 든 판정 파일 — 서버 응답 없음이 아니라 파일 형식 오류로 짚는다
  d().querySelector('#loose tr[data-run="__NAN__"]').click();
  await until(()=>(d().querySelector('#railV .nofig[role="alert"]')||{}).textContent);
  out.nanRun=d().querySelector('#railV .nofig[role="alert"]').textContent;
  f.remove();
  const lv=await fetch('/rail-live');out.livePage={status:lv.status,title:/동적 벤치 시험 · 실시간/.test(await lv.text())};
  // ④ 실시간 화면 — 시험 서버가 qc_now 응답을 바꾼다: 정상 → 갱신 멈춤 → NaN → 끊김 → 정상
  const top=()=>ld().getElementById('topLz').textContent, lvEl=()=>ld().getElementById('lv');
  const snap=()=>({top:top(),frozen:lvEl().classList.contains('frozen'),svg:!!ld().querySelector('#recWrap svg'),paths:ld().querySelectorAll('#recWrap svg path').length,
    empty:!!ld().querySelector('#recWrap .empty'),opacity:ld().querySelector('#recWrap svg')?getComputedStyle(ld().querySelector('#recWrap svg')).opacity:null,
    rem:(ld().querySelector('#now .rem')||{}).textContent||'',upd:ld().getElementById('upd').textContent,toBoard:{target:ld().getElementById('toBoard').target,rel:ld().getElementById('toBoard').getAttribute('rel')}});
  await fetch('/__mode?m=live');
  const lf=await frame('/rail-live');const ld=()=>lf.contentDocument;
  await until(()=>top().includes('시험 중')&&ld().querySelectorAll('#recWrap svg path').length>0);
  await sleep(3000);
  out.liveOk=snap();
  await fetch('/__mode?m=stale');
  await until(()=>top().includes('갱신 멈춤'));
  out.liveStale=snap();
  await fetch('/__mode?m=nan');
  await until(()=>top().includes('파일 형식 오류'));
  out.liveNan=snap();
  await fetch('/__mode?m=down');
  await until(()=>top().includes('결과판 서버 응답 없음'));
  out.liveDown=snap();
  await fetch('/__mode?m=live');
  await until(()=>top().includes('시험 중'));
  out.liveBack=snap();
  // ③ 어댑터 규칙 — 서버가 넘기는 판정 파일 그대로
  const raw={};for(const n of ['__V1__','__SIM__','__VOID__','__V5__','__FAC__','__REP__'])raw[n]=await (await fetch('/api/rail/run?name='+n)).json();
  const M=n=>RAIL.adaptRun(n,raw[n]);
  const kinds=m=>Object.fromEntries((m.items||[]).map(i=>[i.id,i.kind]));
  const v1=M('__V1__'), sim=M('__SIM__'), vo=M('__VOID__'), v5=M('__V5__'), fac=M('__FAC__'), rep=M('__REP__');
  out.adapt={
    ver:[v1.ver,sim.ver,v5.ver,RAIL.verOf({})],
    v1:{counts:v1.counts,kinds:kinds(v1),speed:v1.speed&&v1.speed.src,accel:v1.accel,has:v1.has,c11620:v1.cells['11620'].verdict,review:Object.values(v1.cells).reduce((s,c)=>s+c.review.length,0)},
    sim:{counts:sim.counts,sample:sim.sample,kinds:kinds(sim),speed:sim.speed.type,edges:sim.speed.edges,edgeStatus:sim.speed.edgeStatus,accel:sim.accel.panels.map(p=>p.id),
      flag:sim.cells['10681'].items.gate_on.j,normal:sim.cells['10677'].items.gate_on.j,hold:sim.cells['10693'].verdict,holdItem:sim.cells['10693'].items.lock.j,info:sim.cells['10677'].items.sog_lag.j},
    void:{counts:vo.counts,rig:vo.rig.valid,reasons:vo.rig.reasons.length},
    v5:{unsupported:!!v5.unsupported,protocol:v5.protocol},
    fac:{kinds:kinds(fac),edges:fac.speed.edges},
    rep:{sky:rep.top.sky,kinds:kinds(rep)},
  };
  // sky=repeater 인 파일의 GPS 항목(gps_move · pos_* · sog_*)은 갈래가 합불이어도 정보용으로 보인다(7-2)
  const fake={conditions:{protocol:'v4',sky:'repeater'},criteria:{sog_band:{kind:'합불'},clock:{kind:'합불'}},
    cells:{'1':{items:{sog_band:{value:3,verdict:'pass'},clock:{value:5,verdict:'fail'}},verdict:{overall:'fail',flags:[],reasons:['x']}}}};
  const fm=RAIL.adaptRun('protocol_20261030-000000.json',fake);
  out.forced={kinds:kinds(fm),forced:fm.items.filter(i=>i.forced).map(i=>i.id),j:fm.cells['1'].items.sog_band.j,clock:fm.cells['1'].items.clock.j};
  // 목록 줄 — 서버 요약(GET /api/rail/runs)을 그대로
  out.list2=(await (await fetch('/api/rail/runs')).json()).map(s=>{const m=RAIL.listModel(s);return [m.name,m.ver,m.unsupported,m.counts['합격'],m.rig];});
 }catch(e){out.error=String(e&&e.stack||e);}
 document.getElementById('o').textContent='@@'+JSON.stringify(out)+'@@';
})();
</script>"""


def harness() -> str:
    page = HARNESS.replace("/*BLOCK*/", rail_block() + "\n")
    for k, v in {"__V1__": V1, "__SIM__": SIM, "__VOID__": VOID, "__V5__": V5, "__FAC__": FAC, "__REP__": REP,
                 "__BROKEN__": BROKEN, "__NAN__": NAN}.items():
        page = page.replace(k, v)
    return page


def e2e_server(data: Path):
    H = sb.make_handler(data, PinGuard(None), data / "bench.json")
    page = harness().encode("utf-8")
    # 클라우드 주소를 비워 같은 시험 서버의 /rest/v1 로 묻게 한다 — 가짜 클라우드는 표 rail_run 만 답한다(표본 7개)
    cloud_cfg = b"window.CLOUD_CONFIG={url:'',anon:'test',bench:'test'};"
    gen = demo.Demo("C", w0=time.time() - 5)            # 파트 C 를 막 시작한 데모 — 실시간 화면이 '시험 중'을 그린다
    mode = {"m": None, "last": None}                    # /__mode?m=live|stale|nan|down — 실시간 화면이 받는 qc_now 를 바꾼다

    class E2E(H):
        def do_GET(self):
            if self.path == "/__e2e.html":
                return self._send(page, "text/html; charset=utf-8")
            if self.path == "/cloud/":
                return self._send(sb.BOARD.read_bytes(), "text/html; charset=utf-8")
            if self.path.startswith("/cloud/rail-live.html"):
                return self._send(sb.RAIL_LIVE.read_bytes(), "text/html; charset=utf-8")
            if self.path.startswith("/rest/v1/rail_now?"):          # 가짜 클라우드 — 제어 PC2 가 방금 올린 실시간 한 줄(데모 파트 C)
                return self._json([{"payload": gen.frame(time.time()), "file_mtime": datetime.now(timezone.utc).isoformat()}])
            if self.path == "/cloud/cloud-config.js":
                return self._send(cloud_cfg, "text/javascript; charset=utf-8")
            if self.path.startswith("/rest/v1/rail_run?"):
                q = parse_qs(urlparse(self.path).query)
                if q.get("select") == ["summary"]:
                    rows = [] if int(q.get("offset", ["0"])[0]) else [
                        {"summary": sb.rail_summary(p.name, json.loads(p.read_text(encoding="utf-8")))}
                        for p in sorted(FIX.glob("protocol_*.json"), reverse=True)]
                    return self._json(rows)
                name = q.get("name", [""])[0].removeprefix("eq.")
                found = sb.rail_name_ok(name) and (FIX / name).exists()
                return self._send(b'[{"doc":' + (FIX / name).read_bytes() + b"}]" if found else b"[]", "application/json; charset=utf-8")
            if self.path == "/api/rail/cloud":                   # 이 PC 가 9개 중 7개를 올렸고, 깨진 파일 · NaN 파일은 못 올렸다
                return self._json({"state": "ok", "local": 9, "uploaded": 7,
                                   "bad": {BROKEN: "읽지 못함", NAN: "파일 형식 오류 — NaN"}})
            if self.path.startswith("/__mode?m="):
                mode["m"] = self.path.split("=", 1)[1]
                return self._send(b"ok", "text/plain; charset=utf-8")
            if self.path == "/api/qc_now" and mode["m"]:
                m = mode["m"]
                if m == "down":                          # 응답 없이 끊는다 — 브라우저 fetch 가 실패한다
                    self.close_connection = True
                    return None
                if m == "nan":                           # 약속 밖의 NaN — 서버는 그대로 넘기고 화면이 형식 오류로 드러낸다
                    return self._send(b'{"t": NaN, "step": {"key": "C1", "index": 1}}', "application/json; charset=utf-8")
                if m == "live" or mode["last"] is None:
                    mode["last"] = {**gen.frame(time.time()), "_file_age_s": 0.4}
                    return self._json(mode["last"])
                return self._json({**mode["last"], "_file_age_s": 42.0})   # stale — 마지막 파일이 42초째 그대로
            return super().do_GET()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), E2E)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture(scope="module")
def seen():
    if CHROME is None:
        pytest.skip("Chrome/Edge 없음")
    with tempfile.TemporaryDirectory() as d:
        data = Path(d) / "data"
        data.mkdir()
        for p in FIX.glob("protocol_*.json"):
            shutil.copy(p, data / p.name)
        (data / BROKEN).write_text("{깨진 파일", encoding="utf-8")
        (data / NAN).write_text('{"stamp": "20261028-120000", "conditions": {"protocol": "v4", "sky": "lab"}, "cells": {}, '
                                '"rig": {"유효": true}, "group": {"x": NaN}}', encoding="utf-8")
        srv = e2e_server(data)
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/__e2e.html"
            res = subprocess.run([CHROME, "--headless", "--disable-gpu", "--no-sandbox", f"--user-data-dir={d}/p",
                                  "--virtual-time-budget=120000", "--dump-dom", url], capture_output=True, timeout=120)
        finally:
            srv.shutdown()
    m = re.search(r"@@(.*?)@@", res.stdout.decode("utf-8", "replace"), re.S)
    assert m, "시험 페이지가 결과를 남기지 않았다"
    out = json.loads(m.group(1))
    assert "error" not in out, out.get("error")
    return out


# ---- 진입점: 첫 화면 → 내비 '동적 벤치 시험' → 세트 줄 → 세트 한 장 → 셀 서랍 → 회차 번호 → 회차 결과 (communication 7-2 의 배선 확인) ----
def test_entry_from_first_screen_to_run_by_clicks(seen):
    assert seen["first"]["h1"] == "관제" and seen["first"]["liveHidden"] is True     # 첫 화면은 관제, '실시간 화면' 링크는 레일 화면에서만
    lst = seen["list"]
    assert lst["hash"] == "#rail" and lst["navCurrent"] == "rail"
    assert lst["sets"] == ["세트 1"]                                                    # 읽힌 기록 6개는 셀 구성이 같아 한 세트
    assert lst["loose"] == [V5, NAN, BROKEN]                                            # 묶지 못한 기록은 숨기지 않는다 · 최신이 앞
    assert "이 판은 아직 지원 안 함" in lst["unsup"]
    assert lst["broken"]["ver"] == "–" and "읽지 못함" in lst["broken"]["text"]          # 읽지 못한 파일의 판은 모른다(v1 아님)
    assert lst["dec"] == "QC 판정 대기" and lst["rqLive"] is False                       # 시험 중이 아니면 목록 머리에 '실시간' 단추가 없다
    assert [x[0] for x in lst["stats"]] == ["세트", "QC 판정 대기", "셀 수율", "장비 유효 회차"]   # 목록 지표 카드 넷(승인 시안 2026-11-04)
    assert lst["stats"][1][1].startswith("1")                                           # QC 판정 대기 세트 1개
    # 클릭 한 번으로 실시간 화면을 이름 있는 창으로 — 다시 누르면 같은 창(noopener 를 두면 이름 있는 창을 다시 쓰지 않는다)
    assert lst["live"] == {"hidden": False, "href": "#rail/live", "target": "", "rel": None}   # 새 창이 아니라 결과판 안의 '실시간'
    ll = seen["localLive"]
    assert ll == {"hash": "#rail/live", "src": "/rail-live?embed=1", "embed": True}
    run = seen["run"]
    assert run["hash"] == f"#rail/run/{SIM}" and run["h1"] == "회차 10-29 17:20"           # 시안: 월-일 시:분
    assert "동적 벤치 시험" in run["crumb"] and "세트 1" in run["crumb"] and "회차 10-29 17:20" in run["crumb"]   # 위치 표시: 동적 벤치 시험 / 세트 1 / 회차
    assert run["tiles"] == 24 and run["rows"] == 24 and run["bad"] == 2                 # 층별 독 4 × 6 · 체크시트 24줄 · 불합격 칸 2
    st = {x[0]: x[1:] for x in run["stats"]}
    assert st["합격 셀"][0].startswith("20") and st["합격 셀"][1] == "보류 2"              # 미판정은 프로토콜 어휘 '보류'로
    assert st["불합격 셀"][0].startswith("2") and st["장비"][0] == "유효"
    assert run["critNull"] is False and run["liveHidden"] is False
    assert seen["back"] == "#rail"
    assert seen["livePage"] == {"status": 200, "title": True}                          # 링크가 가리키는 실시간 화면이 실제로 나온다
    # 그려진 화면 글자 — 설명문 · 질문형 제목 · 번호 이야기 단계를 두지 않는다(시안 tool/scan.sh 와 같은 목록)
    for k in ("list", "set", "drawer", "run"):
        for w in RENDER_BAN:
            assert not re.search(w, seen[k]["text"]), (k, w)


def test_set_row_opens_the_set_sheet(seen):
    st = seen["set"]
    assert st["hash"] == "#rail/set/1" and st["h1"] == "세트 1" and st["cells"] == 24 and "세트 1" in st["crumb"]
    assert st["steps"] == ["회차", "장비 유효", "셀 판정", "합격 · 불합격", "QC 판정", "셀 조치"]   # 단계 표시(관제 .stp 틀)
    assert st["stp"] == ["done", "done", "done", "done", "cur", "todo"] and st["badge"] == "QC 판정 대기"
    labels = [x[0] for x in st["stats"]]
    assert labels[:3] == ["셀 수율", "불합격 셀", "장비 유효 회차"] and labels[3].startswith("기준 버전")   # 지표 카드 넷
    for card in ("불량 파레토도", "층별 체크시트", "히스토그램", "QC 판정"):
        assert card in st["cards"], card
    assert st["par"] > 0 and st["hist"] > 0                                             # 파레토도 막대 · 히스토그램이 그려졌다
    assert st["decs"] == ["합격", "불합격", "재시험"] and "기준 상태 제안값" in st["qc"]   # 기준이 제안값이면 QC 판정 줄에 그 사실


def test_cell_drawer_opens_on_the_set_sheet_and_the_old_address_leads_there(seen):
    dr, old = seen["drawer"], seen["oldCell"]
    assert dr["hash"] == "#rail/set/1" and dr["title"] == f"셀 {dr['ser']}" and dr["charts"] > 0 and dr["open"] is True
    assert dr["sel"] == "true" and dr["closed"] is True                                 # 고른 줄이 표시되고, 닫기로 닫힌다
    assert old["hash"] == f"#rail/cell/1/{old['ser']}" and old["h1"] == "세트 1" and old["title"] == f"셀 {old['ser']}"


def test_set_decision_is_saved_to_the_server_file(seen):
    q = seen["qc"]
    assert q["pre"]["badge"] == "재시험" and q["pre"]["stp"][4] == "done"                # 고르면 알약 · 단계가 바뀐다
    assert q["pre"]["act"].startswith("1 / ")                                          # 셀 조치 1대 고름
    assert q["keys"] == [24]                                                            # 열쇠는 셀 구성(시리얼 24개) — 번호가 아니다
    r = q["rec"]
    assert r["verdict"] == "retest" and r["comment"] == "" and r["set"] == "세트 1" and len(r["runs"]) == 6   # 재시험은 의견 없이도
    assert r["actions"] == {q["act"]: {"act": "retest", "note": ""}}                    # 고른 셀 조치만 남는다(조치 없음은 기록 없음)
    assert r["by_addr"] and r["saved_at"] > 0 and r["history"] == [] and "judge_commit" in r
    assert "재시험" in q["stamp"] and q["locked"] is True and q["dec"] == "재시험"         # 저장하면 잠기고 목록 줄도 바뀐다
    assert q["stp"][5] == "done"                                                        # 저장 기록에 없는 셀은 '조치 없음' — 셀 조치 단계도 끝


def test_run_with_nan_is_a_file_format_error_not_a_dead_server(seen):
    assert FMT_ERR in seen["nanRun"] and "NaN" in seen["nanRun"] and "서버 응답 없음" not in seen["nanRun"]


# ---- 실시간 화면: 갱신 멈춤 · 형식 오류 · 서버 끊김 — 상태 표시만 바꾸고 기록은 지우지 않는다 -----------------------------------
def test_live_stale_replaces_running_and_dims_frozen_values(seen):
    ok, st = seen["liveOk"], seen["liveStale"]
    assert "시험 중" in ok["top"] and ok["frozen"] is False and ok["opacity"] == "1" and ok["paths"] > 0
    assert "갱신 멈춤 · 42초 전" in st["top"] and "시험 중" not in st["top"]               # 상태 표지 자체가 바뀐다
    assert st["frozen"] is True and st["opacity"] == "0.45" and st["svg"] is True       # 굳은 값은 흐리게, 기록은 그대로
    assert "마지막 소식" in st["rem"] and "마지막 소식" in st["upd"]
    assert ok["toBoard"] == {"target": "cb-board", "rel": None}                         # 결과판도 이름 있는 창 하나를 다시 쓴다


def test_live_keeps_the_record_when_the_file_breaks_or_the_server_drops(seen):
    nan, down, back = seen["liveNan"], seen["liveDown"], seen["liveBack"]
    assert FMT_ERR in nan["top"] and "NaN" in nan["top"] and "서버 응답 없음" not in nan["top"]
    assert "결과판 서버 응답 없음" in down["top"]
    for s in (nan, down):
        assert s["svg"] is True and s["empty"] is False and s["paths"] > 0 and s["frozen"] is True   # 직전 기록을 지우지 않는다
    assert "시험 중" in back["top"] and back["frozen"] is False


def test_cloud_board_reads_rail_from_the_cloud_table(seen):
    c, r = seen["cloud"], seen["cloudRun"]
    assert c["railNav"] is True and c["perfNav"] is False and c["navN"] == 5             # 관제 · 추이 · 절차 · 점검 · 레일 시험
    assert c["h1"] == "동적 벤치 시험" and c["hash"] == "#rail" and c["liveHidden"] is False   # 클라우드에도 '실시간'이 있다
    assert c["rqLive"] is True                                                          # 표 rail_now 가 시험 중이면 목록 머리에 '실시간' 단추
    assert c["sets"] == ["세트 1"] and c["loose"] == [V5]                               # 표본 7개 = 세트 1(6개) + 모르는 판 1개
    assert "제어 PC2 가 올린 판정 7개" in c["sub"] and "data/protocol" not in c["sub"]
    assert r["hash"] == f"#rail/run/{SIM}" and r["tiles"] == 24 and r["rows"] == 24       # 클라우드의 파일로 그림 1 · 2 를 그렸다
    assert r["stats"][0][1].startswith("20") and r["liveHidden"] is False                 # 합격 셀 20 / 24대
    lv = seen["cloudLive"]
    assert lv["hash"] == "#rail/live" and "실시간" in lv["crumb"] and lv["src"] == "rail-live.html?embed=1"
    assert "시험 중" in lv["top"] and lv["embed"] is True and lv["toBoard"] == "none" and lv["btnHidden"] is True   # 표 rail_now 를 읽었다


def test_control_pc_list_says_what_reached_the_cloud(seen):
    sub = seen["list"]["sub"]
    assert "클라우드에 올림 7/9" in sub and "2개 못 올림 · 읽지 못함" in sub


# ---- 어댑터 규칙 (v4 7-2 · 7-6) — 판정은 다시 하지 않고 파일의 글자를 옮긴다 ----------------------------------------------
def test_adapter_reads_v1_and_v4_shapes(seen):
    a = seen["adapt"]
    assert a["ver"] == ["v1", "v4", "unsupported", "?"]
    v1 = a["v1"]
    assert v1["counts"] == {"합격": 23, "불합격": 1, "미판정": 0, "무효": 0, "기타": 0} and v1["c11620"] == "불합격"
    assert v1["kinds"]["rx"] == "pf" and v1["kinds"]["gps"] == "rv" and v1["kinds"]["cn0"] == "val"
    assert v1["speed"] == "speeds" and v1["accel"] is None and v1["has"] is False      # 그림 4 는 '이 시험에 없음'
    assert v1["review"] == 5                                                           # verdict.GPS_z 의 칸 수 그대로
    s = a["sim"]
    assert s["counts"] == {"합격": 20, "불합격": 2, "미판정": 2, "무효": 0, "기타": 0} and s["sample"] is True
    assert s["kinds"]["clock"] == "pf" and s["kinds"]["gate_on"] == "rv" and s["kinds"]["sog_band"] == "info"   # criteria.kind 그대로
    assert s["speed"] == "band" and s["edges"] == [150, 300, 450, 600] and s["edgeStatus"] == "제안값"
    assert s["accel"] == ["imu", "gate_on", "gate_off", "gate_share"]
    assert s["flag"] == "이상치" and s["normal"] == "정상 범위" and s["hold"] == "미판정" and s["holdItem"] == "미판정" and s["info"] == "참고"
    assert a["void"] == {"counts": {"합격": 0, "불합격": 0, "미판정": 0, "무효": 24, "기타": 0}, "rig": False, "reasons": 1}
    assert a["v5"] == {"unsupported": True, "protocol": "v5"}
    assert a["fac"]["kinds"]["gate_on"] == "hold" and a["fac"]["edges"] is None        # 갈래 보류 · 등급 경계 없음
    assert a["rep"]["sky"] == "repeater" and a["rep"]["kinds"]["gps_rx"] == "info"


def test_adapter_repeater_gps_items_are_info_only(seen):
    f = seen["forced"]
    assert f["kinds"] == {"clock": "pf", "sog_band": "info"} and f["forced"] == ["sog_band"]
    assert f["j"] == "참고" and f["clock"] == "불합격"                                  # GPS 항목만 참고, 나머지 판정은 그대로


def test_list_rows_come_from_the_server_summary(seen):
    rows = {r[0]: r[1:] for r in seen["list2"]}
    assert rows[V1] == ["v1", False, 23, True] and rows[V5][:2] == ["unsupported", True]
    assert rows[VOID] == ["v4", False, 0, False] and rows[SIM] == ["v4", False, 20, True]
    assert rows[BROKEN] == ["?", True, 0, None] and rows[NAN] == ["v4", False, 0, True]   # 깨진 파일은 판을 모른다 · NaN 요약은 서버가 넘긴다


# ---- 소스 검사 — 브라우저 없이도 돈다 -------------------------------------------------------------------------------------
def test_board_opens_rail_and_live_on_both():
    assert "['check','점검','shield'],...(CLOUD?[]:[['perf','성능 비교','monitor']]),['rail','동적 벤치 시험','rail']];" in SRC   # 메뉴: 둘 다
    assert "function railRoute(h){let s,m;" in SRC and "(CLOUD&&/^rail/.test(U.view))" not in SRC
    assert "CLOUD?await API.railRuns():(await railGet('/api/rail/runs')).j" in SRC                    # 클라우드는 표 rail_run
    assert "CLOUD?await API.railRun(name):await railGet('/api/rail/run?name='" in SRC
    assert "rail_run?select=summary&order=name.desc" in SRC and "rail_run?select=doc&name=eq." in SRC
    assert 'id="railLive" href="#rail/live"' in SRC and "$('railLive').hidden=cur.nav!=='rail'||U.view==='railLive';" in SRC
    assert "if(s==='rail/live')return{view:'railLive'};" in SRC and "V.railLive={nav:'rail'" in SRC
    assert "${CLOUD?'rail-live.html':'/rail-live'}?embed=1" in SRC
    assert "V.rail={nav:'rail'" in SRC and "V.railRun={nav:'rail'" in SRC and "V.railCmp={nav:'rail'" in SRC
    assert "V.railSet={nav:'rail'" in SRC and "V.railCell=" not in SRC and "V.railSetA=" not in SRC   # 세트 한 장(셀 상세 · 세트 분석을 흡수)
    assert "return{view:'railSet',rset:'세트 '+m[1],rcell:" in SRC and "return{view:'railSet',rset:'세트 '+m[1]};" in SRC   # 옛 #rail/cell/… 도 세트 한 장으로
    assert "railDisp:()=>getJ('/api/rail/dispositions')" in SRC and "rail_disposition?select=name,doc" in SRC   # QC 판정: 제어 PC · 클라우드


def test_board_names_the_failure_and_the_review_mark():
    rail_js = SRC[SRC.index("// ───── 5-2. 레일 시험"):SRC.index("// ───── 6. 세트 등록")]
    for page in (rail_js, LIVE):
        assert f"FMT_ERR='{FMT_ERR}'" in page                                           # 해석 실패는 서버 끊김과 다른 말로
    assert "j='정상 범위'" in rail_js and "'정상'?'정상 범위'" in rail_js                # 어댑터 글자는 그대로(7-2 의 '벗어남' 과 짝)
    q = rail_js[rail_js.index("/* ---- 동적 벤치 시험 화면"):rail_js.index("/* ---- 4-3. 비교")]
    assert "정상 범위</span>" not in q                                                  # 새 화면은 '정상 범위' 글자 없이 값만(시안)
    assert "protocol:s.error?'–'" in rail_js                                            # 읽지 못한 파일의 판은 '–'


def test_rail_styles_stay_under_the_rail_root():
    css = SRC[SRC.index("/* ── 레일 시험 (목록 · 결과 · 비교)"):SRC.index("</style>")]
    rules = re.findall(r"([^{}]+)\{[^{}]*\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S))
    for sel in (s.strip() for r in rules for s in r.split(",")):
        if sel.startswith("@media") or not sel:
            continue
        assert sel.startswith(".rail") or sel.startswith("#railLive") or sel.startswith(":root"), sel   # 기존 화면에 새지 않게
    assert ":root{--g1:#C9EBD6; --g2:#CDEEF1; --g3:#F6E8B4; --g4:#F5D3BB; --g5:#EEC2BF}" in SRC       # 더한 토큰은 --g1~--g5 뿐


def test_live_page_reads_the_server_and_nothing_outside():
    assert "fetch('/api/qc_now',{cache:'no-store'})" in LIVE and "setInterval(poll,1000)" in LIVE
    assert "mock(" not in LIVE and "Q.get('part')" not in LIVE and "Q.get('state')" not in LIVE   # 시안의 모의 생성기 · 주소 인자를 뺐다
    assert 'href="/#rail" target="cb-board"' in LIVE                                    # 결과판으로 — 이름 있는 창 하나를 다시 쓴다
    assert "_file_age_s" in LIVE                                                        # 갱신 멈춤은 서버가 잰 파일 나이로
    assert ".lv.frozen #diaWrap svg,.lv.frozen #skyRow,.lv.frozen #lad,.lv.frozen #now,.lv.frozen #fld,.lv.frozen #recWrap svg{opacity:.45}" in LIVE   # 굳은 값 흐리게(하늘 줄 · 조건 칸 포함)
    for page in (LIVE, SRC):
        assert not re.search(r"""(src|href)=["']https?://""", page)                    # 외부 리소스 없음(시험망에 인터넷이 없다)
        assert "fonts.googleapis" not in page


def test_rail_screens_do_not_say_hz():
    rail_js = SRC[SRC.index("// ───── 5-2. 레일 시험"):SRC.index("// ───── 6. 세트 등록")]
    for text in (LIVE, rail_js):
        assert not re.search(r"(?<!dB-)Hz", text)                                       # 'Hz' 대신 '1초마다' (dB-Hz 는 C/N0 단위)
        assert "신호 세기" not in text and "dBHz" not in text                         # C/N0 · dB-Hz 로 통일(사용자 11-27)


def test_cloud_deploy_carries_the_same_live_page():
    """클라우드판의 '실시간'은 deploy/board/rail-live.html 을 연다 — tools/build_cloud_board.py 가 원본을 그대로 복사한다."""
    assert (ROOT / "deploy" / "board" / "rail-live.html").read_bytes() == (ROOT / "board" / "rail-live.html").read_bytes()
    assert "const CL=(()=>{try{return window.parent!==window&&window.parent.CLOUD_CONFIG||null;}" in LIVE
    assert "rest/v1/rail_now?select=payload,file_mtime&id=eq.rail" in LIVE and "VM&&VM.watch?5000:2000" in LIVE and "if(!document.hidden)pollCloud()" in LIVE   # 시험 중 2초 · 회차 밖 5초 · 숨긴 탭은 읽지 않음


def test_live_diff_card_uses_the_protocol_group_rule():
    """'차이' 카드는 새 기준을 만들지 않는다 — 무리에서 벗어난 셀은 qc_protocol.robust_z 와 같은 식(중앙값 · MAD × 1.4826, |z| ≥ 3)."""
    assert 'id="diffWrap"' in LIVE and "drawDiff();" in LIVE
    assert "const Z_LOOK=3" in LIVE and "*1.4826" in LIVE
    assert "ZF={sog:5," in LIVE                                                          # 속도 바닥값 = qc_protocol Z_FLOOR.still_speed
    from motionbench import qc_protocol
    assert qc_protocol.Z_FLOOR["still_speed"] == 5.0 and qc_protocol.CRITERIA["gps_z"] == 3


def test_live_scales_ignore_one_gps_spike():
    """GPS 를 다시 잡는 순간 한 셀이 수만 mm/s 로 튀어도 속도 칸 · 왕복 비율의 세로 폭이 그 값에 맞춰지지 않는다 — 넘는 값은 끝에 붙이고 적는다."""
    import re
    lanes = re.findall(r"\{t:'(?:원래 속도 · 장면|원래 속도 · 모터 속도|원래 속도 · 장면 · 모터 속도)',[^\n]*", LIVE)
    assert len(lanes) == 3 and all("rob:" in ln for ln in lanes)            # 파트 A · C · B 의 속도 칸
    assert "pctl(cv,0.98)" in LIVE and "넘친 값" not in LIVE                 # 넘친 값 알림은 뺐다(2026-11-03 사용자 결정 10) · 위 끝에 붙여 그리기는 그대로
    assert "Math.abs(m-1)+6*sd" in LIVE and "끝에 붙인 점" in LIVE           # 왕복 비율: 1.00 ± (|가운데 − 1| + 6σ)


def test_live_sky_tiles_name_the_three_skies():
    """하늘 조건 세 칸 — conditions.sky 의 값 이름(terrace · simulator · repeater)과 맞아야 강조된다."""
    assert "const SKY={terrace:" in LIVE and "simulator:" in LIVE and "repeater:" in LIVE
    assert 'id="skyRow"' in LIVE and "drawSky(v,cor);" in LIVE

# ---- 실시간 어댑터 규칙 — rail-live.html 의 0~2절(상수 · 입력 · 어댑터)을 떼어 node 로 돌린다. 화면은 띄우지 않는다 ----
NODE = shutil.which("node")


def _live_core(script):
    """rail-live.html 의 '0. 상수'부터 '3. 그리기' 앞까지(onQcNow · adaptNow · pushHist)를 node 에서 돌리고 마지막 줄 JSON 을 돌려준다."""
    body = LIVE[LIVE.index("const STALE_S="):LIVE.index("   3. 그리기")]
    body = body[:body.rindex("/* ====")]
    js = "globalThis.location={search:''};globalThis.document={};\n" + body + "\n" + script
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "core.js"
        f.write_text(js, encoding="utf-8")
        r = subprocess.run([NODE, str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


FRAME_JS = """const fr=(t,o={})=>({t,stamp:o.stamp||'S1',part:o.part||'C',conditions:{part:o.part||'C',set:o.set||'Y',sky:'simulator'},
  step:{key:'C1',index:1},motor:{pos_mm:0,v_mm_s:0,state:'stopped',alarms:[]},grid:o.grid||null,cells:o.cells||{}});
const idle=t=>({t,step:{key:'idle',index:null}});"""


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_live_adapter_drops_no_value_marks_and_keeps_unknown_moving():
    """셀 속도 65,533 이상(펌웨어 '값 없음' 표시)은 null — 중앙값 · 최대가 끌려가지 않는다. moving 이 모두 null 이면 움직임 셀 수도 0 이 아니라 null."""
    out = _live_core(FRAME_JS + """
const c=(sog,mv)=>({age_s:0.3,fix:'A',cn0:40,sog_raw:sog,sog_err:sog==null?null:sog-300,moving:mv});
const a=adaptNow(fr(100,{cells:{'1':c(300,null),'2':c(310,null),'3':c(65535,null),'4':c(65533,null)}}));
const b=adaptNow(fr(101,{cells:{'1':c(300,true),'2':c(310,false),'3':c(320,null)},grid:[[1,2,3,9]]}));
console.log(JSON.stringify({sog3:a.cells['3'].sog,err3:a.cells['3'].err,noval:a.agg.novalIds,gpsMax:a.agg.gpsMax,movA:a.agg.movN,movB:b.agg.movN,
  m3:b.cells['3'].moving,n:b.agg.n,lost:b.agg.lostIds,nodata:!!b.cells['9'].nodata}));""")
    assert out["sog3"] is None and out["err3"] is None and sorted(out["noval"]) == ["3", "4"] and out["gpsMax"] == 310
    assert out["movA"] is None and out["movB"] == 1 and out["m3"] is None
    assert out["n"] == 4 and out["lost"] == ["9"] and out["nodata"]          # 배치표에만 있는 셀은 '기록 없음' 끊김으로 센다


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_live_record_starts_over_after_idle_or_a_new_set():
    """같은 파트를 30초 안에 다시 시작해도 앞 시험 기록이 섞이지 않는다 — idle 을 지나거나 stamp · set 이 바뀌면 새 시험(run)."""
    out = _live_core(FRAME_JS + """
const n=[];
[100,101,102].forEach(t=>onQcNow(fr(t),true)); n.push(runPts('C').length);
onQcNow(idle(103),true); [108,109].forEach(t=>onQcNow(fr(t),true)); n.push(runPts('C').length);
onQcNow({_err:'결과판 서버 응답 없음',_kind:'net'},true); onQcNow(fr(110),true); n.push(runPts('C').length);
[111,112].forEach(t=>onQcNow(fr(t,{set:'Y2'}),true)); n.push(runPts('C').length);
onQcNow(fr(113,{set:'Y2',stamp:'S2'}),true); n.push(runPts('C').length);
console.log(JSON.stringify({n,hist:HIST.length}));""")
    assert out["n"] == [3, 2, 3, 2, 1] and out["hist"] == 9                  # 서버 오류는 시험을 끊지 않는다


def _strings(js: str) -> str:
    """주석을 지운 코드 — 화면에 나가는 글자만 남기려고 줄 주석(//)과 덩어리 주석(/* */)을 뺀다."""
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return "\n".join(re.sub(r"(^|\s)//.*$", "", ln) for ln in js.splitlines())


def test_new_rail_screens_use_only_the_agreed_words():
    """세트 한 장 · 목록 · 회차 결과 · 실시간 화면 글자 — 'Hz' · '셀 코드' · '잰다' · em-dash 를 쓰지 않고, 버린 낱말이 돌아오지 않는다."""
    q = _strings(SRC[SRC.index("/* ---- 동적 벤치 시험 화면"):SRC.index("/* ---- 4-3. 비교")])
    live = _strings(LIVE[LIVE.index("<body>"):])
    for text in (q, live):
        for w in ("셀 코드", "잰다", "—", "도크", "선별 제외", "QC 대기", "잠정", "실외 하늘", "테라스", "넘친 값", "셀 GPS 중앙값", "수신 끊김"):
            assert w not in text, w
        assert not re.search(r"(?<!dB-)Hz", text)
    for w in ("합격 · 불합격 · 재시험", "칸 바꿔 재시험", "출하 제외", "판단 보류", "조치 없음", "QC 판정 대기", "GPS 수신 품질", "이동 속도 정확도", "움직임 판단 응답"):
        assert w in q, w
    for w in RENDER_BAN:                                                                # 새 화면 글자에는 설명문 · 질문형 제목이 없다(그려진 화면은 진입점 검사가 본다)
        assert not re.search(w, q), w
    assert "terrace:{ic:'sun',t:'실외'" in LIVE and "simulator:{ic:'bc',t:'시뮬레이터'" in LIVE and "repeater:{ic:'tower',t:'중계기'" in LIVE


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_live_adapter_carries_stray_cells_and_the_layout_name():
    """실시간 요약의 stray_cells(배치표에 없는데 들린 셀) 와 conditions.layout(독 칸 배치 이름)을 화면 모델로 옮긴다 — 없으면 빈 목록 · null."""
    out = _live_core(FRAME_JS + """
const a=adaptNow({...fr(100),stray_cells:[65000,20001],conditions:{part:'C',set:'Y',sky:'simulator',layout:'Y-swap'}});
const b=adaptNow(fr(101));
console.log(JSON.stringify({sa:a.stray,la:a.cond.layout,sb:b.stray,lb:b.cond.layout}));""")
    assert out == {"sa": ["65000", "20001"], "la": "Y-swap", "sb": [], "lb": None}
    assert "배치표에 없는 셀 ${VM.stray.length}대" in LIVE and "['독 칸 배치','layout'," in LIVE


def test_set_sheet_tells_mixed_criteria_and_later_applied_runs():
    """기준 버전이 섞인 세트는 '기준 버전' 지표 카드가 버전마다 판정 파일 수를 세어 보이고(없음 n 포함), criteria_applied_later 칸이 있는
    회차 수를 칸 이름 그대로 보인다. 기준의 모양(lo · hi)을 읽어 이상 기준을 '≤' 로 적지 않는다. 판정은 다시 계산하지 않는다."""
    q = SRC[SRC.index("/* ---- 동적 벤치 시험 화면"):SRC.index("/* ---- 4-3. 비교")]
    assert "기준 버전 ${esc(vk.map(k=>k.split(' ')[0]).join(' · ')||'없음')}" in q and "없음 ${VC['없음']||0}" in q
    assert "criteria_applied_later ${later.length}</span>" in q
    assert "const limOf=c=>" in q and "`≥ ${fmtL(L.lo)} ${u}`" in q



# ---- 셀 신호 칸(2026-11-26 구성안 승인) — 독 칸 배치대로 셀마다 C/N0 · 위성 수 · 위치 상태 · 받은 시각 ----
def _build_tool():
    spec = importlib.util.spec_from_file_location("build_cloud_board", ROOT / "tools" / "build_cloud_board.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_live_signal_card_hides_cells_the_registry_cannot_read():
    """판정 불가 셀은 기종 등록부의 cell_models.check 로 가린다 — 화면에 실린 목록이 등록부와 같아야 한다(다르면 tools/build_cloud_board.py)."""
    block = _build_tool().cell_ok_block()
    assert block in LIVE, "python tools/build_cloud_board.py 로 셀 목록을 다시 쓴다"
    ok = block.split("'")[1].split()
    assert "1" not in ok and "11619" in ok                                  # 시료 CLBY2A(번호 1)는 판정 불가 · Y 셀은 읽는다
    assert LIVE.index('id="sigCard"') < LIVE.index('class="upper"')         # 실시간 화면 맨 위
    assert "renderTop(); renderMsg(); drawSig();" in LIVE                    # 시험이 끝나도(시험 없음) 그린다 — 마지막 값 · 끊김 표시
    assert "const DOCK_RAIL_MM=2008, SIG_LV=[30,35];" in LIVE                # 레일 위 독 그림: 레일 2,008 mm · 색 문턱 30 · 35(사용자 11-27)
    assert LIVE.index('id="sigSum"') < LIVE.index('id="sigHead"') < LIVE.index('id="sigDock"') < LIVE.index('id="sigMore"') < LIVE.index('id="sigGrid"')
    # 요약 상자 → 머리 줄 → 그림(주인공) → 접힌 '자세히' 목록(사용자 11-27 '나열하는 식이라 눈에 안 들어온다')
    assert '<details class="sig-more" id="sigMore">' in LIVE


def test_live_signal_card_colors_come_from_one_rule():
    """색 단계는 lvOf 한 곳 — 30 이하 · 30 초과 ~ 35 이하 · 35 초과 · 값 없음(사용자 11-27). 그림 칸 · 셀 카드 · 요약 상자 · 목록 색 띠가 모두 이것을 쓴다."""
    assert LIVE.count("const lvOf=") == 1
    assert "const lvOf=x=>!x||x.none||x.unk||x.lost||x.empty||!num(x.cn0)?'lvx':x.cn0<=SIG_LV[0]?'lv1':x.cn0<=SIG_LV[1]?'lv2':'lv3';" in LIVE
    row = LIVE[LIVE.index("function sigRow("):LIVE.index("/* ---------- 3-D.")]
    assert "band=lvOf(" in row and "SIG_LV" not in row and "<=30" not in row and "<=35" not in row


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_live_signal_summary_counts_and_problem_first_order():
    """요약 상자: 빨강 · 노랑 · 초록 · 끊김(실시간 끊김 + 배치에 있는데 기록 없음), 판정 불가 · 빈 칸은 세지 않는다.
    '자세히' 목록: 빨강 → 노랑 → 위치 못 잡음 → 끊김 → 초록 → 판정 불가(사용자 11-27)."""
    out = _live_core(FRAME_JS + """
const X=[{cn0:28},{cn0:30},{cn0:30.5},{cn0:35},{cn0:36},{cn0:40,lost:true},{none:true},{unk:true},{empty:true},null];
const R=[{cn0:40,fix:'A'},{cn0:29,fix:'A'},{cn0:33,fix:'A'},{cn0:38,fix:'N'},{lost:true,cn0:20},{unk:true},{cn0:39,fix:null},{cn0:39,fix:'D'},{cn0:39,fix:'F'},{cn0:39,fix:'R'}];
const F=['A','D','F','R','N',null].map(f=>noFix({fix:f}));
console.log(JSON.stringify({n:sigCount(X),rank:R.map(sigRank),nofix:F}));""")
    assert out["n"] == {"r": 2, "y": 2, "g": 1, "x": 2}           # 28 · 30 빨강, 30.5 · 35 노랑, 36 초록, 끊김 · 기록 없음 회색(번호가 없는 모서리 null 은 세지 않는다)
    assert out["rank"] == [4, 0, 1, 2, 3, 5, 2, 4, 4, 4]            # 끊긴 셀은 마지막 값이 빨강이어도 '끊김', 위치 상태 없음도 '위치 못 잡음', D · F · R 은 초록
    assert out["nofix"] == [False, False, False, False, True, True]  # 점선 · '위치 못 잡음'은 N 또는 없음에만(A · D · F · R 은 위치를 잡음, QA 반려 11-27)
    assert LIVE.count("noFix(") >= 3 and "fix!=='A'" not in LIVE     # 그림 칸 · 셀 카드 · 목록 순서가 같은 규칙을 쓴다
    assert "위치 못 잡음 (N)" in LIVE and "위치 상태 A 아님" not in LIVE


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_live_adapter_carries_battery_and_test_id():
    """셀 신호 칸이 쓰는 잔량(cells.battery)과 시험 ID(test)를 화면 모델로 옮긴다 — 없으면 null."""
    out = _live_core(FRAME_JS + """
const a=adaptNow({...fr(100),test:'GNSS-STATIC',grid:[[10,11]],cells:{'10':{age_s:0.2,fix:'A',cn0:41,sats:12,battery:59}}});
const b=adaptNow(fr(101));
console.log(JSON.stringify({bat:a.cells['10'].bat,none:a.cells['11'].bat,ta:a.test,tb:b.test}));""")
    assert out == {"bat": 59, "none": None, "ta": "GNSS-STATIC", "tb": None}


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_live_dock_picture_draws_slots_only_with_a_layout_source():
    """레일 위 독 그림 — 칸 자리는 배치 출처 칸(conditions.layout_source, R5 설계 10-1)이 있을 때만, 기준 셀은 conditions.ref_cells 가
    있을 때만, 위치는 모터 위치 · conditions.rail_mm 순(R&D 래퍼 live_tap_dock.py). 배치 이름으로 추측하지 않는다(QA 반려 11-26)."""
    out = _live_core(FRAME_JS + """
const C=x=>({part:'C',set:'Y',sky:'simulator',...x});
const G=[[10689,null,10679,null],[10690,null,10680,null],[10691,null,10681,null],[10692,null,10682,null],[10693,null,11619,null],[10694,null,10677,null]];
const cell=(n,a)=>({age_s:a,fix:'A',cn0:n,sats:12});
const cells={10689:cell(36,0.2),10679:cell(30,0.3),10680:cell(31,9),11620:cell(28.5,0.1),1:cell(40,0.1)};
const M={pos_mm:null,v_mm_s:0,state:'stopped',alarms:[]};   // 멈춰 재는 시험 — 모터 위치가 오지 않는다
const run=adaptNow({...fr(100),motor:M,grid:G,cells,conditions:C({layout:'Y-12-ref',layout_source:{from:'run',name:'Y-12-ref'},ref_cells:{R1:11620,R2:1,R3:10683},rail_mm:150})});
const none=adaptNow({...fr(101),motor:M,grid:G,cells,conditions:C({layout:'Y',rail_mm:900})});
const moving={...run,motor:{...run.motor,pos:812}};
const a=dockModel(run), b=dockModel(none), m=dockModel(moving);
console.log(JSON.stringify({pos:a.pos,first1:a.slots[0][0],first3:a.slots[2][0],lost:a.slots[2][1].lost,nodata:a.slots[0][1],empty:a.slots[0].length,
  rows:a.slots.length,row2:a.slots[1].every(x=>x.empty),row4:a.slots[3].every(x=>x.empty),
  r1:a.refs.R1,r2:a.refs.R2,r3:a.refs.R3,r4:a.refs.R4,noSlots:b.slots,noRefs:b.refs,posNone:b.pos,posMoving:m.pos}));""")
    assert out["pos"] == 150 and out["posNone"] == 900 and out["posMoving"] == 812                      # 모터 위치가 있으면 그것, 없으면 실행기가 세운 자리
    assert out["first1"] == {"sn": "10689", "cn0": 36, "sats": 12, "fix": "A", "lost": False}            # 1행 1칸 = grid[0][0]
    assert out["first3"] == {"sn": "10679", "cn0": 30, "sats": 12, "fix": "A", "lost": False}            # 3행 1칸 = grid[0][2]
    assert out["rows"] == 4 and out["row2"] is True and out["row4"] is True                          # 독 1 ~ 4행 모두(사용자 11-27) · 배치-12 의 2 · 4행은 빈 칸
    assert out["lost"] is True and out["nodata"] == {"sn": "10690", "none": True} and out["empty"] == 6  # 5초 넘은 셀 · 기록 없는 셀
    assert out["r1"] == {"sn": "11620", "cn0": 28.5, "sats": 12, "fix": "A", "lost": False}
    assert out["r2"] == {"sn": "1", "unk": True} and out["r3"] == {"sn": "10683", "none": True} and out["r4"] is None   # 판정 불가 · 기록 없음 · 번호 없음
    assert out["noSlots"] is None and out["noRefs"] is None                                              # 출처 · 기준 셀 칸이 없으면 '미확인'
    body = LIVE[LIVE.index("function drawSig("):LIVE.index("// 배치표(grid[행][열])의 자리와")]
    assert "cond.layout" not in body.replace("cond.layoutSrc", "")                                       # 배치 이름으로 출처를 추측하지 않는다
    assert "칸 자리 확인 안 됨" in body and "판정 기록의 배치를 보세요" in body and "sigRow(" in body
    assert "if(dm.slots){" in body and "sigCardsHtml(shown)" in body                                    # 칸 자리를 모르면 그림 대신 셀 카드 격자(번호 순)
    assert "`끊김 ${agoTxt(c.age+old)}`" in LIVE                                                         # 끊긴 뒤 칸 안 시간도 머리 줄과 같은 기준

@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_criteria_cn0_unit_reads_db_hz_on_screen():
    """판정 파일(rail_v1.json)의 cn0_sim 단위 · rule 글자는 그대로 두고, 기준 요약(critShort)과 단위(uu)만 화면에서 'dB-Hz' 로(총괄 11-30)."""
    first = lambda k: SRC[SRC.index(k):].splitlines()[0]
    lines = [first("const num=v=>"), first("const fmt="), first("const fmtA="),
             first("const cnUnit="), SRC[SRC.index("const critShort="):SRC.index("/* ---- QC 판정")], first("const uu=")]
    lines.append("const r1=critShort({label:'C/N0',c:{rule:'43.5522 dB'+'Hz 이상 (무리 중앙 48)',status:'제안값'}});")
    lines.append("const r2=critShort({label:'C/N0',c:{value:[40,50],unit:'dB'+'Hz'}});")
    lines.append("console.log(JSON.stringify({r1,r2,u:uu('dB'+'Hz'),s:uu('s'),m:uu('mm/s'),e:uu('')}));")
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "crit.js"
        f.write_text("\n".join(lines), encoding="utf-8")
        r = subprocess.run([NODE, str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["r1"] == "C/N0 43.5522 dB-Hz 이상 (무리 중앙 48) (제안값)"
    assert out["r2"] == "C/N0 40.0 ~ 50.0 dB-Hz"
    assert (out["u"], out["s"], out["m"], out["e"]) == ("dB-Hz", "초", "mm/s", "")


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_v4_item_unit_reads_db_hz_through_adapt_and_compare():
    """판정 파일(qc_v4)이 셀 항목 단위로 싣는 C/N0 단위가 adaptRun(adaptV4) → itemVals(비교 화면 항목 표 · 그림 단위)에서 'dB-Hz' 로 나온다(QA 반려 11-30)."""
    i = SRC.index("<script>", SRC.index("cloud-config.js")) + len("<script>")
    body = SRC[i:SRC.index("</script>", i)]
    k = body.index("function viewCmp(a,b){")                                          # adaptRun · itemVals 와 같은 자리(레일 절 안)
    body = body[:k] + "globalThis.__T={adaptRun,itemVals};" + body[k:]
    raw = (ROOT / "tests" / "fixtures" / "rail" / "protocol_20261029-172000.json").read_text(encoding="utf-8")
    assert '"unit": "dB' + 'Hz"' in raw                                                  # 판정 파일 쪽 글자는 그대로(고치지 않는다)
    stub = ("const P=new Proxy(function(){},{get:(t,k)=>k===Symbol.toPrimitive?()=>'':k==='then'?undefined:P,"
            "apply:()=>P,construct:()=>P,set:()=>true});"
            "for(const k of ['document','window','localStorage','sessionStorage','location','navigator','history','matchMedia',"
            "'requestAnimationFrame','ResizeObserver','MutationObserver','IntersectionObserver','addEventListener','setInterval',"
            "'setTimeout','fetch','getComputedStyle','CSS','Image','HTMLElement','Element','Node'])globalThis[k]=P;"
            "console.error=()=>{};")
    tail = ("const raw=JSON.parse(require('fs').readFileSync(process.argv[2],'utf8'));"
            "const m=__T.adaptRun('protocol_20261029-172000.json',raw);"
            "const iv=Object.values(__T.itemVals(m));"
            "process.stdout.write('\\n'+JSON.stringify({ver:m.ver,items:m.items.filter(x=>/cn0/.test(x.id)).map(x=>x.unit),"
            "cmp:iv.filter(x=>/cn0/.test(x.id)).map(x=>x.unit),any:JSON.stringify(m.items)+JSON.stringify(iv)}));")
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "v4.js"
        f.write_text(stub + "\n" + body + "\n" + tail, encoding="utf-8")
        r = subprocess.run([NODE, str(f), str(ROOT / "tests" / "fixtures" / "rail" / "protocol_20261029-172000.json")],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["ver"] != "v1" and out["items"] and out["cmp"]                           # v4 판정 파일 · C/N0 항목이 있다
    assert set(out["items"]) == {"dB-Hz"} and set(out["cmp"]) == {"dB-Hz"}              # 항목 표 머리 · 비교 그림 단위
    assert "dB" + "Hz" not in out["any"]


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_rail_screens_draw_no_raw_cn0_unit():
    """판정 기록의 단위를 화면에 그리는 길 모두에서 'dB-Hz' 만 나온다(총괄 11-30 · QA 반려 v3 덧붙임).
    판정 파일에 C/N0 불합격 · 사유('cn0_sim <값> dB?Hz 기준 밖') · 근거 · 기준 글자를 넣고 회차 · 비교 · 세트 화면이 쓰는 HTML 을 모두 모은다."""
    i = SRC.index("<script>", SRC.index("cloud-config.js")) + len("<script>")
    raw_unit = "dB" + "Hz"
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "body.js"
        f.write_text(SRC[i:SRC.index("</script>", i)], encoding="utf-8")
        r = subprocess.run([NODE, str(ROOT / "tests" / "rail_render_probe.js"), str(f),
                            str(ROOT / "tests" / "fixtures" / "rail" / "protocol_20261029-172000.json")],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["err"] is None, out["err"]                                              # 세 화면이 끝까지 그려졌다
    assert out["nRun"] > 0 and out["nCmp"] > out["nRun"] and out["nAll"] > out["nCmp"]   # 회차 · 비교 · 세트 화면 모두 글자를 썼다
    assert out["setWhyFail"] is True                                                   # 불합격 사유 길을 실제로 탔다
    assert out["hits"] == 0, out["around"]                                             # 그려진 HTML 에 판정 파일 단위 글자 0건
    assert out["setWhyHit"] is False and out["model"] is False                         # 세트 화면 사유 · 회차 모델에도 없다
    assert out["dbhz"] >= 1                                                            # 비교 화면 항목 단위는 dB-Hz
    assert raw_unit in (ROOT / "tests" / "fixtures" / "rail" / "protocol_20261029-172000.json").read_text(encoding="utf-8")   # 판정 파일은 그대로

