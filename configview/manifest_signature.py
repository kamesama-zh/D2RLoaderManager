# -*- coding: utf-8 -*-
"""清单签名（T11）：发布机签名 → 客户端验签 → 无签名照常用但标注。

## 文件形态

发布时在 `manifest.json` 旁边放一个 `manifest.json.sig`（64 字节签名的
hex 文本，512 字符 + 可选换行）。**签名不进清单本身** —— 清单被哈希、
被打包、被下载校验，往里塞一个 `signature` 字段意味着「先验签名再解析
清单」变成「先解析清单才能拿到签名」，篡改者可以把字段连同 payload 一起
换掉。旁挂文件没有这个问题：签名覆盖的就是 `manifest.json` 的**原始字节**
（与 `pack.json` 里记录的 sha256 同一字节串，两套校验互相独立）。

## 客户端行为（`check_manifest_signature`）

| 情形 | 结果 |
|---|---|
| 有 `.sig` 且验签通过 | `{"state": "ok", ...}` —— 正常放行 |
| 有 `.sig` 但验签**失败** | `{"state": "invalid", ...}` —— **调用方必须拒绝应用**（T11 验收 ①），不是警告 |
| 没有 `.sig` | `{"state": "unsigned", ...}` —— 正常可用，界面标注「未签名」（验收 ③） |
| 公钥文件缺失/格式错 | `{"state": "unsigned", note: 原因}` —— 没配公钥的机器不因配置而变砖 |

## 公钥管理

`state/manifest_pubkey.hex`（32 字节 hex 文本）。来源两种：
1. 整合包里带 `manifest_pubkey.hex`，安装时复制到数据目录（发布方渠道）；
2. 玩家手动放置（高级玩法）。

都不存在 → 一律按「未签名」处理，不阻塞。
"""
import os

from . import ed25519_verify as _ev

#: 签名文件 = 清单文件名 + ".sig"
SIG_SUFFIX = ".sig"
#: 数据目录里的公钥文件（32 字节 hex 文本）
PUBKEY_NAME = os.path.join("state", "manifest_pubkey.hex")
#: 包内随行公钥（发布方渠道，安装时复制到数据目录）
PACK_PUBKEY_NAME = "manifest_pubkey.hex"


def _read_text(path, cap=4096):
    try:
        with open(path, "r", encoding="ascii") as f:
            return f.read(cap)
    except (OSError, ValueError):
        return ""


def load_pubkey(data_dir):
    """读客户端公钥（hex）。优先数据目录；找不到返回 ""。"""
    for p in (os.path.join(data_dir or "", PUBKEY_NAME),):
        t = _read_text(p)
        if t:
            return t.strip()
    return ""


def save_pubkey(data_dir, hex_key):
    """把公钥写进数据目录（安装整合包时从包里复制过来）。返回是否成功。"""
    try:
        p = os.path.join(data_dir or "", PUBKEY_NAME)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        hex_key = str(hex_key or "").strip()
        # 先验证这确实是一个可用公钥：32 字节、能解压成曲线上的点
        raw = bytes.fromhex(hex_key)
        if len(raw) != 32 or _ev._point_decompress(raw) is None:
            return False
        with open(p, "w", encoding="ascii") as f:
            f.write(hex_key)
        return True
    except (OSError, ValueError):
        return False


def sign_file(manifest_path, private_key_hex):
    """发布侧：对清单文件字节做 Ed25519 签名，写 `<清单>.sig`。

    纯 Python 签发 —— 本模块同样给出 `sign()`（实现比 verify 多一步
    nonce 推导；RFC 8032 的 r 是 SHA-512(prefix || M)）。发布机不装任何
    东西也能签。
    返回 (sig_hex, ok, error)。
    """
    try:
        with open(manifest_path, "rb") as f:
            message = f.read()
    except OSError as e:
        return "", False, "读不到清单：%s" % e
    try:
        sk = bytes.fromhex(str(private_key_hex or "").strip())
        if len(sk) != 32:
            return "", False, "私钥必须是 32 字节 hex（Ed25519 seed）"
        sig = sign(message, sk)
        sig_hex = sig.hex()
        with open(manifest_path + SIG_SUFFIX, "w", encoding="ascii") as f:
            f.write(sig_hex)
        return sig_hex, True, ""
    except (ValueError, TypeError, OSError) as e:
        return "", False, str(e)


# ---- 签发（发布侧）----

def _secret_expand(seed):
    h = hashlib_sha512(seed)
    a = bytearray(h[:32])
    # RFC 8032 §5.1.2：clamp
    a[0] &= 0x18
    a[31] &= 0x3F
    a[31] |= 0x40
    return int.from_bytes(bytes(a), "little"), h[32:]


def hashlib_sha512(data):
    import hashlib
    return hashlib.sha512(data).digest()


def sign(message, seed):
    """Ed25519 签发（RFC 8032 §5.1.6）。`seed` = 32 字节私钥。"""
    a_int, prefix = _secret_expand(seed)
    from . import ed25519_verify as _v
    a_bytes = (a_int % _v.L).to_bytes(32, "little")
    # 公钥 = [a]B 的压缩编码
    pk = _v._ext_to_bytes(_v._ext_mul(a_int, _v._B_EXT))
    r = int.from_bytes(hashlib_sha512(prefix + bytes(message)), "little") % _v.L
    r_enc = _v._ext_to_bytes(_v._ext_mul(r, _v._B_EXT))
    h = int.from_bytes(
        hashlib_sha512(r_enc + pk + bytes(message)), "little") % _v.L
    s = (r + h * a_int) % _v.L
    return r_enc + s.to_bytes(32, "little")


def pubkey_of(seed):
    """由私钥 seed 推公钥 hex（发布侧自检用）。"""
    a_int, _prefix = _secret_expand(bytes.fromhex(str(seed or "").strip()))
    from . import ed25519_verify as _v
    return _v._ext_to_bytes(_v._ext_mul(a_int, _v._B_EXT)).hex()


# ---- 客户端验签 ----

def check_manifest_signature(manifest_path, data_dir=None,
                             pack_pubkey_dir=None):
    """对一份清单做签名状态判定（**只读，不改任何东西**）。

    返回::

        {"state": "ok"|"invalid"|"unsigned"|"no-key",
         "sigFile": 路径或"",
         "note": 人话说明（invalid / no-key 时给原因）}

    `pack_pubkey_dir`：整合包解包目录 —— 里面有 `manifest_pubkey.hex`
    且客户端还没配公钥时，按包内公钥验（发布方渠道）。
    """
    sig_path = str(manifest_path) + SIG_SUFFIX
    sig_text = _read_text(sig_path).strip()
    if not sig_text:
        return {"state": "unsigned", "sigFile": "",
                "note": "清单未签名（旁边没有 .sig 文件）"}

    # 公钥：客户端配置优先，其次包内随行
    pubkey_hex = load_pubkey(data_dir)
    key_source = "数据目录"
    if not pubkey_hex and pack_pubkey_dir:
        t = _read_text(os.path.join(pack_pubkey_dir or "",
                                    PACK_PUBKEY_NAME)).strip()
        if t:
            pubkey_hex = t
            key_source = "整合包内"
    if not pubkey_hex:
        return {"state": "no-key", "sigFile": sig_path,
                "note": "清单带签名，但本机没有配置公钥（%s）—— 无法验证"
                        % PUBKEY_NAME}

    try:
        with open(manifest_path, "rb") as f:
            message = f.read()
    except OSError as e:
        return {"state": "invalid", "sigFile": sig_path,
                "note": "读不到清单本体：%s" % e}

    if _ev.verify(pubkey_hex, message, sig_text):
        return {"state": "ok", "sigFile": sig_path,
                "note": "签名验证通过（公钥：%s）" % key_source}
    return {"state": "invalid", "sigFile": sig_path,
            "note": "签名无效 —— 清单内容与签名不符（可能被改动过）"}
