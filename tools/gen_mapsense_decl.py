# -*- coding: utf-8 -*-
"""生成 ruffneckk-mapsense.toml 的玩家声明（维护工具）。

为什么要生成：这配置有 100+ 个键，其中 70 个以前走 auto_append 自动补，
label 直接是英文键名（`shape（monsters.minion）`）。逐个手写太容易漏，
这里用「真实键清单 × 中文表」生成，并在结尾断言**每个真实键都有中文名**，
漏一个就直接报错。

用法：python tools/gen_mapsense_decl.py [--write]

为什么要有这个工具而不是直接手写那个 JSON：这配置 100+ 个键，
手写必然漏（漏了就在页面上变成英文键名）。这里「真实键清单 × 中文表」
生成，漏一个直接报错退出。插件升级加了新键时，在下面的 ITEMS 里补一行
中文名再重跑即可；不改 ITEMS 直接改 JSON 也可以，但下次重跑会被覆盖。
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from configview import config_model                     # noqa: E402
from configview.player_options import _flatten_lines    # noqa: E402

CFG = os.path.join(r"H:\gamess\Diablo3.3\d2rloader\config",
                   "ruffneckk-mapsense.toml")
OUT = os.path.join(ROOT, "configview", "player_options_builtin",
                   "ruffneckk-mapsense.toml.json")

# ---------- 统一术语（与游戏内 MapSense 面板、D2 中文习惯对齐）----------
SHAPE = [
    {"value": "dot", "label": "圆点"},
    {"value": "player_cross", "label": "十字"},
    {"value": "x", "label": "叉号"},
]
IMM_STYLE = [
    {"value": "split_halo", "label": "分段光环"},
    {"value": "colored_i", "label": "元素字母"},
]
IMM_STYLE_DESC = ("分段光环：光环按不同元素的比例分段上色；"
                  "元素字母：在标记上写出元素首字。")
LINE_MODE = [
    {"value": "direct", "label": "直接连线"},
    {"value": "gps_walk", "label": "步行路线"},
    {"value": "gps_teleport", "label": "传送路线"},
]
LINE_MODE_DESC = ("直接连线：穿墙画一条直线；步行路线：沿能走的路画；"
                  "传送路线：允许把可用传送点算进去。")
THEME = [
    {"value": "sanctuary_gold", "label": "圣域金"},
    {"value": "hellfire", "label": "地狱火"},
    {"value": "horadric_sand", "label": "赫拉迪姆砂"},
    {"value": "arcane_sanctuary", "label": "奥术圣所"},
    {"value": "tristram_moon", "label": "崔斯特瑞姆月夜"},
    {"value": "kurast_jade", "label": "库拉斯特翡翠"},
    {"value": "necromancer_bone", "label": "死灵骨白"},
    {"value": "harrogath_frost", "label": "哈洛加斯霜寒"},
    {"value": "blood_moor", "label": "鲜血荒原"},
    {"value": "high_contrast", "label": "高对比"},
]

# 元素：键名 → (中文, 说明里用)
ELEM = {
    "physical": "物理", "fire": "火焰", "cold": "冰霜",
    "lightning": "闪电", "poison": "毒素", "magic": "魔法",
}

# 数值范围（只是界面上的护栏，插件自己还有一层校验）
R_SIZE = (1, 120)
R_THICK = (0.5, 20)
R_NAME = (6, 160)
R_IMM = (2, 60)
R_HALO = (0.5, 12)
R_LINE = (0.5, 12)
R_OPACITY = (0, 1)
R_SCALE = (0.25, 4)
R_FPS = (15, 240)
R_POS = (0, 1)

# ---------- (key, label, extra) ----------
# extra 里写 choices / min / max / unit / desc / advanced；类型由值自动判
ITEMS = {
    # 基础
    "general.enabled": ("启用地图增强", {
        "desc": "MapSense 总开关。关掉后游戏回到原版小地图，下面所有标记都不再显示。"}),
    "general.reveal_map": ("进入新区域自动展开全图", {
        "desc": "走进新区域时直接把整张地图点亮，不用再跑图探路。"
                "关掉只是不再继续揭开，已经点亮的部分不会收回。"}),
    "overlay.opacity": ("地图层不透明度", {
        "min": R_OPACITY[0], "max": R_OPACITY[1],
        "desc": "越低越透，越能看清底下的游戏画面。"}),
    "overlay.scale": ("地图层缩放", {"min": R_SCALE[0], "max": R_SCALE[1]}),
    "overlay.frame_rate": ("地图层刷新帧率", {
        "min": R_FPS[0], "max": R_FPS[1], "unit": "fps",
        "desc": "地图层每秒重画几次。低配机器调低能省性能，和游戏帧率不必一致。"}),
    "overlay.follow_native_automap": ("地图层跟随原版小地图（兼容项）", {
        "advanced": True,
        "desc": "插件说明里写着这是为兼容旧版本保留的键 —— MapSense 的标记本来"
                "就跟着游戏自带小地图走，改它一般没有效果，保持开启即可。"}),
    "overlay.diagnostic_preview": ("旧版诊断场景开关", {
        "advanced": True,
        "desc": "插件说明：为兼容 schema 2 保留的旧键，保持关闭。排查问题时才需要改它。"}),

    # 怪物标记
    "monsters.enabled": ("显示怪物标记", {
        "desc": "把附近怪物画在小地图上；下面按怪物档次分别调形状、颜色、大小。"}),
    "monsters.normal.shape": ("普通怪 · 标记形状", {"choices": SHAPE}),
    "monsters.normal.color": ("普通怪 · 标记颜色", {}),
    "monsters.normal.size": ("普通怪 · 标记大小", {"min": R_SIZE[0], "max": R_SIZE[1]}),
    "monsters.minion.shape": ("喽啰 · 标记形状", {
        "choices": SHAPE, "desc": "金色精英身边的随从小怪。"}),
    "monsters.minion.color": ("喽啰 · 标记颜色", {}),
    "monsters.minion.size": ("喽啰 · 标记大小", {"min": R_SIZE[0], "max": R_SIZE[1]}),
    "monsters.minion.thickness": ("喽啰 · 标记粗细", {
        "min": R_THICK[0], "max": R_THICK[1], "desc": "标记线条的粗细；圆点形状用不到。"}),
    "monsters.champion.shape": ("冠军怪 · 标记形状", {
        "choices": SHAPE, "desc": "蓝色名字的成组精英（Champion）。"}),
    "monsters.champion.color": ("冠军怪 · 标记颜色", {}),
    "monsters.champion.size": ("冠军怪 · 标记大小", {"min": R_SIZE[0], "max": R_SIZE[1]}),
    "monsters.champion.thickness": ("冠军怪 · 标记粗细", {
        "min": R_THICK[0], "max": R_THICK[1], "desc": "标记线条的粗细；圆点形状用不到。"}),
    "monsters.unique.shape": ("金色精英 · 标记形状", {
        "choices": SHAPE, "desc": "金色名字的独有怪（Unique）及其小队。"}),
    "monsters.unique.color": ("金色精英 · 标记颜色", {}),
    "monsters.unique.size": ("金色精英 · 标记大小", {"min": R_SIZE[0], "max": R_SIZE[1]}),
    "monsters.unique.thickness": ("金色精英 · 标记粗细", {
        "min": R_THICK[0], "max": R_THICK[1], "desc": "标记线条的粗细；圆点形状用不到。"}),
    "monsters.super_unique_boss.shape": ("固定首领 · 标记形状", {
        "choices": SHAPE, "desc": "有固定名字的关卡首领（Super Unique / Boss）。"}),
    "monsters.super_unique_boss.color": ("固定首领 · 标记颜色", {}),
    "monsters.super_unique_boss.size": ("固定首领 · 标记大小",
                                        {"min": R_SIZE[0], "max": R_SIZE[1]}),
    "monsters.super_unique_boss.thickness": ("固定首领 · 标记粗细", {
        "min": R_THICK[0], "max": R_THICK[1], "desc": "标记线条的粗细；圆点形状用不到。"}),
    "monsters.super_unique_boss.show_names": ("显示固定首领名字", {
        "desc": "直接在地图上写出首领的全名。"}),
    "monsters.super_unique_boss.name_color": ("首领名字颜色", {}),
    "monsters.super_unique_boss.name_size": ("首领名字字号", {
        "min": R_NAME[0], "max": R_NAME[1]}),

    # 免疫抗性
    "immunities.enabled": ("标记元素免疫", {
        "desc": "免疫某种伤害的怪物，身上会带出对应元素颜色的记号。"}),
    "immunities.style": ("免疫记号样式", {"choices": IMM_STYLE,
                                       "desc": IMM_STYLE_DESC}),
    "immunities.indicator_size": ("免疫记号大小", {"min": R_IMM[0], "max": R_IMM[1]}),
    "immunities.halo_thickness": ("免疫光环粗细", {"min": R_HALO[0], "max": R_HALO[1]}),

    # 投射物
    "missiles.enabled": ("显示投射物", {
        "desc": "把飞行的箭矢、法术按元素类型标出来。"}),

    # 场景物体
    "objects.enabled": ("标记场景物体", {
        "desc": "标出出口、传送站、神龛、箱子、武器架等可交互东西。"}),
    "objects.exit_labels.enabled": ("显示出口名称", {}),
    "objects.waypoint_labels.enabled": ("显示传送站名称", {
        "desc": "小地图上给传送站（Waypoint）写上名字。"}),
    "objects.shrine_labels.enabled": ("显示神龛名称", {}),
    "objects.chests.enabled": ("标记箱子", {}),
    "objects.chests.outline_color": ("箱子 · 外框颜色", {}),
    "objects.chests.interior_color": ("箱子 · 内填充颜色", {}),
    "objects.chests.locked_accent_color": ("箱子 · 上锁标记颜色", {
        "desc": "上锁箱子额外加的颜色；设成全透明就不显示。"}),
    "objects.chests.trapped_accent_color": ("箱子 · 带陷阱标记颜色", {}),
    "objects.super_chests.enabled": ("标记特殊箱子", {
        "desc": "特殊掉落箱（如地狱熔炉、藏宝室一类）。"}),
    "objects.super_chests.stars_enabled": ("给特殊箱子画星星", {}),
    "objects.armor_racks.enabled": ("标记防具架", {}),
    "objects.weapon_racks.enabled": ("标记武器架", {}),

    # 导航
    "navigation.waypoint.enabled": ("显示去传送站的路线", {}),
    "navigation.progression.enabled": ("显示剧情推进路线", {
        "desc": "沿剧情走向画出「下一步该去哪」的连线。"}),
    "navigation.quests.enabled": ("显示任务目标路线", {}),
    "navigation.line_thickness": ("路线粗细", {"min": R_LINE[0], "max": R_LINE[1]}),

    # 高级 · 自定义路线
    "navigation.custom_levels.enabled": ("自定义目标路线", {
        "advanced": True,
        "desc": "给指定区域常驻画导航线。目标列表（targets）是带结构的条目，"
                "本页只提供开关；要增删目标请用文本编辑器改配置文件，改完重启游戏。"}),
    "navigation.custom_levels.line_mode": ("自定义路线 · 画法", {
        "advanced": True, "choices": LINE_MODE, "desc": LINE_MODE_DESC}),
    "navigation.routing.adapt_to_mod_connections": ("按模组地图连通性规划路线", {
        "advanced": True,
        "desc": "让路线计算认模组新增/改动的区域连接；关掉只按原版连接算。"}),
    "navigation.routing.town_shortcuts": ("使用城镇捷径", {
        "advanced": True,
        "desc": "允许走绿洲码头 → 崔凡克这类模组捷径。"}),

    # 高级 · 游戏内菜单
    "menu.visible": ("进入游戏时显示地图菜单", {
        "desc": "MapSense 自带设置面板的显隐；这个面板在游戏里也能用快捷键叫出来。"}),
    "menu.theme": ("游戏内面板配色", {"choices": THEME}),
    "menu.interface_scale": ("游戏内面板缩放", {
        "desc": "填 automatic 跟随游戏窗口自动缩放；也可以填倍数（如 1.25）。"}),
    "menu.show_launcher": ("显示小启动按钮", {
        "desc": "面板收起来时，屏幕上留一个可拖动的小按钮，用来再叫出面板。"}),
    "menu.remember_position": ("记住面板位置", {
        "desc": "拖动结束后把位置写回这个文件，下次进来还是原位。"}),
    "menu.position_x": ("面板横向位置", {"min": R_POS[0], "max": R_POS[1]}),
    "menu.position_y": ("面板纵向位置", {"min": R_POS[0], "max": R_POS[1]}),

    # 高级 · 诊断
    "diagnostics.enabled": ("输出诊断日志", {
        "advanced": True,
        "desc": "给作者反馈问题时才开：会在插件目录写运行日志，平时关着。"}),
}

# 元素配色/大小（免疫、投射物、标签、各架子）——同一套措辞，批量补
for elem, cn in ELEM.items():
    base = "immunities." + elem
    ITEMS[base] = ("%s免疫颜色" % cn, {})
    ITEMS["missiles.%s.color" % elem] = ("%s投射物 · 颜色" % cn, {})
    ITEMS["missiles.%s.size" % elem] = ("%s投射物 · 标记大小" % cn,
                                       {"min": R_SIZE[0], "max": R_SIZE[1]})
for sec, cn in (("exit_labels", "出口"), ("waypoint_labels", "传送站"),
                ("shrine_labels", "神龛")):
    ITEMS["objects.%s.color" % sec] = ("%s名称颜色" % cn, {})
    ITEMS["objects.%s.size" % sec] = ("%s名称字号" % cn,
                                     {"min": R_NAME[0], "max": R_NAME[1]})
for sec, cn in (("chests", "箱子"), ("super_chests", "特殊箱子的星星"),
                ("armor_racks", "防具架"), ("weapon_racks", "武器架")):
    for suffix, tail in (("color", "颜色"), ("size", "标记大小")):
        k = "objects.%s.%s" % (sec, suffix)
        if k in ITEMS:
            continue
        ITEMS[k] = ("%s · %s" % (cn, tail), {"min": R_SIZE[0], "max": R_SIZE[1]})
ITEMS["objects.chests.size"] = ("箱子 · 标记大小", {"min": R_SIZE[0], "max": R_SIZE[1]})
ITEMS["objects.super_chests.stars_color"] = ("特殊箱子的星星 · 颜色", {})
ITEMS["objects.super_chests.stars_size"] = ("特殊箱子的星星 · 大小",
                                            {"min": R_SIZE[0], "max": R_SIZE[1]})
for sec, cn in (("waypoint", "去传送站"), ("progression", "剧情推进"),
                ("quests", "任务目标")):
    ITEMS["navigation.%s.line_mode" % sec] = ("%s路线 · 画法" % cn,
                                             {"choices": LINE_MODE,
                                              "desc": LINE_MODE_DESC})
    ITEMS["navigation.%s.color" % sec] = ("%s路线 · 颜色" % cn, {})
ITEMS["navigation.custom_levels.color"] = ("自定义路线 · 颜色", {"advanced": True})

GROUPS = [
    ("base", "基础与地图层", ["general.", "overlay."]),
    ("monsters", "怪物标记", ["monsters."]),
    ("immunities", "元素免疫", ["immunities."]),
    ("missiles", "投射物", ["missiles."]),
    ("objects", "场景物体", ["objects."]),
    ("nav", "导航路线", ["navigation.waypoint.", "navigation.progression.",
                       "navigation.quests.", "navigation.line_thickness"]),
    ("navplus", "自定义路线 / 捷径（高级）", ["navigation.custom_levels.",
                                        "navigation.routing."]),
    ("menu", "游戏内面板（高级）", ["menu."]),
    ("diag", "诊断（高级）", ["diagnostics."]),
]
ADV_GROUPS = {"navplus", "menu", "diag"}

HIDE = [
    "schema_version",
    # 多行「带结构的数组」：本页不提供编辑（见 custom_levels.enabled 的说明），
    # 隐藏而不是摆一个改不动的文本框。
    "navigation.custom_levels.targets",
    "navigation.routing.overrides",
]


def vtype_of(hit):
    vt = hit["vtype"]
    val = str(hit["value"])
    if vt == "bool":
        return "bool"
    if vt == "number":
        return "number"
    if val.startswith("#"):
        return "color"
    return "text"


def main(write=False):
    txt = io.open(CFG, encoding="utf-8").read()
    lines, _meta = config_model.parse(txt)
    flat = _flatten_lines(lines)
    real = []
    for (sec, k), hit in flat.items():
        if k.startswith("{"):            # 多行数组里的行内表，不是独立选项
            continue
        real.append(((sec + "." + k) if sec else k, hit))

    # 隐藏的键不显示，不需要中文名（但也不能漏进分组）
    missing = [k for k, _ in real if k not in ITEMS and k not in HIDE]
    if missing:
        print("!! 这些真实键还没有中文名：")
        for k in missing:
            print("   ", k)
        sys.exit(1)

    placed = set()
    groups = []
    for gid, gname, prefixes in GROUPS:
        opts = []
        for k, hit in real:
            if k in HIDE or k in placed:
                continue
            if not any(k == p or k.startswith(p) for p in prefixes):
                continue
            label, extra = ITEMS[k]
            # 有 choices 就是下拉（形状 / 样式 / 画法 / 主题）；
            # 没 choices 就按文件里的真实值判类型（bool / number / color / text）
            typ = "select" if extra.get("choices") else vtype_of(hit)
            o = {"key": k, "label": label, "type": typ}
            if typ == "select":
                o["choices"] = extra["choices"]
            for f in ("min", "max", "unit", "desc"):
                if extra.get(f) is not None:
                    o[f] = extra[f]
            if extra.get("advanced"):
                o["advanced"] = True
            # 按本组是否有 advanced 决定整组是否进「更多选项」
            opts.append(o)
            placed.add(k)
        if opts:
            g = {"id": gid, "name": gname, "options": opts}
            if gid in ADV_GROUPS:
                g["advanced"] = True
            groups.append(g)

    unplaced = [k for k, _ in real if k not in placed and k not in HIDE]
    if unplaced:
        print("!! 这些键没被任何分组收进去：", unplaced)
        sys.exit(1)

    decl = {
        "version": 1,
        "target": "ruffneckk-mapsense.toml",
        "title": "地图标记与开图（MapSense）",
        "hide_keys": HIDE,
        "groups": groups,
        # 插件升级新增的键照样自动出现（会是英文 + 标「未翻译」），
        # 但已知的 100+ 个键都在上面有中文名
        "auto_append": True,
        "auto_append_target": "base",
        # 插件认得、但当前配置里还没生成的键：以后插件把它写进文件时，
        # 自动补出来的行也是中文，而不是「start menu open」这种英文。
        "label_map": {
            "start_menu_open": "进游戏时自动打开面板",
            "detection_radius": "怪物探测半径",
            "features_enabled": "功能开关（旧键）",
        },
    }
    text = json.dumps(decl, ensure_ascii=False, indent=1) + "\n"
    n_opt = sum(len(g["options"]) for g in groups)
    print("分组", len(groups), "· 选项", n_opt, "· 隐藏", len(HIDE))
    for g in groups:
        print("  %-34s %3d 项%s" % (g["name"], len(g["options"]),
                                    "（高级）" if g.get("advanced") else ""))
    if write:
        io.open(OUT, "w", encoding="utf-8", newline="\n").write(text)
        print("写入", OUT)
    return decl


if __name__ == "__main__":
    main("--write" in sys.argv)
