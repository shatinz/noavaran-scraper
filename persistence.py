"""Verified SQLite snapshots, independent of executable replacement."""
import os
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path


def weekly_dir(db_path):
    db = Path(db_path).resolve()
    if getattr(sys, "frozen", False) and db.parent.parent == Path(os.environ["LOCALAPPDATA"]) / "NoavaranScraper":
        return Path.home() / "NoavaranScraper Backups" / "Weekly"
    return db.parent.parent / "NoavaranScraper Backups" / "Weekly" if db.parent.name == "data" else db.parent / "Weekly"


def snapshot(source, dest, *, restore=False):
    """Include committed WAL transactions. Never publish an incomplete file."""
    source, dest = Path(source), Path(dest)
    if not source.is_file() or not source.stat().st_size:
        raise FileNotFoundError(source)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        tmp = Path(f.name)
    deadline = time.monotonic() + 240

    def progress(status, left, total):
        if time.monotonic() > deadline:
            raise TimeoutError("Database snapshot timed out")

    try:
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst, pages=512, progress=progress)
            dst.execute("PRAGMA journal_mode=DELETE")
            if dst.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise sqlite3.DatabaseError("Failed backup integrity check")
            dst.execute("SELECT id FROM contacts LIMIT 1")
        if restore and dest.exists() and dest.stat().st_size:
            raise FileExistsError(dest)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def weekly_backup(db_path, now=None):
    week = (now or datetime.now()).strftime("%G-W%V")
    dest = weekly_dir(db_path) / f"scraper_cache_{week}.db"
    if not dest.is_file() or not dest.stat().st_size:
        snapshot(db_path, dest)
    return dest


def recover_missing(db_path):
    db = Path(db_path)
    if db.exists() and db.stat().st_size:
        return
    candidates = list(weekly_dir(db).glob("scraper_cache_????-W??.db"))
    candidates.extend((db.parent / "backups").glob("scraper_cache_backup_*.db"))
    if not candidates:
        return
    if Path(str(db) + "-wal").exists() and Path(str(db) + "-wal").stat().st_size:
        raise RuntimeError("Unrecovered SQLite WAL found. Preserve the data folder before restoring.")
    for path in sorted(candidates, key=lambda p: p.stat().st_mtime_ns, reverse=True):
        try:
            return snapshot(path, db, restore=True)
        except (sqlite3.DatabaseError, FileNotFoundError):
            continue
    raise RuntimeError(f"No readable database backup found in {weekly_dir(db)}")


def schedule_weekly(exe, task_name=None):
    """Per-user interactive token, no stored password or console launcher."""
    from win32com.client import dynamic
    import win32api
    scheduler = dynamic.Dispatch("Schedule.Service")
    scheduler.Connect()
    root = scheduler.GetFolder(chr(92))
    user = win32api.GetUserNameEx(2)
    name = task_name or "NoavaranScraper Weekly Backup " + user.replace(chr(92), "-")
    try:
        previous = root.GetTask(name)
    except Exception:
        previous = None
    if previous and previous.Enabled:
        definition = previous.Definition
        action = definition.Actions.Item(1)
        if action.Path == str(exe) and action.Arguments == "--weekly-backup":
            return name
    task = scheduler.NewTask(0)
    task.Settings.StartWhenAvailable = True
    task.Settings.DisallowStartIfOnBatteries = False
    task.Settings.StopIfGoingOnBatteries = False
    task.Settings.ExecutionTimeLimit = "PT10M"
    task.Settings.MultipleInstances = 2
    task.Principal.UserId = user
    task.Principal.LogonType = 3
    trigger = task.Triggers.Create(3)
    from datetime import timedelta
    now = datetime.now()
    monday = now.replace(hour=10, minute=0, second=0, microsecond=0) - timedelta(days=now.weekday())
    if monday <= now:
        monday += timedelta(days=7)
    trigger.StartBoundary = monday.isoformat()
    trigger.DaysOfWeek = 2
    trigger.WeeksInterval = 1
    action = task.Actions.Create(0)
    action.Path = str(exe)
    action.Arguments = "--weekly-backup"
    root.RegisterTaskDefinition(name, task, 6, user, None, 3)
    return name


def install_shortcuts(exe):
    from win32com.client import dynamic
    shell = dynamic.Dispatch("WScript.Shell")
    for folder in ("Desktop", "Programs"):
        path = Path(shell.SpecialFolders(folder)) / "Noavaran Panjereh Scraper.lnk"
        link = shell.CreateShortcut(str(path))
        link.TargetPath = str(exe)
        link.Arguments = ""
        link.WorkingDirectory = str(exe.parent)
        link.IconLocation = str(exe) + ",0"
        link.Save()
