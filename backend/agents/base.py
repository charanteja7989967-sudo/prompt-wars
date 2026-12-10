from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Any, Callable, Dict, List, Optional, Tuple

from google import genai
from google.genai import types

from backend.config import get_gemini_api_key, get_gemini_model
from backend.world.state import world

logger = logging.getLogger("reliefswarm")
_AGENT_EXECUTOR = ThreadPoolExecutor(max_workers=4)
_RATE_LIMIT_COOLDOWN_UNTIL: float = 0.0


def _is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).upper()
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "QUOTA" in msg


_HARD_FAILURE_MARKERS = (
    "API_KEY_INVALID",
    "API KEY NOT VALID",
    "API KEY EXPIRED",
    "PERMISSION_DENIED",
    "UNAUTHENTICATED",
    "NOT_FOUND",
    " 401",
    " 403",
)


def _is_hard_failure(exc: Exception) -> bool:
    """True only for errors that mean Gemini is really unusable (bad key, no access, unknown model).

    Timeouts, 5xx/overloaded, network blips and malformed JSON are transient: they fall back to the
    rule-based plan for that one call but keep the cached "Gemini" status, so the header never flaps.
    """
    msg = f" {exc}".upper()
    return any(marker in msg for marker in _HARD_FAILURE_MARKERS)


def _gemini_failure_message(agent_name: str, exc: Exception) -> str:
    global _RATE_LIMIT_COOLDOWN_UNTIL
    if _is_rate_limit_error(exc):
        _RATE_LIMIT_COOLDOWN_UNTIL = time.monotonic() + 20.0
        return "Gemini busy, using rule-based plan."
    if _is_hard_failure(exc):
        world.set_gemini_status(False)
        return "Gemini unavailable, using rule-based plan."
    logger.info("%s transient Gemini error kept cached status: %s", agent_name, exc)
    return "Gemini hiccup, using rule-based plan for this step."


def verify_gemini_key() -> bool:
    """Verify GEMINI_API_KEY from .env at server startup and update WorldState status."""
    api_key = get_gemini_api_key()
    model = get_gemini_model()
    if not api_key:
        world.set_gemini_status(
            False,
            "No GEMINI_API_KEY in .env; using rule-based plan.",
        )
        return False

    try:
        client = genai.Client(api_key=api_key)
        model_info = client.models.get(model=model)
        if getattr(model_info, "name", None):
            world.set_gemini_status(
                True,
                "Gemini API connected",
            )
            return True
        world.set_gemini_status(False, "Gemini unavailable, using rule-based plan.")
        return False
    except Exception as exc:  # noqa: BLE001
        logger.warning("Gemini startup check failed: %s", exc)
        if _is_hard_failure(exc):
            world.set_gemini_status(False, "Gemini unavailable, using rule-based plan.")
            return False
        # Transient startup blip (cold network, 5xx): keep the cached status; the next call re-confirms it.
        world.set_gemini_status(True)
        return True


def run_gemini_json_call(
    agent_name: str,
    system_prompt: str,
    user_prompt: str,
    timeout_sec: float = 12.0,
) -> Tuple[Optional[Any], bool]:
    """
    Execute a SINGLE Gemini API call expecting JSON output.
    Retries once with backoff on 429 RESOURCE_EXHAUSTED; logs full errors to server log only.
    Returns (parsed_json, used_gemini).
    """
    global _RATE_LIMIT_COOLDOWN_UNTIL

    api_key = get_gemini_api_key()
    if not api_key:
        return None, False

    now = time.monotonic()
    if now < _RATE_LIMIT_COOLDOWN_UNTIL:
        world.add_event(
            agent=agent_name,
            action="gemini_busy_fallback",
            detail="Gemini busy, using rule-based plan.",
            level="warning",
        )
        return None, False

    model = get_gemini_model()

    def _call_with_retry() -> Any:
        client = genai.Client(api_key=api_key)
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            temperature=0.1,
        )
        last_exc: Optional[Exception] = None
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=user_prompt,
                    config=config,
                )
                raw = (resp.text or "").strip()
                if not raw:
                    raise ValueError("Empty Gemini JSON response")
                return json.loads(raw)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt == 0 and _is_rate_limit_error(exc):
                    logger.warning("%s hit 429 rate limit; backing off 2s and retrying once.", agent_name)
                    time.sleep(2.0)
                    continue
                raise
        if last_exc:
            raise last_exc
        return None

    future = _AGENT_EXECUTOR.submit(_call_with_retry)
    try:
        parsed = future.result(timeout=timeout_sec)
        world.set_gemini_status(True)
        return parsed, True
    except FuturesTimeout:
        logger.warning("%s Gemini JSON call timed out after %.1fs", agent_name, timeout_sec)
        world.add_event(
            agent=agent_name,
            action="gemini_busy_fallback",
            detail="Gemini busy, using rule-based plan.",
            level="warning",
        )
        return None, False
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s Gemini JSON call failed: %s", agent_name, exc)
        msg = _gemini_failure_message(agent_name, exc)
        world.add_event(
            agent=agent_name,
            action="gemini_fallback",
            detail=msg,
            level="warning",
        )
        return None, False


def run_gemini_tool_agent(
    agent_name: str,
    system_prompt: str,
    user_prompt: str,
    tools: List[Callable[..., Any]],
    max_turns: int = 3,
    timeout_sec: float = 12.0,
) -> Tuple[str, List[Dict[str, Any]], bool]:
    """
    Execute a Gemini function-calling turn loop with deterministic Python tools.
    Retries once on 429; never exposes raw exception strings to the UI feed.
    """
    global _RATE_LIMIT_COOLDOWN_UNTIL

    api_key = get_gemini_api_key()
    if not api_key:
        return "", [], False

    if time.monotonic() < _RATE_LIMIT_COOLDOWN_UNTIL:
        world.add_event(
            agent=agent_name,
            action="gemini_busy_fallback",
            detail="Gemini busy, using rule-based plan.",
            level="warning",
        )
        return "", [], False

    model = get_gemini_model()
    tool_map: Dict[str, Callable[..., Any]] = {fn.__name__: fn for fn in tools}

    def _invoke() -> Tuple[str, List[Dict[str, Any]]]:
        client = genai.Client(api_key=api_key)
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=tools,
            temperature=0.1,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents: List[Any] = [user_prompt]
        executed: List[Dict[str, Any]] = []

        for _ in range(max_turns):
            response = None
            for attempt in range(2):
                try:
                    response = client.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                    break
                except Exception as exc:  # noqa: BLE001
                    if attempt == 0 and _is_rate_limit_error(exc):
                        logger.warning("%s tool loop hit 429; backing off 2s and retrying once.", agent_name)
                        time.sleep(2.0)
                        continue
                    raise

            if response is None:
                return "", executed

            fcalls = getattr(response, "function_calls", None) or []
            if not fcalls:
                return (response.text or "").strip(), executed

            if response.candidates and response.candidates[0].content:
                contents.append(response.candidates[0].content)

            fn_parts: List[types.Part] = []
            for fc in fcalls:
                fn = tool_map.get(fc.name)
                args = dict(fc.args or {})
                if fn is None:
                    result: Any = {"error": f"Unknown tool {fc.name}"}
                else:
                    try:
                        result = fn(**args)
                    except Exception as exc:  # noqa: BLE001
                        result = {"error": str(exc)}
                executed.append({"tool": fc.name, "args": args, "result": result})
                fn_parts.append(
                    types.Part.from_function_response(
                        name=fc.name,
                        response={"result": result},
                    )
                )
            contents.append(types.Content(role="user", parts=fn_parts))

        return "", executed

    future = _AGENT_EXECUTOR.submit(_invoke)
    try:
        text, calls = future.result(timeout=timeout_sec)
        world.set_gemini_status(True)
        return text, calls, True
    except FuturesTimeout:
        logger.warning("%s Gemini tool loop timed out after %.1fs", agent_name, timeout_sec)
        world.add_event(
            agent=agent_name,
            action="gemini_busy_fallback",
            detail="Gemini busy, using rule-based plan.",
            level="warning",
        )
        return "", [], False
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s Gemini tool loop failed: %s", agent_name, exc)
        msg = _gemini_failure_message(agent_name, exc)
        world.add_event(
            agent=agent_name,
            action="gemini_fallback",
            detail=msg,
            level="warning",
        )
        return "", [], False
