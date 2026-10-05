// 一次性复现脚本：插件页「配置」链接的内联 onclick 是否会把 Windows 路径反斜杠吞掉
// 用法： node repro_inline_onclick.js
const path = require("path");

// 前端真实实现（app.js::esc2）
function esc2(s) {
  if (s == null) return "";
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

// 后端真实产出的 config_path（Windows 上 os.path.join 用反斜杠）
const configPath = "H:\\gamess\\D2r3.29777\\d2rloader\\config\\bindandsummon.toml";

// 前端真实模板（plugins.js::renderList）
const attr = `onclick="Plugins.openConfig('${esc2(configPath)}')"`;

console.log("后端给出的 config_path :", configPath);
console.log("渲染出的 HTML 属性      :", attr);

const m = attr.match(/openConfig\('(.*)'\)/);
const received = eval("'" + m[1] + "'");
console.log("JS 字符串字面量求值后    :", received);
console.log("与原值是否相同          :", received === configPath);
const ctrl = Array.from(received).map(c => c.charCodeAt(0)).filter(n => n < 32);
console.log("被吃掉的转义字符码点    :", ctrl, ctrl.map(n => JSON.stringify(String.fromCharCode(n))));
