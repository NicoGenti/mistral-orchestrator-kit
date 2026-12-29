"""Specialist activities: tier model binding and contract-driven model calls.

Each specialist is a chat completion whose system prompt is the corresponding
contract in contracts/agents/ (single source of truth, baked into the image)
and whose model is resolved from the tier table. The router invariant is
structural: intake has no write primitives available at all.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .repo_io import Repo

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"

TIER_MODELS: dict[str, str] = {
    "TIER_ROUTER": os.environ.get("KIT_MODEL_ROUTER", "mistral-small-latest"),
    "TIER_REASONING": os.environ.get("KIT_MODEL_REASONING", "mistral-large-latest"),
    "TIER_CODE": os.environ.get("KIT_MODEL_CODE", "codestral-latest"),
    "TIER_FAST": os.environ.get("KIT_MODEL_FAST", "mistral-small-latest"),
    "TIER_REVIEW": os.environ.get("KIT_MODEL_REVIEW", "mistral-large-latest"),
}

TIER_FALLBACKS = {"TIER_ROUTER": "TIER_REASONING", "TIER_REVIEW": "TIER_CODE"}


def resolve_model(tier: str) -> str:
    if tier in TIER_MODELS:
        return TIER_MODELS[tier]
    return TIER_MODELS[TIER_FALLBACKS[tier]]


def load_contract(agent_id: str) -> str:
    path = CONTRACTS / "agents" / f"{agent_id}.md"
    text = path.read_text(encoding="utf-8")
    body = text.split("---", 2)[-1]
    return " ".join(body.split())


class Specialist:
    """A contract-bound model caller with an explicit write surface."""

    def __init__(self, agent_id: str, tier: str, repo: Repo | None = None):
        self.agent_id = agent_id
        self.tier = tier
        self.repo = repo
        self.model = resolve_model(tier)
        self.system = load_contract(agent_id)

    def ask(self, prompt: str, json_mode: bool = False) -> str:
        from mistralai.client import Mistral

        client = Mistral()
        kwargs: dict = {}
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        response = client.chat.complete(
            model=self.model,
            messages=[
                {"role": "system", "content": self.system},
                {"role": "user", "content": prompt},
            ],
            temperature=0.25,
            **kwargs,
        )
        content = response.choices[0].message.content or ""
        if json_mode:
            try:
                return json.loads(content)
            except (TypeError, json.JSONDecodeError):
                stripped = content.strip().removeprefix("```json").removesuffix("```")
                return json.loads(stripped)
        return content


TASK_SPEC_SECTIONS = (
    "Goal",
    "Success Criteria",
    "Scope",
    "Safety",
    "Inputs",
    "Outputs",
    "Test Plan",
    "Verification",
    "Edge Cases",
)


def render_task_spec(spec: dict) -> str:
    """Render a task-spec payload as the 9-section markdown body."""
    lines = []
    for section in TASK_SPEC_SECTIONS:
        value = spec.get(section.lower().replace(" ", "_"), spec.get(section, ""))
        lines.append(f"## {section}\n\n{value}\n")
    return "\n".join(lines)


def task_spec_is_complete(spec: dict) -> bool:
    return all(
        spec.get(section.lower().replace(" ", "_")) or spec.get(section)
        for section in TASK_SPEC_SECTIONS
    )
