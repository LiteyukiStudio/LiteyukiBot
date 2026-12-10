"""Start the installed host in a fresh process and exercise the fixture's command."""

from __future__ import annotations

import argparse
import asyncio
import sys
from importlib import metadata
from pathlib import Path

from liteyukibot_kernel import (
    ActionEnvelope,
    ActionResult,
    ConversationRef,
    EventEnvelope,
    Message,
    Segment,
    SendMessage,
)

import liteyukibot
from liteyukibot import LiteyukiApp
from liteyukibot.config import ConfigWorkspace, load_settings


def verify_installation(state: str) -> None:
    module_file = liteyukibot.__file__
    assert module_file is not None and Path(module_file).resolve().is_relative_to(sys.prefix)
    try:
        installed = metadata.version("example-echo-plugin")
    except metadata.PackageNotFoundError:
        installed = None
    assert installed == (None if state == "absent" else "1.0.0")


async def probe(workspace: Path, *, state: str) -> None:
    settings = load_settings(ConfigWorkspace(workspace).path, environ={})
    enabled = state == "enabled"
    assert settings.cordis.enabled == (("example.echo",) if enabled else ())

    event = EventEnvelope(
        runtime_id="fixture-instance",
        adapter="fixture",
        bot_id="bot",
        type="message",
        conversation=ConversationRef(id="chat", type="group"),
        message=Message(segments=(Segment(type="text", data={"text": "/echo hello"}),)),
    )
    replies: list[str] = []

    async def send(source: EventEnvelope | None, reply: ActionEnvelope) -> ActionResult:
        assert source == event
        assert isinstance(reply.action, SendMessage)
        assert reply.action.conversation == event.conversation
        replies.append(reply.action.message.plain_text)
        return ActionResult(action_id=reply.action_id, success=True)

    app = LiteyukiApp(settings, resource_workspace=workspace, action_backend=send)
    await app.start()
    try:
        result = await app.publish(event)
        assert result.status == "processed" and not result.failures
        assert tuple(outcome.success for outcome in result.action_results) == ((True,) if enabled else ())
        assert replies == (["echo: hello"] if enabled else [])
    finally:
        await app.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("state", choices=("absent", "disabled", "enabled"))
    args = parser.parse_args()
    verify_installation(args.state)
    asyncio.run(probe(args.workspace, state=args.state))
