# -*- coding: utf-8 -*-
"""Ed25519 纯 Python 验签（T11，D5 决策：零新依赖）。

## 为什么自己写而不用 PyNaCl / cryptography

- 打包态（PyInstaller）多一个原生扩展就多一类「漏收 .pyd」的发布事故；
- 验签是本模块唯一用途 —— 只需要 `verify`，不需要签发、加密、X25519；
- 签名**在发布机上用现成工具做**（`openssl pkeyutl -sign -rawin` 或任何
  Ed25519 工具），客户端只验。

## 实现口径

RFC 8032 §5.1.7（PureEdDSA）。点运算用 RFC 8032 §5.1.4 的**统一扩展坐标
加法公式**（completed 坐标，常数时间变体不含旁路考虑但公式与参考实现一致）；
标量乘用简单 double-and-add —— 清单只有 2 MB、每次对齐验一次，秒级完全够，
换更快实现 = 多依赖，违背 D5。

## 测试锚点

RFC 8032 §7.1 TEST 1 / TEST 2（官方向量逐字节对过），见
tests/test_manifest_signature.py。
"""
import hashlib

#: 曲线参数（RFC 8032 §5.1）
P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P

#: 扩展坐标的单位元（Z=1 的仿射等价）
_UNITY = (0, 1, 1, 0)          # (X, Y, Z, T) 表示 x=X/Z, y=Y/Z, x*y=T/Z


def _recover_x(y, sign):
    """由 y 坐标恢复 x（RFC 8032 §5.1.1 的点解压缩）。"""
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P != 0:
        x = x * pow(2, (P - 1) // 4, P) % P
    if (x * x - x2) % P != 0:
        return None
    if (x & 1) != sign:
        x = P - x
    return x


# ---- 基点 B（RFC 8032 §5.1）----
_BY = (4 * pow(5, P - 2, P)) % P
_BX = _recover_x(_BY, 0)
assert _BX is not None
_B_EXT = (_BX % P, _BY % P, 1, (_BX * _BY) % P)     # 扩展坐标


def _ext_add(p, q):
    """RFC 8032 §5.1.4 的统一点加（扩展坐标 X/Y/Z/T）。"""
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q
    a = ((y1 - x1) * (y2 - x2)) % P
    b = ((y1 + x1) * (y2 + x2)) % P
    c = (2 * t1 * t2 * D) % P
    d = (2 * z1 * z2) % P
    e = b - a
    f = d - c
    g = d + c
    h = b + a
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _ext_mul(scalar, point):
    """标量乘：double-and-add（高位到低位）。"""
    result = _UNITY
    addend = point
    while scalar > 0:
        if scalar & 1:
            result = _ext_add(result, addend)
        addend = _ext_add(addend, addend)
        scalar >>= 1
    return result


def _ext_to_bytes(pt):
    """扩展坐标 → 32 字节编码（y 小端 + x 最低位进最高位）。"""
    x, y, z, _t = pt
    zinv = pow(z, P - 2, P)
    x = (x * zinv) % P
    y = (y * zinv) % P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _point_decompress(data):
    """32 字节编码 → 扩展坐标。格式非法返回 None。"""
    if len(data) != 32:
        return None
    sign = (data[31] >> 7) & 1
    y = int.from_bytes(data, "little") & ((1 << 255) - 1)
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, (x * y) % P)


def verify(public_key_bytes, message, signature_bytes):
    """验签。成功返回 True；任何格式问题返回 False（**不抛** ——
    调用方把 False 转成「签名无效」的拒绝，不是异常路径）。

    `public_key_bytes` / `signature_bytes` 可以是 32 / 64 字节 bytes，
    或 hex 字符串（公钥与签名在 JSON 里以 hex 存）。
    """
    try:
        if isinstance(public_key_bytes, str):
            public_key_bytes = bytes.fromhex(public_key_bytes.strip())
        if isinstance(signature_bytes, str):
            signature_bytes = bytes.fromhex(signature_bytes.strip())
        if not isinstance(message, (bytes, bytearray)):
            message = str(message or "").encode("utf-8")
        if len(public_key_bytes) != 32 or len(signature_bytes) != 64:
            return False
        a = _point_decompress(public_key_bytes)
        if a is None:
            return False
        s = int.from_bytes(signature_bytes[32:], "little")
        if s >= L:                          # RFC 8032：S 必须 < L
            return False
        r_enc = signature_bytes[:32]
        r = _point_decompress(r_enc)
        if r is None:
            return False
        h = int.from_bytes(
            hashlib.sha512(r_enc + public_key_bytes + bytes(message)).digest(),
            "little") % L
        # [S]B == R + [h]A（比较压缩编码，避免再写点等价判断）
        left = _ext_to_bytes(_ext_mul(s, _B_EXT))
        right = _ext_to_bytes(_ext_add(r, _ext_mul(h, a)))
        return left == right
    except (ValueError, TypeError, ZeroDivisionError):
        return False
