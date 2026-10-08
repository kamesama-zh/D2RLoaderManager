// 实跑三态逻辑：把 translateSectionsOnDemand 从 editor.js 里抽出来，
// 配上假的 API，用**真实执行**验证「成功不再发 / 失败允许重试」。
//
// 为什么要这个：静态断言只能钉「代码没被改回去」，证不了运行时行为。
// 而 team-lead 要求的核心恰恰是运行时行为 ——
//「失败后切回要能重试」这条，静态看代码是"看起来对"，跑起来才知道对不对。
//
// 用法：node tools/probe_h6g_tristate.mjs
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.dirname(HERE);
const SRC = fs.readFileSync(
  path.join(ROOT, "web", "static", "js", "editor.js"), "utf8");

/** 从 editor.js 里原样截出 translateSectionsOnDemand 的源码（不重写实现）。 */
function extractFn(header) {
  const i = SRC.indexOf(header);
  if (i < 0) throw new Error("找不到 " + header);
  const start = SRC.indexOf("{", i + header.length - 1);
  let depth = 0, j = start;
  for (; j < SRC.length; j++) {
    if (SRC[j] === "{") depth++;
    else if (SRC[j] === "}") { depth--; if (!depth) return SRC.slice(i, j + 1); }
  }
  throw new Error("花括号没配平");
}

const FN_SRC = extractFn("async translateSectionsOnDemand(tabId)");
// 只要**函数体**（去掉 `async translateSectionsOnDemand(tabId) {` 这一行头），
// 因为下面要用 new Function 包一层把 API 注入进去。
const BODY = (() => {
  const braceAt = FN_SRC.indexOf("{");
  return FN_SRC.slice(braceAt + 1, FN_SRC.lastIndexOf("}"));
})();

/** 用假 API 造一个 Editor 出来（实现代码一字不改）。 */
function makeEditor(api) {
  const E = {
    currentData: null,
    _secFlying: null,
    _secTried: null,
    _api: api,
    sectionStem(s) {                       // 与 editor.js 同款
      const t = String(s == null ? "" : s).trim();
      if (t.length >= 2 && t[0] === "[" && t[t.length - 1] === "]") {
        return t.slice(1, -1);
      }
      return t;
    },
    rerender() { E._rerendered = (E._rerendered || 0) + 1; },
  };
  // 真实现原样贴进来（只把 await API.translateNames 改成 this._api）
  const fn = new Function("return async function (tabId) {"
    + BODY.replace(/await API\.translateNames/g, "await this._api.translateNames")
    + "}");
  E.translateSectionsOnDemand = fn().bind(E);
  return E;
}

const data = () => ({ groups: [
  { section: "[alpha]", entries: [] },
  { section: "[beta]", entries: [] },
] });

let pass = 0, fail = 0;
function check(name, cond, detail) {
  if (cond) { pass++; console.log("  PASS " + name); }
  else { fail++; console.log("  FAIL " + name+ (detail ? "  -> " + detail : "")); }
}

const settle = () => new Promise(r => setTimeout(r, 5));

console.log("=== 1) 失败后切回：允许重试（team-lead 要求的核心）===");
{
  let calls = 0;
  const api = { translateNames: async () => {
    calls++;
    return { ok: false, error: "引擎未配置", names_tr: {} };  // 失败
  }};
  const E = makeEditor(api);
  E.currentData = { data: data() };
  await E.translateSectionsOnDemand("tab1");
  check("失败时发了 1 次请求", calls === 1, "calls=" + calls);
  check("★失败后不进 _tried（0 个）", E._secTried.size === 0,
        "tried=" + E._secTried.size);
  check("★失败后 _flying 已清空（0 个）", E._secFlying.size === 0,
        "flying=" + E._secFlying.size);

  await E.translateSectionsOnDemand("tab1");
  check("★★切回同一文件 → 又发了一次（引擎配好了就会真翻出来）",
        calls === 2, "calls=" + calls);
  E.translateSectionsOnDemand("tab1");
  await settle();
  check("★再切回还能重试（不是卡在「在飞」）", calls === 3, "calls=" + calls);
}

console.log("\n=== 2) 成功后切回：不再发请求 ===");
{
  let calls = 0;
  const api = { translateNames: async () => {
    calls++;
    return { ok: true, names_tr: { alpha: "甲", beta: "乙" } };
  }};
  const E = makeEditor(api);
  E.currentData = { data: data() };
  await E.translateSectionsOnDemand("tab1");
  check("成功时发了 1 次", calls === 1, "calls=" + calls);
  check("★成功后进了 _tried", E._secTried.has("tab1"), "tried=" + [...E._secTried]);
  check("★成功后 _flying 清空（无泄漏）", E._secFlying.size === 0,
        "flying=" + [...E._secFlying]);
  check("★译文已填进 groups", E.currentData.data.groups[0].section_tr === "甲",
        String(E.currentData.data.groups[0].section_tr));
  await E.translateSectionsOnDemand("tab1");
  check("★★成功后切回 → 不再发请求", calls === 1, "calls=" + calls);
}

console.log("\n=== 3) 请求在飞时切走再切回：不重复发 ===");
{
  let calls = 0, release;
  const gate = new Promise(r => { release = r; });
  const api = { translateNames: async () => {
    calls++;
    await gate;
    return { ok: true, names_tr: { alpha: "甲", beta: "乙" } };
  }};
  const E = makeEditor(api);
  E.currentData = { data: data() };
  const p1 = E.translateSectionsOnDemand("tab1");   // 不await，故意悬着
  await settle();
  E.translateSectionsOnDemand("tab1");             // 在飞时又切回来了
  await settle();
  check("★★在飞时切回 → 没有第二个请求（仍是 1 个）", calls === 1, "calls=" + calls);
  release();
  await p1;
  await settle();
}

console.log("\n=== 4) 全都有译文时：连请求都不发 ===");
{
  let calls = 0;
  const api = { translateNames: async () => { calls++; return { ok: true, names_tr: {} }; }};
  const E = makeEditor(api);
  const d = data();
  d.groups.forEach(g => { g.section_tr = "已有"; });     // 全部命中缓存
  E.currentData = { data: d };
  await E.translateSectionsOnDemand("tab1");
  check("全都有译文 → 0 个请求", calls === 0, "calls=" + calls);
  check("全都有译文 → 也不进 _tried（下次有新段名还能翻）",
        E._secTried.size === 0, "tried=" + E._secTried.size);
}

console.log("\n=== 5) 等的过程中切到别的文件：不把译文写错文件 ===");
{
  const api = { translateNames: async () => {
    return { ok: true, names_tr: { alpha: "甲", beta: "乙" } };
  }};
  const E = makeEditor(api);
  const mine = data();
  E.currentData = { data: mine };
  const p = E.translateSectionsOnDemand("tab1");
  E.currentData = { data: data() };        // 立刻切到"别的文件"
  await p;
  // 用 !x 判"空"：section_tr 初始是 **undefined**（不是 ""），
  // 写死 === "" 会把这个用例变成永远红的死断言。
  check("已切走 → 原文件数据没被动过", !mine.groups[0].section_tr,
        String(mine.groups[0].section_tr));
}

console.log("\n=== 6) 引擎抛异常（网络炸了）：也允许重试 ===");
{
  let calls = 0;
  const api = { translateNames: async () => {
    calls++;
    throw new Error("网络炸了");
  }};
  const E = makeEditor(api);
  E.currentData = { data: data() };
  await E.translateSectionsOnDemand("tab1");
  check("抛异常后 _flying 清空", E._secFlying.size === 0,
        "flying=" + [...E._secFlying]);
  check("抛异常后不进 _tried", E._secTried.size === 0,
        "tried=" + [...E._secTried]);
  await E.translateSectionsOnDemand("tab1");
  check("★抛异常后切回 → 允许重试", calls === 2, "calls=" + calls);
}

const total = pass + fail;
console.log("\n共 " + total + " 项：通过 " + pass + "，失败 " + fail);
process.exit(fail ? 1 : 0);