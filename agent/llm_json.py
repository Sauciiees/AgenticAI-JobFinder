"""Checked JSON answers from the model.

The thinking steps (search plan, job scoring, dry-run plans) ask the model for JSON. A model can
answer with broken JSON, the wrong shape, or odd values (a score of 250, a job with no title).
ask_json() checks every answer against a pydantic schema; when it fails, the model is asked once
more with the error, and after that the caller gets None and tells the user what was dropped.
"""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from langchain_core.messages import HumanMessage
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

T = TypeVar("T")


def _text(content: Any) -> str:
    if isinstance(content, list) and content and isinstance(content[0], dict) and "text" in content[0]:
        return str(content[0]["text"])
    return content if isinstance(content, str) else str(content)


def _json_part(text: str) -> str:
    text = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fence:
        return fence.group(1)
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        return text
    start = min(starts)
    end = max(text.rfind("}"), text.rfind("]"))
    return text[start:end + 1] if end > start else text


def ask_json(llm, prompt: str, schema: Any) -> Any | None:
    """The model's answer parsed and checked against schema (a pydantic model or type), or None
    when it's still wrong after one retry."""
    adapter = TypeAdapter(schema)
    error = ""
    for _ in range(2):
        message = prompt if not error else (
            f"{prompt}\n\nYour previous answer was not valid: {error[:500]}\n"
            "Reply again with ONLY valid JSON in exactly the requested shape.")
        try:
            reply = _text(llm.invoke([HumanMessage(content=message)]).content)
        except Exception as e:  # the model call itself failed; the caller handles None
            print(f"LLM call failed: {e}")
            return None
        try:
            return adapter.validate_python(json.loads(_json_part(reply)))
        except (ValueError, ValidationError) as e:
            error = str(e)
    return None


# --- schemas --------------------------------------------------------------------------------------

class SearchPlan(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str = Field(min_length=1, max_length=80)
    location: str = Field(default="", max_length=80)


class JobScore(BaseModel):
    model_config = ConfigDict(extra="ignore")
    index: int = Field(ge=0)
    match_score: int = Field(ge=0, le=100)
    details: str = Field(min_length=1, max_length=1500)

    @field_validator("match_score", mode="before")
    @classmethod
    def _percent(cls, v: Any) -> Any:
        return v.strip().rstrip("%") if isinstance(v, str) else v


class DryRunPlan(BaseModel):
    model_config = ConfigDict(extra="ignore")
    index: int = Field(ge=0)
    answers: dict[str, str] = Field(default_factory=dict, max_length=12)
    steps: list[str] = Field(min_length=1, max_length=12)

    @field_validator("answers", mode="before")
    @classmethod
    def _strings(cls, v: Any) -> Any:
        return {str(k)[:120]: str(a)[:600] for k, a in v.items()} if isinstance(v, dict) else v
