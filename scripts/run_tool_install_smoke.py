"""Verify a built ``uv tool`` install and its external Cordis plugin lifecycle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from scripts.bundles import BUNDLE_VERSION
from scripts.run_isolated_install import _clean_environment

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_FIXTURE = ROOT / "tests" / "fixtures" / "external_cordis_plugin"
PLUGIN_ID = "example.echo"


def _root_wheel() -> Path:
    wheels = tuple((ROOT / "dist" / "workspace").glob("liteyukibot_v7-*-py3-none-any.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"expected one root wheel in dist/workspace, found {len(wheels)}")
    return wheels[0].resolve()


def _kernel_wheel() -> Path:
    wheels = tuple((ROOT / "dist" / "workspace").glob("liteyukibot_v7_kernel-*-py3-none-any.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"expected one kernel wheel in dist/workspace, found {len(wheels)}")
    return wheels[0].resolve()


def _cordis_wheel() -> Path:
    wheels = tuple((ROOT / "dist" / "workspace").glob("liteyukibot_v7_cordis-*-py3-none-any.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"expected one Cordis wheel in dist/workspace, found {len(wheels)}")
    return wheels[0].resolve()


def _adapter_onebot_wheel() -> Path:
    wheels = tuple((ROOT / "dist" / "workspace").glob("liteyukibot_v7_adapter_onebot-*-py3-none-any.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"expected one OneBot adapter wheel in dist/workspace, found {len(wheels)}")
    return wheels[0].resolve()


def _run(
    command: list[str], *, cwd: Path, environment: dict[str, str], expect: int = 0
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, cwd=cwd, env=environment, text=True, capture_output=True, check=False)
    if result.returncode != expect:
        raise RuntimeError(f"{command!r} exited {result.returncode}, expected {expect}\n{result.stdout}{result.stderr}")
    return result


def _run_liteyuki(
    arguments: list[str], *, workspace: Path, cwd: Path, environment: dict[str, str], expect: int = 0
) -> subprocess.CompletedProcess[str]:
    return _run(
        ["liteyuki", "--workspace", str(workspace), *arguments],
        cwd=cwd,
        environment=environment,
        expect=expect,
    )


def _verify_external_plugin(uv: str, *, root: Path, workspace: Path, environment: dict[str, str]) -> None:
    """Exercise a genuine wheel built from a project outside the host workspace."""
    environment = {**environment, "UV_OFFLINE": "1"}
    project = root / "external-plugin"
    shutil.copytree(PLUGIN_FIXTURE, project)
    wheels = root / "plugin-wheels"
    _run([uv, "build", "--wheel", "--out-dir", str(wheels), str(project)], cwd=root, environment=environment)
    (wheel,) = wheels.glob("*.whl")
    content = wheel.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    index = root / "index.json"
    document = json.loads((project / "index.json").read_text(encoding="utf-8"))
    artifacts = document["bundles"][0]["facets"][0]["wheels"]

    def write_index(sha256: str) -> None:
        artifacts[:] = [{"url": wheel.as_uri(), "bytes": len(content), "sha256": sha256}]
        index.write_text(json.dumps(document), encoding="utf-8")

    def plugin(operation: str, *arguments: str, expect: int = 0) -> subprocess.CompletedProcess[str]:
        return _run_liteyuki(
            ["plugin", operation, PLUGIN_ID, *arguments],
            workspace=workspace,
            cwd=root,
            environment=environment,
            expect=expect,
        )

    tool = Path(environment["UV_TOOL_DIR"]) / "liteyukibot-v7"
    tool_python = tool / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    def probe(state: str) -> None:
        _run(
            [str(tool_python), "-I", str(project / "probe.py"), str(workspace), state],
            cwd=root,
            environment=environment,
        )

    write_index(("1" if digest[0] == "0" else "0") + digest[1:])
    rejected = plugin("install", "--index-url", str(index), expect=2)
    if "SHA-256 digest different from the index" not in rejected.stderr:
        raise RuntimeError(f"plugin wheel was rejected for an unexpected reason\n{rejected.stderr}")
    probe("absent")

    write_index(digest)
    plugin("install", "--index-url", str(index), "--no-enable")
    probe("disabled")
    plugin("enable")
    probe("enabled")
    plugin("disable")
    probe("disabled")
    plugin("remove")
    probe("absent")


def main(argv: list[str] | None = None) -> int:
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv executable was not found")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin-index", help="use a local or HTTPS plugin index instead of the offline fixture")
    parser.add_argument("--plugin-id", help="bundle ID to exercise from --plugin-index")
    args = parser.parse_args(argv)
    if args.plugin_index and not args.plugin_id:
        parser.error("--plugin-id is required with --plugin-index")
    with tempfile.TemporaryDirectory(prefix="liteyuki-tool-smoke-") as directory:
        root = Path(directory)
        tool_directory = root / "tools"
        workspace = root / "workspace"
        environment = _clean_environment(os.environ)
        environment["UV_TOOL_DIR"] = str(tool_directory)
        environment["UV_TOOL_BIN_DIR"] = str(root / "bin")
        bin_directory = Path(_run([uv, "tool", "dir", "--bin"], cwd=root, environment=environment).stdout.strip())
        environment["PATH"] = os.pathsep.join((str(bin_directory), environment.get("PATH", "")))

        _run(
            [
                uv,
                "tool",
                "install",
                "--python",
                "3.14",
                "--force",
                "--with",
                str(_kernel_wheel()),
                "--with",
                str(_cordis_wheel()),
                "--with",
                str(_adapter_onebot_wheel()),
                str(_root_wheel()),
            ],
            cwd=root,
            environment=environment,
        )
        version = _run(["liteyuki", "version"], cwd=root, environment=environment).stdout.strip()
        if version != BUNDLE_VERSION:
            raise RuntimeError(f"installed liteyuki CLI reported {version!r}; expected {BUNDLE_VERSION!r}")
        _run(
            ["liteyuki", "--workspace", str(workspace), "init", "--locale", "en-US"],
            cwd=root,
            environment=environment,
        )
        _run_liteyuki(["check"], workspace=workspace, cwd=root, environment=environment)
        if args.plugin_index:
            _run_liteyuki(
                ["plugin", "install", args.plugin_id, "--index-url", args.plugin_index],
                workspace=workspace,
                cwd=root,
                environment=environment,
            )
            _run_liteyuki(
                ["plugin", "config", "set", args.plugin_id, "smoke=true"],
                workspace=workspace,
                cwd=root,
                environment=environment,
            )
            _run_liteyuki(
                ["plugin", "config", "show", args.plugin_id],
                workspace=workspace,
                cwd=root,
                environment=environment,
            )
            _run_liteyuki(["check"], workspace=workspace, cwd=root, environment=environment)
            _run_liteyuki(
                ["plugin", "disable", args.plugin_id],
                workspace=workspace,
                cwd=root,
                environment=environment,
            )
            _run_liteyuki(["check"], workspace=workspace, cwd=root, environment=environment)
            _run_liteyuki(
                ["plugin", "enable", args.plugin_id],
                workspace=workspace,
                cwd=root,
                environment=environment,
            )
            _run_liteyuki(["check"], workspace=workspace, cwd=root, environment=environment)
            _run_liteyuki(
                ["plugin", "remove", args.plugin_id],
                workspace=workspace,
                cwd=root,
                environment=environment,
            )
            _run_liteyuki(["check"], workspace=workspace, cwd=root, environment=environment)
        else:
            _verify_external_plugin(uv, root=root, workspace=workspace, environment=environment)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
