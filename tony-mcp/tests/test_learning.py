from tony_mcp import server, tools_learning


def _act(tool, success=True, **params):
    return {"tool": tool, "success": success, "params": params}


def test_draft_keeps_only_steps_since_last_lesson():
    actions = [
        _act("click_at", x=1, y=1),
        _act("record_skill_lesson"),
        _act("get_screen_info"),
        _act("take_screenshot", resize_factor=0.5),
        _act("take_screenshot", resize_factor=0.5),
        _act("press_key", keys=["ctrl", "l"]),
        _act("paste_text", text="<REDACTED_TEXT: length=5>"),
        _act("click_at", success=False, x=9, y=9),
        _act("click_text", text_query="Pesquisar", occurrence=1),
        _act("wait_seconds", seconds=1.5),
    ]
    lesson = tools_learning.draft(actions, "Pesquisar na web")
    assert lesson["action_sequence"] == [
        "take_screenshot to check the screen",
        "press_key ['ctrl', 'l']",
        "paste_text <text>",
        'click_text "Pesquisar"',
        "wait_seconds 1.5",
    ]
    assert "click_at (x=9, y=9)" in lesson["notes"]
    assert lesson["task_summary"] == "Pesquisar na web" and lesson["success"] is True


def test_draft_never_contains_typed_text():
    lesson = tools_learning.draft([_act("type_text", text="segredo123")])
    assert "segredo123" not in str(lesson)


def test_terminal_steps_show_only_program():
    step = tools_learning.describe(_act("run_terminal_command", program="git", args_count=3))
    assert step == "run_terminal_command <git ...>"


def test_suggest_lesson_tool_reads_log(monkeypatch, tmp_path):
    store = server.TrajectoryStore(tmp_path)
    monkeypatch.setattr(server, "STORE", store)
    assert server.suggest_lesson()["ok"] is False
    store.log_action("press_key", {"keys": ["enter"]}, success=True)
    result = server.suggest_lesson("Confirmar um diálogo")
    assert result["ok"] and result["draft"]["action_sequence"] == ["press_key ['enter']"]
    assert not store.lessons_path.exists()  # drafts are never saved automatically
