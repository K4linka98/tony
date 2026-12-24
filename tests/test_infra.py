"""Testes de infraestrutura: servidor HTTP (token), skills e atualização via git."""

import json
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tony import config, skills, updater
from tony.config import load_settings
from tony.server import TonyServer


@pytest.fixture()
def tony_home(tmp_path, monkeypatch):
    monkeypatch.setenv("TONY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TONY_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("TONY_AUTO_UPDATE", "0")
    return tmp_path


def _post(port, path, token, payload):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode(),
                                 method="POST", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read())


def test_server_requires_token_and_runs_phrase(tony_home):
    settings = load_settings()
    server = TonyServer(settings, port=0, idle_seconds=None)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if settings.daemon_file.exists():
                break
            threading.Event().wait(0.05)
        token = settings.token_file.read_text().strip()
        assert oct(settings.token_file.stat().st_mode & 0o777) == "0o600"

        with pytest.raises(urllib.error.HTTPError) as err:
            _post(server.port, "/run", "token-errado", {"phrase": "ajuda"})
        assert err.value.code == 401

        status, body = _post(server.port, "/run", token, {"phrase": "ajuda", "cwd": str(tony_home)})
        assert status == 200 and body["ok"] and body["steps"][0]["action"] == "help"

        status, body = _post(server.port, "/run", token, {"phrase": "blablabla"})
        assert body["ok"] is False and "hint" in body["steps"][0]
        errors = (settings.logs_dir / "errors.jsonl").read_text().splitlines()
        assert json.loads(errors[-1])["action"] == "unknown"
    finally:
        server.stop()
        thread.join(timeout=20)
    assert server.httpd.server_address[0] == "127.0.0.1"


def test_install_skills_only_into_existing_ais(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("KIMI_CODE_HOME", raising=False)
    (tmp_path / ".claude").mkdir()
    installed = skills.install_skills()
    paths = {item.get("path") for item in installed}
    commands = {item.get("command") for item in installed}
    assert str(tmp_path / ".claude" / "skills" / "tony") in paths
    assert str(tmp_path / ".agents" / "skills" / "tony") in paths
    assert not (tmp_path / ".codex").exists()
    text = (tmp_path / ".claude" / "skills" / "tony" / "SKILL.md").read_text()
    assert text.startswith("---\nname: tony\n")
    # o slash-command /games é instalado em ~/.claude/commands (o Claude Code existe neste teste)
    games_cmd = tmp_path / ".claude" / "commands" / "games.md"
    assert str(games_cmd) in commands
    assert games_cmd.is_file()
    assert len(skills.uninstall_skills()) == 3  # 2 skills (.claude, .agents) + 1 comando /games


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


def test_update_pulls_new_commits(tmp_path, monkeypatch, tony_home):
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    (work / "a.txt").write_text("v1")
    _git(work, "add", ".")
    _git(work, "commit", "-q", "-m", "v1")
    _git(work, "push", "-q", "origin", "main")
    installed = tmp_path / "installed"
    _git(tmp_path, "clone", "-q", str(origin), str(installed))

    monkeypatch.setattr(updater, "package_root", lambda: installed)
    monkeypatch.setattr(config, "package_root", lambda: installed)
    monkeypatch.setattr(skills, "install_skills", lambda: [])

    assert updater.check()["update_available"] is False
    (work / "a.txt").write_text("v2")
    _git(work, "commit", "-q", "-am", "v2: melhoria")
    _git(work, "push", "-q", "origin", "main")

    assert updater.check()["commits_behind"] == 1
    result = updater.update()
    assert result["updated"] is True and "v2: melhoria" in result["changes"][0]
    assert (installed / "a.txt").read_text() == "v2"
    assert updater.update()["updated"] is False


# ---------------------------------------------------------------- atualização SEM git (.zip do GitHub)
def _zip_bytes(files: dict[str, str]) -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(f"tony-main/{name}", text)
    return buffer.getvalue()


def test_github_slug_ignores_placeholder_and_non_github():
    assert updater._github_slug("https://github.com/dono/tony.git") == "dono/tony"
    assert updater._github_slug("https://github.com/dono/tony") == "dono/tony"
    assert updater._github_slug("https://github.com/SEU_USUARIO/tony.git") is None
    assert updater._github_slug("C:\\Tony") is None


def test_update_without_git_downloads_zip(tmp_path, monkeypatch, tony_home):
    installed = tmp_path / "installed"
    installed.mkdir()
    (installed / "a.txt").write_text("v1")
    (installed / ".tony_commit").write_text("zip\n")
    monkeypatch.setenv("TONY_REPO_URL", "https://github.com/dono/tony.git")
    monkeypatch.setattr(updater, "package_root", lambda: installed)
    monkeypatch.setattr(skills, "install_skills", list)
    monkeypatch.setattr(updater, "_remote_sha", lambda slug, branch: "b" * 40)
    monkeypatch.setattr(updater, "_download_zip", lambda slug, branch: _zip_bytes({"a.txt": "v2"}))

    assert updater.check()["update_available"] is True
    result = updater.update()
    assert result["updated"] is True and result["to"] == "bbbbbbb"
    assert (installed / "a.txt").read_text() == "v2"
    assert updater.check()["update_available"] is False
    assert updater.update()["updated"] is False


def test_update_without_git_refuses_unsafe_zip(tmp_path, monkeypatch, tony_home):
    installed = tmp_path / "installed"
    installed.mkdir()
    monkeypatch.setenv("TONY_REPO_URL", "https://github.com/dono/tony.git")
    monkeypatch.setattr(updater, "package_root", lambda: installed)
    monkeypatch.setattr(updater, "_remote_sha", lambda slug, branch: "c" * 40)
    monkeypatch.setattr(updater, "_download_zip", lambda slug, branch: _zip_bytes({"../../fora.txt": "x"}))
    with pytest.raises(updater.TonyError):
        updater.update()
    assert not (tmp_path / "fora.txt").exists()


def test_local_copy_without_github_url_explains_how_to_update(tmp_path, monkeypatch, tony_home):
    installed = tmp_path / "installed"
    installed.mkdir()
    (installed / ".tony_commit").write_text("local\n")
    monkeypatch.setattr(updater, "package_root", lambda: installed)
    monkeypatch.setenv("TONY_REPO_URL", "https://github.com/SEU_USUARIO/tony.git")
    with pytest.raises(updater.TonyError, match="endereço no GitHub"):
        updater.update()


# ---------------------------------------------------------------- tony instalar-mcp (tony-mcp nas IAs)
def test_register_mcp_only_in_existing_ais(monkeypatch, tmp_path):
    from tony import mcp_register

    exe = tmp_path / "tony-mcp"
    exe.write_text("")
    monkeypatch.setattr(mcp_register, "tony_mcp_executable", lambda: exe)
    monkeypatch.setattr(mcp_register.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "claude" else None)
    calls = []

    class Done:
        returncode, stdout, stderr = 1, "", "MCP server tony-vision already exists in user config"

    monkeypatch.setattr(mcp_register.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Done())
    result = mcp_register.register()
    assert result["ok"] is True  # "already exists" counts as success (safe to re-run)
    assert [r["ai"] for r in result["registered"]] == ["Claude Code"]
    assert calls[0][-2:] == ["--", str(exe)] and calls[0][0] == "/usr/bin/claude"
    assert result["other_clients_json"]["mcpServers"]["tony-vision"]["command"] == str(exe)


def test_register_mcp_reports_missing_server(monkeypatch):
    from tony import mcp_register

    monkeypatch.setattr(mcp_register, "tony_mcp_executable", lambda: None)
    result = mcp_register.register()
    assert result["ok"] is False and "hint" in result
