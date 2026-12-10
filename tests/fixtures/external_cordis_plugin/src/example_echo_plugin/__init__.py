"""A small command plugin independently installable as a wheel."""

from typing import cast

from liteyukibot_cordis import Scope
from liteyukibot_kernel import HandlerResult

from liteyukibot.features.commands import (
    COMMAND_SERVICE,
    ArgumentSpec,
    CommandInvocation,
    CommandSchema,
    CommandService,
    CommandSpec,
)


async def activate(scope: Scope) -> None:
    commands = cast(CommandService, await scope.use(COMMAND_SERVICE))

    async def echo(invocation: CommandInvocation) -> HandlerResult:
        return invocation.reply(f"echo: {invocation.parse().arguments['text']}")

    spec = CommandSpec("echo", schema=CommandSchema(arguments=(ArgumentSpec("text"),)))
    registration = commands.register(spec, echo, owner=scope.plugin_id)

    async def unregister() -> None:
        commands.unregister(registration)

    scope.own(unregister)
