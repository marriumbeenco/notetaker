"""Small wrapper around the Gemini API (free tier) returning parsed JSON.

Free models are often overloaded ("high demand"), so each call has a list of
models in order of preference: when one is busy or rate-limited it moves on
to the next, and only waits once every model in the list has failed.
"""
import json
import time
from typing import Callable

from . import config


class LLMUnavailable(RuntimeError):
    pass


_gone: set[str] = set()   # models Google reports as not available (404) for this key


def generate_json(prompt: str, schema, system: str, models: list[str] | None = None,
                  on_wait: Callable[[str], None] | None = None, rounds: int = 6) -> dict | list:
    key = config.gemini_key()
    if not key:
        raise LLMUnavailable("GEMINI_API_KEY is not set in .env")
    from google import genai
    from google.genai import errors, types

    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=300_000))  # long meetings need long answers; hung models get cut off
    cfg = types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json",
        response_schema=schema,
        temperature=0.0,
    )
    models = models or config.gemini_models()
    last_err: Exception | None = None
    for rnd in range(rounds):
        for model in [m for m in models if m not in _gone]:
            try:
                resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
                return json.loads(resp.text or "")
            except errors.APIError as e:
                last_err = e
                code = getattr(e, "code", 0) or 0
                if code == 404:
                    _gone.add(model)
                elif code not in (429, 500, 502, 503, 504):
                    raise
            except json.JSONDecodeError as e:
                last_err = e
            except Exception as e:   # network drop, timeout, server disconnected
                last_err = e
        if not [m for m in models if m not in _gone]:
            break
        wait = 20 + 10 * rnd
        if on_wait:
            on_wait(f"Free AI models are busy, retrying in {wait}s…")
        time.sleep(wait)
    raise LLMUnavailable(f"All AI models failed. Last error: {last_err}")
