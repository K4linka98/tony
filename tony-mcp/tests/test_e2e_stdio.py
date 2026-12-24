"""End-to-end: start the real server as a subprocess and talk MCP over stdio, like an AI client.

Only tools that never touch the real mouse, keyboard or screen are called, so this runs the
same on a developer PC and in CI (Linux, Windows, macOS). It catches what unit tests miss:
registration, argument schemas, JSON serialization and errors crossing the protocol.
"""

from __future__ import annotations

import json
import os
import sys

import anyio
import pytest

mcp_client = pytest.importorskip("mcp.client.stdio")
from mcp import ClientSession, StdioServerParameters  # noqa: E402

EXPECTED_TOOLS = {
    "get_screen_info", "take_screenshot", "crop_screenshot", "get_active_window",
    "move_mouse", "click_at", "drag_mouse", "scroll_screen",
    "type_text", "press_key", "paste_text", "wait_seconds",
    "find_text", "click_text", "wait_for_text", "list_elements", "do_steps",
    "run_terminal_command", "record_skill_lesson", "list_skill_lessons", "recall_lessons", "suggest_lesson",
}


def _is_error(result) -> bool:
    """mcp 2.x calls it ``is_error``; 1.x called it ``isError``."""
    value = getattr(result, "is_error", None)
    return bool(result.isError if value is None else value)


def _payload(result) -> dict:
    text = "".join(getattr(part, "text", "") for part in result.content)
    return json.loads(text) if text.strip().startswith("{") else {"text": text}


async def _session_run(tmp_path, scenario):
    env = {**os.environ, "TONY_MCP_TRAJECTORIES": str(tmp_path), "TONY_MCP_INPUT": "pyautogui"}
    env.pop("TONY_MCP_ALLOW_TERMINAL", None)
    params = StdioServerParameters(command=sys.executable, args=["-m", "tony_mcp"], env=env)
    async with mcp_client.stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await scenario(session)


def run(tmp_path, scenario):
    return anyio.run(_session_run, tmp_path, scenario)


def test_all_tools_are_registered(tmp_path):
    async def scenario(session):
        return {tool.name for tool in (await session.list_tools()).tools}

    assert run(tmp_path, scenario) == EXPECTED_TOOLS


def test_lesson_round_trip_and_privacy(tmp_path):
    async def scenario(session):
        saved = await session.call_tool("record_skill_lesson", {
            "task_summary": "Abrir o terminal pelo menu",
            "action_sequence": ["press_key ['ctrl', 'alt', 't']"],
            "success": True, "notes": "mandar para fulano@example.com",
        })
        recalled = await session.call_tool("recall_lessons", {"query": "como abro o terminal"})
        draft = await session.call_tool("suggest_lesson", {})
        return _payload(saved), _payload(recalled), _payload(draft)

    saved, recalled, draft = run(tmp_path, scenario)
    assert "fulano@example.com" not in json.dumps(saved)  # e-mail scrubbed before saving
    assert any("terminal" in lesson["task_summary"].lower() for lesson in recalled["lessons"])
    assert "ok" in draft
    assert "fulano@example.com" not in (tmp_path / "tony_lessons.jsonl").read_text(encoding="utf-8")


def test_safety_rails_hold_over_the_protocol(tmp_path):
    async def scenario(session):
        terminal = await session.call_tool("run_terminal_command", {"command": "echo hi"})
        batch = await session.call_tool("do_steps", {"steps": [
            {"tool": "run_terminal_command", "args": {"command": "echo hi"}}]})
        waited = await session.call_tool("wait_seconds", {"seconds": 99})
        return terminal, batch, waited

    terminal, batch, waited = run(tmp_path, scenario)
    assert "TONY_MCP_ALLOW_TERMINAL" in json.dumps(_payload(terminal))  # off by default
    assert _is_error(batch)  # terminal can never be smuggled into a batch
    assert _is_error(waited)  # limits are enforced (max 30 s)
