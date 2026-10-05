// 只读复现（第 2 步）：用真实 JS 语义求值内联 onclick 里的字符串字面量，
// 看浏览器最终传给 Versions.detail() 的路径是否还等于后端给的原值。
const fs = require("fs");
const items = JSON.parse(fs.readFileSync("build/pack_attr.json", "utf8"));

const re = /Versions\.detail\('([\s\S]*)'\)"/;

let bad = 0;
for (const it of items) {
  const m = it.attr.match(re);
  if (!m) { console.log("属性解析失败:", it.attr); continue; }
  // 关键：浏览器把内联属性当 JS 源码解析，这里用同语义求值
  let got;
  try {
    got = new Function("return '" + m[1] + "'")();
  } catch (e) {
    got = `<语法错误: ${e.message}>`;
  }
  const ok = got === it.path;
  if (!ok) bad++;
  console.log("-".repeat(70));
  console.log("label      :", JSON.stringify(it.label));
  console.log("后端 path  :", JSON.stringify(it.path), "  isdir=", it.isdir);
  console.log("渲染属性    :", it.attr);
  console.log("JS 收到     :", JSON.stringify(got));
  console.log("一致?       :", ok ? "一致" : "★ 不一致 → 后端 isdir=False → 404「档案目录不存在」");
}
console.log("\n共", items.length, "条，其中", bad, "条会被改写成不存在的路径");
