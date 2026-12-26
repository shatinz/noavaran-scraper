import os
import sys
import tempfile
import sqlite3
import pytest
from unittest.mock import patch

import updater
from database import (
    is_temp_directory,
    get_base_dir,
    seed_database_if_needed,
    checkpoint_db,
    init_db,
    upsert_contact_db,
    upsert_project_db,
    get_all_contacts,
    get_all_projects,
    backup_database_for_update,
)
from models import ContactEntity, ActiveProject


def test_version_bump_to_2_3_1():
    """Verify application version is bumped to 2.3.1."""
    assert updater.CURRENT_VERSION == "2.3.1"
    assert updater.parse_version(updater.CURRENT_VERSION) == (2, 3, 1)
    assert updater.parse_version(updater.CURRENT_VERSION) > updater.parse_version("2.2.0")


def test_is_temp_directory():
    """Verify detection of Windows temporary directories and archive extract paths."""
    temp_dir = tempfile.gettempdir()
    assert is_temp_directory(temp_dir) is True
    assert is_temp_directory(os.path.join(temp_dir, "some_subfolder")) is True
    assert is_temp_directory(os.path.join(temp_dir, "Temp1_NoavaranScraper.zip")) is True
    assert is_temp_directory("C:\\Users\\User\\AppData\\Local\\Temp\\Temp1_NoavaranScraper-Windows-x64.zip") is True
    assert is_temp_directory("C:\\Users\\User\\AppData\\Local\\Temp\\Rar$EXa123.456") is True
    assert is_temp_directory("C:\\Users\\User\\AppData\\Local\\Temp\\7zO1234.tmp") is True
    assert is_temp_directory("C:\\Users\\User\\AppData\\Local\\Temp\\_MEI123456") is True

    # Real non-temp folders must return False
    assert is_temp_directory("C:\\Program Files\\NoavaranScraper") is False
    assert is_temp_directory("C:\\Users\\User\\Desktop\\NoavaranScraper") is False
    assert is_temp_directory("C:\\Users\\User\\Documents\\Projects") is False
    assert is_temp_directory("") is False


def test_get_base_dir_when_frozen_in_temp():
    """When frozen and running from a zip temp directory, get_base_dir must use safe permanent AppData."""
    with patch.object(sys, "frozen", True, create=True), \
         patch.object(sys, "executable", "C:\\Users\\User\\AppData\\Local\\Temp\\Temp1_Noavaran.zip\\NoavaranScraper.exe"):
        base_dir = get_base_dir()
        assert "Temp" not in base_dir
        assert "NoavaranScraper" in base_dir
        localappdata = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if localappdata:
            assert base_dir.startswith(localappdata)


def test_seed_database_if_needed():
    """Verify seed_database_if_needed populates an empty target DB from existing seed."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        target_db = os.path.join(tmp_dir, "new_cache.db")
        assert not os.path.exists(target_db)

        # Run seeding
        seed_database_if_needed(target_db)

        # If repository data/scraper_cache.db exists, it should have copied it
        repo_seed = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "scraper_cache.db")
        if os.path.exists(repo_seed) and os.path.getsize(repo_seed) > 0:
            assert os.path.exists(target_db)
            assert os.path.getsize(target_db) > 0
            contacts = get_all_contacts(target_db)
            assert len(contacts) > 0


def test_checkpoint_db():
    """Verify checkpoint_db runs cleanly without errors."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        test_db = os.path.join(tmp_dir, "test_wal.db")
        init_db(test_db)
        checkpoint_db(test_db)
        assert os.path.exists(test_db)


def test_persistence_across_app_sessions():
    """Verify contacts and projects saved in session 1 are properly preserved and readable in session 2."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = os.path.join(tmp_dir, "persistent.db")

        # Session 1: initialize and save records
        init_db(db_path)
        c = ContactEntity(
            entity_type="office",
            name="مهندس حسینی - شرکت معماری نقش آفرین",
            company="شرکت معماری نقش آفرین",
            city="Isfahan",
            phone="09131234567",
            email="naghsh@example.com",
            source_url="https://example.com/naghsh",
            confidence="verified",
        )
        p = ActiveProject(
            project_name="پروژه برج آفتاب اصفهان",
            city="Isfahan",
            scale_scope="12 طبقه مسکونی تجاری",
            associated_contractors="شرکت نقش آفرین",
            contact_info="09131234567",
            source_url="https://example.com/aftab",
            confidence="high",
        )
        upsert_contact_db(c, db_path)
        upsert_project_db(p, db_path)
        checkpoint_db(db_path)

        # Session 2: simulate restarting application and reloading from disk
        contacts_reloaded = get_all_contacts(db_path)
        projects_reloaded = get_all_projects(db_path)

        assert any("نقش آفرین" in cont.company for cont in contacts_reloaded)
        assert any("برج آفتاب" in proj.project_name for proj in projects_reloaded)


def test_launch_preserves_previous_versions(tmp_path):
    old = tmp_path / "old.exe"
    old.write_bytes(b"working")
    previous = tmp_path / "NoavaranScraper.exe.old_version"
    previous.write_bytes(b"recovery")
    with patch("updater.get_base_dir", return_value=str(tmp_path)):
        updater.save_app_state(dict(current_exe=str(old), pending_delete_exe=str(old)))
        updater.record_app_launch(current_exe=str(tmp_path / "new.exe"))
        assert "pending_delete_exe" not in updater.load_app_state()
        assert old.read_bytes() == b"working"
        assert previous.read_bytes() == b"recovery"


def test_database_stability_during_updates():
    """Verify that existing user data is protected against overwrite during updates and can be backed up."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        user_db = os.path.join(tmp_dir, "user_data.db")
        init_db(user_db)

        # Insert user data
        c = ContactEntity(
            entity_type="office",
            name="مهندس پایداری دیتابیس",
            company="شرکت سازه پایدار",
            city="Isfahan",
            phone="09139990000",
            email="paydar@example.com",
            confidence="verified",
        )
        upsert_contact_db(c, user_db)
        checkpoint_db(user_db)

        # 1. Verify seed_database_if_needed NEVER overwrites the database
        seed_database_if_needed(user_db)
        contacts = get_all_contacts(user_db)
        assert len(contacts) == 1
        assert contacts[0].name == "مهندس پایداری دیتابیس"

        # 2. Verify pre-update online backup works cleanly
        backup_path = backup_database_for_update(user_db)
        assert backup_path is not None
        assert os.path.exists(backup_path)

        # Check backup content integrity with explicit connection closure
        conn = sqlite3.connect(backup_path)
        cur = conn.cursor()
        cur.execute("SELECT name FROM contacts WHERE normalized_phone='09139990000'")
        row = cur.fetchone()
        conn.close()
        assert row is not None
        assert row[0] == "مهندس پایداری دیتابیس"

        checkpoint_db(user_db)
        checkpoint_db(backup_path)

