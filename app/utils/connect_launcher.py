# File connect_launcher.py for NetNeighbor version 2.1.1
# Internal version : 2.1.1 date: 2026-11-30 20:23
# Owner: Luc LEBOSSE all copyrights
# License: LGPL3
"""Launch resolved connect URIs: system default (empty template) or per-scheme command from preferences."""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

from utils.browser import open_url
from utils.custom_command import build_argv_from_template, spawn_custom_command_detached

_LOG = logging.getLogger(__name__)
_SCHEME_ORDER = ("http", "https", "smb", "ftp", "ssh", "telnet", "sftp", "spotify")

# Pseudo-template for the "spotify" scheme: open the Spotify desktop app when installed,
# otherwise the web player (utils.spotify_launch). Same on every OS.
_LOCAL_SPOTIFY_TEMPLATE = "localspotify:"
_SCHEME_DEFAULT_PORT = {"ssh": 22, "sftp": 22, "telnet": 23, "ftp": 21, "http": 80, "https": 443}

_SKIP_JSON_KEYS = frozenset({"version", "comment", "schema"})

# Windows-native pseudo-schemes: resolved to their real scheme and opened via
# open_url() (ShellExecute/os.startfile) instead of spawning a console process.
_LOCAL_PSEUDO_SCHEMES: dict[str, str] = {
    "localsmb": "smb",
    "localhttps": "https",
    "localhttp": "http",
    "localsftp": "sftp",
    "localftp": "ftp",
}

_HARDCODED_DEFAULTS_BY_OS: dict[str, dict[str, str]] = {
    "linux": {
        "http": "xdg-open {url}",
        "https": "xdg-open {url}",
        "smb": "nemo smb://{ip}",
        "ftp": "nemo ftp://{ip}",
        "ssh": "x-terminal-emulator -e ssh -p {port} {ip}",
        "telnet": "x-terminal-emulator -e nc {ip} {port}",
        "sftp": "nemo sftp://{ip}",
        "spotify": _LOCAL_SPOTIFY_TEMPLATE,
    },
    "darwin": {
        "http": "open {url}",
        "https": "open {url}",
        "smb": "open smb://{ip}",
        "ftp": "open ftp://{ip}",
        "ssh": "open ssh://{ip}:{port}",
        "telnet": "open telnet://{ip}:{port}",
        "sftp": "open sftp://{ip}",
        "spotify": _LOCAL_SPOTIFY_TEMPLATE,
    },
    "win32": {
        # "{url}" alone opens the full discovered URL (port + path) with the
        # system default handler via ShellExecute (no console flash).
        "http": "{url}",
        "https": "{url}",
        "smb": "localsmb://{ip}",
        "ftp": "localftp://{ip}",
        "ssh": "cmd.exe /k ssh -p {port} {ip}",
        "telnet": "cmd.exe /k telnet {ip} {port}",
        "sftp": "localsftp://{ip}",
        "spotify": _LOCAL_SPOTIFY_TEMPLATE,
    },
}


def _get_hardcoded_defaults() -> dict[str, str]:
    key = _platform_branch_key()
    out = dict(_HARDCODED_DEFAULTS_BY_OS.get("linux", {}))
    if key != "linux":
        out.update(_HARDCODED_DEFAULTS_BY_OS.get(key, {}))
    return out


def _platform_branch_key() -> str:
    p = sys.platform
    if p == "win32":
        return "win32"
    if p == "darwin":
        return "darwin"
    return "linux"


def _coerce_scheme_map(obj: object) -> dict[str, str]:
    if not isinstance(obj, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in obj.items():
        if not isinstance(k, str) or k in _SKIP_JSON_KEYS:
            continue
        if isinstance(v, str) and v.strip():
            out[k] = v
    return out


def _json_has_os_branches(data: dict) -> bool:
    for k in ("linux", "darwin", "win32"):
        v = data.get(k)
        if isinstance(v, dict) and v:
            return True
    return False


def _merge_templates_from_json_doc(data: dict) -> dict[str, str]:
    """Extract scheme→template from either per-OS branches or legacy flat mapping."""
    if _json_has_os_branches(data):
        merged: dict[str, str] = {}
        linux_b = data.get("linux")
        if isinstance(linux_b, dict):
            merged.update(_coerce_scheme_map(linux_b))
        plat_key = _platform_branch_key()
        if plat_key != "linux":
            plat = data.get(plat_key)
            if isinstance(plat, dict):
                for k, v in plat.items():
                    if not isinstance(k, str) or k in _SKIP_JSON_KEYS:
                        continue
                    if isinstance(v, str):
                        if v.strip():
                            merged[k] = v
                        else:
                            # Explicit empty in platform branch clears the linux default.
                            merged.pop(k, None)
        return merged
    return _coerce_scheme_map(data)


def _load_json_defaults() -> dict[str, str]:
    json_path = Path(__file__).resolve().parent.parent / "config" / "default_commands.json"
    try:
        with json_path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        _LOG.debug("Could not load %s; using hardcoded defaults", json_path)
        return {}
    if not isinstance(data, dict):
        return {}
    return _merge_templates_from_json_doc(data)


def default_connect_command_templates() -> dict[str, str]:
    defaults = _get_hardcoded_defaults()
    defaults.update(_load_json_defaults())
    return defaults


# Former HTTP(S) defaults that dropped the discovered port and path (opened :80 / :443 root).
# A saved preference still equal to one of them is upgraded to the current default.
_LEGACY_URL_DROPPING_DEFAULTS: frozenset[str] = frozenset({
    "localhttp://{ip}",
    "localhttps://{ip}",
    "xdg-open http://{ip}",
    "xdg-open https://{ip}",
    "open http://{ip}",
    "open https://{ip}",
})


def normalize_connect_templates(raw: object) -> dict[str, str]:
    out = default_connect_command_templates()
    if isinstance(raw, dict):
        for k in out:
            v = raw.get(k)
            if isinstance(v, str):
                if k in ("http", "https") and v.strip() in _LEGACY_URL_DROPPING_DEFAULTS:
                    continue  # keep the new default
                out[k] = v
    return out


def launch_connect_for_uri(
    uri: str,
    templates: dict[str, str],
    *,
    ip: str,
    port: int,
    name: str,
    type_: str,
    category: str,
    device_cmd_override: str = "",
    on_spawn_error: Callable[[str], None] | None = None,
) -> str | None:
    """
    Open *uri* with the desktop default, or run the template for ``urlparse(uri).scheme``.

    If *device_cmd_override* is set it takes priority over the scheme template from *templates*.
    ``{ip}`` and ``{port}`` in the template are resolved from the URI itself when present
    (this transparently respects per-device endpoint overrides).

    Returns a **user-visible error** when the template is set but invalid; ``None`` on success
    (including spawn scheduled). Spawn failures invoke *on_spawn_error* asynchronously.
    """
    u = (uri or "").strip()
    if not u:
        return None

    parsed = urlparse(u)
    scheme = parsed.scheme.lower()
    if not scheme:
        open_url(u)
        return None

    # Prefer ip/port embedded in the URI (handles endpoint overrides automatically).
    effective_ip = parsed.hostname or ip
    effective_port = parsed.port if parsed.port is not None else port
    if effective_port == 0:
        effective_port = _SCHEME_DEFAULT_PORT.get(scheme, 0)

    # Per-device command override > scheme template > open_url fallback.
    tmpl = (device_cmd_override or "").strip()
    if not tmpl:
        tmpl = ((templates.get(scheme) if isinstance(templates, dict) else None) or "").strip()
    if not tmpl:
        _LOG.debug("open: no template for scheme=%s → system default url=%s", scheme, u)
        open_url(u)
        return None

    # "{url}" alone: open the full resolved URI (port + path) with the system default
    # handler (ShellExecute on Windows → no console flash).
    if tmpl == "{url}":
        _LOG.debug("open: {url} template → system default url=%s", u)
        open_url(u)
        return None

    low = tmpl.lower()
    if low.startswith(_LOCAL_SPOTIFY_TEMPLATE):
        from utils.spotify_launch import open_spotify

        _LOG.debug("open: localspotify: template → Spotify app or web player")
        if not open_spotify():
            return _("Could not open Spotify.")
        return None

    # local* pseudo-schemes (localsmb/localhttp/localhttps) route through
    # open_url() so Windows opens them via ShellExecute/os.startfile — no
    # console window flash — while still honouring {ip}/{port} overrides.
    for pseudo, real in _LOCAL_PSEUDO_SCHEMES.items():
        if low.startswith(pseudo + ":"):
            local_url = (
                tmpl
                .replace("{ip}", str(effective_ip))
                .replace("{port}", str(effective_port))
                .replace(pseudo + "://", real + "://", 1)
            )
            _LOG.debug("open: %s pseudo-scheme → %s", pseudo, local_url)
            open_url(local_url)
            return None

    argv = build_argv_from_template(
        tmpl,
        ip=effective_ip,
        port=effective_port,
        name=name,
        type_=type_,
        category=category,
        url=u,
    )
    if argv is None:
        return _("Invalid command template for this protocol.")

    _LOG.debug("open: scheme=%s template=%r argv=%s", scheme, tmpl, argv)
    spawn_custom_command_detached(argv, on_error=on_spawn_error or (lambda _s: None))
    return None
