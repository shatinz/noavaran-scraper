import csv
import os
from typing import List, Optional
from database import get_all_contacts, get_all_projects, DEFAULT_DB_PATH, get_base_dir
from models import ContactEntity, ActiveProject

PROJECTS_CSV_PATH = os.path.join(get_base_dir(), "active_projects.csv")
CONTACTS_CSV_PATH = os.path.join(get_base_dir(), "contacts.csv")

PROJECTS_CSV_HEADERS = [
    "project name",
    "city",
    "scale/scope",
    "associated contractor(s)",
    "associated architect(s)/office",
    "contact info",
    "source URL",
    "confidence",
    "date found",
]

CONTACTS_CSV_HEADERS = [
    "entity_type (office/contractor/student/individual)",
    "name",
    "role",
    "company",
    "city",
    "phone",
    "email",
    "social handle",
    "source_url",
    "confidence",
    "last_verified",
]


import sys
import shutil
from database import get_all_contacts, get_all_projects, DEFAULT_DB_PATH, get_base_dir, is_temp_directory


def _mirror_csv_if_applicable(src_path: str, filename: str) -> None:
    """If running as a frozen executable in an extracted/permanent directory, also mirror the CSV next to the .exe."""
    if getattr(sys, "frozen", False):
        try:
            exe_dir = os.path.dirname(sys.executable)
            if not is_temp_directory(exe_dir):
                dest_path = os.path.join(exe_dir, filename)
                if os.path.abspath(src_path) != os.path.abspath(dest_path):
                    shutil.copy2(src_path, dest_path)
        except Exception:
            pass


def export_projects_to_csv(csv_path: str = PROJECTS_CSV_PATH, db_path: str = DEFAULT_DB_PATH) -> int:
    """Export all active projects from database to active_projects.csv with UTF-8 BOM."""
    projects: List[ActiveProject] = get_all_projects(db_path)
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    with open(csv_path, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=PROJECTS_CSV_HEADERS)
        writer.writeheader()
        for p in projects:
            row = {
                "project name": p.project_name,
                "city": p.city,
                "scale/scope": p.scale_scope,
                "associated contractor(s)": p.associated_contractors,
                "associated architect(s)/office": p.associated_architects,
                "contact info": p.contact_info,
                "source URL": p.source_url,
                "confidence": p.confidence,
                "date found": p.date_found,
            }
            writer.writerow(row)
    _mirror_csv_if_applicable(csv_path, "active_projects.csv")
    return len(projects)


def export_contacts_to_csv(csv_path: str = CONTACTS_CSV_PATH, db_path: str = DEFAULT_DB_PATH) -> int:
    """Export all contacts from database to contacts.csv with UTF-8 BOM."""
    contacts: List[ContactEntity] = get_all_contacts(db_path)
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    with open(csv_path, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CONTACTS_CSV_HEADERS)
        writer.writeheader()
        for c in contacts:
            row = {
                "entity_type (office/contractor/student/individual)": c.entity_type,
                "name": c.name,
                "role": c.role,
                "company": c.company,
                "city": c.city,
                "phone": c.phone,
                "email": c.email,
                "social handle": c.social_handle,
                "source_url": c.source_url,
                "confidence": c.confidence,
                "last_verified": c.last_verified,
            }
            writer.writerow(row)
    _mirror_csv_if_applicable(csv_path, "contacts.csv")
    return len(contacts)


def export_all_csvs(db_path: str = DEFAULT_DB_PATH, contacts_path: Optional[str] = None, projects_path: Optional[str] = None) -> dict:
    """Export both active_projects.csv and contacts.csv."""
    c_path = contacts_path or CONTACTS_CSV_PATH
    p_path = projects_path or PROJECTS_CSV_PATH
    proj_count = export_projects_to_csv(p_path, db_path)
    cont_count = export_contacts_to_csv(c_path, db_path)
    return {
        "projects_exported": proj_count,
        "contacts_exported": cont_count,
        "projects_file": p_path,
        "contacts_file": c_path,
    }

