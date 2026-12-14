// 결과판 화면에 판정 파일의 C/N0 단위 글자가 몇 번 그려지는지 센다(test_rail_screens.py 가 부른다, 총괄 11-30).
// argv[2] = index.html 의 본 스크립트, argv[3] = v4 판정 파일. 판정 파일을 C/N0 불합격 · 사유 · 근거 · 기준 글자가 든 모양으로 바꿔
// 회차 화면(viewRun) · 비교 화면(viewCmp) · 세트 화면(viewSet, 셀별 불합격 사유 setCells)이 쓰는 HTML 글자를 가짜 화면에서 모두 모은다.
const fs = require('fs');
let body = fs.readFileSync(process.argv[2], 'utf8');
const k = body.indexOf('function viewCmp(a,b){');
body = body.slice(0, k) + 'globalThis.__T={adaptRun,itemVals,viewRun,viewCmp,viewSet,setsOf,setCells,RL,U};' + body.slice(k);
const OUT = [];
const mk = () => {
  const o = new Proxy(function () {}, {
    get: (t, p) => {
      if (p === Symbol.toPrimitive) return () => '';
      if (p === Symbol.iterator) return function* () {};
      if (p === 'then') return undefined;
      if (p === 'length') return 0;
      if (p === 'value') return '';
      if (p === 'innerHTML' || p === 'textContent' || p === 'outerHTML') return '';
      return mk();
    },
    set: (t, p, v) => { if (typeof v === 'string') OUT.push(v); return true; },
    apply: (t, th, args) => { for (const a of args) if (typeof a === 'string' && a.includes('<')) OUT.push(a); return mk(); },
    construct: () => mk(),
  });
  return o;
};
for (const n of ['document', 'window', 'localStorage', 'sessionStorage', 'location', 'navigator', 'history', 'matchMedia',
  'requestAnimationFrame', 'ResizeObserver', 'MutationObserver', 'IntersectionObserver', 'addEventListener', 'setInterval',
  'setTimeout', 'fetch', 'getComputedStyle', 'CSS', 'Image', 'HTMLElement', 'Element', 'Node']) globalThis[n] = mk();
console.error = () => {};
(0, eval)(body);
const raw = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
// C/N0 를 한 셀에서 불합격으로 — qc_v4 가 쓰는 글자 모양 그대로(사유 '<id> <값> <단위> 기준 밖', 근거 rule 글자)
const U8 = 'dB' + 'Hz';
const cells = raw.cells || {};
const first = Object.keys(cells).find(s => cells[s].items && cells[s].items.cn0_sim);
const c = cells[first];
c.items.cn0_sim.verdict = 'fail';
c.items.cn0_sim.basis = `43.5522 ${U8} 이상`;
c.verdict = c.verdict || {};
c.verdict.overall = 'fail';
c.verdict.reasons = [`cn0_sim ${c.items.cn0_sim.value} ${U8} 기준 밖`];
c.verdict.flags = ['cn0_sim'];
raw.criteria = raw.criteria || {};
raw.criteria.cn0_sim = Object.assign({}, raw.criteria.cn0_sim || {}, { unit: U8, rule: `43.5522 ${U8} 이상`, lo: 43.5522 });
const A = 'protocol_20261029-172000.json', B = 'protocol_20261029-172001.json';
const T = __T;
T.RL.raw[A] = raw; T.RL.raw[B] = JSON.parse(JSON.stringify(raw));
T.RL.runs = [{ name: A }, { name: B }];
T.RL.at = Date.now();
const m = T.adaptRun(A, raw);
let err = null;
try { T.viewRun(A); } catch (e) { err = 'run: ' + e.message; }
const nRun = OUT.length;
try { T.viewCmp(A, B); } catch (e) { err = (err ? err + ' / ' : '') + 'cmp: ' + e.message; }
const nCmp = OUT.length;
let setWhy = null, setKey = null;
try { const S = T.setsOf()[0]; setKey = S && S.key; setWhy = JSON.stringify(T.setCells(S)); T.viewSet(setKey); } catch (e) { err = (err ? err + ' / ' : '') + 'set: ' + e.message; }
const html = OUT.join('\n');
process.stdout.write('\n' + JSON.stringify({
  err, nRun, nCmp, setKey, setWhyHit: setWhy ? setWhy.includes(U8) : null, setWhyFail: setWhy ? setWhy.includes('기준 밖') : null, nAll: OUT.length, len: html.length, hits: (html.match(new RegExp(U8, 'g')) || []).length,
  dbhz: (html.match(/dB-Hz/g) || []).length, fail: html.includes('기준 밖'),
  model: JSON.stringify({ items: m.items.map(x => x.unit), cells: m.cells && m.cells[first] }).includes(U8),
  around: (html.match(new RegExp('.{0,60}' + U8 + '.{0,30}', 'g')) || []).slice(0, 5),
}));
