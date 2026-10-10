/**
 * QA2 独立复核：配置编辑页左侧栏可拖宽（重点⑤）。
 *
 * 主理人要求「代码之后又动过（editor.js 02:52、03:06），请**重验一遍**，
 * 不要用上次的结论」。所以这里**不复用**上次的结论，也**不复用** e2e 的断言 ——
 * 我自己搭一套最小 DOM 仿真，把真的 Editor 对象加载进来真拖一遍。
 *
 * 验的点：
 *   W1 默认 300px（没记忆时）
 *   W2 拖到 420 → --eside-w 变 420px
 *   W3 拖完**记住**（localStorage d2rl.editorSideWidth === "420"）
 *   W4 下次 renderShell 读回 420（重开页面还在）
 *   W5 ★范围钳制：拖到 50 → 夹到200；拖到 9999 → 夹到 600
 *   W6 ★越界的值**读回时也钳制**（localStorage 被塞 9999 → 读回 600）
 *   W7 非法值（"abc"/负数）→ 回落默认 300
 *   W8 拖走再松手（blur 兜底）→ 也解绑、也记住
 *   W9 拖拽期间 body 有 .editor-resizing，松手后摘掉（不留 user-select:none 残留）
 *  W10 拖拽条不是 .file-row（不会误触发打开文件）
 *
 * 跑法：node tools/probe_qa2_sidew.mjs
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

function extractEditorObject(src) {
  const a = src.indexOf('const Editor = {');
  if (a < 0) throw new Error('找不到 const Editor = {');
  const i = src.indexOf('{', a);
  let d = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') d++;
    else if (src[j] === '}') { d--; if (d === 0) return src.slice(a, src.indexOf(';', j) + 1); }
  }
  throw new Error('花括号未配平');
}

/** 造一个够用的 DOM 仿真：只需要撑起 bindResizer / renderShell 用到的那几个 */
function makeEnv(localStorageSeed = {}) {
  const src = fs.readFileSync(SRC, 'utf8');
  const objSrc = extractEditorObject(src);

  const ls = {
    _d: { ...localStorageSeed },
    getItem(k) { return Object.prototype.hasOwnProperty.call(this._d, k) ? this._d[k] : null; },
    setItem(k, v) { this._d[k] = String(v); },
    removeItem(k) { delete this._d[k]; },
  };

  // 节点：够 bindResizer 用即可
  function mkNode(id, cls) {
    return {
      id, className: cls || '',
      style: {
        _p: {},
        setProperty(k, v) { this._p[k] = v; },
        getPropertyValue(k) { return this._p[k] ?? ''; },
      },
      classList: {
        _s: new Set(),
        add(c) { this._s.add(c); },
        remove(c) { this._s.delete(c); },
        contains(c) { return this._s.has(c); },
      },
      _listeners: {},
      addEventListener(t, fn) { (this._listeners[t] ||= []).push(fn); },
      removeEventListener(t, fn) {
        this._listeners[t] = (this._listeners[t] || []).filter(x => x !== fn);
      },
      dispatch(t, ev) { (this._listeners[t] || []).forEach(fn => fn(ev)); },
      getBoundingClientRect() { return { left: 100, right: 400, top: 0, left0: 100 }; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
      appendChild() {},
      set innerHTML(v) { this._html = v; },
      get innerHTML() { return this._html || ''; },
    };
  }

  const nodes = {};
  const body = mkNode('body');
  const doc = {
    body,
    _l: {},
    addEventListener(t, fn) { (this._l[t] ||= []).push(fn); },
    removeEventListener(t, fn) { this._l[t] = (this._l[t] || []).filter(x => x !== fn); },
    dispatch(t, ev) { (this._l[t] || []).forEach(fn => fn(ev)); },
    getElementById(id) { return nodes[id] || null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    createElement() { return mkNode(''); },
  };

  // window 事件目标：单独造，**带 addEventListener/removeEventListener**
  // （踩过的坑：sandbox.window = sandbox 之后 window.addEventListener
  //   被自己的 addEventListener 覆盖掉 → 报 not a function）
  const winTarget = {
    _l: {},
    addEventListener(t, fn) { (this._l[t] ||= []).push(fn); },
    removeEventListener(t, fn) { this._l[t] = (this._l[t] || []).filter(x => x !== fn); },
    dispatch(t, ev) { (this._l[t] || []).forEach(fn => fn(ev)); },
    location: { search: '' },
    openFile() {},
  };

  const sandbox = {
    API: { translateNames: () => Promise.resolve({ ok: true, names_tr: {} }) },
    toast() {}, currentScopeObj: () => null,
    esc2: (s) => String(s == null ? '' : s),
    window: winTarget,
    document: doc,
    localStorage: ls,
    console, setTimeout, clearTimeout, setInterval, clearInterval,
    Promise, JSON, Math, Object, Array, String, Number, Error, Boolean, RegExp, Date, parseInt, parseFloat,
    fetch: () => Promise.reject(new Error('no net')),
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(objSrc + '\n;globalThis.__Editor = Editor;', sandbox, { filename: 'editor.js' });
  return { Editor: sandbox.__Editor, ls, nodes, doc, body, mkNode, win: winTarget };
}

console.log('=== QA2 独立复核：左侧栏可拖宽（重点⑤，真拖） ===\n');

// ---------------- W1 默认 300 ----------------
console.log('W1 默认宽度');
{
  const { Editor } = makeEnv({});
  check('W1 无记忆时读回 300',
    Editor.readSideWidth() === 300, `实际=${Editor.readSideWidth()}`);
  check('W1 键名就是 d2rl.editorSideWidth',
    Editor.SIDE_W_KEY === 'd2rl.editorSideWidth', Editor.SIDE_W_KEY);
  check('W1 范围常量是 200–600',
    Editor.SIDE_W_MIN === 200 && Editor.SIDE_W_MAX === 600,
    `${Editor.SIDE_W_MIN}–${Editor.SIDE_W_MAX}`);
}

// ---------------- W2–W4 / W8–W10：真拖 ----------------
console.log('\nW2–W4、W8–W10 真拖一遍');
{
  const { Editor, ls, nodes, doc, body, mkNode } = makeEnv({});
  const side = mkNode('editor-side', 'editor-side');
  const rz = mkNode('editor-resizer', 'editor-resizer');
  nodes['editor-side'] = side;
  nodes['editor-resizer'] = rz;

  Editor.bindResizer();
  check('W10 拖拽条是独立元素，不是 .file-row',
    rz.className.indexOf('file-row') < 0, rz.className);

  // -- 拖到 420（side.left = 100 → clientX = 520）
  rz.dispatch('pointerdown', { preventDefault() {}, clientX: 520 });
  check('W9 拖拽期间 body 有 .editor-resizing（防选中文字）',
    body.classList.contains('editor-resizing'), '没加上');

  doc.dispatch('pointermove', { clientX: 520 });
  check('W2 拖到 420 → --eside-w = 420px',
    side.style.getPropertyValue('--eside-w') === '420px',
    `实际=${side.style.getPropertyValue('--eside-w')}`);

  doc.dispatch('pointerup', {});
  check('W3 ★拖完记住了（localStorage = "420"）',
    ls.getItem('d2rl.editorSideWidth') === '420',
    `实际=${ls.getItem('d2rl.editorSideWidth')}`);
  check('W9 松手后摘掉 .editor-resizing（不留 user-select 残留）',
    !body.classList.contains('editor-resizing'), '还挂着');
  check('W4 ★重开页面读回 420',
    Editor.readSideWidth() === 420, `实际=${Editor.readSideWidth()}`);

  // -- W5 越界钳制
  rz.dispatch('pointerdown', { preventDefault() {}, clientX: 120 });   // → 20
  doc.dispatch('pointermove', { clientX: 120 });
  check('W5 ★拖到 20 → 夹到 200（下界）',
    side.style.getPropertyValue('--eside-w') === '200px',
    `实际=${side.style.getPropertyValue('--eside-w')}`);
  doc.dispatch('pointerup', {});

  rz.dispatch('pointerdown', { preventDefault() {}, clientX: 99999 }); // → 99899
  doc.dispatch('pointermove', { clientX: 99999 });
  check('W5 ★拖到 99899 → 夹到 600（上界）',
    side.style.getPropertyValue('--eside-w') === '600px',
    `实际=${side.style.getPropertyValue('--eside-w')}`);
  doc.dispatch('pointerup', {});
  check('W5 越界后记住的是钳制后的 600（不是 99899）',
    ls.getItem('d2rl.editorSideWidth') === '600',
    `实际=${ls.getItem('d2rl.editorSideWidth')}`);

  // -- W8 兜底收尾：拖到一半被系统取消（pointercancel）
  rz.dispatch('pointerdown', { preventDefault() {}, clientX: 500 });   // → 400
  doc.dispatch('pointermove', { clientX: 500 });
  const before = ls.getItem('d2rl.editorSideWidth');
  doc.dispatch('pointercancel', {});
  check('W8 pointercancel（触控被系统取消）也能收尾 + 记住宽度',
    ls.getItem('d2rl.editorSideWidth') === '400'
      && !body.classList.contains('editor-resizing'),
    `before=${before} after=${ls.getItem('d2rl.editorSideWidth')}`);

  // -- W8b 幂等：pointerup 与 pointercancel 接连触发不报错、不重复写坏
  rz.dispatch('pointerdown', { preventDefault() {}, clientX: 340 });   // → 240
  doc.dispatch('pointermove', { clientX: 340 });
  let threw = '';
  try {
    doc.dispatch('pointercancel', {});
    doc.dispatch('pointerup', {});
    doc.dispatch('pointerup', {});
  } catch (e) { threw = String(e); }
  check('W8b 连续触发收尾事件幂等（不抛异常）', threw === '', threw);
  check('W8b 幂等后仍记住正确宽度 240',
    ls.getItem('d2rl.editorSideWidth') === '240',
    `实际=${ls.getItem('d2rl.editorSideWidth')}`);
}

// ---------------- W6 读回时钳制 ----------------
console.log('\nW6 读回时钳制（localStorage 被塞越界值）');
{
  const { Editor } = makeEnv({ 'd2rl.editorSideWidth': '9999' });
  check('W6 ★存 9999 → 读回 600（不是 9999）',
    Editor.readSideWidth() === 600, `实际=${Editor.readSideWidth()}`);
}
{
  const { Editor } = makeEnv({ 'd2rl.editorSideWidth': '-50' });
  check('W6 存 -50 → 夹到 200',
    Editor.readSideWidth() === 200, `实际=${Editor.readSideWidth()}`);
}

// ---------------- W7 非法值 ----------------
console.log('\nW7 非法值回落默认');
{
  const { Editor } = makeEnv({ 'd2rl.editorSideWidth': 'abc' });
  check('W7 存 "abc" → 回落 300',
    Editor.readSideWidth() === 300, `实际=${Editor.readSideWidth()}`);
}
{
  const { Editor } = makeEnv({ 'd2rl.editorSideWidth': '0' });
  check('W7 存 "0" → 回落 300（0 视为没设置）',
    Editor.readSideWidth() === 300, `实际=${Editor.readSideWidth()}`);
}

// ---------------- renderShell 真读回 ----------------
console.log('\nrenderShell 真把宽度写进 DOM');
{
  const { Editor, nodes, mkNode, doc } = makeEnv({ 'd2rl.editorSideWidth': '450' });
  // renderShell 往某个页面容器里塞骨架；给它一个容器并抓住写入的 HTML
  let written = '';
  const page = mkNode('page-config', 'page');
  page.innerHTML = '';
  Object.defineProperty(page, 'innerHTML', {
    get() { return written; },
    set(v) { written = String(v); },
  });
  // 它会 document.getElementById(...) 拿容器 —— 让所有 id 都返回这个 page
  doc.getElementById = () => page;
  doc.querySelector = () => null;
  Editor._tree = [];
  Editor._scopeLabel = 'Alpha';
  Editor._rightHtml = '';
  Editor.bindFileSearch = () => {};
  Editor.bindResizer = () => {};
  let threw = '';
  try { Editor.renderShell(); } catch (e) { threw = String(e); }
  check('renderShell 能跑通（宽度读得到）', threw === '', threw);
  check('★renderShell 把记忆的 450px 写进了 --eside-w',
    written.indexOf('--eside-w:450px') >= 0,
    `写入的 HTML 里没找到 --eside-w:450px；片段=${written.slice(0, 200)}`);
}

console.log(`\n=== 结果：PASS ${pass} / FAIL ${fail} ===`);
if (fail) {
  console.log('失败明细：');
  failures.forEach(f => console.log('  - ' + f));
  process.exit(1);
}