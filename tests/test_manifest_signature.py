# -*- coding: utf-8 -*-
"""T11 清单签名（Ed25519 纯 Python 验签）。

验收（需求清单 T11）：
- ① 篡改清单被拒并拒绝应用（invalid → execute 端 409）
- ② RFC 8032 官方测试向量单测通过（§7.1 TEST 1/2/3）
- ③ 无签名清单正常可用但显示「未签名」
- ④ 打包态验证不新增依赖（spec 收录的模块只 import 标准库）
"""
import io
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import ed25519_verify as ev          # noqa: E402
from configview import manifest_signature as ms      # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


# ---- ② RFC 8032 §7.1 官方向量 ----
RFC = [
    # (pub, msg, sig) —— §7.1 TEST 1（空消息）
    ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
     b"",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
     "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
    # TEST 2（1 字节 0x72）
    ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
     bytes.fromhex("72"),
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
     "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
    # TEST 3（2 字节 af82）
    ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
     bytes.fromhex("af82"),
     "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
     "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
]

for i, (pub, msg, sig) in enumerate(RFC, 1):
    t0 = time.time()
    ok = ev.verify(pub, msg, sig)
    check("[RFC] TEST %d 验签通过（%.3f s）" % (i, time.time() - t0), ok)

# 篡改签名 / 篡改消息 / 坏公钥 / 短签名 → 全部拒绝
bad = bytearray(bytes.fromhex(RFC[1][2])); bad[0] ^= 1
check("[拒绝] 篡改签名 1 字节",
      not ev.verify(RFC[1][0], RFC[1][1], bytes(bad)))
check("[拒绝] 篡改消息",
      not ev.verify(RFC[1][0], b"73", RFC[1][2]))
check("[拒绝] 公钥长度不对",
      not ev.verify(b"x" * 31, RFC[1][1], RFC[1][2]))
check("[拒绝] 签名长度不对",
      not ev.verify(RFC[1][0], RFC[1][1], b"short"))
# S ≥ L：构造一个 S = L（合法编码但 RFC 8032 要求 S < L，必须拒收）
sig_s_at_l = (RFC[1][2][:64] +                      # R 原样
              (2**252 + 27742317777372353535851937790883648493)
              .to_bytes(32, "little").hex())
check("[拒绝] S ≥ L（RFC 8032 硬性要求）",
      not ev.verify(RFC[1][0], RFC[1][1], sig_s_at_l))
# 公钥被换（张冠李戴）
check("[拒绝] 公钥与签名不配对",
      not ev.verify(RFC[0][0], RFC[1][1], RFC[1][2]))

# ---- ①④ 端到端：签 → 验 → 篡改 → 四态 ----
tmp = tempfile.mkdtemp(prefix="sig_")
try:
    seed_hex = os.urandom(32).hex()
    pk = ms.pubkey_of(seed_hex)
    check("[发布] seed → 公钥", len(pk) == 64)

    mani = os.path.join(tmp, "manifest.json")
    io.open(mani, "w", encoding="utf-8").write(
        json.dumps({"formatVersion": 2, "mod": {"name": "X"}, "files": []},
                   ensure_ascii=False))
    sig_hex, ok, err = ms.sign_file(mani, seed_hex)
    check("[发布] sign_file 成功且写 .sig", ok and
          os.path.isfile(mani + ".sig") and len(sig_hex) == 128, err)

    data = tempfile.mkdtemp(prefix="data_")
    os.makedirs(os.path.join(data, "state"), exist_ok=True)
    check("[公钥] save_pubkey 收真公钥", ms.save_pubkey(data, pk))
    check("[公钥] save_pubkey 拒收坏公钥",
          not ms.save_pubkey(data, "ab" * 16) or
          not ms.save_pubkey(data, "zz"))

    r = ms.check_manifest_signature(mani, data_dir=data)
    check("[客户端] 正常清单 → ok", r["state"] == "ok", str(r))

    # 篡改 1 字节（T11 验收 ①）
    with open(mani, "ab") as f:
        f.write(b" ")
    r2 = ms.check_manifest_signature(mani, data_dir=data)
    check("[客户端] ★篡改清单 → invalid（不是警告）", r2["state"] == "invalid",
          str(r2))

    os.remove(mani + ".sig")
    r3 = ms.check_manifest_signature(mani, data_dir=data)
    check("[客户端] ★无 .sig → unsigned（照常可用）",
          r3["state"] == "unsigned", str(r3))

    ms.sign_file(mani, seed_hex)
    r4 = ms.check_manifest_signature(mani, data_dir=tempfile.mkdtemp())
    check("[客户端] 有签名无公钥 → no-key（不因配置变砖）",
          r4["state"] == "no-key", str(r4))

    # 包内公钥兜底（发布方渠道）
    io.open(os.path.join(tmp, "manifest_pubkey.hex"), "w").write(pk)
    r5 = ms.check_manifest_signature(mani, data_dir=tempfile.mkdtemp(),
                                     pack_pubkey_dir=tmp)
    check("[客户端] 包内公钥兜底 → ok", r5["state"] == "ok", str(r5))

    # 错误公钥（另一个 seed）→ invalid
    pk2 = ms.pubkey_of(os.urandom(32).hex())
    io.open(os.path.join(tmp, "manifest_pubkey.hex"), "w").write(pk2)
    r6 = ms.check_manifest_signature(mani, data_dir=tempfile.mkdtemp(),
                                     pack_pubkey_dir=tmp)
    check("[客户端] 公钥错配 → invalid", r6["state"] == "invalid", str(r6))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---- ④ 打包态不新增依赖 ----
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for mod_name, path in (("ed25519_verify",
                        "configview/ed25519_verify.py"),
                       ("manifest_signature",
                        "configview/manifest_signature.py")):
    src = io.open(os.path.join(root, path), encoding="utf-8").read()
    import ast
    tree = ast.parse(src)
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                mods.add(node.module.split(".")[0])
    third = mods - set(sys.stdlib_module_names) - {"configview"}
    check("[依赖] %s 只用标准库（%s）" % (mod_name, "、" .join(sorted(mods))),
          not third, str(sorted(third)))

print("=" * 62)
bad_r = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad_r),
                                     len(bad_r)))
sys.exit(0 if not bad_r else 1)
