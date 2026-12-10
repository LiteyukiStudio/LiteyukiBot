"""Built-in help and status commands."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from liteyukibot_kernel.events import HandlerResult
from liteyukibot_kernel.status import KernelStatusProvider

from liteyukibot.i18n import Translator
from liteyukibot.logging import Logger

from .commands import (
    ArgumentSpec,
    CommandBinding,
    CommandInvocation,
    CommandParseError,
    CommandSchema,
    CommandService,
    CommandSpec,
)
from .common import NullLogger
from .essentials_render import Language, messages, render_help, render_parse_error, render_status
from .permissions import Principal
from .profile import ProfileService

_PUBLIC_PERMISSION = "public"
_STATUS_READ_CAPABILITY = "liteyukibot.status.read"


def _language(config: Mapping[str, object]) -> Language:
    unknown = set(config) - {"language"}
    if unknown:
        raise ValueError(f"unknown essentials config keys: {', '.join(sorted(unknown))}")
    value = config.get("language", "zh-CN")
    if value not in {"zh-CN", "en"}:
        raise ValueError("essentials language must be 'zh-CN' or 'en'")
    return cast(Language, value)


def register_commands(
    command_service: CommandService,
    *,
    owner: str,
    config: Mapping[str, object],
    status_provider: KernelStatusProvider,
    profile_service: ProfileService,
    translator: Translator,
    logger: Logger | NullLogger,
) -> None:
    """Register help and status against explicitly supplied application services."""
    language = _language(config)
    text = messages(language, translator)

    async def event_language(invocation: CommandInvocation) -> Language:
        if invocation.event.actor is None:
            return language
        try:
            profile = await profile_service.get(
                Principal(invocation.event.runtime_id, invocation.event.bot_id, invocation.event.actor.id)
            )
        except Exception:
            logger.warning("profile language lookup failed; using essentials default", event_id=invocation.event.id)
            return language
        return cast(Language, profile.language) if profile.language in {"zh-CN", "en"} else language

    async def help_command(invocation: CommandInvocation) -> HandlerResult:
        current_language = await event_language(invocation)
        try:
            parsed = invocation.parse()
        except CommandParseError as error:
            return invocation.reply(render_parse_error(error, language=current_language, translator=translator))
        target = cast(tuple[str, ...], parsed.arguments["path"])
        visible = command_service.visible(invocation.event)
        if target:
            registration = command_service.resolve(invocation.event, target)
            if registration is None:
                visible = ()
            else:
                visible = (registration,)
                target = registration.spec.command_path
        return invocation.reply(
            render_help(
                visible,
                prefix=invocation.prefix,
                language=current_language,
                translator=translator,
                target=target or None,
            )
        )

    async def status_command(invocation: CommandInvocation) -> HandlerResult:
        return invocation.reply(
            render_status(status_provider.snapshot(), language=await event_language(invocation), translator=translator)
        )

    bindings: tuple[CommandBinding, ...] = (
        (
            CommandSpec(
                "help",
                aliases=("帮助",),
                summary=text.help_summary,
                permission=_PUBLIC_PERMISSION,
                schema=CommandSchema(arguments=(ArgumentSpec("path", required=False, variadic=True),)),
            ),
            help_command,
        ),
        (
            CommandSpec(
                "status",
                aliases=("状态",),
                summary=text.status_summary,
                permission=_STATUS_READ_CAPABILITY,
            ),
            status_command,
        ),
    )
    command_service.register_many(bindings, owner=owner)


__all__ = [
    "Language",
    "messages",
    "register_commands",
    "render_help",
    "render_parse_error",
    "render_status",
]
