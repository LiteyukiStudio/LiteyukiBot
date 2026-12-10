"""Verify the published distribution without importing the source checkout."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import importlib.metadata
import importlib.util
import json
import os
import tempfile
from pathlib import Path

from websockets.asyncio.server import ServerConnection, serve

from liteyukibot import LiteyukiApp
from liteyukibot.config import ConfigWorkspace, load_settings

SOURCE_ROOT = Path(__file__).resolve().parents[1]
_SMOKE_TIMEOUT = 15.0


def _module_version(module_name: str) -> str:
    module = importlib.import_module(module_name)
    module_file = getattr(module, "__file__", None)
    if not isinstance(module_file, str):
        raise RuntimeError(f"{module_name} does not expose __file__")
    if Path(module_file).resolve().is_relative_to(SOURCE_ROOT):
        raise RuntimeError(f"workspace source import detected: {module_file}")
    version = getattr(module, "__version__", None)
    if not isinstance(version, str):
        raise RuntimeError(f"{module_name} does not expose a string __version__")
    return version


def _verify_module_location(module_name: str) -> None:
    module = importlib.import_module(module_name)
    module_file = getattr(module, "__file__", None)
    if not isinstance(module_file, str):
        raise RuntimeError(f"{module_name} does not expose __file__")
    if Path(module_file).resolve().is_relative_to(SOURCE_ROOT):
        raise RuntimeError(f"workspace source import detected: {module_file}")


def _verify_removed_runtime_surface(distribution_name: str) -> None:
    """Reject a root wheel that still ships the retired child Runtime package.

    Args:
        distribution_name: Installed root distribution name.

    Returns:
        None.

    Notes:
        Both metadata and import discovery are checked so packaging and import
        regressions fail the isolated-install verifier.
    """
    distribution = importlib.metadata.distribution(distribution_name)
    files = distribution.files or ()
    if any(tuple(path.parts[:2]) == ("liteyukibot", "runtime") for path in files):
        raise RuntimeError("installed root distribution still contains liteyukibot.runtime")
    if importlib.util.find_spec("liteyukibot.runtime") is not None:
        raise RuntimeError("retired liteyukibot.runtime package remains importable")


def _verify_cli_first_surface(distribution_name: str) -> None:
    """Reject root artifacts that still expose retired package surfaces."""

    requirements = importlib.metadata.requires(distribution_name) or ()
    retired = ("liteyukibot-v7-broker", "liteyukibot-v7-runtime", "liteyukibot-v7-webui")
    if any(requirement.lower().split("[", 1)[0].startswith(retired) for requirement in requirements):
        raise RuntimeError("installed root distribution depends on a retired package")
    for module_name in ("liteyukibot_broker", "liteyukibot_runtime_adapter", "liteyukibot_webui"):
        if importlib.util.find_spec(module_name) is not None:
            raise RuntimeError(f"root installation unexpectedly provides {module_name}")


async def _verify_onebot_round_trip(workspace: Path) -> None:
    """Run the installed app against a disposable OneBot WebSocket peer."""
    bot_id = 1001
    group_id = 2002
    token = "loopback-smoke"
    group_event = {
        "post_type": "message",
        "message_type": "group",
        "sub_type": "normal",
        "self_id": bot_id,
        "user_id": 3003,
        "group_id": group_id,
        "time": 1_700_000_000,
        "message": "/help",
    }
    exchanged: asyncio.Queue[Exception | int] = asyncio.Queue()
    disconnected = asyncio.Event()
    connections = 0

    async def gateway(connection: ServerConnection) -> None:
        nonlocal connections
        connections += 1
        message_id = connections
        try:
            if message_id > 2:
                raise RuntimeError("OneBot loopback unexpectedly connected more than twice")
            request = connection.request
            if (
                request is None
                or request.headers.get("Authorization") != f"Bearer {token}"
                or request.headers.get("X-Self-ID") != str(bot_id)
            ):
                raise RuntimeError("OneBot loopback did not connect using the configured account")
            await connection.send(json.dumps({**group_event, "message_id": message_id}))
            payload = json.loads(await connection.recv())
            params = payload.get("params") if isinstance(payload, dict) else None
            if (
                not isinstance(params, dict)
                or payload.get("action") != "send_group_msg"
                or params.get("group_id") != group_id
                or not isinstance(payload.get("echo"), str)
            ):
                raise RuntimeError("OneBot loopback did not send a correlated reply to the source group")
            message = params.get("message")
            if not isinstance(message, list) or not any(
                isinstance(segment, dict)
                and segment.get("type") == "text"
                and isinstance(data := segment.get("data"), dict)
                and isinstance(text := data.get("text"), str)
                and "/help" in text
                for segment in message
            ):
                raise RuntimeError("OneBot loopback reply did not include the built-in help command")
            acknowledgement = {
                "status": "ok",
                "retcode": 0,
                "data": {"message_id": message_id + 10},
                "echo": payload["echo"],
            }
            await connection.send(json.dumps(acknowledgement))
            if message_id == 1:
                await connection.close(code=1001, reason="simulated gateway restart")
        except Exception as error:
            exchanged.put_nowait(error)
        else:
            exchanged.put_nowait(message_id)
        if message_id == 2:
            await connection.wait_closed()
            disconnected.set()

    async with serve(gateway, "127.0.0.1", 0, close_timeout=2) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        account = {
            "implementation": "snowluma",
            "self_id": str(bot_id),
            "ws_url": f"ws://127.0.0.1:{port}/",
            "access_token": token,
        }
        config = ConfigWorkspace(workspace).initialize(
            logging_console=False,
            onebot={"v11": {"accounts": {"loopback": account}}},
        )
        app = LiteyukiApp(load_settings(config, environ={}), resource_workspace=workspace)
        try:
            async with asyncio.timeout(_SMOKE_TIMEOUT):
                await app.start()
                for expected in (1, 2):
                    exchange = await exchanged.get()
                    if isinstance(exchange, Exception):
                        raise exchange
                    if exchange != expected:
                        raise RuntimeError("OneBot loopback replies arrived out of connection order")
                # Wait for the event to consume the wire acknowledgement before closing the connection.
                while app.events.outstanding:  # noqa: ASYNC110 - the installed EventBus exposes an idle count
                    await asyncio.sleep(0.01)
                if disconnected.is_set():
                    raise RuntimeError("recovered OneBot connection closed before application shutdown")
        except TimeoutError as error:
            raise RuntimeError("installed OneBot app did not reply before and after reconnecting in time") from error
        finally:
            async with asyncio.timeout(_SMOKE_TIMEOUT):
                await app.stop()
        async with asyncio.timeout(_SMOKE_TIMEOUT):
            await disconnected.wait()
        if connections != 2 or app.status()["state"] != "stopped" or not app.events.closed:
            raise RuntimeError("OneBot loopback application did not stop cleanly")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--distribution", default="liteyukibot-v7")
    parser.add_argument("--expected-version")
    parser.add_argument("--expect-kernel", action="store_true")
    parser.add_argument("--expect-cordis", action="store_true")
    parser.add_argument("--expect-adapter-onebot", action="store_true")
    parser.add_argument("--expect-no-legacy-runtime", action="store_true")
    args = parser.parse_args()

    distribution_version = importlib.metadata.version(args.distribution)
    expected_version = args.expected_version or distribution_version
    observed = {
        args.distribution: distribution_version,
        "liteyukibot": _module_version("liteyukibot"),
    }
    if args.expect_kernel:
        observed["liteyukibot-v7-kernel"] = importlib.metadata.version("liteyukibot-v7-kernel")
        observed["liteyukibot_kernel"] = _module_version("liteyukibot_kernel")
    if args.expect_cordis:
        observed["liteyukibot-v7-cordis"] = importlib.metadata.version("liteyukibot-v7-cordis")
        _verify_module_location("liteyukibot_cordis")
    if args.expect_adapter_onebot:
        observed["liteyukibot-v7-adapter-onebot"] = importlib.metadata.version("liteyukibot-v7-adapter-onebot")
        _verify_module_location("liteyukibot_adapter_onebot")
    _verify_cli_first_surface(args.distribution)
    if args.expect_no_legacy_runtime:
        _verify_removed_runtime_surface(args.distribution)
    mismatches = {name: version for name, version in observed.items() if version != expected_version}
    if mismatches:
        rendered = ", ".join(f"{name}={version}" for name, version in mismatches.items())
        raise RuntimeError(f"expected {expected_version}; observed {rendered}")
    if args.expect_adapter_onebot:
        # Do not send the smoke handshake through a system or environment proxy.
        os.environ["no_proxy"] = "127.0.0.1"
        with tempfile.TemporaryDirectory(prefix="liteyuki-onebot-wheel-") as directory:
            asyncio.run(_verify_onebot_round_trip(Path(directory)))

    print(json.dumps({"expected": expected_version, "observed": observed}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
