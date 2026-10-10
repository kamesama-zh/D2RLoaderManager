/**
 * QA 独立复核探针（software-qa-engineer-2）
 *
 * 目的：独立验证 editor.js `translateSectionsOnDemand` 的**三态标记**行为。
 * ⚠️ 主理人明确要求：不得用「检查函数体源码」的静态断言来验 —— 静态断言会跟着实现走。
 *    所以这里**真跑**：把 editor.js 的 Editor 类抽出来，注入可控的 API 桩，
 *    然后按真实时序驱动（切走 → 切回）。
 *
 * 三个必验行为：
 *   T1失败 → 切走 → 切回：应**再发一次**请求（能自动补翻）
 *   T2 请求在飞 → 切走 → 切回：只发 **1 次**
 *   T3 成功后再切回：**不再发**
 *
 * 跑法：node tools/probe_qa2_tristate.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const SRC = path.join(ROOT, 'web', 'static', 'js', 'editor.js');

let pass = 0, fail = 0;
const failures = [];
function check(name, cond, detail) {
  if (cond) { pass++; console.log(`  [PASS] ${name}`); }
  else { fail++; failures.push(`${name} :: ${detail}`); console.log(`  [FAIL] ${name} -- ${detail}`); }
}

/**
 * 截出 `const Editor = { ... };` 整个对象字面量（editor.js 里 Editor 是**对象字面量**
 * 不是 class，所以整段原样加载 —— 比"只抽函数体再 new Function 包一层"更忠实：
 * 方法之间的相互调用、this 链都是真的。
 */
function extractEditorObject(src) {
  const anchor = src.indexOf('const Editor = {');
  if (anchor < 0) throw new Error('editor.js 里找不到 const Editor = {');
  let i = src.indexOf('{', anchor);
  let depth = 0;
  for (let j = i; j < src.length; j++) {
    const c = src[j];
    if (c === '{') depth++;
    else if (c === '}') {
      depth--;
      if (depth === 0) return src.slice(anchor, src.indexOf(';', j) + 1);
    }
  }
  throw new Error('Editor 对象字面量花括号未配平');
}

/**
 * 造一个可控沙盒：
 *  - calls：记录每次 API.translateNames 调用（用于数「发了几次」）
 *  - mode：`fail_then_ok`（第一次抛异常=引擎不可用，第二次成功）
 *          / `always_fail` / `always_ok`
 *  - gate：手动控制响应何时返回（用来卡在「请求在飞」这个时刻）
 */
function makeSandbox({ mode, gate = null }) {
  const src = fs.readFileSync(SRC, 'utf8');
  const objSrc = extractEditorObject(src);

  const calls = [];
  const pending = [];
  const API = {
    translateNames(names) {
      calls.push({ names: names.slice() });
      const p = new Promise((resolve, reject) => {
        pending.push({ resolve, reject });
      });
      return p;
    },
  };
  // 把 API / window / document / localStorage 等最小依赖塞进沙盒
  const toastCalls = [];
  const sandbox = {
    API,
    toast: (...a) => { toastCalls.push(a); },
    currentScopeObj: () => null,
    window: { location: { search: '' }, openFile: () => {} },
    document: {
      getElementById: () => null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener: () => {},
      createElement: () => ({ style: {}, classList: { add() {}, remove() {} }, appendChild() {} }),
    },
    localStorage: {
      _d: {},
      getItem(k) { return Object.prototype.hasOwnProperty.call(this._d, k) ? this._d[k] : null; },
      setItem(k, v) { this._d[k] = String(v); },
      removeItem(k) { delete this._d[k]; },
    },
    console,
    setTimeout, clearTimeout, Promise, JSON, Math, Object, Array, String, Number, Error,
    Boolean, RegExp, Date, fetch: () => Promise.reject(new Error('no network in sandbox')),
  };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;      // editor.js 里有 window.xxx 交叉引用
  sandbox.window.Editor = undefined;
  vm.createContext(sandbox);
  // 整段原样加载 → 拿到**真的** Editor 实例（对象字面量本身就是实例）
  vm.runInContext(objSrc + '\n;globalThis.__Editor = Editor;', sandbox, { filename: 'editor.js' });
  return { sandbox, Editor: sandbox.__Editor, calls, pending, toastCalls };
}

/** 造一份最小的「打开某配置」后的实例状态 */
function mount(editor, tabId = 'tab-1') {
  const ed = editor;
  const data = {
    groups: [
      { section: '[Alpha]', section_tr: '' },
      { section: '[Beta]', section_tr: '' },
    ],
  };
  ed.currentData = { tab_id: tabId, data };
  ed.rerender = () => {};
  // 干净的三态起点（每次 mount 都重置，避免用例间串味）
  ed._secFlying = new Set();
  ed._secTried = new Set();
  return { ed, data, tabId };
}

const flush = () => new Promise(r => setImmediate(r));

console.log('=== QA2 独立复核：三态标记（真跑，非静态断言） ===\n');

// ---------------------------------------------------------------- T1
console.log('T1 ★引擎失败 → 切走 → 切回 → 应再发一次（能自动补翻）');
{
  const { Editor, calls, pending } = makeSandbox({ mode: 'fail_then_ok' });
  const { ed, data, tabId } = mount(Editor);

  // 第 1 次切到该配置 → 触发按需翻译
  const p1 = ed.translateSectionsOnDemand(tabId);
  await flush();
  check('T1 第1次切到确实发了请求', calls.length === 1, `calls=${calls.length}`);

  // 引擎不可用 → 抛异常（模拟 HTTP 层失败/网络不可达）
  pending[0].reject(new Error('EngineError: 翻译引擎未配置或不可达'));
  try { await p1; } catch (_) { /* 吞掉，函数内部应已 catch */ }
  await flush();

  check('T1 失败后不在 _secTried（否则永不补翻）',
    !ed._secTried.has(tabId), `_secTried=${[...ed._secTried]}`);
  check('T1 失败后已从 _secFlying 撤走（否则卡死发不出）',
    !ed._secFlying.has(tabId), `_secFlying=${[...ed._secFlying]}`);

  // 用户切走 → 切回（模拟：重新 openFile 该配置）
  const p2 = ed.translateSectionsOnDemand(tabId);
  await flush();
  check('T1 ★切回后【又发了一次】请求（这是最关键的一条）',
    calls.length === 2, `期望 2 次，实际 ${calls.length} 次`);

  // 这次引擎配好了 → 成功
  if (!pending[1]) {
    check('T1 切回后能拿到第2个请求的响应句柄', false,
      `pending 只有 ${pending.length} 个 —— 说明第2次请求根本没发出（变异体）`);
  } else {
    pending[1].resolve({
      ok: true, names_tr: { Alpha: '阿尔法', Beta: '贝塔' },
    });
    await p2;
    await flush();

    check('T1 成功后进 _secTried', ed._secTried.has(tabId), `_secTried=${[...ed._secTried]}`);
    check('T1 成功后译文写回 groups',
      data.groups[0].section_tr === '阿尔法' && data.groups[1].section_tr === '贝塔',
      `实际=${JSON.stringify(data.groups.map(g => g.section_tr))}`);
  }
}

// ---------------------------------------------------------------- T2
console.log('\nT2 请求在飞 → 切走 → 切回 → 只发 1 次（不能把一个请求变两个）');
{
  const { Editor, calls, pending } = makeSandbox({ mode: 'always_ok' });
  const { ed, data, tabId } = mount(Editor);

  const p1 = ed.translateSectionsOnDemand(tabId);
  await flush();
  check('T2 第1次发了请求', calls.length === 1, `calls=${calls.length}`);
  check('T2 请求在飞时 _secFlying 已标记（await 之前就标记）',
    ed._secFlying.has(tabId), `_secFlying=${[...ed._secFlying]}`);

  // 用户在请求还在飞的时候切走 → 切回
  const p2 = ed.translateSectionsOnDemand(tabId);
  await flush();
  check('T2 ★在飞期间切走再切回，只发 1 次',
    calls.length === 1, `期望 1 次，实际 ${calls.length} 次`);

  pending[0].resolve({ ok: true, names_tr: { Alpha: '阿尔法', Beta: '贝塔' } });
  await p1;
  await flush();

  check('T2 结束后 _secFlying 已清空', !ed._secFlying.has(tabId), `_secFlying=${[...ed._secFlying]}`);
}

// ---------------------------------------------------------------- T3
console.log('\nT3 成功后切走 → 切回 → 不再发（成功过就不再打扰）');
{
  const { Editor, calls, pending } = makeSandbox({ mode: 'always_ok' });
  const { ed, data, tabId } = mount(Editor);

  const p1 = ed.translateSectionsOnDemand(tabId);
  await flush();
  pending[0].resolve({ ok: true, names_tr: { Alpha: '阿尔法', Beta: '贝塔' } });
  await p1;
  await flush();
  check('T3 首次发了 1 次', calls.length === 1, `calls=${calls.length}`);
  check('T3 译文已写回', data.groups[0].section_tr === '阿尔法',
    `实际=${data.groups[0].section_tr}`);

  // 切走 → 切回
  await ed.translateSectionsOnDemand(tabId);
  await flush();
  check('T3 ★成功后切回不再发请求',
    calls.length === 1, `期望仍是 1 次，实际 ${calls.length} 次`);
}

// ---------------------------------------------------------------- T4
console.log('\nT4 附加：ok:false（引擎失败但不抛异常）也必须允许重试');
{
  const { Editor, calls, pending } = makeSandbox({ mode: 'always_ok' });
  const { ed, tabId } = mount(Editor);
  const p1 = ed.translateSectionsOnDemand(tabId);
  await flush();
  // 后端在引擎不可用时返回 HTTP 200 + ok:false（团队定的默认：不阻断）
  pending[0].resolve({ ok: false, translated: 0, skipped: 0, dropped: 0,
                       error: '翻译引擎未配置或不可达', names_tr: {} });
  await p1;
  await flush();
  check('T4 ok:false 后不进 _secTried',
    !ed._secTried.has(tabId), `_secTried=${[...ed._secTried]}`);
  check('T4 ok:false 后已撤出 _secFlying',
    !ed._secFlying.has(tabId), `_secFlying=${[...ed._secFlying]}`);
  const p2 = ed.translateSectionsOnDemand(tabId);
  await flush();
  check('T4 ★ok:false 后切回能重试（再发一次）',
    calls.length === 2, `期望 2 次，实际 ${calls.length}`);
  if (pending[1]) {
    pending[1].resolve({ ok: true, names_tr: { Alpha: '阿尔法', Beta: '贝塔' } });
    await p2;
  } else {
    check('T4 重试请求拿到了响应句柄', false, '第2次请求没发出（变异体）');
  }
}

// ---------------------------------------------------------------- T5
console.log('\nT5 附加：段名全都有译文时，连请求都不该发');
{
  const { Editor, calls } = makeSandbox({ mode: 'always_ok' });
  const ed = mount(Editor, 't5').ed;
  ed.currentData = { tab_id: 't5', data: {
    groups: [{ section: '[Alpha]', section_tr: '阿尔法' }] } };
  ed.rerender = () => {};
  await ed.translateSectionsOnDemand('t5');
  await flush();
  check('T5 全部命中缓存 → 0 次请求', calls.length === 0, `calls=${calls.length}`);
}

console.log(`\n=== 结果：PASS ${pass} / FAIL ${fail} ===`);
if (fail) {
  console.log('失败明细：');
  failures.forEach(f => console.log('  - ' + f));
  process.exit(1);
}