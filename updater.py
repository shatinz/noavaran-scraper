"""
Auto-Update Engine for Noavaran Scraper
Connects to GitHub Releases API (shatinz/noavaran-scraper), checks for new releases,
downloads updated binaries, and safely swaps executables on Windows without deleting installed or downloaded copies.
"""

import os
import sys
import re
import time
import json
import logging
import subprocess
import tempfile
import hashlib
import shutil
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, Callable
import requests

from database import get_base_dir

logger = logging.getLogger(__name__)

CURRENT_VERSION = "2.3.1"
GITHUB_REPO = "shatinz/noavaran-scraper"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def parse_version(version_str: str) -> Tuple[int, ...]:
    """
    Parses semantic version strings like 'v2.1.0', '2.1.0', or '2.1' into a comparable tuple of integers.
    """
    cleaned = re.sub(r"^[^\d]*", "", version_str.strip())
    # Extract only the numeric components before any pre-release dash
    main_part = cleaned.split("-")[0]
    tokens = [int(p) for p in re.findall(r"\d+", main_part)]
    while len(tokens) < 3:
        tokens.append(0)
    return tuple(tokens[:4])


def check_for_updates(
    current_version: str = CURRENT_VERSION,
    repo_url: str = GITHUB_RELEASES_API,
    timeout: Tuple[float, float] = (5.0, 10.0)
) -> Optional[Dict[str, Any]]:
    """
    Queries GitHub API to determine if a newer release is available.
    Returns release information dictionary if an update is available, or None.
    """
    headers = {
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": f"NoavaranScraper-Updater/{current_version}"
    }

    try:
        response = requests.get(repo_url, headers=headers, timeout=timeout)
        if response.status_code == 404:
            logger.info("No releases found on GitHub repository yet.")
            return None
        if response.status_code != 200:
            logger.warning(f"GitHub Releases API returned status code {response.status_code}")
            return None

        release_data = response.json()
        latest_tag = release_data.get("tag_name", "")
        if not latest_tag:
            return None

        current_v = parse_version(current_version)
        latest_v = parse_version(latest_tag)

        if latest_v <= current_v:
            logger.info(f"Current version {current_version} is up to date (Latest: {latest_tag}).")
            return None

        assets = release_data.get("assets", [])
        asset = next((a for a in assets if a.get("name", "").lower() == "noavaranscraper.exe"), None)
        if not asset or not asset.get("browser_download_url"):
            return None
        download_url = asset["browser_download_url"]
        asset_name = asset["name"]
        asset_size = asset.get("size", 0)

        return {
            "has_update": True,
            "current_version": current_version,
            "latest_version": latest_tag,
            "title": release_data.get("name") or latest_tag,
            "release_notes": release_data.get("body", "تغییرات و بهبودهای جدید نسخه منتشر شده است."),
            "download_url": download_url,
            "asset_name": asset_name,
            "asset_size": asset_size,
            "digest": asset.get("digest"),
            "published_at": release_data.get("published_at", "")
        }

    except requests.exceptions.RequestException as e:
        logger.warning(f"Network error checking for updates: {e}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error checking for updates: {e}")
        return None


def download_update(
    download_url: str,
    target_path: Optional[str] = None,
    progress_callback: Optional[Callable[[float, int, int], None]] = None,
    timeout: Tuple[float, float] = (10.0, 90.0),
    expected_size: int = 0,
    digest: Optional[str] = None,
) -> str:
    """Only publish a complete, matching release asset to a fresh staging directory."""
    if not digest or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) or expected_size <= 0:
        raise ValueError("Missing executable size or checksum")
    if not target_path:
        folder = Path(get_base_dir()) / "updates"
        folder.mkdir(parents=True, exist_ok=True)
        target_path = Path(tempfile.mkdtemp(dir=folder)) / "NoavaranScraper.exe"
    target = Path(target_path)
    if target.exists():
        raise FileExistsError(target)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as part:
        temp = Path(part.name)
    try:
        with requests.get(download_url, stream=True, timeout=timeout) as response, temp.open("wb") as out:
            response.raise_for_status()
            for chunk in response.iter_content(65536):
                out.write(chunk)
                if progress_callback:
                    progress_callback(100 * out.tell() / expected_size, out.tell(), expected_size)
        if temp.stat().st_size != expected_size or _digest(temp) != digest[7:].lower():
            raise ValueError("Incomplete or incorrect executable download")
        temp.rename(target)
        return str(target)
    finally:
        temp.unlink(missing_ok=True)


def get_app_state_path() -> str:
    """Returns the path to the app state file storing current/previous version and executable path."""
    return os.path.join(get_base_dir(), "app_state.json")


def load_app_state() -> Dict[str, Any]:
    """Loads the application state dictionary."""
    state_file = get_app_state_path()
    if os.path.exists(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_app_state(state: Dict[str, Any]) -> None:
    """Saves the application state dictionary safely."""
    state_file = get_app_state_path()
    try:
        os.makedirs(os.path.dirname(state_file), exist_ok=True)
        temp_state = state_file + ".tmp"
        with open(temp_state, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(temp_state, state_file)
    except Exception as e:
        logger.warning(f"Failed to save app state: {e}")


def record_app_launch(current_version: str = CURRENT_VERSION, current_exe: Optional[str] = None) -> None:
    """Records the current running version and executable path into app_state.json."""
    if not current_exe:
        current_exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
    state = load_app_state()
    state.pop("pending_delete_exe", None)
    state["current_version"] = current_version
    state["current_exe"] = os.path.abspath(current_exe)
    state["last_launched_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    save_app_state(state)


def _digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def installed_path():
    return Path(os.environ["LOCALAPPDATA"]) / "Programs" / "NoavaranScraper" / "NoavaranScraper.exe"


def _copy_verified(source, target):
    """Stage beside the destination, so even a failed replace leaves it intact."""
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        shutil.copyfile(source, temp)
        if _digest(source) != _digest(temp):
            raise IOError("Executable copy verification failed")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def install_binary(source, target, wait_seconds=0):
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if source.samefile(target) or _digest(source) == _digest(target):
            return False
        _copy_verified(target, target.with_suffix(".previous.exe"))
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            _copy_verified(source, target)
            return True
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)


def launch_binary(path, *args):
    # An independent one-file process must unpack into its own PyInstaller directory.
    return subprocess.Popen(
        [str(path), *args], cwd=str(Path(path).parent),
        env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True,
    )


def install_and_launch():
    """Called by the new, already running application. Never move the running image."""
    from database import backup_database_for_update, DEFAULT_DB_PATH
    target = installed_path()
    source = Path(sys.executable)
    if source == target or Path(get_base_dir()) == source.parent:
        return False
    if target.exists() and parse_version(load_app_state().get("current_version") or "0") > parse_version(CURRENT_VERSION):
        raise RuntimeError("A newer installation exists. Open " + str(target))
    if not backup_database_for_update(DEFAULT_DB_PATH):
        raise IOError("Cannot create the pre-install database backup")
    replaced = install_binary(source, target, wait_seconds=25)
    try:
        launch_binary(target, *(["--autorun"] if "--autorun" in sys.argv else []))
    except OSError:
        previous = target.with_suffix(".previous.exe")
        if replaced and previous.exists():
            _copy_verified(previous, target)
        raise
    return True


def apply_update_and_restart(new_binary_path: str) -> bool:
    from database import backup_database_for_update, DEFAULT_DB_PATH
    if not getattr(sys, "frozen", False):
        return False
    if Path(sys.executable).parent == Path(get_base_dir()):
        raise RuntimeError("Portable installation. Close the app and copy the downloaded EXE beside portable.txt: " + new_binary_path)
    if not backup_database_for_update(DEFAULT_DB_PATH):
        raise IOError("Cannot create a pre-update database backup")
    launch_binary(new_binary_path)
    return True
