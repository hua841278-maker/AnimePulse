"""
AI Content Generator for Anime SEO Articles.
Connects to actual AI models (OpenAI, Gemini, Zhipu GLM, SiliconFlow) based on user's database settings.
"""
import os
import re
import time
import uuid
import html as html_module
import io
import json
import math
import asyncio
import sys
from datetime import date, datetime
import requests
import psycopg2
from urllib.parse import urlparse
from dotenv import load_dotenv

load_dotenv()

import logger as L


from database import get_connection, release_connection
from agent_contracts import AgentContractError, parse_json_object, validate_research_dossier
from article_history import HistorySession
import technical_publish_gate
from agent_prompts import resolve_editorial_prompt
from harness_trace import trace_span
from generation_policy import (
    GenerationAuditError,
    build_generation_prompts,
    decode_generated_payload,
    recover_locale_text,
    resolve_media_placeholders,
    ensure_source_attribution,
    normalize_article_category,
    normalize_source_url,
    normalize_usage_metrics,
    parse_generated_payload,
    select_article_archetype,
    select_article_keywords,
    select_text_model,
    validate_claim_evidence_sources,
    validate_agentic_locale,
)

def get_db_connection():
    return get_connection()


def get_ai_settings():
    """从数据库 ai_settings 表中获取模型配置"""
    conn = get_db_connection()
    cur = conn.cursor()
    settings = {}
    try:
        cur.execute("SELECT key, value FROM ai_settings")
        for row in cur.fetchall():
            settings[row[0]] = row[1]
    except Exception as e:
        L.error(f"获取 AI 设置失败: {e}")
    finally:
        cur.close()
        release_connection(conn)

    defaults = {
        "text_model": "Qwen/Qwen3.5-35B-A3B",
        "text_flash_model": "Qwen/Qwen3.5-35B-A3B",
        "text_pro_model": "Qwen/Qwen3.5-122B-A10B",
        "text_api_key": "",
        "text_base_url": "",
        "text_temperature": "0.7",
        "text_top_p": "1.0",
        "text_max_tokens": "8192",
        "text_system_prompt": (
            "你是一个深谙二次元文化与搜索引擎优化的内容主编。"
            "创作高质量、高原创度并且事实边界清晰的动漫资讯。"
        ),
        "prompt_en": "",
        "prompt_zh": "",
        "prompt_ja": "",
        "prompt_ko": "",
        "prompt_new_anime": "",
        "prompt_old_anime": "",
        "image_model": "nano-banana-fast",
        "image_api_key": "",
        "image_prompt_template": "",
        "image_prompt_with_image": "",
        "image_prompt_no_image": "",
        "image_enhance_prompt": "",
        "relational_rule": "提取并优化 SEO 核心关键词。",
    }
    defaults.update(settings)
    return defaults


class TextModelError(AgentContractError):
    """Provider/response failure, never a generated article or judgment."""

    def __init__(self, reason, *, retryable=False):
        super().__init__(reason)
        self.retryable = retryable


class LocaleRepairError(AgentContractError):
    """The per-locale budget is exhausted; never rewrite the canonical article."""


def _text_response(data, *, strict=False, json_mode=False):
    choice = data["choices"][0]
    content = choice["message"]["content"]
    if strict:
        finish = choice.get("finish_reason")
        if finish == "length":
            raise TextModelError("truncated: model output hit the token limit")
        if finish == "content_filter":
            raise TextModelError("content_filtered: provider withheld the output")
        if not isinstance(content, str) or not content.strip():
            raise TextModelError("empty_response", retryable=True)
        if json_mode:
            try:
                parse_json_object(content)
            except AgentContractError as exc:
                raise TextModelError("invalid_json: model response violates the JSON object contract",
                                     retryable=True) from exc
    return content


class AIGenerator:
    """AI 内容生成器：文章改写 + 图像生成"""

    def __init__(self):
        self.settings = get_ai_settings()

    # ------------------------------------------------------------------ helpers

    def _slugify(self, title: str) -> str:
        text = title.lower()
        text = re.sub(r"[^\w\s-]", "", text)
        text = re.sub(r"\s+", "-", text)
        return text[:50]

    def _log_token_usage(self, model: str, prompt: str, response: str, usage: dict):
        metrics = normalize_usage_metrics(usage)
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO token_usage_logs
                       (model_name, prompt_content, response_content,
                        prompt_tokens, completion_tokens, total_tokens, cached_tokens)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (model, prompt, response,
                     metrics["prompt_tokens"],
                     metrics["completion_tokens"],
                     metrics["total_tokens"],
                     metrics["cached_tokens"]),
                )
                row = cur.fetchone()
                conn.commit()
            return row[0] if row and type(row[0]) is int else None
        except Exception as e:
            L.error(f"记录 Token 日志失败: {e}")
            return None
        finally:
            if conn is not None:
                release_connection(conn)


    # ------------------------------------------------------------------ text model

    def _validated_text_response(self, data, *, strict, json_mode, model, max_tokens, attempt):
        """Persist only safe failure metadata before propagating the original error."""
        try:
            return _text_response(data, strict=strict, json_mode=json_mode)
        except TextModelError as exc:
            try:
                choice = data["choices"][0]
                content = choice["message"].get("content")
                finish = choice.get("finish_reason")
                usage = data.get("usage")
                usage = usage if isinstance(usage, dict) else {}
                def count(name):
                    value = usage.get(name)
                    return value if type(value) is int and value >= 0 else 0
                category = str(exc).split(":", 1)[0]
                details = {
                    "failure_category": category if category in {
                        "truncated", "content_filtered", "empty_response", "invalid_json"} else "response_invalid",
                    "finish_reason": finish if finish in {
                        "stop", "length", "content_filter", "tool_calls", "function_call"} else "unknown",
                    "output_chars": len(content) if isinstance(content, str) else 0,
                    "prompt_tokens": count("prompt_tokens"),
                    "completion_tokens": count("completion_tokens"),
                    "total_tokens": count("total_tokens"),
                    "model": model, "max_tokens": max_tokens, "attempt": attempt,
                }
                L.db_log("WARN", "text_model_response", "Model response rejected", details)
            except Exception:
                # Diagnostics cannot change response validation or provider retries.
                pass
            raise

    async def _call_text_model(self, prompt: str, system_override: str = "", model_override: str = None,
                               *, strict: bool = False, json_mode: bool = False,
                               json_schema: dict = None, attempt_limit=None,
                               timeout_seconds=None, validate_json_response=True) -> str:
        if attempt_limit is not None and (type(attempt_limit) is not int or attempt_limit <= 0):
            raise TextModelError("attempt_limit must be a positive integer")
        if timeout_seconds is not None and (
                isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or timeout_seconds <= 0
                or (isinstance(timeout_seconds, float) and not math.isfinite(timeout_seconds))):
            raise TextModelError("timeout_seconds must be finite and positive")
        from editorial_runtime import _budget, remaining_seconds
        if _budget.get() is not None:
            timeout_seconds = min(timeout_seconds or remaining_seconds(),remaining_seconds())
            if timeout_seconds <= 0:
                raise TextModelError('editorial deadline exhausted')
        # Preserve finite huge integer budgets without overflowing float conversion.
        deadline = (asyncio.get_running_loop().time() + min(timeout_seconds, sys.float_info.max)
                    if timeout_seconds is not None else None)

        def remaining():
            if deadline is None:
                return None
            value = deadline - asyncio.get_running_loop().time()
            if value <= 0:
                raise TextModelError("request_failed: review deadline exhausted")
            return value

        async def run_sync(function, *args, **kwargs):
            # Only explicitly bounded calls move response diagnostics / DB logs
            # off-loop. Cancellation stops waiting, not the synchronous worker.
            if deadline is None:
                return function(*args, **kwargs)
            wait_left = remaining()
            try:
                return await asyncio.wait_for(asyncio.to_thread(function, *args, **kwargs), wait_left)
            except asyncio.TimeoutError as exc:
                raise TextModelError("request_failed: review deadline exhausted") from exc

        def safe_log(function, *args):
            try:
                return function(*args)
            except Exception:
                return None

        def consume_response(response, trace_receipt):
            response.raise_for_status()
            data = response.json()
            usage = data.get('usage') if isinstance(data, dict) else None
            usage = usage if isinstance(usage, dict) else {}
            # Missing provider accounting is unknown, never a fabricated zero.
            def observed(*names):
                for name in names:
                    value = usage.get(name)
                    if type(value) is int and value >= 0:
                        return value
                return None
            cached = observed('cached_tokens', 'cache_read_input_tokens', 'prompt_cache_hit_tokens')
            details = usage.get('prompt_tokens_details')
            if cached is None and isinstance(details, dict):
                value = details.get('cached_tokens')
                cached = value if type(value) is int and value >= 0 else None
            trace_receipt.update(prompt_tokens=observed('prompt_tokens','input_tokens'),
                completion_tokens=observed('completion_tokens','output_tokens'),
                total_tokens=observed('total_tokens'), cached_tokens=cached)
            content = self._validated_text_response(
                data, strict=strict, json_mode=json_mode and validate_json_response,
                model=model, max_tokens=max_tokens, attempt=attempt + 1)
            identity = safe_log(self._log_token_usage, model, prompt, content, usage)
            trace_receipt.update(token_log_id=identity if type(identity) is int else None)
            return content

        if json_schema is not None:
            json_mode = True
        model   = model_override or self.settings.get("text_model", "gpt-4o")
        api_key = self.settings.get("text_api_key", "")
        sys_p   = system_override.strip() if system_override.strip() else self.settings.get("text_system_prompt", "你是一个深谙二次元文化与搜索引擎优化的顶级内容主编。")
        
        # Advanced configurations
        base_url = self.settings.get("text_base_url", "").strip()
        temperature = float(self.settings.get("text_temperature", 0.7))
        top_p = float(self.settings.get("text_top_p", 1.0))
        max_tokens = int(self.settings.get("text_max_tokens", 4000))
        is_flash_model = "flash" in model.lower()
        timeout_key = "text_flash_timeout" if is_flash_model else "text_request_timeout"
        retry_key = "text_flash_retries" if is_flash_model else "text_max_retries"
        request_timeout = int(self.settings.get(timeout_key, 75 if is_flash_model else 90))
        max_retries = int(self.settings.get(retry_key, 1 if is_flash_model else 3))
        if attempt_limit is not None:
            max_retries = min(max_retries, attempt_limit)

        if not api_key:
            if strict:
                raise TextModelError("missing_api_key: text provider is not configured")
            return f"错误: 尚未配置 {model} 的 API Key。"

        await run_sync(safe_log, L.debug, f"调用文本模型 {model}...")
        
        for attempt in range(max_retries):
            try:
                if attempt > 0:
                    wait_sec = attempt * 15
                    await run_sync(safe_log, L.warn, f"文本模型调用失败，{wait_sec}s 后重试（第 {attempt} 次）...")
                    if deadline is None:
                        await asyncio.sleep(wait_sec)
                    else:
                        wait_left = remaining()
                        await asyncio.wait_for(asyncio.sleep(wait_sec), wait_left)

                # 智谱 GLM
                if "glm" in model.lower():
                    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
                    payload = {
                        "model": model,
                        "messages": [
                            {"role": "system", "content": sys_p},
                            {"role": "user",   "content": prompt},
                        ],
                        "temperature": temperature,
                        "top_p": top_p,
                        "max_tokens": max_tokens
                    }
                    if json_schema is not None:
                        payload["response_format"] = {"type": "json_schema", "json_schema": {
                            "name": "research_action", "strict": True, "schema": json_schema}}
                    elif json_mode:
                        payload["response_format"] = {"type": "json_object"}
                    endpoint = base_url if base_url else "https://open.bigmodel.cn/api/paas/v4/chat/completions"

                # OpenAI / DeepSeek / SiliconFlow / Other Compatible
                else:
                    if base_url:
                        base = base_url
                    elif ("gpt" in model.lower() or "deepseek" in model.lower()) and "/" not in model:
                        base = ("https://api.deepseek.com/chat/completions"
                                if "deepseek" in model.lower()
                                else "https://api.openai.com/v1/chat/completions")
                    else:
                        base = "https://api.siliconflow.cn/v1/chat/completions"

                    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
                    payload = {
                        "model": model, 
                        "messages": [
                            {"role": "system", "content": sys_p},
                            {"role": "user",   "content": prompt},
                        ], 
                        "temperature": temperature,
                        "top_p": top_p,
                        "max_tokens": max_tokens
                    }
                    if json_schema is not None:
                        payload["response_format"] = {"type": "json_schema", "json_schema": {
                            "name": "research_action", "strict": True, "schema": json_schema}}
                    elif json_mode:
                        payload["response_format"] = {"type": "json_object"}
                    if model.startswith("Qwen/Qwen3.5-"):
                        payload["enable_thinking"] = False
                    endpoint = base

                wait_left = remaining()
                provider_timeout = request_timeout if wait_left is None else min(request_timeout, wait_left)
                from editorial_runtime import consume
                consume('model')
                with trace_span('text_provider', kind='provider', model_name=model,
                        attempt=attempt + 1, token_log_id=None, prompt_tokens=None,
                        completion_tokens=None, total_tokens=None, cached_tokens=None) as request_span:
                    request = asyncio.to_thread(requests.post, endpoint, headers=headers, json=payload,
                                                timeout=provider_timeout, proxies={"http": None, "https": None})
                    resp = await request if deadline is None else await asyncio.wait_for(request, wait_left)
                    return await run_sync(consume_response, resp, request_span)

            except Exception as e:
                from editorial_runtime import BudgetExceeded
                if isinstance(e, BudgetExceeded):
                    raise
                error = e
                retryable = True
                if isinstance(e, requests.HTTPError) and e.response is not None:
                    status = e.response.status_code
                    retryable = status in (408, 409, 429) or status >= 500
                    try:
                        provider_code = (await run_sync(e.response.json)).get("code")
                    except (ValueError, AttributeError):
                        provider_code = None
                    if not isinstance(provider_code, (int, float)):
                        provider_code = "unknown"
                    error = TextModelError(
                        f"http_error HTTP {status} code {provider_code}", retryable=retryable)
                elif isinstance(e, TextModelError):
                    retryable = e.retryable
                elif strict:
                    error = TextModelError(f"request_failed: {type(e).__name__}", retryable=True)
                # Logging errors must neither fabricate success nor add a request.
                try:
                    await run_sync(safe_log, L.warn, f"文本模型调用异常 (第{attempt+1}次): {error}")
                except (asyncio.TimeoutError, TextModelError):
                    pass
                if not retryable or attempt >= max_retries - 1:
                    if strict:
                        raise error from (e if error is not e else None)
                    return f"AI 生成失败（请求{attempt+1}次）: {error}"
        
        if strict:
            raise TextModelError("request_failed: no successful provider attempt")
        return "AI 生成失败: 超出最大重试次数"



    # ------------------------------------------------------------------ image helpers

    def _build_image_prompt(self, article_title: str, has_existing_image: bool, visual_prompt: str = "") -> str:
        """
        构建图像提示词（针对 Kolors / FLUX 优化）。

        优先级：
          1. AI 提取的 visual_prompt（如果有，最准确）
          2. 后台配置了对应场景的模板（image_prompt_with_image / image_prompt_no_image）
          3. 否则 → 自动清洗标题生成
        """
        # 公共质量词
        quality = "masterpiece, best quality, ultra-detailed, 8k resolution, professional illustration, sharp focus"
        # 公共负向描述（Kolors 不支持 negative_prompt 参数，统一写在正向里）
        no_tags = "no text, no watermark, no subtitle, no logo, no signature"

        # 如果大模型直接生成了高质量的 visual_prompt，直接拿来做核心
        if visual_prompt:
            return f"{quality}, {visual_prompt}, {no_tags}"

        # 清洗标题：去掉停用词，保留核心实体
        stopwords = r"\b(the|a|an|is|are|was|were|in|of|to|and|for|with|on|at|by|from|as|gets|new|tv|reveals|season|episode|manga|anime|series)\b"
        topic = re.sub(stopwords, "", article_title.lower())
        topic = re.sub(r"\s+", " ", topic).strip()[:70]

        if has_existing_image:
            # ── 有原图场景 ──
            tmpl = self.settings.get("image_prompt_with_image", "").strip()
            if tmpl and "[Article Topic]" in tmpl:
                return tmpl.replace("[Article Topic]", article_title)
            # 自动 Prompt：横版 Key Visual
            return (
                f"{quality}, "
                f"anime key visual, topic: {topic}, "
                "cinematic wide shot, rich background environment, "
                "vibrant saturated colors, dramatic rim lighting, "
                f"{no_tags}"
            )
        else:
            # ── 无原图场景 ──
            tmpl = self.settings.get("image_prompt_no_image", "").strip()
            if tmpl and "[Article Topic]" in tmpl:
                return tmpl.replace("[Article Topic]", article_title)
            # 自动 Prompt：封面风格
            return (
                f"{quality}, "
                f"anime magazine cover art, theme: {topic}, "
                "dynamic composition, expressive main character or iconic scene, "
                "colorful gradient background, glowing particle effects, "
                f"{no_tags}"
            )


    def _download_to_local(self, image_url: str, slug: str) -> str:
        """Localize safe raster bytes, verifying decodability before writing."""
        from outbound_web import PublicWebClient
        from PIL import Image
        if self._usable_local_media(image_url):
            return image_url
        if not isinstance(image_url, str) or not image_url.startswith(("http://", "https://")):
            return ""
        try:
            result = PublicWebClient(max_bytes=8_000_000).fetch_image(image_url)
            body = result["body"]
            with Image.open(io.BytesIO(body)) as image:
                image_format = image.format
                image.verify()
            extension = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp",
                         "GIF": ".gif", "BMP": ".bmp", "ICO": ".ico"}.get(image_format)
            if not extension:
                return ""
            upload_dir = technical_publish_gate._DEFAULT_MEDIA_ROOT
            upload_dir.mkdir(parents=True, exist_ok=True)
            safe_slug = re.sub(r"[^a-zA-Z0-9-]", "", str(slug))[:40] or "image"
            filename = f"{safe_slug}-{uuid.uuid4().hex[:8]}{extension}"
            (upload_dir / filename).write_bytes(body)
            return f"/uploads/{filename}"
        except Exception as e:
            L.warn(f"图片下载失败: {e}")
            return ""

    @staticmethod
    def _usable_local_media(value):
        """Use the same path/decoding checks as the final technical gate."""
        return (isinstance(value, str) and value.startswith("/uploads/")
                and technical_publish_gate._usable_media(
                    value, technical_publish_gate._DEFAULT_MEDIA_ROOT, None))

    # Web image search has been moved to scrape_news.py into a 4-engine matrix

    # ------------------------------------------------------------------ image model

    def _log_image_usage(self, model: str, prompt: str, result_url: str):
        """将图像生成记录写入 token_usage_logs（图像无 token，用 -1 标记）"""
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO token_usage_logs
                       (model_name, prompt_content, response_content,
                        prompt_tokens, completion_tokens, total_tokens)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (model, prompt, result_url, -1, -1, -1),
                )
                conn.commit()
            release_connection(conn)
        except Exception as e:
            L.error(f"记录图像 Token 日志失败: {e}")

    async def _call_image_model(self, article_title: str,
                                existing_image_url: str = "", slug: str = "", visual_prompt: str = "", prompt_override: str = "") -> str:
        """
        调用 AI 成图模型。统一使用 Nano Banana 进行生图或垫图二次加工。
        """
        model   = "nano-banana-fast"
        api_key = self.settings.get("image_api_key", "")

        if not api_key:
            return ""

        has_img = bool(existing_image_url)
        prompt  = prompt_override if prompt_override else self._build_image_prompt(article_title, has_img, visual_prompt)
        L.debug(f"调用图像模型 {model} ({'有原图二次加工' if has_img else '无图新建'})...")
        L.debug(f"Image Prompt: {prompt[:90]}...")

        try:
            # ===== Grsai Nano Banana =====
            headers  = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
            
            init_image = ""
            if has_img and existing_image_url:
                import base64
                try:
                    img_data = None
                    mime_type = "image/jpeg"
                    
                    if existing_image_url.startswith("http"):
                        import asyncio
                        import requests
                        resp_img = await asyncio.to_thread(requests.get, existing_image_url, timeout=10)
                        if resp_img.status_code == 200:
                            img_data = resp_img.content
                            mime_type = resp_img.headers.get("Content-Type", "image/jpeg")
                    else:
                        # 拼接本地路径
                        import os
                        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                        local_path = existing_image_url.lstrip("/")
                        full_path = os.path.join(base_dir, "public", local_path)
                        if os.path.exists(full_path):
                            import asyncio
                            def _read_img():
                                with open(full_path, "rb") as f:
                                    return f.read()
                            img_data = await asyncio.to_thread(_read_img)
                            if full_path.endswith(".png"):
                                mime_type = "image/png"
                            elif full_path.endswith(".webp"):
                                mime_type = "image/webp"
                                
                    if img_data:
                        img_b64 = base64.b64encode(img_data).decode("utf-8")
                        init_image = f"data:{mime_type};base64,{img_b64}"
                except Exception as e:
                    L.warn(f"[IMAGE] 获取垫图失败: {e}")
            
            payload = {
                "model": "nano-banana-fast",
                "prompt": prompt,
                "aspectRatio": "auto",
                "imageSize": "1K",
                "urls": [init_image] if init_image else [],
                "webHook": "",
                "shutProgress": True
            }

            import asyncio
            import requests
            L.info("正在调用 Grsai Nano Banana API...")
            resp = await asyncio.to_thread(requests.post,
                "https://api.grsai.com/v1/draw/nano-banana",
                headers=headers, json=payload, timeout=150,
                proxies={"http": None, "https": None},
                stream=True
            )
            
            if resp.status_code != 200:
                L.warn(f"Grsai API 异常响应: {resp.status_code} - {resp.text}")
            resp.raise_for_status()
            
            # Grsai 返回的是 SSE (Server-Sent Events) 格式
            image_url = ""
            import json
            for line in resp.iter_lines():
                if not line: continue
                line_str = line.decode('utf-8').strip()
                if line_str.startswith("data: "):
                    json_str = line_str[len("data: "):].strip()
                    if not json_str: continue
                    try:
                        result = json.loads(json_str)
                        if result.get("status") == "succeeded" and result.get("results"):
                            image_url = result["results"][0].get("url", "")
                            break
                        elif result.get("code") == -1:
                            L.warn(f"Grsai API 错误: {result.get('msg')}")
                            break
                    except Exception:
                        pass
            
            if not image_url:
                L.error(f"Grsai API 无法提取图片 URL，可能已超时或异常中止。")
                
            if image_url:
                local = self._download_to_local(image_url, slug or self._slugify(article_title))
                L.info(f"[IMAGE] Nano Banana 生图成功 → {local or image_url}")
                self._log_image_usage("nano-banana-fast", prompt, local or image_url)
                return local or image_url
            return ""

        except Exception as e:
            L.error(f"图像生成失败 [{model}]: {e}")
            return ""

    async def edit_image(self, image_path: str, edit_prompt: str, slug: str) -> str:
        """
        使用 Nano Banana 进行图生图/局部修改
        """
        L.info(f"[IMAGE EDIT] 调用 Nano Banana 进行精修: {edit_prompt}")
        return await self._call_image_model("", existing_image_url=image_path, slug=slug+"-edit", prompt_override=edit_prompt)

    # ------------------------------------------------------------------ main entry

    async def _translate_locale(self, language, canonical_english, dossier, flash_model):
        import json

        bundle = resolve_editorial_prompt("translation", article=canonical_english)
        request = {
            "target_locale": language,
            "untrusted_data": {"canonicalEnglish": canonical_english,
                               "research_dossier": dossier,
                               "locale_preference": self.settings.get(f"prompt_{language}", "")},
        }
        for attempt in range(2):
            # Provider failure is terminal. Only local format validation can consume
            # the one correction request, with no nested model retries/correction.
            with trace_span('translation', kind='model', model_name=flash_model, attempt=attempt + 1,
                            **bundle.trace_metadata()):
                raw = await self._call_text_model(
                    prompt=bundle.with_skills(json.dumps(request, ensure_ascii=False)), system_override=bundle.system,
                    model_override=flash_model, strict=True, json_mode=True,
                    attempt_limit=1, validate_json_response=False,
                )
            try:
                translated = parse_json_object(raw)
                parse_generated_payload(json.dumps(translated, ensure_ascii=False), agentic=True,
                                        required_locales=(language,))
                return translated["translations"][language]
            except (AgentContractError, GenerationAuditError, TypeError, ValueError, RecursionError):
                if attempt == 1:
                    raise LocaleRepairError(f"{language} translation format-invalid after two requests.") from None
                # Do not reflect malformed/untrusted model output into control feedback.
                request["format_feedback"] = {
                    "code": "format-invalid",
                    "required": "Return the requested locale with nonempty text title, meta_description, and safe visible html_content.",
                }

    async def _translate_missing_locales(self, translations, flash_model, dossier=None,
                                         languages=("zh", "ja", "ko")):
        # Structure alone is repairable; never replace unsafe or wrongly typed
        # public text, including when this controller is called through an adapter.
        for language, translation in translations.items():
            validate_agentic_locale(translation, language, require_complete=False)
        validate_agentic_locale(translations.get("en"), "en")
        for language in languages:
            try:
                validate_agentic_locale(translations.get(language), language)
            except GenerationAuditError:
                translations[language] = await self._translate_locale(
                    language, translations["en"], dossier or {}, flash_model)
        return translations

    async def _translate_ja_ko(self, translations: dict, flash_model: str) -> dict:
        """Compatibility adapter; production uses the same per-locale controller."""
        return await self._translate_missing_locales(translations, flash_model, languages=("ja", "ko"))

    async def _resolve_trailer_html(self, trailer_keyword: str) -> str:
        if not trailer_keyword:
            return ""
        try:
            import asyncio
            from duckduckgo_search import DDGS

            results = await asyncio.to_thread(
                lambda: list(DDGS().videos(trailer_keyword, max_results=3))
            )
            for result in results:
                url = result.get("content", "") or result.get("embed_url", "")
                match = re.search(r"(?:v=|embed/)([A-Za-z0-9_-]{6,})", url)
                if match:
                    video_id = match.group(1)
                    return (
                        '<div class="trailer-container">'
                        f'<iframe src="https://www.youtube-nocookie.com/embed/{video_id}" '
                        'title="Official trailer" loading="lazy" '
                        'allow="accelerometer; autoplay; clipboard-write; encrypted-media; '
                        'gyroscope; picture-in-picture" allowfullscreen></iframe></div>'
                    )
        except Exception as exc:
            L.warn(f"[TRAILER] 搜索预告片失败: {exc}")
        return ""

    async def _agent_model_call(self, system, user, model_override=None):
        """Fresh two-message JSON calls for independent review."""
        return await self._call_text_model(
            prompt=user, system_override=system,
            strict=True, json_mode=True,
            model_override=(model_override or self.settings.get("text_pro_model")
                            or self.settings.get("text_model") or "Qwen/Qwen3.5-122B-A10B"),
        )

    async def _review_model_call(self, system, user, *, timeout_seconds):
        """One provider request; action parsing/correction belongs to the controller."""
        if timeout_seconds is None:
            raise TextModelError("timeout_seconds must be finite and positive")
        from review_protocol import review_action_schema
        try:
            context=json.loads(user)
        except (TypeError,ValueError):
            context={}
        observations=context.get('review_observations',[]) if isinstance(context,dict) else []
        policy = context.get("trusted_control_feedback", {}).get("claim_check_policy", {}) if isinstance(context, dict) else {}
        return await self._call_text_model(
            prompt=user, system_override=system, strict=True, json_mode=True,
            json_schema=review_action_schema(
                observations,
                claim_check_ids=tuple(target["id"] for target in policy.get("targets", ())),
                claim_source_ids=tuple(source["id"] for source in policy.get("allowed_body_sources", ())),
            ),
            model_override=(self.settings.get("text_pro_model") or self.settings.get("text_model")
                            or "Qwen/Qwen3.5-122B-A10B"),
            attempt_limit=1, timeout_seconds=timeout_seconds, validate_json_response=False,
        )

    async def _research_model_call(self, system, user, model_override=None):
        """Research-only structured output, without weakening local evidence checks."""
        from research_agent import research_action_schema
        return await self._call_text_model(
            prompt=user, system_override=system, strict=True,
            json_schema=research_action_schema(),
            model_override=(model_override or self.settings.get("text_pro_model")
                            or self.settings.get("text_model") or "Qwen/Qwen3.5-122B-A10B"),
        )

    async def _research_candidate(self, item, recent_articles=None, *, history_session=None):
        from research_agent import ResearchTools, run_research_agent
        session = HistorySession() if history_session is None else history_session
        dossier = await run_research_agent(
            item, self._research_model_call, ResearchTools(history_session=session),
            now=getattr(self, "_clock", None),
        )
        dossier["research_model"] = (self.settings.get("text_pro_model")
                                     or self.settings.get("text_model") or "Qwen/Qwen3.5-122B-A10B")
        return dossier

    async def _judge_article(self, article, dossier, recent=None, *, history_session=None):
        import os
        from ai_quality_judge import judge_article_quality, judge_article_quality_multi_agent
        from review_tools import ReviewTools
        from review_protocol import ReviewUnavailable, attach_review_trace
        article["judge_model"] = (self.settings.get("text_pro_model")
                                  or self.settings.get("text_model") or "Qwen/Qwen3.5-122B-A10B")
        use_multi_agent = (
            bool(self.settings.get("multi_agent_review"))
            or os.getenv("ANIME_MULTI_AGENT_REVIEW") == "1"
        )
        use_progressive = (
            bool(self.settings.get("progressive_skills"))
            or os.getenv("ANIME_PROGRESSIVE_SKILLS") == "1"
        )
        try:
            tools = ReviewTools() if history_session is None else ReviewTools(history_session=history_session)
            if use_multi_agent:
                audit = await judge_article_quality_multi_agent(
                    article, dossier, [], self._review_model_call,
                    tools=tools, history_session=history_session,
                    technical_eligibility=article["technical_publish_gate"],
                    now=getattr(self, "_clock", None),
                    progressive_skills=use_progressive or True,
                )
            else:
                extra_kwargs = {"progressive_skills": True} if use_progressive else {}
                audit = await judge_article_quality(
                    article, dossier, [], self._review_model_call,
                    tools=tools, history_session=history_session,
                    technical_eligibility=article["technical_publish_gate"],
                    now=getattr(self, "_clock", None),
                    **extra_kwargs,
                )
        except ReviewUnavailable as exc:
            if isinstance(getattr(exc, "review_diagnostic", None), dict):
                exc.review_diagnostic["model_name"] = article["judge_model"]
            raise
        audit["model_name"] = article["judge_model"]
        attach_review_trace(article, audit)
        return audit

    def _localize_body_images(self, body, slug):
        """Localize writer img tags; invalid inline media may be omitted."""
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(body, "html.parser")
        replacements = {}
        for index, image in enumerate(soup.find_all("img")):
            local = self._download_to_local(image.get("src", ""), slug)
            if not self._usable_local_media(local):
                image.decompose()
                continue
            marker = f"LOCALIZED_IMAGE_{uuid.uuid4().hex}_{index}"
            alt = html_module.escape(str(image.get("alt") or ""), quote=True)
            src = html_module.escape(local, quote=True)
            replacements[marker] = f'<img src="{src}" alt="{alt}" loading="lazy" decoding="async">'
            image.replace_with(soup.new_string(marker))
        serialized = str(soup)
        for marker, replacement in replacements.items():
            serialized = serialized.replace(marker, replacement)
        return serialized

    async def generate_article(self, scraped_item: dict, recent_articles: list = None,
                               research_dossier=None, *, forced_category=None,
                               history_session=None, write_only=False) -> dict:
        import json

        title = str(scraped_item.get("title") or "").strip()
        if not title:
            raise GenerationAuditError("Scraped article has no title.")
        session = HistorySession() if history_session is None else history_session
        # Keep the receipt local to this call; AIGenerator instances are reused.
        from research_agent import ResearchTools, initial_history_observation
        tools = ResearchTools(history_session=session)
        if research_dossier is not None:
            research_dossier = validate_research_dossier(research_dossier)
            await initial_history_observation(
                {**scraped_item, 'topic': research_dossier.get('topic', '')}, tools)
        dossier = (await self._research_candidate(scraped_item, history_session=session)
                   if research_dossier is None else research_dossier)
        dossier = validate_research_dossier(dossier)
        if (dossier['decision'] == 'UPDATE_EXISTING'
                and session.target_state(dossier['existing_article_slug']) is None):
            raise AgentContractError('update slug must have been observed in site history lookup')
        update_guard = None
        if dossier['decision'] == 'UPDATE_EXISTING':
            # Direct generation uses the same bounded, observed-version body
            # read as the pipeline. Never trust a caller-provided original date.
            from publisher import _bind_update_target
            update_guard = await _bind_update_target(dossier['existing_article_slug'], history_session=session)
            scraped_item = dict(scraped_item, existing_publish_date=update_guard['date'])
        if dossier["decision"] == "ABANDON":
            error = AgentContractError("Research decision ABANDON: " + dossier["reasoning_summary"])
            error.research_dossier = dossier
            raise error

        source_text = str(scraped_item.get("text_content") or "")
        seed_url = normalize_source_url(scraped_item.get("link"))
        dossier_urls = {
            normalize_source_url(source.get("url"))
            for source in dossier["sources"] if isinstance(source, dict)
        }
        dossier_urls.discard("")
        allowed_urls = dossier_urls | ({seed_url} if seed_url else set())
        source_url = seed_url or next(iter(sorted(dossier_urls)), "")
        if not source_url:
            raise AgentContractError("Research dossier has no valid source URL.")

        category = normalize_article_category(scraped_item.get("category", "新闻资讯"), dossier["topic"])
        selected_model, routing_reason = select_text_model(category, source_text, self.settings)
        flash_model = self.settings.get("text_flash_model") or self.settings.get("text_model") or selected_model
        archetype = select_article_archetype(dossier["topic"], category, source_text)
        target = session.target_state(dossier['existing_article_slug']) if dossier['decision'] == 'UPDATE_EXISTING' else None
        update_target = (dict(slug=target['slug'], title=target['title'], content=target['content'],
                              truncated=not target['body_complete']) if target and target['body_read'] else None)
        bundle = resolve_editorial_prompt("writing", dossier=dossier)
        system_prompt, user_prompt = build_generation_prompts(
            title=title, category=category, text_content=source_text,
            settings=self.settings, source_url=source_url,
            history_context=session.public_context(), update_target=update_target,
            generation_feedback=scraped_item.get("generation_feedback", ""),
            research_dossier=dossier,
            candidate_context=scraped_item, now=getattr(self, "_clock", None),
            editorial_prompt=bundle,
        )
        with trace_span('writing', model_name=selected_model, **bundle.trace_metadata()):
            session.record_prompt_usage('write', user_prompt)
            raw = await self._call_text_model(
                prompt=user_prompt, system_override=system_prompt, model_override=selected_model,
                strict=True, json_mode=True,
            )
        # Retain actual available locale text before optional writer fields are
        # processed. A missing/malformed locale must not erase the other locale.
        decoded = decode_generated_payload(raw)
        raw_locales = decoded.get("translations")
        available_locales = recover_locale_text(raw_locales)
        primary = next((available_locales[language] for language in ("zh", "en")
                        if language in available_locales
                        and isinstance(available_locales[language].get("html_content"), str)
                        and available_locales[language]["html_content"].strip()), {})
        recoverable_article = {
            "slug": dossier.get("existing_article_slug") or self._slugify(title),
            "title": primary.get("title") if isinstance(primary.get("title"), str) else title,
            "content": primary.get("html_content", ""), "translations": available_locales,
            "cover_image": "", "status": "draft", "research_dossier": dossier,
            "research_prompt_version": dossier.get("prompt_version", ""),
            "research_model": dossier.get("research_model", ""),
            "_review_diagnostic": "writer_format_invalid",
        }
        from publisher import _history_receipt
        recoverable_article['_history_receipt'] = _history_receipt(session, update_guard)
        if update_guard is not None:
            recoverable_article['_update_target'] = update_guard
        try:
            payload = parse_generated_payload(raw, agentic=True, required_locales=("en",))
            translations = payload["translations"]
            recoverable_article["translations"] = translations
            validate_claim_evidence_sources(payload, source_url, source_text, allowed_source_urls=allowed_urls)
            await self._translate_missing_locales(translations, flash_model, dossier)
            payload = parse_generated_payload(json.dumps(payload, ensure_ascii=False), agentic=True,
                                              required_locales=("en", "zh", "ja", "ko"))
        except (GenerationAuditError, AgentContractError) as exc:
            recoverable_article["translations"] = recover_locale_text(recoverable_article["translations"])
            current_zh = recoverable_article["translations"].get("zh", {})
            if current_zh.get("html_content"):
                recoverable_article["content"] = current_zh["html_content"]
                recoverable_article["title"] = current_zh.get("title") or recoverable_article["title"]
            exc.article = recoverable_article
            raise

        translations = payload["translations"]
        zh = translations["zh"]
        slug = (dossier["existing_article_slug"] if dossier["decision"] == "UPDATE_EXISTING"
                else re.sub(r"[^a-z0-9-]", "", str(payload.get("slug") or "").lower()).strip("-")
                or self._slugify(dossier["topic"]))
        from agent_runtime_context import trusted_server_context
        article_date = (scraped_item.get("existing_publish_date")
                        if dossier["decision"] == "UPDATE_EXISTING"
                        else trusted_server_context(getattr(self, "_clock", None))["as_of"][:10])
        article = {
            "slug": slug, "title": zh["title"], "content": zh["html_content"],
            "excerpt": zh["meta_description"], "meta_description": zh["meta_description"],
            "category": normalize_article_category(payload.get("category"), dossier["topic"]),
            "author": "AnimePulse", "cover_image": "", "date": article_date,
            "read_time": max(1, len(re.sub(r"<[^>]+>", "", zh["html_content"])) // 400),
            "keywords": select_article_keywords(scraped_item.get("keywords"), payload.get("keywords"),
                                                dossier["topic"], category),
            "translations": translations, "schema_data": payload.get("schema_data") or {},
            "claim_evidence": payload.get("claim_evidence", []),
            "unique_value": payload.get("unique_value") or "",
            "needs_editor_review": payload.get("needs_editor_review", False),
            "self_check": payload.get("self_check") or {}, "status": "draft",
            "generation_model": selected_model, "generation_route": routing_reason,
            "article_archetype": archetype, "require_source": True,
            "research_dossier": dossier, "research_prompt_version": dossier.get("prompt_version", ""),
            "research_model": dossier.get("research_model", ""),
        }
        article['_history_receipt'] = _history_receipt(session, update_guard)
        if update_guard is not None:
            article['_update_target'] = update_guard
        # CLI-forced categories are part of the reviewed public snapshot. Bind
        # them before the technical gate and independent judge so the audit
        # fingerprint cannot be invalidated by a post-review mutation.
        if forced_category is not None:
            forced_category = str(forced_category).strip()
            if not forced_category:
                raise GenerationAuditError("forced_category must be non-empty")
            article["category"] = forced_category
        try:
            if not article_date:
                raise GenerationAuditError("UPDATE_EXISTING requires the canonical existing publish date.")
            try:
                if isinstance(article_date, datetime):
                    article["date"] = article_date.date().isoformat()
                elif isinstance(article_date, date):
                    article["date"] = article_date.isoformat()
                elif isinstance(article_date, str):
                    article["date"] = datetime.fromisoformat(article_date.strip().replace("Z", "+00:00")).date().isoformat()
                else:
                    raise ValueError("date must be ISO text or a date object")
            except ValueError as exc:
                raise GenerationAuditError("Article publish date is invalid.") from exc
            # Attribute researched evidence rather than elevating the seed clue.
            for citation in sorted(dossier_urls):
                ensure_source_attribution(translations, citation)

            inline_images = [dict(image) for image in payload.get("inline_images", [])
                             if isinstance(image, dict)] if isinstance(payload.get("inline_images", []), list) else []
            scraped_extra = scraped_item.get("extra_images") or []
            replacements = {}
            for index, image in enumerate(inline_images):
                image_id = str(image.get("id") or f"img{index + 1}")
                if not re.fullmatch(r"img[1-9][0-9]*", image_id):
                    continue
                image_url = image.get("source_url") or (scraped_extra[index] if index < len(scraped_extra) else "")
                local = self._download_to_local(image_url, slug) if image_url else ""
                replacements[image_id] = local if self._usable_local_media(local) else ""
            trailer_html = await self._resolve_trailer_html(payload.get("trailer_keyword", ""))
            resolve_media_placeholders(translations, inline_images, replacements, trailer_html)
            for translation in translations.values():
                if not isinstance(translation, dict):
                    continue
                body = translation.get("html_content", "")
                if not isinstance(body, str):
                    raise GenerationAuditError("Translation body must be text.")
                translation["html_content"] = self._localize_body_images(body, slug)

            raw_cover = scraped_item.get("cover_image") or ""
            local_raw = self._download_to_local(raw_cover, slug) if raw_cover else ""
            generated_cover = ""
            if self.settings.get("image_api_key"):
                try:
                    generated = await self._call_image_model(article["title"], local_raw, slug, payload.get("visual_prompt", ""))
                    generated_cover = self._download_to_local(generated, slug) if generated else ""
                except Exception as exc:
                    L.warn(f"Cover generation failed; using verified raw cover if available: {exc}")
            article["cover_image"] = generated_cover if self._usable_local_media(generated_cover) else (
                local_raw if self._usable_local_media(local_raw) else "")
            article["content"] = translations["zh"]["html_content"]
            gate = technical_publish_gate.check_publish_eligibility(
                article, now=getattr(self, "_clock", None),
            )
            article["technical_publish_gate"] = gate
            # A timing conflict needs evidence-aware review, not a format retry.
            if any(code != technical_publish_gate.PAST_EVENT for code in gate["blockers"]):
                raise GenerationAuditError("Technical publish gate failed: " + ", ".join(gate["blockers"]))
            if not write_only:
                article["quality_audit"] = await self._judge_article(article, dossier, history_session=session)
            article['_history_receipt'] = _history_receipt(session, update_guard)
            return article
        except (GenerationAuditError, AgentContractError) as exc:
            article["content"] = translations.get("zh", {}).get("html_content", article["content"])
            article['_history_receipt'] = _history_receipt(session, update_guard)
            exc.article = article
            raise
