"""Apple Music access used by the recommendation pipeline."""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from typing import Protocol

from .errors import (
    ConfigError,
)
from .models import (
    CatalogSong,
    LibraryTrack,
    ListeningProfile,
    RecentLibraryAdd,
)


class AppleAdapter(Protocol):
    """Client contract for an independently authorized Apple integration."""

    storefront: str

    def get_listening_profile(self) -> ListeningProfile: ...
    def search_song(self, title: str, artist: str) -> list[CatalogSong]: ...
    def search_artists(self, artist: str, limit: int = 1) -> list[str]: ...
    def get_song_ratings(self, catalog_ids: Sequence[str]) -> dict[str, int]: ...
    def check_library_presence(
        self, catalog_ids: Sequence[str], *, kind: str = "songs"
    ) -> dict[str, bool | None]: ...
    def library_item_exists(self, library_id: str, *, kind: str = "song") -> bool: ...
    def get_recently_added(self, limit: int = 25) -> list[RecentLibraryAdd]: ...
    def get_library_playlist_tracks(
        self, playlist_id: str, *, max_pages: int = 20
    ) -> list[LibraryTrack]: ...
    def add_tracks_to_playlist(
        self, playlist_id: str, catalog_ids: Sequence[str], *, max_attempts: int = 3
    ) -> None: ...
    def remove_tracks_from_playlist(
        self,
        playlist_id: str,
        library_song_ids: Sequence[str],
        *,
        max_attempts: int = 3,
    ) -> None: ...
    def update_playlist_description(self, playlist_id: str, description: str) -> None: ...


def load_apple_adapter(storefront: str):
    """Load the bundled Apple Music adapter or a compatible replacement."""
    try:
        module = importlib.import_module("daily_dj_adapter")
    except ModuleNotFoundError as exc:
        if exc.name != "daily_dj_adapter":
            raise
        raise ConfigError(
            "缺少 daily_dj_adapter.py。请从模板恢复 Apple Music 接入文件，或运行离线演示。"
        ) from exc
    factory = getattr(module, "create_adapter", None)
    if not callable(factory):
        raise ConfigError("daily_dj_adapter.py 必须提供 create_adapter(*, storefront)")
    return factory(storefront=storefront)
