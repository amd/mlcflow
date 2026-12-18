"""Unit tests for mlc.mcp_server using a throwaway MLC repo; nothing is executed."""
import asyncio
import importlib
import json
import sys

import pytest

if sys.version_info < (3, 10):
    pytest.skip("mlc.mcp_server needs Python >= 3.10", allow_module_level=True)
pytest.importorskip("mcp")

META = """alias: demo-script
uid: 0123456789abcdef
automation_alias: script
tags:
- demo
- run
input_mapping:
  size: MLC_DEMO_SIZE
input_description:
  size:
    desc: Problem size
variations:
  small:
    group: size
    default: true
  version.#:
    env:
      MLC_DEMO_VERSION: '#'
  a,b:
    env: {}
"""


@pytest.fixture
def srv(tmp_path, monkeypatch):
    repos = tmp_path / "repos"
    repo = repos / "demo-repo"
    (repo / "script" / "demo-script").mkdir(parents=True)
    (repo / "meta.yaml").write_text("alias: demo-repo\n")
    (repo / "AGENTS.md").write_text("# Demo\n\n## Conventions\nUse tags.\n\n## Pitfalls\nNone.\n")
    (repo / "script" / "demo-script" / "meta.yaml").write_text(META)
    (repos / "repos.json").write_text(json.dumps([str(repo)]))
    monkeypatch.setenv("MLC_REPOS", str(repos))
    monkeypatch.setenv("MLC_MCP_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("MLC_MCP_TOKENS_FILE", str(tmp_path / "tokens.json"))
    for key in ("MLC_MCP_REPO", "MLC_MCP_RUN_AS_HELPER",
                "MLC_MCP_REMOTE_HOSTS"):
        monkeypatch.delenv(key, raising=False)
    import mlc.mcp_server as m
    return importlib.reload(m)


def test_scripts_are_indexed_from_registered_repos(srv):
    scripts = srv.list_scripts()
    assert [(s["alias"], s["repo"])
            for s in scripts] == [("demo-script", "demo-repo")]
    assert srv._resolve_script("demo,run")[0] == "demo-script"
    with pytest.raises(srv.ToolError):
        srv._resolve_script("nosuch")


def test_describe_lists_inputs_and_variations(srv):
    d = srv.describe_script("demo-script")
    assert d["inputs"] == [
        {"flag": "--size", "env": "MLC_DEMO_SIZE", "desc": "Problem size"}]
    assert {v["name"] for v in d["variations"]} == {"small", "version.#"}


def test_build_command_validates_inputs(srv):
    cmd = srv.build_command("demo-script",
                            ["small",
                             "version.1.2"],
                            {"size": 4,
                             "quiet": True,
                             "env.MLC_X": "y"})
    assert cmd["argv"] == [
        "mlcr",
        "demo,run,_small,_version.1.2",
        "--size=4",
        "--quiet",
        "--env.MLC_X=y"]
    for bad in ({"variations": ["nosuch"]}, {"inputs": {"rm -rf": 1}}, {"inputs": {"size": "a\nb"}},
                {"remote_host": "anyhost"}):
        with pytest.raises(srv.ToolError):
            srv.build_command("demo-script", **bad)


def test_launch_needs_matching_confirmation(srv):
    preview = srv.launch_run("demo-script", inputs={"size": 1})
    assert preview["status"] == "confirmation_required"
    with pytest.raises(srv.ToolError):
        srv.launch_run(
            "demo-script",
            inputs={
                "size": 2},
            confirm_token=preview["confirm_token"])
    with pytest.raises(srv.ToolError):
        srv.launch_run(
            "demo-script",
            inputs={
                "size": 1},
            confirm_token=preview["confirm_token"])


def test_guide_and_help_limits(srv):
    sections = srv.mlc_guide()["sections"]
    assert "demo-repo/AGENTS.md: Conventions" in sections
    hits = srv.mlc_guide("conventions")["matches"]
    assert any("Use tags." in m["content"] for m in hits)
    docs = [m["doc"] for m in srv.mlc_guide("demo-repo/AGENTS")["matches"]]
    assert "demo-repo/AGENTS.md" in docs
    with pytest.raises(srv.ToolError):
        srv.mlc_help(target="cache", action="rm")
    with pytest.raises(srv.ToolError):
        srv.find_cache("x; rm -rf /")


def test_http_requires_bearer_token(srv):
    seen = {}

    async def app(scope, receive, send):
        seen["user"] = srv.CURRENT_USER.get()

    sent = []

    async def send(msg):
        sent.append(msg)

    auth = srv.BearerAuth(app, {"secret-token": "alice"})
    asyncio.run(auth({"type": "http", "headers": []}, None, send))
    assert sent[0]["status"] == 401 and "user" not in seen
    asyncio.run(auth({"type": "http", "headers": [
                (b"authorization", b"Bearer secret-token")]}, None, send))
    assert seen["user"] == "alice"


def test_mlc_imports_from_read_only_cwd(tmp_path):
    import os
    import subprocess
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o555)
    try:
        res = subprocess.run([sys.executable, "-c", "import mlc"],
                             cwd=ro, capture_output=True, text=True)
    finally:
        ro.chmod(0o755)
    assert res.returncode == 0, res.stderr
    assert not os.path.exists(ro / ".mlc-log.txt")
