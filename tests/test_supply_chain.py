from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
_ACTION = re.compile(r"^\s*(?:- )?uses:\s+[^@\s]+@[0-9a-f]{40}(?:\s+#\s+v[^\s]+)?\s*$", re.MULTILINE)


def test_release_workflow_actions_are_pinned_to_immutable_commits() -> None:
    workflows = tuple(sorted((ROOT / ".github" / "workflows").glob("*.y*ml")))
    assert workflows
    for workflow in workflows:
        lines = [line for line in workflow.read_text(encoding="utf-8").splitlines() if "uses:" in line]
        assert lines
        assert all(_ACTION.match(line) for line in lines), workflow


def test_python_workspace_lockfile_is_present() -> None:
    assert (ROOT / "uv.lock").is_file()


@pytest.mark.parametrize("filename", ["publish.yml", "publish-plugins.yaml"])
def test_pypi_workflows_require_manual_dispatch_and_reject_alpha(filename: str) -> None:
    text = (ROOT / ".github" / "workflows" / filename).read_text(encoding="utf-8")
    workflow = yaml.load(text, Loader=yaml.BaseLoader)

    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert "--reject-alpha" in text


def test_docker_lifecycle_smoke_checks_exit_and_oom_state() -> None:
    workflow = (ROOT / ".github" / "workflows" / "docker.yaml").read_text(encoding="utf-8")

    assert 'exit_code="$(docker wait "$container_id")"' in workflow
    assert 'test "$exit_code" = "0"' in workflow
    assert "{{.State.OOMKilled}}" in workflow
