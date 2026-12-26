import hashlib
import sqlite3
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

import database
import persistence
import updater
from models import ContactEntity


def test_failed_replacement_keeps_both_executables(tmp_path):
    old, new = tmp_path / "installed.exe", tmp_path / "new.exe"
    old.write_bytes(b"working")
    new.write_bytes(b"replacement")
    replace = updater.os.replace

    def blocked(temp, target):
        if target == old:
            raise PermissionError("locked")
        replace(temp, target)

    with patch("updater.os.replace", side_effect=blocked), pytest.raises(PermissionError):
        updater.install_binary(new, old)
    assert old.read_bytes() == b"working"
    assert new.read_bytes() == b"replacement"
    with patch("updater.shutil.copyfile", return_value=None), pytest.raises(IOError):
        updater.install_binary(new, old)
    assert old.read_bytes() == b"working"
    assert updater.install_binary(new, old)
    assert old.read_bytes() == b"replacement"
    assert old.with_suffix(".previous.exe").read_bytes() == b"working"
    assert not updater.install_binary(old, old)


def test_failed_restart_rolls_back(tmp_path, monkeypatch):
    old, new = tmp_path / "installed.exe", tmp_path / "new.exe"
    old.write_bytes(b"working")
    new.write_bytes(b"replacement")
    monkeypatch.setattr(updater.sys, "executable", str(new))
    monkeypatch.setattr(updater, "installed_path", lambda: old)
    monkeypatch.setattr(updater, "get_base_dir", lambda: str(tmp_path / "profile"))
    with patch("database.backup_database_for_update", return_value=None), pytest.raises(IOError):
        updater.install_and_launch()
    assert old.read_bytes() == b"working"
    with patch("database.backup_database_for_update", return_value="backup"), patch(
        "updater.launch_binary", side_effect=OSError("denied")
    ), pytest.raises(OSError):
        updater.install_and_launch()
    assert old.read_bytes() == b"working"
    assert new.read_bytes() == b"replacement"


def test_download_requires_complete_verified_asset(tmp_path):
    exe = tmp_path / "app.exe"
    digest = "sha256:" + hashlib.sha256(b"abc").hexdigest()
    with patch("updater.requests.get") as get:
        response = get.return_value.__enter__.return_value
        for data in [b"ab", b"bad"]:
            response.iter_content.return_value = [data]
            with pytest.raises(ValueError):
                updater.download_update("url", exe, expected_size=3, digest=digest)
            assert not exe.exists()
        response.iter_content.return_value = [b"abc"]
        updater.download_update("url", exe, expected_size=3, digest=digest)
        assert exe.read_bytes() == b"abc"


def test_weekly_wal_and_recovery(tmp_path):
    db = tmp_path / "data" / "scraper_cache.db"
    database.init_db(str(db))
    now = datetime(2026, 12, 21)
    handle = database.get_connection(str(db))
    try:
        database.upsert_contact_db(ContactEntity(name="First office"), str(db))
        first = persistence.weekly_backup(db, now)
        assert first.parent.parent != db.parent
        assert len(database.get_all_contacts(str(first))) == 1
        database.upsert_contact_db(ContactEntity(name="Second office"), str(db))
        assert persistence.weekly_backup(db, now + timedelta(days=5)) == first
        second = persistence.weekly_backup(db, now + timedelta(days=7))
        assert second != first
        assert len(database.get_all_contacts(str(second))) == 2
        assert persistence.recover_missing(db) is None
    finally:
        handle.close()
    db.unlink()
    persistence.recover_missing(db)
    assert len(database.get_all_contacts(str(db))) == 2
    db.unlink()
    second.write_bytes(b"broken")
    persistence.recover_missing(db)
    assert len(database.get_all_contacts(str(db))) == 1


def test_scheduled_backup_never_creates_empty_database(tmp_path):
    db = tmp_path / "absent.db"
    with pytest.raises(FileNotFoundError):
        persistence.weekly_backup(db)
    assert not db.exists()
