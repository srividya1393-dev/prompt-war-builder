"""Shared Google ADK + Gemini helper with deterministic fallback safety."""

from __future__ import annotations

import logging
import os
from typing import Optional

from app.config import Settings

logger = logging.getLogger(__name__)


async def run_adk_reasoning(
    settings: Settings,
    agent_name: str,
    instruction: str,
    prompt: str,
) -> Optional[str]:
    """Run a single reasoning turn via Google ADK LlmAgent + Gemini, or return None on fallback."""
    if not settings.has_gemini_key:
        return None

    try:
        # Ensure google-genai / ADK picks up GEMINI_API_KEY
        os.environ.setdefault("GEMINI_API_KEY", settings.gemini_api_key)
        os.environ.setdefault("GOOGLE_API_KEY", settings.gemini_api_key)

        from google.adk.agents import LlmAgent  # type: ignore
        from google.adk.runners import InMemoryRunner  # type: ignore
        from google.genai import types  # type: ignore

        adk_agent = LlmAgent(
            name=agent_name,
            model=settings.gemini_model,
            description=f"Disaster Relief Swarm {agent_name}",
            instruction=instruction,
        )
        runner = InMemoryRunner(agent=adk_agent, app_name="disaster_relief_swarm")
        session = await runner.session_service.create_session(
            app_name="disaster_relief_swarm",
            user_id="swarm-operator",
        )
        user_msg = types.Content(role="user", parts=[types.Part(text=prompt)])

        final_parts: list[str] = []
        async for event in runner.run_async(
            user_id="swarm-operator",
            session_id=session.id,
            new_message=user_msg,
        ):
            if getattr(event, "content", None) and getattr(event.content, "parts", None):
                for part in event.content.parts:
                    text = getattr(part, "text", None)
                    if text:
                        final_parts.append(text.strip())

        combined = " ".join(final_parts).strip()
        return combined or None
    except Exception as exc:
        logger.warning("ADK/Gemini call failed for %s (%s); using rule-based fallback.", agent_name, exc)
        return None
