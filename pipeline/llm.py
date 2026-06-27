from __future__ import annotations

import json
import logging
import re
from time import perf_counter
from typing import Any

from groq import Groq


logger = logging.getLogger(__name__)


class LLMRouter:
    def __init__(self, api_key: str, model: str, fallback_model: str):
        self.client = Groq(api_key=api_key)
        self.model = model
        self.fallback_model = fallback_model

    def chat(self, system_prompt: str, user_prompt: str, max_tokens: int = 700) -> str:
        def _call(model_name: str) -> str:
            start = perf_counter()
            logger.info("LLM call started model=%s max_tokens=%s", model_name, max_tokens)
            response = self.client.chat.completions.create(
                model=model_name,
                temperature=0.0,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
            content = (response.choices[0].message.content or "").strip()
            logger.info(
                "LLM call completed model=%s chars=%s duration_ms=%.1f",
                model_name,
                len(content),
                (perf_counter() - start) * 1000,
            )
            return content

        output = _call(self.model)
        if output:
            return output

        if self.model != self.fallback_model:
            return _call(self.fallback_model)

        return ""


def extract_sql(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""

    fenced = re.search(r"```(?:sql)?\s*(.*?)\s*```", raw, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        candidate = fenced.group(1).strip()
        if candidate:
            return candidate

    cleaned = re.sub(r"^\s*sql\s*:\s*", "", raw, flags=re.IGNORECASE).strip()
    statement = cleaned.split(";")[0].strip()
    if statement:
        return statement

    return raw


def extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {}

    fenced = re.search(r"```(?:json)?\s*(.*?)\s*```", raw, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        raw = fenced.group(1).strip()

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            return {}
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
