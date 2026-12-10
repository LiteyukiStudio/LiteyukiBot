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


def _launcher(environment: dict[str, str]) -> str:
    # Windows subprocess executable lookup need not use the child's PATH.
    name = "liteyuki.exe" if os.name == "nt" else "liteyuki"
    launcher = Path(environment["UV_TOOL_BIN_DIR"]) / name
    if not launcher.is_file():
        raise RuntimeError(f"isolated uv tool installation did not create {launcher}")
    return str(launcher)


def _run_liteyuki(
    arguments: list[str], *, workspace: Path, cwd: Path, environment: dict[str, str], expect: int = 0
) -> subprocess.CompletedProcess[str]:
    return _run(
        [_launcher(environment), "--workspace", str(workspace), *arguments],
        cwd=cwd,
        environment=environment,
        expect=expect,
    )


def _verify_external_plugin(uv: str, *, root: Path, workspace: Path, environment: dict[str, str]) -> None:
    """Exercise a genuine wheel built from a project outside the host workspace."""
    environment = {**environment, "UV_OFFLINE": "1"}
    project = root / "external-plugin"
    shutil.copytree(PLUGIN_FIXTURE, project)

    def build(project: Path, destination: Path) -> Path:
        _run([uv, "build", "--wheel", "--out-dir", str(destination), str(project)], cwd=root, environment=environment)
        (wheel,) = destination.glob("*.whl")
        return wheel

    wheel = build(project, root / "plugin-wheels")
    index = root / "index.json"
    document = json.loads((project / "index.json").read_text(encoding="utf-8"))
    artifacts = document["bundles"][0]["facets"][0]["wheels"]

    def write_index(wheel: Path, *, wrong_digest: bool = False) -> None:
        content = wheel.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if wrong_digest:
            digest = ("1" if digest[0] == "0" else "0") + digest[1:]
        artifacts[:] = [{"url": wheel.as_uri(), "bytes": len(content), "sha256": digest}]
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
            [str(tool_python), "-I", str(project / "probe.py"), str(workspace), state, BUNDLE_VERSION],
            cwd=root,
            environment=environment,
        )

    write_index(wheel, wrong_digest=True)
    rejected = plugin("install", "--index-url", str(index), expect=2)
    if "SHA-256 digest different from the index" not in rejected.stderr:
        raise RuntimeError(f"plugin wheel was rejected for an unexpected reason\n{rejected.stderr}")
    probe("absent")

    # Offer a real alternate build of the same public version, which a regular `==` pin would allow.
    alternate_version = f"{BUNDLE_VERSION}+fixture"
    alternate_kernel = root / "alternate-kernel"
    shutil.copytree(ROOT / "packages" / "kernel", alternate_kernel)
    kernel_metadata = alternate_kernel / "pyproject.toml"
    kernel_metadata.write_text(
        kernel_metadata.read_text(encoding="utf-8").replace(
            f'version = "{BUNDLE_VERSION}"', f'version = "{alternate_version}"'
        ),
        encoding="utf-8",
    )
    wheelhouse = root / "alternatives"
    alternative = build(alternate_kernel, wheelhouse)
    if not alternative.name.startswith(f"liteyukibot_v7_kernel-{alternate_version}-"):
        raise RuntimeError(f"unexpected alternative kernel wheel {alternative.name}")
    environment["UV_FIND_LINKS"] = wheelhouse.as_uri()
    plugin_metadata = project / "pyproject.toml"
    plugin_metadata.write_text(
        plugin_metadata.read_text(encoding="utf-8").replace(
            'dependencies = ["liteyukibot-v7>=7.0.0a15,<8"]',
            f'dependencies = ["liteyukibot-v7-kernel=={alternate_version}"]',
        ),
        encoding="utf-8",
    )
    write_index(build(project, root / "incompatible-plugin-wheels"))
    rejected = plugin("install", "--index-url", str(index), expect=2)
    if "installed LiteyukiBot versions pinned" not in rejected.stderr or "liteyukibot-v7-kernel" not in rejected.stderr:
        raise RuntimeError(f"incompatible plugin was rejected for an unexpected reason\n{rejected.stderr}")
    probe("absent")

    write_index(wheel)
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
        version = _run([_launcher(environment), "version"], cwd=root, environment=environment).stdout.strip()
        if version != BUNDLE_VERSION:
            raise RuntimeError(f"installed liteyuki CLI reported {version!r}; expected {BUNDLE_VERSION!r}")
        _run_liteyuki(["init", "--locale", "en-US"], workspace=workspace, cwd=root, environment=environment)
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
