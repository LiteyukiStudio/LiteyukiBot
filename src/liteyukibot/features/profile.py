"""Built-in persistent profile resource."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

from liteyukibot.i18n import Translator

from .profile_service import (
    PROFILE_SERVICE,
    ProfileMigrationRequiredError,
    ProfileService,
    ProfileSnapshot,
    SQLiteProfileService,
    language_value,
    nickname_value,
)
from .resources_models import ResourceField, ResourceSpec
from .resources_service import ResourceService


async def register_resource(
    resources: ResourceService,
    *,
    database: Path,
    translator: Translator,
    owner: str,
) -> tuple[ProfileService, Callable[[], Awaitable[None]]]:
    """Start profile storage and register the resource that generates the `/profile` commands."""
    database.parent.mkdir(parents=True, exist_ok=True)
    service = SQLiteProfileService(database)
    try:
        await service.start()
        registration = resources.register(
            ResourceSpec(
                "profile",
                summary=translator.text("profile.summary", "Manage your user profile"),
                fields=(
                    ResourceField(
                        "nickname",
                        nickname_value,
                        description=translator.text("profile.field.nickname", "Display name; 1 to 32 characters"),
                    ),
                    ResourceField(
                        "language",
                        language_value,
                        description=translator.text("profile.field.language", "Display language: zh-CN or en"),
                    ),
                ),
            ),
            service,
            owner=owner,
        )
    except BaseException:
        await service.close()
        raise

    async def close() -> None:
        try:
            resources.unregister(registration)
        finally:
            await service.close()

    return service, close


__all__ = [
    "PROFILE_SERVICE",
    "ProfileMigrationRequiredError",
    "ProfileService",
    "ProfileSnapshot",
    "SQLiteProfileService",
    "language_value",
    "nickname_value",
    "register_resource",
]
