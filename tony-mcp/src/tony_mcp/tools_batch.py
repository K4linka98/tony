"""Run several simple actions in one call: fewer round-trips and fewer screenshots.

``do_steps`` executes a short list of GUI steps in order (click, type, keys, waits,
click_text, wait_for_text) and stops at the first one that fails. Only these GUI tools are
allowed: the terminal and the lesson tools can never be batched. Every step is still
logged and validated exactly as if the AI had called that tool itself.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from tony_mcp import server as srv
from tony_mcp import tools_text

MAX_STEPS = 20
MAX_BATCH_SECONDS = 90.0


def allowed_tools() -> dict[str, Callable[..., Any]]:
    """Tools a batch may call (looked up at call time, so tests can patch them)."""
    return {
        "move_mouse": srv.move_mouse, "click_at": srv.click_at, "drag_mouse": srv.drag_mouse,
        "scroll_screen": srv.scroll_screen, "type_text": srv.type_text, "paste_text": srv.paste_text,
        "press_key": srv.press_key, "wait_seconds": srv.wait_seconds,
        "click_text": tools_text.click_text, "wait_for_text": tools_text.wait_for_text,
        "find_text": tools_text.find_text,
    }


def _step_failed(result: Any) -> bool:
    return isinstance(result, dict) and result.get("ok") is False


def run_steps(steps: list[dict[str, Any]]) -> dict[str, Any]:
    if not steps:
        raise ValueError("steps is empty")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"at most {MAX_STEPS} steps per call (got {len(steps)})")
    tools = allowed_tools()
    for index, step in enumerate(steps, 1):  # validate everything BEFORE acting
        if not isinstance(step, dict) or step.get("tool") not in tools:
            names = ", ".join(sorted(tools))
            raise ValueError(f"step {index}: 'tool' must be one of: {names}")
        if not isinstance(step.get("args", {}), dict):
            raise ValueError(f"step {index}: 'args' must be an object")
    done: list[dict[str, Any]] = []
    started = time.monotonic()
    for index, step in enumerate(steps, 1):
        if time.monotonic() - started > MAX_BATCH_SECONDS:
            return {"ok": False, "completed": len(done), "steps": done,
                    "error": f"batch stopped after {MAX_BATCH_SECONDS:.0f} s"}
        try:
            result = tools[step["tool"]](**step.get("args", {}))
        except TypeError as exc:  # wrong argument names
            result = {"ok": False, "error": f"bad args for {step['tool']}: {exc}"}
        except Exception as exc:  # noqa: BLE001 - tool errors stop the batch, reported to the AI
            result = {"ok": False, "error": str(exc)}
        done.append({"step": index, "tool": step["tool"], "result": result})
        if _step_failed(result):
            return {"ok": False, "completed": index - 1, "failed_step": index, "steps": done,
                    "hint": "Take a screenshot to see the screen, then continue from the failed step."}
    return {"ok": True, "completed": len(done), "steps": done}


@srv.mcp.tool()
def do_steps(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Run up to 20 simple GUI steps in order, stopping at the first failure.

    Each step: {"tool": "<name>", "args": {...}} using these tools and their normal arguments:
    move_mouse, click_at, drag_mouse, scroll_screen, type_text, paste_text, press_key,
    wait_seconds, click_text, wait_for_text, find_text.
    Example: [{"tool": "press_key", "args": {"keys": ["ctrl", "l"]}},
              {"tool": "paste_text", "args": {"text": "example.com"}},
              {"tool": "press_key", "args": {"keys": ["enter"]}},
              {"tool": "wait_for_text", "args": {"text": "Example Domain"}}]
    Use it for routine sequences you are sure of; take a screenshot afterwards to verify.
    """
    names = [step.get("tool") if isinstance(step, dict) else None for step in steps]
    return srv._tracked("do_steps", {"tools": names}, lambda: run_steps(steps))
