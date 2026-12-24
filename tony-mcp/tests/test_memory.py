import json

import pytest
from pydantic import ValidationError

from tony_mcp.memory import TrajectoryStore, redact_params, scrub


def test_type_text_content_is_never_logged(tmp_path):
    store = TrajectoryStore(tmp_path)
    store.log_action("type_text", {"text": "minhaSenha123", "interval": 0.02}, success=True)
    line = store.actions_path.read_text()
    assert "minhaSenha123" not in line
    assert json.loads(line)["params"]["text"] == "<REDACTED_TEXT: length=13>"


def test_redact_params_returns_new_dict():
    params = {"text": "segredo", "x": 1}
    safe = redact_params(params)
    assert params["text"] == "segredo"
    assert safe is not params


@pytest.mark.parametrize(
    ("raw", "hidden"),
    [
        ("mande para joao@example.com", "joao@example.com"),
        ("abra https://site.com/?token=abc", "https://site.com"),
        ("arquivo /home/maria/doc.txt", "maria"),
        ("cpf 123.456.789-00", "123.456.789-00"),
        ("key sk_live_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    ],
)
def test_scrub_masks_personal_data(raw, hidden):
    assert hidden not in scrub(raw)


def test_record_lesson_scrubs_and_appends(tmp_path):
    store = TrajectoryStore(tmp_path)
    store.record_lesson("Abrir navegador e pesquisar", ["press_key ['super']", "type_text <app>"], True)
    store.record_lesson("Enviar e-mail para ana@x.com", ["click_at send"], False, notes="ok")
    lessons = store.read_lessons()
    assert len(lessons) == 2
    assert "ana@x.com" not in lessons[1]["task_summary"]
    assert lessons[0]["kind"] == "lesson" and lessons[0]["success"] is True


def test_lesson_validation_rejects_empty_steps(tmp_path):
    with pytest.raises(ValidationError):
        TrajectoryStore(tmp_path).record_lesson("Tarefa", ["  "], True)


def test_read_lessons_skips_malformed_and_limits(tmp_path):
    store = TrajectoryStore(tmp_path)
    store.record_lesson("Tarefa um", ["a"], True)
    with store.lessons_path.open("a") as fh:
        fh.write("not json\n")
    store.record_lesson("Tarefa dois", ["b"], True)
    assert [item["task_summary"] for item in store.read_lessons(1)] == ["Tarefa dois"]
    assert len(store.read_lessons(10)) == 2
    assert store.read_lessons(0) == []


def test_log_action_survives_unwritable_dir(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    store = TrajectoryStore(blocker / "sub")  # parent is a file: mkdir fails
    record = store.log_action("click_at", {"x": 1}, success=True)
    assert record.tool == "click_at"
