"""AI provider layer. Every AI feature calls `complete()`.

Provider and keys come only from the .env file:
  GEMINI_API_KEY=...            -> Google Gemini (default; free tier from Google AI Studio)
  ANTHROPIC_API_KEY=...         -> Claude (optional alternative)
  AI_PROVIDER=gemini|claude     -> force one when both keys are present
  GEMINI_MODEL=...              -> override the Gemini model (default below)
"""
from __future__ import annotations

import json
import os
import re
import time

# Free-tier Gemini models (Google AI Studio, Dec 2026). The first one that works is used;
# if a model is unavailable for your key or out of free quota, the next one is tried.
GEMINI_DEFAULT_MODELS = ["gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
GEMINI_TIMEOUT = 90  # seconds to wait for one model before trying the next (a busy model may never answer)
CLAUDE_DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    pass


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def provider() -> str | None:
    forced = _env("AI_PROVIDER").lower()
    if forced in ("gemini", "claude"):
        return forced
    if _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY"):
        return "gemini"
    if _env("ANTHROPIC_API_KEY") or _env("ANTHROPIC_AUTH_TOKEN"):
        return "claude"
    return None


def available() -> bool:
    p = provider()
    if p == "gemini":
        return bool(_env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY"))
    if p == "claude":
        return bool(_env("ANTHROPIC_API_KEY") or _env("ANTHROPIC_AUTH_TOKEN"))
    return False


def describe() -> dict:
    p = provider()
    if p == "gemini":
        models = [_env("GEMINI_MODEL")] if _env("GEMINI_MODEL") else GEMINI_DEFAULT_MODELS
        return {"provider": "gemini", "ready": available(), "model": models[0], "fallbacks": models[1:]}
    if p == "claude":
        return {"provider": "claude", "ready": available(), "model": _env("ANTHROPIC_MODEL") or CLAUDE_DEFAULT_MODEL}
    return {"provider": None, "ready": False, "model": None}


def complete(system: str, prompt: str, *, max_tokens: int = 16000, effort: str = "medium",
             schema: dict | None = None) -> str | dict:
    """One AI call. Returns text, or a parsed dict when `schema` (JSON Schema) is given."""
    p = provider()
    if p is None or not available():
        raise LLMError("AI is not set up. Put GEMINI_API_KEY=... in the .env file in the app folder, then restart the app.")
    text = _gemini(system, prompt, max_tokens, effort, schema) if p == "gemini" else \
        _claude(system, prompt, max_tokens, effort, schema)
    if schema:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", text, re.S)  # tolerate stray text around the JSON
            if m:
                try:
                    return json.loads(m.group(0))
                except json.JSONDecodeError:
                    pass
            raise LLMError("The AI returned malformed JSON. Try again.")
    return text


# ------------------------------------------------------------------- Gemini
_dead_models: dict[str, float] = {}  # model -> time it failed with quota/not-found (skipped for 10 min)


def _gemini(system: str, prompt: str, max_tokens: int, effort: str, schema: dict | None) -> str:
    import httpx
    from google import genai
    from google.genai import errors, types

    key = _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY")
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=GEMINI_TIMEOUT * 1000))
    models = [_env("GEMINI_MODEL")] if _env("GEMINI_MODEL") else GEMINI_DEFAULT_MODELS
    level = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH"}.get(effort, "MEDIUM")
    last_err = "unknown error"
    for model in models:
        if time.time() - _dead_models.get(model, 0) < 600 and model != models[-1]:
            continue
        cfg = dict(system_instruction=system, max_output_tokens=min(max_tokens, 65536))
        if schema:
            cfg.update(response_mime_type="application/json", response_json_schema=schema)
        attempts = [dict(cfg, thinking_config=types.ThinkingConfig(thinking_level=level)), cfg]
        for i, c in enumerate(attempts):
            try:
                resp = client.models.generate_content(model=model, contents=prompt,
                                                      config=types.GenerateContentConfig(**c))
                text = (resp.text or "").strip()
                if not text:
                    fr = ""
                    try:
                        fr = str(resp.candidates[0].finish_reason)
                    except Exception:  # noqa: BLE001
                        pass
                    raise LLMError(f"Gemini returned no text ({fr or 'blocked or empty'}).")
                return text
            except errors.ClientError as e:
                code = getattr(e, "code", 0)
                msg = str(e)
                if code in (401, 403) or "API_KEY_INVALID" in msg or "API key not valid" in msg:
                    raise LLMError("Google rejected GEMINI_API_KEY. Check the key in the .env file, then restart the app.") from e
                if code in (404, 429) or (code == 400 and "not found" in msg.lower()):
                    _dead_models[model] = time.time()
                    last_err = ("free-tier limit reached" if code == 429 else "model not available for this key") + f" ({model})"
                    break  # try the next model
                if code == 400 and i == 0:
                    continue  # e.g. this model doesn't take a thinking level: retry without it
                raise LLMError(f"Gemini error {code}: {msg[:300]}") from e
            except errors.ServerError as e:
                _dead_models[model] = time.time() - 480  # overloaded: skip it for 2 minutes, not 10
                last_err = f"Gemini server error ({model}): {str(e)[:200]}"
                break
            except httpx.TimeoutException:
                _dead_models[model] = time.time()
                last_err = f"no answer in time ({model})"
                break
            except LLMError:
                raise
            except Exception as e:  # noqa: BLE001
                raise LLMError(f"Could not reach Gemini: {e}") from e
    raise LLMError(f"Gemini is unavailable right now: {last_err}. On the free tier, wait a minute and try again.")


# ------------------------------------------------------------------- Claude
def _claude(system: str, prompt: str, max_tokens: int, effort: str, schema: dict | None) -> str:
    import anthropic

    model = _env("ANTHROPIC_MODEL") or CLAUDE_DEFAULT_MODEL
    kwargs: dict = dict(model=model, max_tokens=max_tokens, system=system,
                        messages=[{"role": "user", "content": prompt}], output_config={"effort": effort})
    if schema:
        kwargs["output_config"]["format"] = {"type": "json_schema", "schema": schema}
    try:
        client = anthropic.Anthropic()
        try:
            with client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kwargs) as st:
                msg = st.get_final_message()
        except (TypeError, anthropic.BadRequestError):
            with client.messages.stream(**kwargs) as st:
                msg = st.get_final_message()
    except anthropic.AuthenticationError as e:
        raise LLMError("Anthropic rejected the API key. Check ANTHROPIC_API_KEY in the .env file.") from e
    except anthropic.RateLimitError as e:
        raise LLMError("Rate limited by the Anthropic API. Try again in a minute.") from e
    except anthropic.APIConnectionError as e:
        raise LLMError("Could not reach the Anthropic API. Check your internet connection.") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
    except Exception as e:  # noqa: BLE001
        raise LLMError(f"Claude is not set up: {e}") from e
    if msg.stop_reason == "refusal":
        raise LLMError("Claude declined this request.")
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
