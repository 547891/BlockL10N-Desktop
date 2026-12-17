"""OpenAI 兼容 API 客户端（支持自定义 base_url / key / model）。

这一层的核心职责不是"发请求"，而是把上游千奇百怪的返回**翻译成人能看懂的话**：
- 正规 JSON → 取 choices[0].message.content
- 上游忽略 stream:false、硬返回 SSE → 自动拼回完整文本
- 空响应 / HTML 拦截页 / 网关错误页 → 明确告诉用户是哪一种，而不是"Expecting value"
"""
from __future__ import annotations

import gzip
import json
import re
import time
import zlib
from typing import Any
from urllib.parse import urlparse

import requests

UA = "BlockL10N/1.7.0 (+https://github.com/blockl10n)"


class AIError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, detail: dict | None = None):
        super().__init__(message)
        self.status = status
        self.detail = detail or {}


def _normalize_endpoint(base_url: str) -> str:
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise AIError("尚未填写 API 地址")
    if url.endswith("/chat/completions"):
        return url
    if re.search(r"/v\d+$", url) or url.endswith("/openai"):
        return url + "/chat/completions"
    return url + "/v1/chat/completions"


def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return key[:2] + "***"
    return f"{key[:6]}…{key[-4:]}"


def _raw_bytes(resp: requests.Response) -> bytes:
    """拿到解压后的原始字节。requests 通常已解压，但中转站常发 br/zlib 且头部不规范。"""
    raw = resp.content or b""
    enc = (resp.headers.get("Content-Encoding") or "").lower().strip()
    if raw[:2] == b"\x1f\x8b":  # gzip magic
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    if enc == "deflate" and raw[:1] not in (b"{", b"[", b" ", b"\n", b"\r", b"d"):
        for fn in (zlib.decompress, lambda b: zlib.decompress(b, -zlib.MAX_WBITS)):
            try:
                return fn(raw)
            except zlib.error:
                continue
    return raw


def _body_text(resp: requests.Response) -> str:
    raw = _raw_bytes(resp)
    if not raw:
        return ""
    txt = raw.decode("utf-8", errors="replace")
    if txt.startswith("\ufeff"):
        txt = txt[1:]
    return txt


_HOST_HINTS = (
    ("api.openai.com", "OpenAI 官方域名在中国大陆通常无法直连，需要可用的网络环境，或改用中转地址"),
    ("api.anthropic.com", "Anthropic 官方域名在中国大陆通常无法直连，需改用中转地址"),
    ("generativelanguage.googleapis.com", "Google 接口在中国大陆通常无法直连"),
    ("api.x.ai", "该域名在中国大陆可能无法直连"),
)


def _host_hint(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    for name, tip in _HOST_HINTS:
        if host == name or host.endswith("." + name):
            return "；" + tip
    return ""


def _summarize(text: str, limit: int = 240) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return "（空）"
    return t[:limit] + ("…" if len(t) > limit else "")


def _diag(resp: requests.Response, url: str, key: str, text: str) -> dict:
    return {
        "url": url,
        "key": _mask_key(key),
        "status": resp.status_code,
        "content_type": (resp.headers.get("Content-Type") or "").split(";")[0].strip(),
        "encoding": resp.headers.get("Content-Encoding") or "",
        "bytes": len(resp.content or b""),
        "body_head": _summarize(text, 300),
    }


def _pick_content(data: dict) -> str:
    """从标准响应里取文本；顺便把上游的 error / code / msg 结构识别出来。"""
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    if err:
        if isinstance(err, dict):
            msg = err.get("message") or err.get("msg") or json.dumps(err, ensure_ascii=False)
            etype = err.get("type") or err.get("code") or ""
            raise AIError(f"接口报错：{msg}" + (f"（{etype}）" if etype else ""))
        raise AIError(f"接口报错：{err}")

    choices = data.get("choices")
    if not choices:
        # 国产/中转站常见：{"code":401,"msg":"invalid api key"}
        code = data.get("code") or data.get("status")
        msg = data.get("msg") or data.get("message")
        if msg and code not in (None, 0, 200, "0", "200"):
            raise AIError(f"接口报错（code {code}）：{msg}")
        return ""

    choice = choices[0] or {}
    msg = choice.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        content = "".join(x.get("text", "") for x in content if isinstance(x, dict))
    if not content:
        content = choice.get("text") or ""
    return content if isinstance(content, str) else ""


def _parse_sse(text: str) -> str:
    """上游忽略 stream:false、直接回 SSE 时，把增量拼回完整文本。"""
    parts: list[str] = []
    last_message = ""
    seen_event = False
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            seen_event = True
            line = line[5:].strip()
        elif not line.startswith("{"):
            continue
        if line in ("[DONE]", "[done]"):
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("error"):
            try:
                _pick_content(obj)
            except AIError:
                raise
        choice = (obj.get("choices") or [{}])[0] or {}
        delta = choice.get("delta") or {}
        piece = delta.get("content")
        if isinstance(piece, str) and piece:
            parts.append(piece)
        message = choice.get("message") or {}
        if isinstance(message.get("content"), str) and message["content"]:
            last_message = message["content"]
    if last_message:
        return last_message
    if parts:
        return "".join(parts)
    if not seen_event:
        raise AIError("响应看起来是流式格式，但没有解析出内容")
    raise AIError(
        "流式响应里没有任何内容（接口返回了空流，通常是瞬时抖动或限流，稍后重试即可）"
    )


def _parse_chat_body(resp: requests.Response, url: str, key: str) -> str:
    """把一次 HTTP 响应的 body 变成模型文本；失败时抛出带诊断的 AIError。"""
    text = _body_text(resp)
    diag = _diag(resp, url, key, text)
    ctype = diag["content_type"].lower()

    if not text.strip():
        ctype_hint = f"，Content-Type: {ctype}" if ctype else ""
        raise AIError(
            f"接口返回空响应（HTTP {resp.status_code}，0 字节{ctype_hint}）。"
            "常见于网络被中途重置、中转站限流，或该地址只支持流式"
            + _host_hint(url),
            resp.status_code, diag,
        )

    stripped = text.lstrip()

    # 1) SSE：Content-Type 标明，或 body 以 data: 开头
    if "event-stream" in ctype or stripped.startswith("data:") or "\ndata: " in text[:200]:
        try:
            content = _parse_sse(text)
        except AIError as exc:
            if exc.status is None:
                exc.status = resp.status_code
            exc.detail = diag
            raise
        if content.strip():
            return content
        raise AIError("流式响应里没有内容", resp.status_code, diag)

    # 2) HTML：WAF / 运营商拦截 / 地址填成网页
    if stripped.startswith("<"):
        title = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
        name = re.sub(r"\s+", " ", title.group(1)).strip()[:80] if title else ""
        head = _summarize(text, 120)
        raise AIError(
            f"接口返回的是网页，不是 JSON（HTTP {resp.status_code}"
            + (f"，页面标题「{name}」" if name else "")
            + f"）。通常是被防火墙/WAF 拦截，或 API 地址填成了网站首页"
            + _host_hint(url)
            + f"。响应开头：{head}",
            resp.status_code, diag,
        )

    # 3) 正常 JSON
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AIError(
            f"接口返回的不是 JSON（HTTP {resp.status_code}，{diag['content_type'] or '未知类型'}）："
            f"{_summarize(text, 200)}",
            resp.status_code, diag,
        ) from exc

    # 少数网关把 JSON 又编码成字符串返回
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            raise AIError(f"接口返回了一段文本而不是对话结果：{_summarize(data, 160)}",
                          resp.status_code, diag)

    # 直接返回 choices 数组的网关
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and (item.get("message") or item.get("delta")):
                data = {"choices": data}
                break
        else:
            raise AIError(f"接口返回了数组而不是对话结果：{_summarize(text, 160)}",
                          resp.status_code, diag)

    content = _pick_content(data)
    if content and content.strip():
        return content

    finish = ""
    try:
        finish = ((data.get("choices") or [{}])[0] or {}).get("finish_reason") or ""
    except Exception:
        pass
    if finish == "length":
        raise AIError(
            "模型输出被 max_tokens 截断，没有产生内容。可在设置里把 max_tokens 调大",
            resp.status_code, diag,
        )
    raise AIError(
        f"接口返回成功但内容为空（HTTP {resp.status_code}）。原始返回：{_summarize(text, 200)}",
        resp.status_code, diag,
    )


def extract_json(text: str) -> Any:
    if not text:
        raise AIError("模型返回为空")
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
    t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    # 从文本中截取第一个完整的 JSON 对象/数组
    start = min([i for i in (t.find("{"), t.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise AIError("模型未返回 JSON：" + _summarize(t, 180))
    stack = []
    in_str = False
    esc = False
    last_good = -1  # 最近一个完整值/闭括号结束的位置
    for i in range(start, len(t)):
        ch = t[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
                last_good = i
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if not stack:
                break
            stack.pop()
            if not stack:
                snippet = t[start:i + 1]
                try:
                    return json.loads(snippet)
                except Exception as exc:
                    raise AIError("模型输出的 JSON 不完整，通常是输出被截断") from exc
            last_good = i
        elif ch == ",":
            last_good = i - 1
    # 走到这里说明 JSON 没闭合（多半是被 max_tokens 截断）。
    # 尝试自愈：截到最后一个完整值，去掉悬空的逗号/键名，再补齐闭合括号。
    hint = "（常见原因：输出超过 max_tokens 被截断，可在设置里调大 max_tokens）"
    if last_good > start and stack:
        repaired = _repair_truncated_json(t[start:last_good + 1], stack)
        if repaired is not None:
            return repaired
    raise AIError("JSON 解析失败：输出被截断" + hint + "。原文：" + _summarize(t, 120))


def _repair_truncated_json(snippet: str, stack: list) -> Any:
    """把截断的 JSON 修复成可解析的结构；修不好返回 None。

    对皮肤这类长输出，修复后可能缺个别部位——上层有严格校验和重画循环兜底，
    比「一整版直接报废」好得多。
    """
    s = snippet.rstrip()
    for _ in range(8):
        # 去掉悬空的逗号 / 只剩键名的 "xxx": / 连冒号都没输出的 "xxx"
        if s.endswith(","):
            s = s[:-1].rstrip()
            continue
        m = re.search(r",?\s*\"[^\"\n]*\"\s*:\s*$", s)
        if m:
            s = s[: m.start()].rstrip()
            continue
        m = re.search(r",\s*\"[^\"\n]*\"\s*$", s)
        if m:
            s = s[: m.start()].rstrip()
            continue
        break
    if not s:
        return None
    closes = {"{": "}", "[": "]"}
    try:
        return json.loads(s + "".join(closes[c] for c in reversed(stack)))
    except Exception:
        return None


def _explain_request_error(exc: Exception) -> str:
    """把 requests 的底层异常翻译成用户能行动的说明。"""
    text = str(exc)
    if isinstance(exc, requests.exceptions.SSLError):
        return (
            "TLS/证书校验失败。若用的是自建或中转地址，可能是证书不合规；"
            f"也检查手机时间是否准确。详情：{_summarize(text, 160)}"
        )
    if isinstance(exc, requests.exceptions.ProxyError):
        return f"代理连接失败：{_summarize(text, 160)}"
    if isinstance(exc, requests.exceptions.ConnectionError):
        low = text.lower()
        if "name or service not known" in low or "nodename nor servname" in low or "getaddrinfo" in low:
            return f"域名解析失败，检查 API 地址拼写或当前网络 DNS：{_summarize(text, 160)}"
        if "connection refused" in low:
            return f"目标端口拒绝连接，地址或端口可能不对：{_summarize(text, 160)}"
        if "reset by peer" in low or "eof occurred" in low or "broken pipe" in low:
            return f"连接被中途断开，常见于网络不稳定或该地址在当前网络不可达：{_summarize(text, 160)}"
        return f"连接失败：{_summarize(text, 200)}"
    if isinstance(exc, requests.exceptions.Timeout):
        return "请求超时。可调低并发、换更快的模型，或检查网络"
    return f"请求失败：{_summarize(text, 200)}"


class AIClient:
    def __init__(self, cfg: dict):
        self.base_url = cfg.get("base_url", "")
        self.api_key = cfg.get("api_key", "")
        self.model = cfg.get("model", "")
        raw_temp = cfg.get("temperature", 0.2)
        try:
            self.temperature = 0.2 if raw_temp in (None, "") else float(raw_temp)
        except (TypeError, ValueError):
            self.temperature = 0.2
        self.max_tokens = int(cfg.get("max_tokens", 8192) or 8192)
        self.timeout = int(cfg.get("timeout", 300) or 300)
        self.json_mode = bool(cfg.get("json_mode", True))
        self.session = requests.Session()
        self._no_json_mode = False
        # 兼容旧属性：真正的流式兜底通过参数传递，避免多线程互相改状态
        self._force_stream = False
        self.last_diag: dict = {}

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream;q=0.9, */*;q=0.8",
            "User-Agent": UA,
        }

    def _payload(self, messages: list[dict], json_mode: bool, max_tokens: int | None = None,
                 force_stream: bool | None = None) -> dict:
        stream = self._force_stream if force_stream is None else force_stream
        p = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": max_tokens or self.max_tokens,
            "stream": bool(stream),
        }
        if json_mode and self.json_mode and not self._no_json_mode:
            p["response_format"] = {"type": "json_object"}
        return p

    def chat(self, messages: list[dict], json_mode: bool = True, max_tokens: int | None = None) -> str:
        return self._chat(messages, json_mode, max_tokens, force_stream=False)

    def _chat(self, messages: list[dict], json_mode: bool, max_tokens: int | None,
              force_stream: bool) -> str:
        if not self.api_key:
            raise AIError("尚未填写 API Key")
        if not self.model:
            raise AIError("尚未填写模型名称")
        url = _normalize_endpoint(self.base_url)
        drop_temperature = False

        def build_payload() -> dict:
            payload = self._payload(messages, json_mode, max_tokens, force_stream=force_stream)
            if drop_temperature:
                payload.pop("temperature", None)
            return payload

        payload_obj = build_payload()
        body = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")

        last_err: AIError | None = None
        retries = 4
        for attempt in range(retries):
            try:
                resp = self.session.post(
                    url, headers=self._headers(), data=body, timeout=(20, self.timeout),
                )
            except requests.RequestException as exc:
                last_err = AIError(_explain_request_error(exc))
                if attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise last_err from exc
            except Exception as exc:
                raise AIError(f"请求失败：{_summarize(str(exc), 200)}") from exc

            # 兼容不支持 response_format / temperature 的上游：按本次实际发送的字段决定是否降级重试。
            # 注意不能只看共享标志（并发线程可能刚把它置真），必须看本次 body 里有没有带该字段。
            if resp.status_code == 400:
                text = _body_text(resp)
                low = text.lower()
                changed = False
                if ("response_format" in text or "json_object" in low or "json mode" in low) \
                        and "response_format" in payload_obj:
                    self._no_json_mode = True
                    changed = True
                if "temperature" in low and "unsupported" in low and "temperature" in payload_obj:
                    drop_temperature = True
                    changed = True
                if changed and attempt < retries - 1:
                    self.last_diag = _diag(resp, url, self.api_key, text)
                    payload_obj = build_payload()
                    body = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")
                    continue

            text = _body_text(resp)
            self.last_diag = _diag(resp, url, self.api_key, text)

            # 鉴权与配额：重试无意义，直接说清楚
            if resp.status_code == 401:
                raise AIError(
                    f"API Key 被拒绝（HTTP 401）。密钥可能已过期、被撤销，或与这个地址不属于同一平台。"
                    f"原始返回：{_summarize(text, 200)}",
                    401, self.last_diag,
                )
            if resp.status_code == 403:
                head = text.lstrip()[:1]
                if head == "<":
                    raise AIError(
                        "请求被拒绝（HTTP 403），返回的是网页而不是接口数据。"
                        "通常是被 WAF / 防火墙拦截，或该地址不允许当前网络访问。",
                        403, self.last_diag,
                    )
                raise AIError(
                    f"无权限（HTTP 403）：{_summarize(text, 220)}", 403, self.last_diag,
                )
            if resp.status_code == 404:
                raise AIError(
                    f"接口地址不存在（HTTP 404）：{url}。"
                    "检查 API 地址是否应带 /v1，或是否把完整路径也填进去了。"
                    f"原始返回：{_summarize(text, 160)}",
                    404, self.last_diag,
                )
            if resp.status_code == 429:
                last_err = AIError(
                    f"触发限流（HTTP 429）：{_summarize(text, 200)}", 429, self.last_diag,
                )
                if attempt < retries - 1:
                    time.sleep(3 * (attempt + 1))
                    continue
                raise last_err
            if resp.status_code in (500, 502, 503, 504):
                last_err = AIError(
                    f"上游服务异常（HTTP {resp.status_code}）：{_summarize(text, 200)}",
                    resp.status_code, self.last_diag,
                )
                if attempt < retries - 1:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise last_err
            if resp.status_code >= 400:
                raise AIError(
                    f"接口返回 HTTP {resp.status_code}：{_summarize(text, 240)}",
                    resp.status_code, self.last_diag,
                )

            # 空响应 / 非 JSON 属于"可能是瞬时抖动"，重试一次；其余直接抛出
            try:
                return _parse_chat_body(resp, url, self.api_key)
            except AIError as exc:
                self.last_diag = exc.detail or self.last_diag
                msg = str(exc)
                # HTML 拦截页重试没有意义；空响应/空流/乱码属于瞬时抖动，自动重试
                transient = exc.status == 200 and (
                    "空响应" in msg
                    or "没有任何内容" in msg
                    or "流式响应里没有内容" in msg
                    or "内容为空" in msg
                    or ("不是 JSON" in msg and "网页" not in msg)
                )
                if transient and not force_stream:
                    last_err = exc
                    if attempt == 0:
                        time.sleep(1.2)
                        continue
                    break
                if transient and force_stream:
                    last_err = exc
                    if attempt < retries - 1:
                        time.sleep(1.2)
                        continue
                    raise
                raise

        # 非流式拿到空响应/空内容/非 JSON：有些中转站只认流式，改用 stream=true 再试一轮
        if (
            last_err is not None
            and not force_stream
            and (
                "空响应" in str(last_err)
                or "不是 JSON" in str(last_err)
                or "没有任何内容" in str(last_err)
                or "内容为空" in str(last_err)
            )
        ):
            return self._chat(messages, json_mode, max_tokens, force_stream=True)

        raise last_err or AIError("请求失败")

    def list_models(self) -> list[dict]:
        """读取 /v1/models，返回可用模型。部分中转站没有这个接口，会明确报错。"""
        if not self.api_key:
            raise AIError("尚未填写 API Key")
        base = _normalize_endpoint(self.base_url)
        url = base[: -len("/chat/completions")] + "/models"
        try:
            resp = self.session.get(
                url,
                headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json", "User-Agent": UA},
                timeout=(10, 40),
            )
        except requests.RequestException as exc:
            raise AIError(_explain_request_error(exc)) from exc

        text = _body_text(resp)
        diag = _diag(resp, url, self.api_key, text)
        if resp.status_code == 404:
            raise AIError("这个接口没有 /models，请手动填写模型名", 404, diag)
        if resp.status_code == 401:
            raise AIError("API Key 无效或没有权限", 401, diag)
        if resp.status_code >= 400:
            raise AIError(f"接口返回 HTTP {resp.status_code}：{_summarize(text, 200)}", resp.status_code, diag)

        try:
            data = json.loads(text) if text.strip() else None
        except json.JSONDecodeError as exc:
            if text.lstrip().startswith("<"):
                raise AIError(
                    f"模型列表返回的是网页而不是 JSON（HTTP {resp.status_code}），地址可能填错或被拦截",
                    resp.status_code, diag,
                ) from exc
            raise AIError(f"模型列表不是合法 JSON：{_summarize(text, 180)}", resp.status_code, diag) from exc
        if data is None:
            raise AIError("模型列表返回为空", resp.status_code, diag)

        items = data.get("data") if isinstance(data, dict) else data
        if isinstance(items, dict):
            items = items.get("models") or items.get("items") or []

        out: list[dict] = []
        seen: set[str] = set()
        for item in items or []:
            if isinstance(item, dict):
                mid = item.get("id") or item.get("name") or item.get("model")
                owner = item.get("owned_by") or item.get("owner") or ""
            elif isinstance(item, str):
                mid, owner = item, ""
            else:
                continue
            mid = str(mid or "").strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            out.append({"id": mid, "owned_by": str(owner or "")})

        out.sort(key=lambda m: m["id"].lower())
        if not out:
            raise AIError("接口没有返回任何模型", resp.status_code, diag)
        return out

    def test(self) -> dict:
        t0 = time.time()
        content = self.chat(
            [
                {"role": "system", "content": "只输出 JSON。"},
                {"role": "user", "content": '回复 {"ok":true,"hello":"你好"}'},
            ],
            json_mode=True,
            max_tokens=64,
        )
        latency = int((time.time() - t0) * 1000)
        try:
            data = extract_json(content)
        except Exception:
            data = {"raw": content[:120]}
        return {"ok": True, "latency_ms": latency, "sample": data, "model": self.model}


def normalize_translations(data: Any) -> dict[str, str]:
    """把各种返回结构统一成 {id: 译文}。"""
    out: dict[str, str] = {}
    if isinstance(data, dict):
        for key in ("translations", "results", "data", "items"):
            if key in data and isinstance(data[key], (dict, list)):
                return normalize_translations(data[key])
        if all(isinstance(v, str) for v in data.values()) and data:
            return {str(k): v for k, v in data.items()}
        for k, v in data.items():
            if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_\-]+", str(k)):
                out[str(k)] = v
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            eid = item.get("id") or item.get("key") or item.get("k")
            txt = item.get("text") or item.get("translation") or item.get("zh") or item.get("value") or item.get("v")
            if eid is not None and isinstance(txt, str):
                out[str(eid)] = txt
    return out


# ---------------------------------------------------------------- 深度自检
def diagnose(cfg: dict) -> dict:
    """逐层探测：DNS → TCP → TLS → /models → /chat/completions。

    目的不是"再试一次"，而是把失败点定位到具体一层，避免用户在
    key / 地址 / 网络 之间反复猜。
    """
    import socket
    import ssl
    import time as _t

    base_url = (cfg.get("base_url") or "").strip()
    api_key = (cfg.get("api_key") or "").strip()
    model = (cfg.get("model") or "").strip()
    steps: list[dict] = []

    def add(name: str, ok: bool, note: str, ms: int = 0) -> None:
        steps.append({"name": name, "ok": ok, "note": note, "ms": ms})

    try:
        url = _normalize_endpoint(base_url)
    except AIError as exc:
        add("解析地址", False, str(exc))
        return {"ok": False, "endpoint": "", "steps": steps}

    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    # 1) DNS
    t0 = _t.time()
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        ips = sorted({i[4][0] for i in infos})
        add("DNS 解析", True, f"{host} → {', '.join(ips[:3])}", int((_t.time() - t0) * 1000))
    except Exception as exc:
        add("DNS 解析", False, f"无法解析 {host}：{exc}", int((_t.time() - t0) * 1000))
        return {"ok": False, "endpoint": url, "steps": steps}

    # 2) TCP
    t0 = _t.time()
    try:
        with socket.create_connection((host, port), timeout=8):
            add("TCP 连接", True, f"{host}:{port} 可连接", int((_t.time() - t0) * 1000))
    except Exception as exc:
        add("TCP 连接", False, f"{host}:{port} 连接失败：{exc}", int((_t.time() - t0) * 1000))
        return {"ok": False, "endpoint": url, "steps": steps}

    # 3) TLS
    if parsed.scheme == "https":
        t0 = _t.time()
        try:
            # Android/Chaquopy 上系统 CA 路径可能为空，优先用 certifi 的证书包
            try:
                import certifi
                ctx = ssl.create_default_context(cafile=certifi.where())
            except Exception:
                ctx = ssl.create_default_context()
            with socket.create_connection((host, port), timeout=8) as sock:
                with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                    cert = ssock.getpeercert() or {}
                    issuer = ""
                    for rdn in cert.get("issuer", ()):
                        for k, v in rdn:
                            if k == "commonName":
                                issuer = v
                    add("TLS 握手", True, f"证书由 {issuer or '未知机构'} 签发",
                        int((_t.time() - t0) * 1000))
        except Exception as exc:
            add("TLS 握手", False, f"握手失败：{exc}", int((_t.time() - t0) * 1000))
            return {"ok": False, "endpoint": url, "steps": steps}

    sess = requests.Session()
    sess.headers.update({"User-Agent": UA, "Accept": "application/json"})

    # 4) /models
    murl = url[: -len("/chat/completions")] + "/models"
    t0 = _t.time()
    try:
        r = sess.get(murl, headers={"Authorization": f"Bearer {api_key}"}, timeout=(10, 25))
        text = _body_text(r)
        ms = int((_t.time() - t0) * 1000)
        ctype = (r.headers.get("Content-Type") or "").split(";")[0]
        if r.status_code == 401:
            add("模型接口", False, f"HTTP 401：Key 被拒绝（{_summarize(text, 90)}）", ms)
        elif r.status_code == 404:
            add("模型接口", True, "该服务没有 /models（不影响对话）", ms)
        elif r.status_code >= 400:
            add("模型接口", False, f"HTTP {r.status_code}：{_summarize(text, 90)}", ms)
        elif text.lstrip().startswith("<"):
            add("模型接口", False, f"返回网页而非 JSON（{ctype}）", ms)
        else:
            try:
                n = len(json.loads(text).get("data") or [])
                add("模型接口", True, f"HTTP 200，返回 {n} 个模型", ms)
            except Exception:
                add("模型接口", True, f"HTTP 200（返回内容非模型列表）", ms)
    except requests.RequestException as exc:
        add("模型接口", False, _explain_request_error(exc), int((_t.time() - t0) * 1000))

    # 5) 对话
    t0 = _t.time()
    payload = {
        "model": model or "gpt-4o-mini",
        "messages": [{"role": "user", "content": "回复 ok 两个字"}],
        "max_tokens": 16,
        "stream": False,
    }
    try:
        r = sess.post(url, headers={"Authorization": f"Bearer {api_key}",
                                    "Content-Type": "application/json"},
                      data=json.dumps(payload).encode(), timeout=(15, 60))
        text = _body_text(r)
        ms = int((_t.time() - t0) * 1000)
        ctype = (r.headers.get("Content-Type") or "").split(";")[0]
        if r.status_code >= 400:
            add("对话接口", False, f"HTTP {r.status_code}：{_summarize(text, 120)}", ms)
        elif text.lstrip().startswith("<"):
            add("对话接口", False, f"返回网页而非 JSON（{ctype}）：{_summarize(text, 100)}", ms)
        elif not text.strip():
            add("对话接口", False, f"HTTP {r.status_code} 但响应为 0 字节", ms)
        else:
            try:
                data = json.loads(text)
                c = _pick_content(data)
                add("对话接口", True, f"HTTP {r.status_code}，返回 {len(c)} 字", ms)
            except AIError as exc:
                add("对话接口", False, str(exc)[:140], ms)
            except Exception:
                add("对话接口", False, f"返回内容不是 JSON：{_summarize(text, 100)}", ms)
    except requests.RequestException as exc:
        add("对话接口", False, _explain_request_error(exc), int((_t.time() - t0) * 1000))

    return {"ok": all(s["ok"] for s in steps), "endpoint": url, "steps": steps}
