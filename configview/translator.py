# -*- coding: utf-8 -*-
"""翻译层：百度翻译 API + OpenAI 兼容 AI 接口，本地缓存，批量与进度回调。
纯逻辑，不依赖 UI。网络通过模块级 _urlopen 注入，便于测试打桩。"""
import hashlib
import json
import random
import threading
import time
import urllib.parse
import urllib.request

LANG_NAME = {"zh": "简体中文", "en": "English"}
BAIDU_MIN_INTERVAL = 0.7  # 免费版 QPS 限制


class EngineError(RuntimeError):
    """翻译引擎不可用（未配置密钥/网络失败）。"""


def _urlopen(req, timeout):
    return urllib.request.urlopen(req, timeout=timeout)


def baidu_translate(text, target, appid, secret):
    if not appid or not secret:
        raise EngineError("未配置百度翻译 APPID/密钥")
    salt = str(random.randint(100000, 999999))
    sign = hashlib.md5((appid + text + salt + secret).encode("utf-8")).hexdigest()
    params = urllib.parse.urlencode({
        "q": text, "from": "auto", "to": target,
        "appid": appid, "salt": salt, "sign": sign,
    })
    req = urllib.request.Request(
        "https://fanyi-api.baidu.com/api/trans/vip/translate?" + params,
        headers={"User-Agent": "D2RLoaderManager/1.0"})
    with _urlopen(req, 10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error_code" in data:
        raise EngineError(f"百度翻译错误 {data['error_code']}: {data.get('error_msg', '')}")
    return "\n".join(i["dst"] for i in data.get("trans_result", [])) or text


def ai_translate(texts, target, cfg):
    """AI 批量翻译：编号列表进、编号列表出。返回与 texts 等长的结果列表。"""
    base = cfg.get("ai_base_url", "")
    key = cfg.get("ai_api_key", "")
    model = cfg.get("ai_model", "")
    if not (base and key and model):
        raise EngineError("未配置 AI 接口 (base_url / api_key / model)")
    numbered = "\n".join(f"{i+1}. {t}" for i, t in enumerate(texts))
    payload = json.dumps({
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content":
                f"你是配置文件翻译助手。把用户给出的编号列表每一项翻译为{LANG_NAME.get(target, target)}，"
                "内容多为软件配置项名称或注释。选项名(如 enable_auto_save)译为简洁中文词组。"
                "严格按相同编号逐行输出译文，不要输出其他内容。"},
            {"role": "user", "content": numbered},
        ],
    }).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=payload,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {key}"})
    with _urlopen(req, 30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"].strip()
    results = {}
    for ln in content.splitlines():
        s = ln.strip()
        if not s:
            continue
        if "." in s and s.split(".", 1)[0].isdigit():
            n, _, rest = s.partition(".")
            results[int(n)] = rest.strip()
        else:
            # 无编号兜底：按行序回填
            for i in range(len(texts), 0, -1):
                if i not in results:
                    results[i] = s
                    break
    out = []
    for i in range(1, len(texts) + 1):
        out.append(results.get(i, texts[i - 1]))  # 缺项回退原文
    return out


class Translator:
    def __init__(self, settings, cache_path):
        self.settings = settings
        self.cache_path = cache_path
        self.cache = self._load(cache_path)
        self._lock = threading.Lock()

    @staticmethod
    def _load(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save(self):
        try:
            with open(self.cache_path, "w", encoding="utf-8") as f:
                json.dump(self.cache, f, ensure_ascii=False, indent=1)
        except Exception:
            pass  # 缓存写失败不影响翻译

    def cache_key(self, engine, target, text):
        return hashlib.md5(f"{engine}|{target}|{text}".encode("utf-8")).hexdigest()

    def cached(self, engine, target, text):
        with self._lock:
            return self.cache.get(self.cache_key(engine, target, text))

    def put_cache(self, engine, target, text, result):
        with self._lock:
            self.cache[self.cache_key(engine, target, text)] = result
            self._save()

    def translate_one(self, text, engine=None, target=None):
        engine = engine or self.settings.get("engine", "baidu")
        target = target or self.settings.get("target_lang", "zh")
        if not text.strip():
            return ""
        hit = self.cached(engine, target, text)
        if hit is not None:
            return hit
        if engine == "baidu":
            res = baidu_translate(text, target,
                                  self.settings.get("baidu_appid", ""),
                                  self.settings.get("baidu_secret", ""))
        else:
            res = ai_translate([text], target, self.settings)[0]
        self.put_cache(engine, target, text, res)
        return res

    def translate_batch(self, texts, engine=None, target=None,
                        on_progress=None, cancel=None):
        """批量翻译。返回 {text: result}。逐条回调 on_progress(done, total)。
        引擎故障抛 EngineError（已完成的条目仍会入缓存）。"""
        engine = engine or self.settings.get("engine", "baidu")
        target = target or self.settings.get("target_lang", "zh")
        results = {}
        # 去重后的待翻清单
        unique, seen = [], set()
        for t in texts:
            if t and t.strip() and t not in seen:
                seen.add(t)
                unique.append(t)
        pending = [t for t in unique if self.cached(engine, target, t) is None]
        total = len(unique)
        for t in unique:
            if t in pending:
                continue
            results[t] = self.cached(engine, target, t)
            if on_progress:
                on_progress(len(results), total)
        if not pending:
            return results
        last = [time.monotonic()]
        for i, t in enumerate(pending):
            if cancel and cancel.is_set():
                break
            if engine == "baidu":
                gap = time.monotonic() - last[0]
                if gap < BAIDU_MIN_INTERVAL:
                    time.sleep(BAIDU_MIN_INTERVAL - gap)
                res = baidu_translate(t, target,
                                      self.settings.get("baidu_appid", ""),
                                      self.settings.get("baidu_secret", ""))
                last[0] = time.monotonic()
                results[t] = res
                self.put_cache(engine, target, t, res)
                if on_progress:
                    on_progress(len(results), total)
            else:
                # AI 按每批 20 条请求
                batch = pending[i:i + 20]
                outs = ai_translate(batch, target, self.settings)
                for src, res in zip(batch, outs):
                    results[src] = res
                    self.put_cache(engine, target, src, res)
                if on_progress:
                    on_progress(len(results), total)
                return self._finish(results, texts)
        return self._finish(results, texts)

    @staticmethod
    def _finish(results, texts):
        for t in texts:
            if t and t.strip() and t not in results:
                results[t] = ""  # 取消时标记空，UI 显示原文
        return results

    def clear_cache(self):
        with self._lock:
            self.cache = {}
            self._save()
