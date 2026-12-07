"""Interactive local CLI runner demonstrating stateless event-driven HITL pause/resume.

Uses ADK `Runner` with `DatabaseSessionService` and `ResumabilityConfig(is_resumable=True)`.
When a high-stakes tool emits an `adk_request_confirmation` event, Run #1 exits and
checkpoints cleanly; the CLI prompts a human supervisor and dispatches a separate
event-driven Run #2 carrying `confirmed=True/False` on the saved `invocation_id`.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from typing import Any

from google.genai import types

from novacart_agent.agent import create_runner
from novacart_agent.memory.async_memory import get_memory_service
from novacart_agent.observability.logging_config import get_logger

logger = get_logger("novacart.cli")


def _write_line(text: str = "") -> None:
    sys.stdout.write(f"{text}\n")
    sys.stdout.flush()


def _extract_confirmation_request(event: Any) -> dict[str, Any] | None:
    """Detect ADK's `adk_request_confirmation` function call in a streamed event."""
    content = getattr(event, "content", None)
    if content is None or not getattr(content, "parts", None):
        return None
    for part in content.parts:
        fc = getattr(part, "function_call", None)
        if fc is not None and getattr(fc, "name", None) == "adk_request_confirmation":
            args = dict(getattr(fc, "args", None) or {})
            return {
                "function_call_id": getattr(fc, "id", None),
                "invocation_id": getattr(event, "invocation_id", None),
                "args": args,
            }
    return None


def _extract_text_parts(event: Any) -> list[str]:
    content = getattr(event, "content", None)
    if content is None or not getattr(content, "parts", None):
        return []
    return [str(p.text) for p in content.parts if getattr(p, "text", None)]


async def run_interactive_cli(user_id: str = "CUST-101") -> None:
    """Run an interactive local NovaCart support session with HITL approval support."""
    runner = create_runner()
    session_id = f"cli-{uuid.uuid4().hex[:8]}"

    _write_line("============================================================")
    _write_line(" NovaCart Support & Refund Resolution Agent (Local CLI Demo)")
    _write_line(f" Session: {session_id} | User: {user_id}")
    _write_line(" Type 'exit' or 'quit' to end the session.")
    _write_line("============================================================")

    try:
        while True:
            sys.stdout.write("\nYou> ")
            sys.stdout.flush()
            raw = await asyncio.to_thread(sys.stdin.readline)
            if not raw:
                break
            user_input = raw.strip()
            if not user_input:
                continue
            if user_input.lower() in {"exit", "quit"}:
                break

            message = types.Content(
                role="user",
                parts=[types.Part.from_text(text=user_input)],
            )
            pending_hitl: dict[str, Any] | None = None

            async for event in runner.run_async(
                user_id=user_id,
                session_id=session_id,
                new_message=message,
            ):
                hitl = _extract_confirmation_request(event)
                if hitl is not None:
                    pending_hitl = hitl
                if event.is_final_response():
                    for text in _extract_text_parts(event):
                        _write_line(f"\nNovaCart> {text}")

            # Phase 2: Event-driven HITL resume (stateless new Runner invocation)
            if pending_hitl is not None:
                args = pending_hitl["args"]
                hint = (
                    args.get("toolConfirmation", {}).get("hint")
                    or args.get("hint")
                    or "Supervisor approval required for high-stakes action."
                )
                _write_line(f"\n[HITL SUPERVISOR GATE] {hint}")
                sys.stdout.write("Approve this action? [y/N]: ")
                sys.stdout.flush()
                decision_raw = (await asyncio.to_thread(sys.stdin.readline)).strip().lower()
                approved = decision_raw in {"y", "yes"}

                confirmation_payload = dict(args.get("toolConfirmation", {}).get("payload") or {})
                confirmation_payload["approved"] = approved

                resume_message = types.Content(
                    role="user",
                    parts=[
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=pending_hitl["function_call_id"],
                                name="adk_request_confirmation",
                                response={
                                    "confirmed": approved,
                                    "payload": confirmation_payload,
                                },
                            )
                        )
                    ],
                )
                logger.info(
                    "cli_hitl_resume_dispatched",
                    session_id=session_id,
                    invocation_id=pending_hitl["invocation_id"],
                    approved=approved,
                )
                async for event in runner.run_async(
                    user_id=user_id,
                    session_id=session_id,
                    invocation_id=pending_hitl["invocation_id"],
                    new_message=resume_message,
                ):
                    if event.is_final_response():
                        for text in _extract_text_parts(event):
                            _write_line(f"\nNovaCart> {text}")
    finally:
        await get_memory_service().drain()
        _write_line("\nSession closed cleanly (background memory tasks drained).")


def main() -> None:
    """CLI entrypoint."""
    asyncio.run(run_interactive_cli())


if __name__ == "__main__":
    main()
