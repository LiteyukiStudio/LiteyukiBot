"""Fixed Alpha15 built-in feature chain."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from liteyukibot_cordis import CordisManager, PluginFactory, Scope
from liteyukibot_kernel import KERNEL_STATUS_SERVICE, KernelStatusProvider

from liteyukibot.i18n import DEFAULT_LOCALE, I18N_SERVICE, Translator

from . import commands, essentials, permissions, profile, resources
from .common import LOGGER_PROVIDER, NullLogger, optional_use, publish_service

_SCOPED_FEATURES: tuple[tuple[str, PluginFactory], ...] = (
    ("liteyukibot.permissions", permissions.activate),
    ("liteyukibot.commands", commands.activate),
    ("liteyukibot.resources", resources.activate),
)
_PROFILE_ID = "liteyukibot.profile"
_ESSENTIALS_ID = "liteyukibot.essentials"


def feature_order() -> tuple[str, ...]:
    return tuple(feature_id for feature_id, _ in _SCOPED_FEATURES) + (_PROFILE_ID, _ESSENTIALS_ID)


async def activate_builtin_features(
    manager: CordisManager,
    *,
    profile_database: Path,
    configs: Mapping[str, Mapping[str, object]] | None = None,
    providers: Mapping[object, object] | None = None,
) -> tuple[Scope, ...]:
    configs = {} if configs is None else configs
    unknown = set(configs) - (set(feature_order()) - {_PROFILE_ID})
    if unknown:
        raise ValueError(f"unknown built-in feature configs: {', '.join(sorted(unknown))}")
    if providers:
        for key, value in providers.items():
            manager.scope.provide(key, _constant_provider(value))

    scopes: dict[str, Scope] = {}
    parent = manager.scope
    for feature_id, factory in _SCOPED_FEATURES:
        scope = await manager.activate(
            feature_id,
            factory,
            config=dict(configs.get(feature_id, {})),
            parent=parent,
        )
        scopes[feature_id] = scope
        parent = scope

    translator: Translator = await optional_use(manager.scope, I18N_SERVICE, Translator(DEFAULT_LOCALE, {}))
    resource_service = cast(
        resources.ResourceService, await scopes["liteyukibot.resources"].use(resources.RESOURCE_SERVICE)
    )

    async def activate_profile(scope: Scope) -> None:
        service, close = await profile.register_resource(
            resource_service,
            database=profile_database,
            translator=translator,
            owner=scope.plugin_id,
        )
        # Own the registration before publishing the service so failed publication still rolls it back.
        scope.own(close)
        await publish_service(scope, profile.PROFILE_SERVICE, service)

    profile_scope = await manager.activate(
        _PROFILE_ID,
        activate_profile,
        config={"database": str(profile_database)},
        parent=parent,
    )

    async def activate_essentials(scope: Scope) -> None:
        command_service = cast(
            commands.CommandService, await scopes["liteyukibot.commands"].use(commands.COMMAND_SERVICE)
        )
        essentials.register_commands(
            command_service,
            owner=scope.plugin_id,
            config=scope.config,
            status_provider=cast(KernelStatusProvider, await manager.scope.use(KERNEL_STATUS_SERVICE)),
            profile_service=cast(profile.ProfileService, await profile_scope.use(profile.PROFILE_SERVICE)),
            translator=translator,
            logger=await optional_use(manager.scope, LOGGER_PROVIDER, NullLogger()),
        )

        async def unregister() -> None:
            command_service.unregister_owner(scope.plugin_id)

        scope.own(unregister)

    essentials_scope = await manager.activate(
        _ESSENTIALS_ID,
        activate_essentials,
        config=dict(configs.get(_ESSENTIALS_ID, {})),
        parent=profile_scope,
    )
    return (*scopes.values(), profile_scope, essentials_scope)


def _constant_provider(value: object) -> Callable[[], object]:
    def provide() -> object:
        return value

    return provide


__all__ = ["activate_builtin_features", "feature_order"]
