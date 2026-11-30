# File spotify_launch.py for NetNeighbor version 2.1.1
# Internal version : 2.1.1 date: 2026-11-30 20:23
# Owner: Luc LEBOSSE all copyrights
# License: LGPL3
"""Launcher behind the ``localspotify:`` template of the ``spotify`` connect scheme.

Devices advertising Spotify Connect (``_spotify-connect._tcp``) get a « Spotify » open target
(utils.double_click_open). Nothing is sent to the device: the local Spotify app (or the web
player) is opened and the user picks the speaker from Spotify's own « Devices » menu.
Selecting the target directly would need the Spotify Web API (developer app + OAuth + Premium).
"""

from __future__ import annotations

import logging
import shutil
import sys
from pathlib import Path

from utils.browser import open_url

_LOG = logging.getLogger(__name__)

_SPOTIFY_APP_URI = "spotify:"
_SPOTIFY_WEB_URL = "https://open.spotify.com"


def _win32_protocol_has_handler(protocol: str) -> bool:
    """Ask the shell (``AssocQueryStringW``) whether *protocol* resolves to an application.

    A classic install answers ASSOCSTR_COMMAND; the Microsoft Store (AppX) Spotify has no
    ``shell\\open\\command`` and only answers ASSOCSTR_APPID. An unknown protocol fails both.
    """
    try:
        import ctypes
        from ctypes import wintypes

        query = ctypes.windll.shlwapi.AssocQueryStringW
        query.argtypes = [
            wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
            wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        query.restype = ctypes.c_long
    except (AttributeError, OSError):
        return False
    assocf_is_protocol = 0x1000
    for assocstr in (1, 21):  # ASSOCSTR_COMMAND, ASSOCSTR_APPID
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if query(assocf_is_protocol, assocstr, protocol, None, buf, ctypes.byref(size)) == 0 and buf.value:
            return True
    return False


def _spotify_app_installed() -> bool:
    """Best-effort check that a ``spotify:`` URI handler exists on this machine."""
    if sys.platform == "win32":
        return _win32_protocol_has_handler("spotify")
    if sys.platform == "darwin":
        return any(
            p.is_dir()
            for p in (Path("/Applications/Spotify.app"), Path.home() / "Applications" / "Spotify.app")
        )
    if shutil.which("spotify"):
        return True
    return any(
        p.exists()
        for p in (
            Path("/snap/bin/spotify"),
            Path("/var/lib/flatpak/exports/bin/com.spotify.Client"),
            Path.home() / ".local/share/flatpak/exports/bin/com.spotify.Client",
        )
    )


def open_spotify() -> bool:
    """Open the Spotify desktop app when installed, otherwise the web player."""
    target = _SPOTIFY_APP_URI if _spotify_app_installed() else _SPOTIFY_WEB_URL
    _LOG.info("Open Spotify -> %s", target)
    if open_url(target):
        return True
    if target != _SPOTIFY_WEB_URL:
        return open_url(_SPOTIFY_WEB_URL)
    return False
