"""Install a Windows application from the WinGet community source.

Searches by the requested name, accepts only one exact name or package-ID
match, and asks for an on-screen confirmation before downloading anything.
The package ID is then pinned in the install command so the name cannot resolve
to a different package between the search and installation.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

from core import confirm, outcome


def _log(player, message: str) -> None:
    if player is not None:
        try:
            player.write_log(message)
        except Exception:
            pass


def _show_matches(player, title: str, body: str) -> None:
    if player is not None:
        try:
            player.show_content(title, body)
        except Exception:
            _log(player, f"SYS: {title} — {body}")


def _winget() -> str | None:
    found = shutil.which("winget") or shutil.which("winget.exe")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        alias = Path(local) / "Microsoft" / "WindowsApps" / "winget.exe"
        if alias.exists():
            return str(alias)
    return None


def _parse_search(output: str) -> list[tuple[str, str, str]]:
    """Extract (name, ID, version) rows from WinGet's aligned text table."""
    rows: list[tuple[str, str, str]] = []
    started = False
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = re.split(r"\s{2,}", stripped)
        if len(parts) >= 3 and parts[0].casefold() == "name" \
                and parts[1].casefold() == "id":
            started = True
            continue
        if not started or stripped.startswith("-"):
            continue
        if len(parts) >= 3 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", parts[1]):
            rows.append((parts[0].strip(), parts[1].strip(), parts[2].strip()))
    return rows


def _search_unique(winget: str, query: str) -> tuple[tuple[str, str, str] | None,
                                                       list[tuple[str, str, str]],
                                                       str]:
    try:
        result = subprocess.run(
            [winget, "search", "--query", query, "--source", "winget",
             "--accept-source-agreements", "--disable-interactivity"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=75,
        )
    except subprocess.TimeoutExpired:
        return None, [], "WinGet search timed out. Check the connection and retry."
    except Exception as exc:
        return None, [], f"WinGet search failed: {exc}"

    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    rows = _parse_search(output)
    if result.returncode != 0 and not rows:
        return None, [], (output.strip().splitlines()[-1:][0][:240]
                           if output.strip() else "WinGet could not search its source.")

    q = query.casefold()
    exact = [row for row in rows if row[0].casefold() == q or row[1].casefold() == q]
    if len(exact) == 1:
        return exact[0], rows, ""
    return None, rows, ""


def _install_confirmed(player, winget: str, name: str, package_id: str) -> str:
    _log(player, f"SYS: Installing {name} ({package_id}) with WinGet…")
    try:
        result = subprocess.run(
            [winget, "install", "--id", package_id, "--exact", "--source", "winget",
             "--accept-source-agreements", "--interactive"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=1800,
        )
    except subprocess.TimeoutExpired:
        return f"WinGet timed out while installing {name}; check whether its installer is still open."
    except Exception as exc:
        return f"WinGet could not install {name}: {exc}"

    output = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
    if result.returncode != 0:
        tail = output.splitlines()[-1:] or [f"WinGet exited with code {result.returncode}."]
        return f"Installation of {name} failed: {tail[0][:220]}"

    try:
        verified = subprocess.run(
            [winget, "list", "--id", package_id, "--exact", "--source", "winget",
             "--disable-interactivity"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=45,
        )
    except Exception as exc:
        return f"WinGet finished installing {name}, but I could not verify it: {exc}"
    installed_text = "\n".join((verified.stdout or "", verified.stderr or ""))
    if verified.returncode == 0 and package_id.casefold() in installed_text.casefold():
        return f"Verified installed: {name} ({package_id})."
    return f"WinGet finished for {name}, but the installed package could not be verified."


def _prepare_install(player, query: str) -> None:
    winget = _winget()
    if not winget:
        _log(player, "ERR: WinGet is unavailable. Install or update App Installer from Microsoft Store.")
        return

    _log(player, f"SYS: Searching WinGet for an exact match for {query}…")
    package, rows, error = _search_unique(winget, query)
    if error:
        _log(player, f"ERR: {error}")
        return
    if package is None:
        if rows:
            suggestions = "\n".join(f"{name} — {package_id} ({version})"
                                     for name, package_id, version in rows[:8])
            _show_matches(
                player, "Choose an exact app package",
                "I did not find one unique exact name or ID match. Ask for the "
                "publisher package ID from this list:\n\n" + suggestions,
            )
        else:
            _log(player, f"SYS: No WinGet package matched {query!r}.")
        return

    name, package_id, version = package
    if confirm.pending_title():
        _log(player, "SYS: Another confirmation is already waiting. Finish or cancel it before installing an app.")
        return
    detail = (
        f"WinGet package {package_id}, version {version}. The installer may "
        "ask for administrator access or show its own license prompts."
    )
    message = confirm.request(
        key="install-app", title=f"Install {name}", detail=detail,
        run=lambda: _install_confirmed(player, winget, name, package_id),
    )
    if not message.startswith("[CONFIRMATION_PENDING]"):
        _log(player, f"ERR: {message}")


def install_app(parameters=None, player=None, **_kwargs) -> str:
    query = str((parameters or {}).get("app_name") or "").strip()
    if not query:
        return outcome.failed("install_app", "no application name was given")
    if os.name != "nt":
        return outcome.failed("install_app", "WinGet installation is supported on Windows")
    threading.Thread(
        target=_prepare_install, args=(player, query[:100]), daemon=True,
        name="install-app-search",
    ).start()
    _log(player, f"SYS: Checking the WinGet catalog for {query}.")
    return outcome.started("install_app", app=query)


TOOL = {
    "name": "install_app",
    "description": (
        "Finds and installs a Windows application from the official WinGet "
        "community source. Search results must have one exact app-name or "
        "package-ID match. The user must approve the package on the on-screen "
        "confirmation before anything downloads or installs. If several close "
        "matches exist, show them and ask the user for the publisher package ID. "
        "Use open_app to launch an installed application; this tool is only for "
        "installing software."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "app_name": {
                "type": "STRING",
                "description": "Exact app name or publisher.package ID to search for.",
            }
        },
        "required": ["app_name"],
    },
    "handler": install_app,
    "behavior": "NON_BLOCKING",
    "scheduling": "SILENT",
    "tier": "core",
    "brief": "Finds and installs a Windows app after on-screen confirmation.",
}
