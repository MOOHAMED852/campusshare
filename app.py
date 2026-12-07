import hashlib
import io
import os
import re
import secrets
import smtplib
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

from flask import Flask, abort, jsonify, redirect, request, send_file, send_from_directory, session
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError, PdfStreamError
import pypdfium2 as pdfium
from werkzeug.datastructures import FileStorage
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from student_activity import (
    create_student_activity_blueprint,
    initialize_student_activity_schema,
    record_student_activity,
)


ROOT = Path(__file__).resolve().parent
INSTANCE_DIR = ROOT / "instance"
UPLOAD_DIR = INSTANCE_DIR / "uploads"
DATABASE_PATH = INSTANCE_DIR / "mabibliotheque.sqlite"
LEVELS = ("Tronc Commun", "Licence", "Master", "Cycle Ingénieur")
CATEGORIES = ("Exams", "Courses", "TD & TP", "Others")
SEMESTERS = tuple(f"S{number}" for number in range(1, 11))
EXAM_TYPES = ("Normal Session", "Rattrapage")
DOCUMENT_TYPES = {
    "Exams": ("Exam",),
    "Courses": ("Course",),
    "TD & TP": ("TD", "TP", "Correction"),
    "Others": ("Other",),
}
ACADEMIC_YEARS = ("2025–2026", "2024–2025", "2023–2024", "2022–2023")
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_BATCH_UPLOAD_BYTES = 40 * 1024 * 1024
MAX_REQUEST_BYTES = MAX_BATCH_UPLOAD_BYTES + 1024 * 1024
MAX_CAMERA_PAGES = 10
MAX_CAMERA_IMAGE_PIXELS = 40_000_000
VISITOR_COOKIE_NAME = "mabiblio_visitor"
VISITOR_COOKIE_MAX_AGE = 365 * 24 * 60 * 60
VIDEO_EXTENSIONS = frozenset((
    ".3g2", ".3gp", ".asf", ".avi", ".flv", ".m2v", ".m2ts", ".m4v",
    ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".mts", ".ogv", ".rmvb",
    ".ts", ".vob", ".webm", ".wmv",
))
INLINE_IMAGE_MIMES = frozenset(("image/png", "image/jpeg"))
REQUIRED_STUDENT_CONTRIBUTIONS = 3
STUDENT_ACCESS_DURATION = timedelta(days=3)
EMAIL_VERIFICATION_DURATION = timedelta(hours=24)
PASSWORD_RESET_DURATION = timedelta(hours=1)
ALLOWED_PAGES = {
    "index.html",
    "resource.html",
    "library.html",
    "admin.html",
    "favicon.svg",
    "style.css",
    "script.js",
    "download-access.js",
    "resource-details.js",
    "library.js",
    "admin.js",
    "activity.js",
}


def load_session_secret(instance_dir):
    configured_secret = os.environ.get("MABIBLIO_SESSION_SECRET", "").strip()
    if configured_secret:
        return configured_secret

    instance_dir.mkdir(parents=True, exist_ok=True)
    secret_path = instance_dir / ".session-secret"
    try:
        secret = secret_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        secret = secrets.token_urlsafe(48)
        try:
            file_descriptor = os.open(
                secret_path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
        except FileExistsError:
            for _ in range(100):
                try:
                    secret = secret_path.read_text(encoding="utf-8").strip()
                except FileNotFoundError:
                    continue
                if secret:
                    break
                time.sleep(0.01)
            else:
                raise RuntimeError("The persisted Flask session secret could not be read.")
        else:
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as secret_file:
                secret_file.write(secret)

    if not secret:
        for _ in range(100):
            try:
                secret = secret_path.read_text(encoding="utf-8").strip()
            except FileNotFoundError:
                continue
            if secret:
                break
            time.sleep(0.01)

    if not secret:
        raise RuntimeError("The persisted Flask session secret is empty.")
    return secret


INSTANCE_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)
app = Flask(__name__, static_folder=None)
app.secret_key = load_session_secret(INSTANCE_DIR)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("MABIBLIO_HTTPS") == "1"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config["SESSION_REFRESH_EACH_REQUEST"] = True
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES


def normalized_filename(filename):
    return secure_filename(filename).casefold()


def inspect_pdf(data):
    digest = hashlib.sha256(data).hexdigest()
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
    except (PdfReadError, PdfStreamError, ValueError, OSError) as error:
        raise ValueError("Le fichier téléversé n’est pas un PDF lisible.") from error
    if reader.is_encrypted:
        return digest, None
    try:
        page_count = len(reader.pages)
    except (FileNotDecryptedError, PdfReadError, PdfStreamError, ValueError, OSError) as error:
        raise ValueError("Le fichier téléversé n’est pas un PDF lisible.") from error
    if page_count < 1:
        raise ValueError("Le PDF doit contenir au moins une page.")
    return digest, page_count


def backfill_resource_metadata(connection):
    rows = connection.execute(
        """
        SELECT id, file_path, file_name FROM resources
        WHERE file_size IS NULL OR file_name_normalized IS NULL
        """
    ).fetchall()
    for row in rows:
        path = UPLOAD_DIR / row["file_path"]
        if not path.is_file():
            raise FileNotFoundError(f"Le document référencé par la ressource {row['id']} est introuvable : {path}")
        connection.execute(
            """
            UPDATE resources
            SET file_size = COALESCE(file_size, ?),
                file_name_normalized = COALESCE(file_name_normalized, ?)
            WHERE id = ?
            """,
            (path.stat().st_size, normalized_filename(row["file_name"]), row["id"]),
        )


def backfill_matching_file_hashes(connection, file_size):
    rows = connection.execute(
        "SELECT id, file_path FROM resources WHERE file_size = ? AND file_sha256 IS NULL",
        (file_size,),
    ).fetchall()
    for row in rows:
        path = UPLOAD_DIR / row["file_path"]
        if not path.is_file():
            raise FileNotFoundError(f"Le document référencé par la ressource {row['id']} est introuvable : {path}")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        connection.execute("UPDATE resources SET file_sha256 = ? WHERE id = ?", (digest.hexdigest(), row["id"]))


@contextmanager
def connect_db():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_db():
    with connect_db() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS majors (
                id INTEGER PRIMARY KEY,
                academic_level TEXT NOT NULL,
                name TEXT NOT NULL,
                UNIQUE (academic_level, name)
            );
            CREATE TABLE IF NOT EXISTS academic_years (
                year TEXT PRIMARY KEY,
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS site_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS site_visitors (
                visitor_hash TEXT NOT NULL,
                visit_date TEXT NOT NULL,
                PRIMARY KEY (visitor_hash, visit_date)
            );
            CREATE INDEX IF NOT EXISTS site_visitors_visit_date
                ON site_visitors (visit_date);
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY,
                username TEXT,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                email_verified_at TEXT,
                is_blocked INTEGER NOT NULL DEFAULT 0,
                verification_token_hash TEXT,
                verification_expires_at TEXT,
                password_reset_token_hash TEXT,
                password_reset_expires_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS official_publishers (
                student_id INTEGER PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE,
                granted_by INTEGER NOT NULL REFERENCES students(id),
                granted_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS student_access_grants (
                id INTEGER PRIMARY KEY,
                student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
                starts_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                grant_type TEXT NOT NULL DEFAULT 'contribution',
                source_resource_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS resources (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                academic_level TEXT NOT NULL,
                major TEXT NOT NULL,
                category TEXT NOT NULL,
                academic_year TEXT NOT NULL,
                semester TEXT NOT NULL,
                module TEXT NOT NULL,
                document_type TEXT NOT NULL,
                exam_type TEXT,
                file_path TEXT NOT NULL,
                file_name TEXT NOT NULL,
                correction_path TEXT,
                correction_name TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                visibility TEXT NOT NULL DEFAULT 'public',
                viewer_count INTEGER NOT NULL DEFAULT 0,
                download_count INTEGER NOT NULL DEFAULT 0,
                correction_download_count INTEGER NOT NULL DEFAULT 0,
                owner_id INTEGER REFERENCES students(id),
                access_grant_id INTEGER REFERENCES student_access_grants(id),
                file_sha256 TEXT,
                file_name_normalized TEXT,
                page_count INTEGER,
                file_size INTEGER,
                upload_group_id TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS resources_public_browse
                ON resources (status, academic_level, major, category, academic_year, semester, module);
            CREATE INDEX IF NOT EXISTS student_access_grants_owner_expiry
                ON student_access_grants (student_id, starts_at, expires_at);
            """
        )
        connection.execute(
            "INSERT OR IGNORE INTO site_settings (key, value) VALUES ('student_sharing_enabled', '1')"
        )
        connection.execute(
            "INSERT OR IGNORE INTO site_settings (key, value) VALUES ('student_download_sharing_required', '1')"
        )
        student_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(students)").fetchall()
        }
        if "username" not in student_columns:
            connection.execute("ALTER TABLE students ADD COLUMN username TEXT")
        if "is_blocked" not in student_columns:
            connection.execute(
                "ALTER TABLE students ADD COLUMN is_blocked INTEGER NOT NULL DEFAULT 0"
            )
        if "password_reset_token_hash" not in student_columns:
            connection.execute("ALTER TABLE students ADD COLUMN password_reset_token_hash TEXT")
        if "password_reset_expires_at" not in student_columns:
            connection.execute("ALTER TABLE students ADD COLUMN password_reset_expires_at TEXT")
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS students_username_unique ON students (username COLLATE NOCASE) WHERE username IS NOT NULL"
        )
        resource_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(resources)").fetchall()
        }
        if "correction_download_count" not in resource_columns:
            connection.execute(
                "ALTER TABLE resources ADD COLUMN correction_download_count INTEGER NOT NULL DEFAULT 0"
            )
        resource_migrations = {
            "visibility": "TEXT NOT NULL DEFAULT 'public'",
            "owner_id": "INTEGER REFERENCES students(id)",
            "access_grant_id": "INTEGER REFERENCES student_access_grants(id)",
            "file_sha256": "TEXT",
            "file_name_normalized": "TEXT",
            "page_count": "INTEGER",
            "file_size": "INTEGER",
            "upload_group_id": "TEXT",
            "file_type": "TEXT NOT NULL DEFAULT 'PDF'",
            "file_mime": "TEXT NOT NULL DEFAULT 'application/pdf'",
        }
        for column, definition in resource_migrations.items():
            if column not in resource_columns:
                connection.execute(f"ALTER TABLE resources ADD COLUMN {column} {definition}")
        legacy_groups = {}
        for row in connection.execute(
            "SELECT id, file_path FROM resources WHERE upload_group_id IS NULL ORDER BY id"
        ).fetchall():
            path = row["file_path"] or f"resource:{row['id']}"
            group_id = legacy_groups.setdefault(path, uuid.uuid4().hex)
            connection.execute(
                "UPDATE resources SET upload_group_id = ? WHERE id = ?",
                (group_id, row["id"]),
            )
        grant_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(student_access_grants)").fetchall()
        }
        grant_migrations = {
            "grant_type": "TEXT NOT NULL DEFAULT 'contribution'",
            "source_resource_id": "INTEGER",
        }
        for column, definition in grant_migrations.items():
            if column not in grant_columns:
                connection.execute(f"ALTER TABLE student_access_grants ADD COLUMN {column} {definition}")
        initialize_student_activity_schema(connection)
        connection.execute("CREATE INDEX IF NOT EXISTS resources_file_sha256 ON resources (file_sha256)")
        connection.execute("CREATE INDEX IF NOT EXISTS resources_file_size ON resources (file_size)")
        connection.execute("CREATE INDEX IF NOT EXISTS resources_upload_group_id ON resources (upload_group_id)")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS resources_visibility_public_browse "
            "ON resources (visibility, status, academic_level, major, category, academic_year, semester, module)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS student_access_grants_source_resource "
            "ON student_access_grants (source_resource_id, grant_type)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS resources_normalized_name_pages ON resources (file_name_normalized, page_count)"
        )
        backfill_resource_metadata(connection)
        connection.executemany(
            "INSERT OR IGNORE INTO academic_years (year) VALUES (?)",
            ((year,) for year in ACADEMIC_YEARS),
        )
        default_majors = (
            ("Tronc Commun", "Génie Informatique"),
            ("Tronc Commun", "Génie Chimique"),
            ("Tronc Commun", "Mathématiques et Sciences des Données"),
            ("Tronc Commun", "Génie Électrique et Systèmes Embarqués"),
            ("Tronc Commun", "Génie Mécanique et Systèmes Industriels"),
            ("Tronc Commun", "Génie Biologie"),
            ("Licence", "Génie Informatique"),
            ("Licence", "Génie Civil"),
            ("Licence", "Génie Digital & Intelligence Artificielle"),
            ("Licence", "LST – Mathématiques et Sciences des Données"),
            ("Licence", "Génie Chimique, Environnement et Digitalisation"),
            ("Licence", "Mécatronique"),
            ("Licence", "Génie des Procédés, Techniques d'Analyse et Contrôle Qualité"),
            ("Licence", "Sciences Biomédicales"),
            ("Licence", "Agriculture et Développement Durable"),
            ("Licence", "Électronique, Électrotechnique et Automatique"),
            ("Licence", "Géophysique Appliquée, Matériaux et Ingénierie Minière"),
            ("Licence", "Systèmes Intelligents et Objets Connectés"),
            ("Licence", "Système d'Information et Transformation Digitale"),
            ("Licence", "Technologie Agroalimentaire"),
            ("Master", "Analyses et Gestion Qualité"),
            ("Master", "Analyses et Gestion Qualité Sécurité Hygiène Environnement"),
            ("Master", "Automatique, Traitement de Signal et Informatique Industrielle"),
            ("Master", "Bio-ingénierie"),
            ("Master", "Eau, Sol et Environnement Durable"),
            ("Master", "Génie Civil - Bâtiments, Ponts et Chaussées"),
            ("Master", "Ingénierie Chimique et Sciences des Matériaux"),
            ("Master", "Ingénierie des Réseaux Informatique et Systèmes de Télécoms Intelligents"),
            ("Master", "Ingénierie et Sciences des Matériaux"),
            ("Master", "MECATRONIQUE"),
            ("Master", "MST Ingénierie Logicielle et Cybersécurité"),
            ("Master", "Management et Qualité en Agroalimentaire dans la Grande Distribution"),
            ("Master", "Master Ingénierie et Management Industriel"),
            ("Master", "Master Mathématiques et Sciences des Données"),
            ("Master", "Mathématiques et Technologies Emergentes"),
            ("Master", "Prospection et Valorisation des Ressources Minérales"),
            ("Master", "Réseaux et Systèmes Informatiques"),
            ("Master", "Systèmes Intelligents Connectés, Réseaux Avancés et Télécoms"),
            ("Cycle Ingénieur", "Génie Informatique"),
            ("Cycle Ingénieur", "Procédés et Ingénierie Chimique"),
            ("Cycle Ingénieur", "Ingénierie Biomédicale : Instrumentation & Maintenance"),
            ("Cycle Ingénieur", "Ingénierie de Conception et Productique"),
            ("Cycle Ingénieur", "Ingénierie des Systèmes Electriques et Systèmes Embarqués"),
        )
        connection.execute(
            "DELETE FROM majors WHERE academic_level = ? AND name = ?",
            ("Licence", "Sciences Économiques"),
        )
        connection.execute(
            "DELETE FROM majors WHERE academic_level = ? AND name = ?",
            ("Tronc Commun", "Analyse"),
        )
        connection.execute(
            "DELETE FROM majors WHERE academic_level = ? AND name IN (?, ?)",
            ("Master", "Génie Informatique", "Génie Civil"),
        )
        connection.execute(
            "DELETE FROM majors WHERE academic_level = ? AND name = ?",
            ("Cycle Ingénieur", "Génie Civil"),
        )
        connection.executemany(
            "INSERT OR IGNORE INTO majors (academic_level, name) VALUES (?, ?)",
            default_majors,
        )


initialize_db()


def api_error(message, status=400):
    return jsonify({"error": message}), status


def require_admin():
    if session.get("admin_role") != "administrator":
        return False
    student_id = student_session_id()
    admin_email = os.environ.get("MABIBLIO_ADMIN_EMAIL", "").strip().lower()
    if student_id is None or not admin_email:
        return False
    with connect_db() as connection:
        student = connection.execute(
            "SELECT email, email_verified_at, is_blocked FROM students WHERE id = ?",
            (student_id,),
        ).fetchone()
    return bool(
        student
        and student["email_verified_at"]
        and not student["is_blocked"]
        and student["email"].strip().lower() == admin_email
    )


def require_admin_response():
    if not os.environ.get("MABIBLIO_ADMIN_EMAIL", "").strip():
        return api_error("L’accès administrateur n’est pas configuré. Définissez MABIBLIO_ADMIN_EMAIL avant de démarrer le serveur.", 503)
    if not require_admin():
        return api_error("Connectez-vous avec le compte administrateur vérifié.", 401)
    return None


def require_publisher():
    if require_admin():
        return True
    if session.get("admin_role") != "publisher":
        return False
    student_id = student_session_id()
    if student_id is None:
        return False
    with connect_db() as connection:
        publisher = connection.execute(
            """
            SELECT 1
            FROM official_publishers
            JOIN students ON students.id = official_publishers.student_id
            WHERE official_publishers.student_id = ?
              AND students.email_verified_at IS NOT NULL
              AND students.is_blocked = 0
            """,
            (student_id,),
        ).fetchone()
    return publisher is not None


def require_publisher_response():
    if not require_publisher():
        return api_error("Connectez-vous avec un compte responsable autorisé.", 401)
    return None


def student_session_id():
    student_id = session.get("student_id")
    return student_id if isinstance(student_id, int) else None


def has_student_download_access(student_id):
    now = datetime.now(timezone.utc).isoformat()
    with connect_db() as connection:
        grant = connection.execute(
            """
            SELECT 1 FROM student_access_grants
            WHERE student_id = ? AND starts_at <= ? AND expires_at > ?
            LIMIT 1
            """,
            (student_id, now, now),
        ).fetchone()
    return grant is not None


def is_student_sharing_enabled():
    with connect_db() as connection:
        setting = connection.execute(
            "SELECT value FROM site_settings WHERE key = 'student_sharing_enabled'"
        ).fetchone()
    return setting is None or setting["value"] == "1"


def is_student_download_sharing_required():
    with connect_db() as connection:
        setting = connection.execute(
            "SELECT value FROM site_settings WHERE key = 'student_download_sharing_required'"
        ).fetchone()
    return setting is None or setting["value"] == "1"


def student_account_status(student_id):
    now = datetime.now(timezone.utc).isoformat()
    with connect_db() as connection:
        student = connection.execute(
            "SELECT id,username,email,email_verified_at,is_blocked FROM students WHERE id = ?",
            (student_id,),
        ).fetchone()
        if not student:
            return {"authenticated": False}
        if student["is_blocked"]:
            return {"authenticated": False, "blocked": True}
        approved_count = connection.execute(
            """
            SELECT COUNT(DISTINCT file_sha256) FROM resources
            WHERE owner_id = ? AND status = 'approved' AND visibility = 'public'
              AND access_grant_id IS NULL AND file_sha256 IS NOT NULL
            """,
            (student_id,),
        ).fetchone()[0]
        active_grant = connection.execute(
            """
            SELECT expires_at FROM student_access_grants
            WHERE student_id = ? AND starts_at <= ? AND expires_at > ?
            ORDER BY expires_at DESC LIMIT 1
            """,
            (student_id, now, now),
        ).fetchone()
        next_grant = connection.execute(
            """
            SELECT starts_at,expires_at FROM student_access_grants
            WHERE student_id = ? AND starts_at > ?
            ORDER BY starts_at LIMIT 1
            """,
            (student_id, now),
        ).fetchone()
        sharing_setting = connection.execute(
            "SELECT value FROM site_settings WHERE key = 'student_sharing_enabled'"
        ).fetchone()
        download_sharing_setting = connection.execute(
            "SELECT value FROM site_settings WHERE key = 'student_download_sharing_required'"
        ).fetchone()
    student_download_sharing_required = (
        download_sharing_setting is None or download_sharing_setting["value"] == "1"
    )
    return {
        "authenticated": True,
        "username": student["username"],
        "email": student["email"],
        "studentSharingEnabled": sharing_setting is None or sharing_setting["value"] == "1",
        "studentDownloadSharingRequired": student_download_sharing_required,
        "approvedForNextAccess": approved_count,
        "remainingContributions": max(REQUIRED_STUDENT_CONTRIBUTIONS - approved_count, 0),
        "requiredContributions": REQUIRED_STUDENT_CONTRIBUTIONS,
        "accessDurationHours": int(STUDENT_ACCESS_DURATION.total_seconds() // 3600),
        "canDownloadStudentContributions": (
            active_grant is not None or not student_download_sharing_required
        ),
        "accessUntil": active_grant["expires_at"] if active_grant else None,
        "nextAccessStartsAt": next_grant["starts_at"] if next_grant else None,
    }


def grant_eligible_student_access(connection, student_id):
    created_grants = []
    while True:
        contributions = connection.execute(
            """
            SELECT MIN(id) AS resource_id, file_sha256
            FROM resources
            WHERE owner_id = ? AND status = 'approved' AND visibility = 'public'
              AND access_grant_id IS NULL AND file_sha256 IS NOT NULL
            GROUP BY file_sha256
            ORDER BY MIN(id)
            LIMIT ?
            """,
            (student_id, REQUIRED_STUDENT_CONTRIBUTIONS),
        ).fetchall()
        if len(contributions) < REQUIRED_STUDENT_CONTRIBUTIONS:
            return created_grants
        now = datetime.now(timezone.utc)
        previous_expiry = connection.execute(
            """
            SELECT MAX(expires_at) FROM student_access_grants
            WHERE student_id = ? AND grant_type = 'contribution'
            """,
            (student_id,),
        ).fetchone()[0]
        starts_at = now
        if previous_expiry:
            starts_at = max(starts_at, datetime.fromisoformat(previous_expiry))
        expires_at = starts_at + STUDENT_ACCESS_DURATION
        cursor = connection.execute(
            """
            INSERT INTO student_access_grants (student_id, starts_at, expires_at, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (student_id, starts_at.isoformat(), expires_at.isoformat(), now.isoformat()),
        )
        grant_id = cursor.lastrowid
        connection.executemany(
            "UPDATE resources SET access_grant_id = ? WHERE id = ?",
            ((grant_id, row["resource_id"]) for row in contributions),
        )
        created_grants.append({"startsAt": starts_at.isoformat(), "expiresAt": expires_at.isoformat()})


def grant_submission_access(connection, student_id, resource_id):
    now = datetime.now(timezone.utc)
    expires_at = now + STUDENT_ACCESS_DURATION
    connection.execute(
        """
        INSERT INTO student_access_grants (
            student_id, starts_at, expires_at, created_at, grant_type, source_resource_id
        ) VALUES (?, ?, ?, ?, 'submission', ?)
        """,
        (student_id, now.isoformat(), expires_at.isoformat(), now.isoformat(), resource_id),
    )
    return expires_at.isoformat()


def get_public_base_url():
    configured_url = os.environ.get("MABIBLIO_PUBLIC_URL", "").strip()
    if configured_url:
        return configured_url.rstrip("/")

    try:
        host = request.host.lower()
    except RuntimeError:
        host = ""

    if host.startswith(("127.0.0.1", "localhost", "[::1]", "::1")):
        try:
            return request.host_url.rstrip("/")
        except RuntimeError:
            return "http://127.0.0.1:8000"

    return "https://mabiblio.pythonanywhere.com"


def send_student_verification_email(email, token):
    host = os.environ.get("MABIBLIO_SMTP_HOST", "").strip()
    sender = os.environ.get("MABIBLIO_FROM_EMAIL", "").strip()
    if not host or not sender:
        raise RuntimeError("La vérification par e-mail n’est pas configurée sur le serveur.")
    try:
        port = int(os.environ.get("MABIBLIO_SMTP_PORT", "587"))
        message = EmailMessage()
        message["Subject"] = "Vérifiez votre adresse e-mail — MaBiblio"
        message["From"] = sender
        message["To"] = email
        base_url = get_public_base_url()
        verification_url = f"{base_url}/api/student/verify?token={quote(token)}"
        message.set_content(
            f"Confirmez votre adresse e-mail en ouvrant ce lien (valable 24 heures) :\n{verification_url}\n"
        )
        username = os.environ.get("MABIBLIO_SMTP_USERNAME", "")
        password = os.environ.get("MABIBLIO_SMTP_PASSWORD", "")
        if bool(username) != bool(password):
            raise RuntimeError("Le nom d’utilisateur et le mot de passe SMTP doivent être configurés ensemble.")
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            if os.environ.get("MABIBLIO_SMTP_STARTTLS", "1") != "0":
                smtp.starttls()
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException, ValueError) as error:
        if isinstance(error, smtplib.SMTPResponseException):
            app.logger.error(
                "Student verification email failed (%s, SMTP status %s)",
                type(error).__name__,
                error.smtp_code,
            )
        elif isinstance(error, OSError):
            app.logger.error(
                "Student verification email failed (%s, errno %s)",
                type(error).__name__,
                error.errno,
            )
        else:
            app.logger.error(
                "Student verification email failed (%s)",
                type(error).__name__,
            )
        raise RuntimeError("Impossible d’envoyer l’e-mail de vérification. Vérifiez la configuration SMTP.") from error


def normalize_category(value):
    aliases = {
        "exams": "Exams",
        "exam": "Exams",
        "courses": "Courses",
        "course": "Courses",
        "td & tp": "TD & TP",
        "td/tp": "TD & TP",
        "td": "TD & TP",
        "tp": "TD & TP",
        "others": "Others",
        "other": "Others",
        "autres": "Others",
        "autre": "Others",
    }
    return aliases.get(str(value or "").strip().lower())


def resource_group_key_sql(alias=""):
    prefix = f"{alias}." if alias else ""
    return f"COALESCE({prefix}upload_group_id, {prefix}file_path, 'resource:' || {prefix}id)"


def resource_file_metadata(row):
    file_type = row["file_type"] if "file_type" in row.keys() else "PDF"
    file_mime = row["file_mime"] if "file_mime" in row.keys() else "application/pdf"
    filename = row["file_name"] if "file_name" in row.keys() else ""
    suffix = Path(filename).suffix.lower()

    if suffix == ".png" or str(file_type).upper() == "PNG":
        return "PNG", "image/png"
    if suffix in (".jpg", ".jpeg") or str(file_type).upper() in ("JPG", "JPEG"):
        return "JPG", "image/jpeg"
    if str(file_mime).strip().lower() in ("image/jpeg", "image/jpg", "image/pjpeg"):
        return "JPG", "image/jpeg"
    if str(file_mime).strip().lower() == "image/png":
        return "PNG", "image/png"
    return file_type, file_mime


def render_pdf_page(path, page_number):
    if page_number < 1:
        return None
    page_path = path.with_name(
        f"{path.name}.thumbnail.png"
        if page_number == 1
        else f"{path.name}.page-{page_number}.png"
    )
    if page_path.is_file():
        return page_path

    temporary_path = path.with_name(
        f".{path.name}.{uuid.uuid4().hex}.page.png"
    )
    try:
        document = pdfium.PdfDocument(str(path))
        try:
            if page_number > len(document):
                return None
            page = document[page_number - 1]
            try:
                width, height = page.get_size()
                if width <= 0 or height <= 0:
                    return None
                scale = min(1.5, 1200 / max(width, height))
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    try:
                        image.save(temporary_path, format="PNG", optimize=True)
                    finally:
                        image.close()
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            document.close()
        temporary_path.replace(page_path)
        return page_path
    except pdfium.PdfiumError as error:
        app.logger.warning("PDF thumbnail rendering failed (%s)", type(error).__name__)
        return None
    finally:
        temporary_path.unlink(missing_ok=True)


def render_pdf_thumbnail(path):
    return render_pdf_page(path, 1)


def serialize_resource(row, include_status=False):
    file_type, file_mime = resource_file_metadata(row)
    preview_type = "pdf" if file_type == "PDF" else "image" if file_mime in INLINE_IMAGE_MIMES else "download"
    result = {
        "id": row["id"],
        "title": row["title"],
        "academicLevel": row["academic_level"],
        "major": row["major"],
        "majorNames": (row["major_names"] or row["major"]) if "major_names" in row.keys() else row["major"],
        "submitterName": (
            row["student_username"].strip()
            if "student_username" in row.keys() and row["student_username"]
            else None
        ),
        "category": row["category"],
        "academicYear": row["academic_year"],
        "semester": row["semester"],
        "module": row["module"],
        "documentType": row["document_type"],
        "examType": row["exam_type"],
        "fileType": file_type,
        "previewType": preview_type,
        "pageCount": row["page_count"] if preview_type == "pdf" else None,
        "previewUrl": f"/api/resources/{row['id']}/preview",
        "pagesUrl": f"/api/resources/{row['id']}/pages" if preview_type == "pdf" else None,
        "thumbnailUrl": (
            f"/api/resources/{row['id']}/thumbnail"
            if preview_type == "pdf"
            else f"/api/resources/{row['id']}/preview"
            if preview_type == "image"
            else None
        ),
        "downloadUrl": f"/api/resources/{row['id']}/download",
        "studentDownloadUrl": f"/api/resources/{row['id']}/student-download",
        "viewerCount": row["viewer_count"],
        "downloadCount": row["download_count"],
        "correctionDownloadCount": row["correction_download_count"],
        "visibility": row["visibility"],
        "createdAt": row["created_at"],
        "hasCorrection": bool(row["correction_path"]),
        "correctionPreviewUrl": f"/api/resources/{row['id']}/correction/preview" if row["correction_path"] else None,
        "correctionDownloadUrl": f"/api/resources/{row['id']}/correction/download" if row["correction_path"] else None,
        "studentCorrectionDownloadUrl": f"/api/resources/{row['id']}/student-correction/download" if row["correction_path"] else None,
    }
    if include_status:
        result["status"] = row["status"]
        result["fileName"] = row["file_name"]
        result["submittedBy"] = row["student_email"] if "student_email" in row.keys() else None
    else:
        result["status"] = "approved"
    return result


def get_resource(resource_id, approved_only=True, public_only=True):
    conditions = ["id = ?"]
    if approved_only:
        conditions.append("status = 'approved'")
    if public_only:
        conditions.append("visibility = 'public'")
    with connect_db() as connection:
        row = connection.execute(
            f"SELECT * FROM resources WHERE {' AND '.join(conditions)}",
            (resource_id,),
        ).fetchone()
    return row


def store_upload_data(data, digest, connection=None):
    if connection is None:
        with connect_db() as storage_connection:
            storage_connection.execute("BEGIN IMMEDIATE")
            backfill_matching_file_hashes(storage_connection, len(data))
            existing = storage_connection.execute(
                """
                SELECT file_path FROM resources
                WHERE file_sha256 = ? AND file_path IS NOT NULL
                ORDER BY id
                LIMIT 1
                """,
                (digest,),
            ).fetchone()
            return _write_upload_data(data, digest, existing)

    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    backfill_matching_file_hashes(connection, len(data))
    existing = connection.execute(
        """
        SELECT file_path FROM resources
        WHERE file_sha256 = ? AND file_path IS NOT NULL
        ORDER BY id
        LIMIT 1
        """,
        (digest,),
    ).fetchone()
    return _write_upload_data(data, digest, existing)


def _write_upload_data(data, digest, existing):
    relative_path = existing["file_path"] if existing else f"{digest}.blob"
    if Path(relative_path).name != relative_path:
        raise ValueError("Le chemin de stockage du document est invalide.")
    destination = UPLOAD_DIR / relative_path
    if destination.is_file():
        existing_digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        if existing_digest != digest:
            raise RuntimeError(f"Le fichier de stockage {relative_path} ne correspond pas à son empreinte.")
        return relative_path, False

    created = False
    try:
        with destination.open("xb") as target:
            created = True
            target.write(data)
    except FileExistsError:
        existing_digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        if existing_digest != digest:
            raise RuntimeError(f"Le fichier de stockage {relative_path} ne correspond pas à son empreinte.")
        return relative_path, False
    except Exception:
        if created:
            destination.unlink(missing_ok=True)
        raise
    return relative_path, created


def store_pdf(upload):
    if not upload or not upload.filename:
        raise ValueError("Un document PDF est requis.")
    original_name = secure_filename(upload.filename)
    if not original_name or Path(original_name).suffix.lower() != ".pdf":
        raise ValueError("Seuls les fichiers PDF sont autorisés.")
    data = upload.stream.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Chaque PDF doit faire 20 Mo ou moins.")
    if not data.startswith(b"%PDF-"):
        raise ValueError("Le fichier téléversé n’est pas un PDF valide.")
    digest, page_count = inspect_pdf(data)
    relative_path, newly_created = store_upload_data(data, digest)
    return relative_path, original_name, digest, page_count, newly_created


def store_document(upload, connection=None):
    if not upload or not upload.filename:
        raise ValueError("Sélectionnez au moins un document.")
    original_name = secure_filename(upload.filename)
    suffix = Path(original_name).suffix.lower()
    data = upload.stream.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Chaque document doit faire 20 Mo ou moins.")
    if is_video_upload(upload, original_name, data):
        raise ValueError("Les fichiers vidéo ne sont pas acceptés. Choisissez un document ou une image.")

    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise ValueError("Le fichier téléversé n’est pas un PDF valide.")
        digest, page_count = inspect_pdf(data)
        file_type = "PDF"
        mime_type = "application/pdf"
    elif suffix in (".png", ".jpg", ".jpeg"):
        if suffix == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Le fichier téléversé n’est pas une image PNG valide.")
        if suffix in (".jpg", ".jpeg") and not data.startswith(b"\xff\xd8\xff"):
            raise ValueError("Le fichier téléversé n’est pas une image JPG valide.")
        digest = hashlib.sha256(data).hexdigest()
        page_count = None
        file_type = "PNG" if suffix == ".png" else "JPG"
        mime_type = "image/png" if suffix == ".png" else "image/jpeg"
    else:
        digest = hashlib.sha256(data).hexdigest()
        page_count = None
        file_type = suffix.lstrip(".").upper() or "FILE"
        mime_type = "application/octet-stream"

    relative_path, newly_created = store_upload_data(data, digest, connection)
    return relative_path, original_name, digest, page_count, file_type, mime_type, newly_created


def is_video_upload(upload, filename, data):
    mime_type = str(getattr(upload, "mimetype", "") or "").split(";", 1)[0].strip().lower()
    return (
        Path(filename).suffix.lower() in VIDEO_EXTENSIONS
        or mime_type.startswith("video/")
        or data[4:8] == b"ftyp"
        or (data.startswith(b"RIFF") and data[8:12] == b"AVI ")
        or data.startswith(b"\x1a\x45\xdf\xa3")
        or data.startswith(b"\x00\x00\x01\xba")
    )


def create_camera_pages_pdf(uploads):
    if not uploads:
        raise ValueError("Prenez ou sélectionnez au moins une photo.")
    if len(uploads) > MAX_CAMERA_PAGES:
        raise ValueError(f"Vous pouvez ajouter jusqu’à {MAX_CAMERA_PAGES} photos par document.")

    pages = []
    total_bytes = 0
    try:
        for upload in uploads:
            filename = secure_filename(upload.filename or "")
            if not filename or Path(filename).suffix.lower() not in (".png", ".jpg", ".jpeg"):
                raise ValueError("Les pages photo doivent être au format PNG ou JPG.")
            image_data = upload.stream.read(MAX_UPLOAD_BYTES + 1)
            total_bytes += len(image_data)
            if total_bytes > MAX_UPLOAD_BYTES:
                raise ValueError("Les photos combinées ne doivent pas dépasser 20 Mo.")
            if is_video_upload(upload, filename, image_data):
                raise ValueError("Les fichiers vidéo ne sont pas acceptés.")
            try:
                with Image.open(io.BytesIO(image_data)) as source:
                    if source.format not in ("PNG", "JPEG"):
                        raise ValueError("Les pages photo doivent être au format PNG ou JPG.")
                    if source.width * source.height > MAX_CAMERA_IMAGE_PIXELS:
                        raise ValueError("Chaque photo doit faire 40 mégapixels ou moins.")
                    oriented = ImageOps.exif_transpose(source)
                    oriented.load()
                    if oriented.mode in ("RGBA", "LA") or "transparency" in oriented.info:
                        rgba = oriented.convert("RGBA")
                        page = Image.new("RGB", rgba.size, "white")
                        page.paste(rgba, mask=rgba.getchannel("A"))
                    else:
                        page = oriented.convert("RGB")
                    page.thumbnail((2480, 3508), Image.Resampling.LANCZOS)
                    pages.append(page)
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as image_error:
                raise ValueError("Une des photos n’est pas une image PNG ou JPG valide.") from image_error

        output = io.BytesIO()
        pages[0].save(
            output,
            format="PDF",
            save_all=True,
            append_images=pages[1:],
            resolution=150.0,
        )
        pdf_data = output.getvalue()
        if len(pdf_data) > MAX_UPLOAD_BYTES:
            raise ValueError("Le PDF créé à partir des photos dépasse la limite de 20 Mo.")
        return pdf_data
    finally:
        for page in pages:
            page.close()


def validate_resource_form(form):
    title = form.get("title", "").strip()
    level = form.get("academicLevel", "").strip()
    major_values = form.getlist("majors") if hasattr(form, "getlist") else []
    major = form.get("major", "").strip() or next(iter(major_values), "").strip()
    general_document = form.get("generalDocument", "").strip().lower() in ("1", "true", "on")
    category = normalize_category(form.get("category"))
    year = form.get("academicYear", "").strip()
    semester = form.get("semester", "").strip()
    module = form.get("module", "").strip()
    document_type = form.get("documentType", "").strip()
    exam_type = form.get("examType", "").strip() or None

    if not title and form.get("bulk") == "1":
        title = ""
    elif not title or len(title) > 180:
        raise ValueError("Saisissez un titre de document (180 caractères maximum).")
    if level not in LEVELS:
        raise ValueError("Sélectionnez un niveau académique valide.")
    if general_document:
        if major or module:
            raise ValueError("Un document général ne peut pas être associé à une filière ou un module.")
    else:
        if not major or len(major) > 120:
            raise ValueError("Sélectionnez ou saisissez une filière valide.")
        with connect_db() as connection:
            known_major = connection.execute(
                "SELECT 1 FROM majors WHERE academic_level = ? AND name = ?",
                (level, major),
            ).fetchone()
        if not known_major:
            raise ValueError("Sélectionnez une filière configurée par l’administrateur pour ce niveau.")
    if not category:
        raise ValueError("Sélectionnez Examens, Cours, TD & TP ou Autres.")
    if not re.fullmatch(r"\d{4}[–-]\d{4}", year):
        raise ValueError("Saisissez une année académique telle que 2025–2026.")
    with connect_db() as connection:
        known_year = connection.execute(
            "SELECT 1 FROM academic_years WHERE year = ? AND active = 1",
            (year.replace("-", "–"),),
        ).fetchone()
    if not known_year:
        raise ValueError("Sélectionnez une année académique configurée par l’administrateur.")
    if semester not in SEMESTERS:
        raise ValueError("Sélectionnez un semestre valide.")
    if not general_document and (not module or len(module) > 120):
        raise ValueError("Sélectionnez ou saisissez un module (120 caractères maximum).")
    if document_type not in DOCUMENT_TYPES[category]:
        raise ValueError("Sélectionnez un type de document valide pour la catégorie choisie.")
    if category == "Exams" and exam_type not in EXAM_TYPES:
        raise ValueError("Sélectionnez Session normale ou Rattrapage pour un examen.")
    if category != "Exams":
        exam_type = None

    return {
        "title": title,
        "academic_level": level,
        "major": major,
        "general_document": general_document,
        "category": category,
        "academic_year": year.replace("-", "–"),
        "semester": semester,
        "module": module,
        "document_type": document_type,
        "exam_type": exam_type,
    }


@app.get("/")
def home():
    return send_from_directory(ROOT, "index.html")


@app.get("/<path:page>")
def public_page(page):
    if page not in ALLOWED_PAGES:
        abort(404)
    return send_from_directory(ROOT, page)


@app.after_request
def record_site_visitor(response):
    is_visitor_page = (
        request.method == "GET"
        and (
            request.endpoint == "home"
            or (
                request.endpoint == "public_page"
                and request.view_args
                and request.view_args.get("page") in {"index.html", "resource.html", "library.html"}
            )
        )
        and response.status_code == 200
    )
    if not is_visitor_page:
        return response

    visitor_id = request.cookies.get(VISITOR_COOKIE_NAME, "")
    if not re.fullmatch(r"[a-f0-9]{32}", visitor_id):
        visitor_id = uuid.uuid4().hex
        response.set_cookie(
            VISITOR_COOKIE_NAME,
            visitor_id,
            max_age=VISITOR_COOKIE_MAX_AGE,
            httponly=True,
            secure=app.config["SESSION_COOKIE_SECURE"],
            samesite="Lax",
        )

    visitor_hash = hashlib.sha256(visitor_id.encode("ascii")).hexdigest()
    today = datetime.now(timezone.utc).date()
    with connect_db() as connection:
        connection.execute(
            "DELETE FROM site_visitors WHERE visit_date < ?",
            ((today - timedelta(days=180)).isoformat(),),
        )
        connection.execute(
            "INSERT OR IGNORE INTO site_visitors (visitor_hash, visit_date) VALUES (?, ?)",
            (visitor_hash, today.isoformat()),
        )
    return response


@app.get("/api/levels")
def get_levels():
    return jsonify({"levels": list(LEVELS)})


@app.get("/api/majors")
def get_majors():
    level = request.args.get("level", "").strip()
    if level and level not in LEVELS:
        return api_error("Niveau académique inconnu.")
    with connect_db() as connection:
        if level:
            rows = connection.execute(
                "SELECT academic_level, name FROM majors WHERE academic_level = ? ORDER BY name COLLATE NOCASE",
                (level,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT academic_level, name FROM majors ORDER BY academic_level, name COLLATE NOCASE"
            ).fetchall()
    return jsonify({"majors": [{"academicLevel": row["academic_level"], "name": row["name"]} for row in rows]})


@app.get("/api/academic-years")
def get_academic_years():
    with connect_db() as connection:
        rows = connection.execute("SELECT year FROM academic_years WHERE active = 1 ORDER BY year DESC").fetchall()
    return jsonify({"academicYears": [row["year"] for row in rows]})


@app.post("/api/student/register")
def register_student():
    values = request.get_json(silent=True) or request.form
    username = str(values.get("username", "")).strip()
    email = str(values.get("email", "")).strip().lower()
    password = str(values.get("password", ""))
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,32}", username):
        return api_error("Le nom d’utilisateur doit contenir 3 à 32 lettres, chiffres, points, tirets ou soulignés.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
        return api_error("Saisissez une adresse e-mail valide, personnelle ou institutionnelle.")
    if len(password) < 12 or len(password) > 128:
        return api_error("Le mot de passe doit contenir entre 12 et 128 caractères.")
    if not os.environ.get("MABIBLIO_SMTP_HOST") or not os.environ.get("MABIBLIO_FROM_EMAIL"):
        return api_error("La vérification par e-mail n’est pas encore configurée sur le serveur.", 503)

    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    try:
        with connect_db() as connection:
            username_owner = connection.execute(
                "SELECT 1 FROM students WHERE username = ? COLLATE NOCASE AND email != ? LIMIT 1",
                (username, email),
            ).fetchone()
            if username_owner:
                return api_error("Ce nom d’utilisateur est déjà utilisé.", 409)
            student = connection.execute(
                "SELECT id,email_verified_at FROM students WHERE email = ?",
                (email,),
            ).fetchone()
            if student and student["email_verified_at"]:
                return api_error("Un compte existe déjà pour cette adresse e-mail.", 409)
            if student:
                connection.execute(
                    """
                    UPDATE students
                    SET username = ?, password_hash = ?, verification_token_hash = ?,
                        verification_expires_at = ?
                    WHERE id = ?
                    """,
                    (
                        username,
                        generate_password_hash(password),
                        token_hash,
                        (now + EMAIL_VERIFICATION_DURATION).isoformat(),
                        student["id"],
                    ),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO students (
                        username, email, password_hash, verification_token_hash,
                        verification_expires_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        username,
                        email,
                        generate_password_hash(password),
                        token_hash,
                        (now + EMAIL_VERIFICATION_DURATION).isoformat(),
                        now.isoformat(),
                    ),
                )
    except sqlite3.IntegrityError:
        return api_error("Ce nom d’utilisateur ou cette adresse e-mail est déjà utilisé.", 409)
    try:
        send_student_verification_email(email, token)
    except RuntimeError as error:
        return api_error(str(error), 503)
    return jsonify({"message": "Un lien de vérification a été envoyé par e-mail."}), 202


@app.get("/api/student/verify")
def verify_student_email():
    token = request.args.get("token", "")
    if not token:
        return redirect("/?emailVerified=0#upload")
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with connect_db() as connection:
        result = connection.execute(
            """
            UPDATE students
            SET email_verified_at = ?, verification_token_hash = NULL, verification_expires_at = NULL
            WHERE verification_token_hash = ? AND verification_expires_at > ? AND email_verified_at IS NULL
            """,
            (now, token_hash, now),
        )
    return redirect("/?emailVerified=1#upload" if result.rowcount == 1 else "/?emailVerified=0#upload")


def send_student_password_reset_email(email, token):
    host = os.environ.get("MABIBLIO_SMTP_HOST", "").strip()
    sender = os.environ.get("MABIBLIO_FROM_EMAIL", "").strip()
    if not host or not sender:
        raise RuntimeError("La réinitialisation du mot de passe n’est pas configurée sur le serveur.")
    try:
        port = int(os.environ.get("MABIBLIO_SMTP_PORT", "587"))
        message = EmailMessage()
        message["Subject"] = "Réinitialisez votre mot de passe — MaBiblio"
        message["From"] = sender
        message["To"] = email
        base_url = get_public_base_url()
        reset_url = f"{base_url}/api/student/password/reset?token={quote(token)}"
        message.set_content(
            f"Vous pouvez choisir un nouveau mot de passe en ouvrant ce lien (valable 1 heure) :\n"
            f"{reset_url}\n\nSi vous n’avez pas demandé cette modification, ignorez cet e-mail.\n"
        )
        username = os.environ.get("MABIBLIO_SMTP_USERNAME", "")
        password = os.environ.get("MABIBLIO_SMTP_PASSWORD", "")
        if bool(username) != bool(password):
            raise RuntimeError("Le nom d’utilisateur et le mot de passe SMTP doivent être configurés ensemble.")
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            if os.environ.get("MABIBLIO_SMTP_STARTTLS", "1") != "0":
                smtp.starttls()
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException, ValueError) as error:
        app.logger.error("Student password reset email failed (%s)", type(error).__name__)
        raise RuntimeError("Impossible d’envoyer l’e-mail de réinitialisation. Réessayez plus tard.") from error


@app.post("/api/student/password/forgot")
def forgot_student_password():
    values = request.get_json(silent=True) or request.form
    identifier = str(values.get("identifier") or values.get("email") or "").strip()
    generic_message = "Si un compte vérifié correspond, un lien de réinitialisation a été envoyé par e-mail."
    if not identifier:
        return api_error("Saisissez votre adresse e-mail ou votre nom d’utilisateur.")
    normalized_identifier = identifier.lower()
    with connect_db() as connection:
        student = connection.execute(
            """
            SELECT id,email,email_verified_at FROM students
            WHERE (email = ? OR username = ? COLLATE NOCASE) AND email_verified_at IS NOT NULL
            """,
            (normalized_identifier, identifier),
        ).fetchone()
    if student:
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = (datetime.now(timezone.utc) + PASSWORD_RESET_DURATION).isoformat()
        with connect_db() as connection:
            connection.execute(
                """
                UPDATE students
                SET password_reset_token_hash = ?, password_reset_expires_at = ?
                WHERE id = ?
                """,
                (token_hash, expires_at, student["id"]),
            )
        try:
            send_student_password_reset_email(student["email"], token)
        except RuntimeError:
            app.logger.error("Password reset email delivery failed for student ID %s", student["id"])
    return jsonify({"message": generic_message}), 202


@app.get("/api/student/password/reset")
def password_reset_link():
    token = request.args.get("token", "")
    if not token:
        return redirect("/?passwordReset=0#upload")
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with connect_db() as connection:
        student = connection.execute(
            """
            SELECT id FROM students
            WHERE password_reset_token_hash = ? AND password_reset_expires_at > ?
            """,
            (token_hash, now),
        ).fetchone()
    if student:
        return redirect(f"/?passwordReset=1&token={quote(token, safe='')}#upload")
    return redirect("/?passwordReset=0#upload")


@app.post("/api/student/password/reset")
def reset_student_password():
    values = request.get_json(silent=True) or request.form
    token = str(values.get("token", ""))
    password = str(values.get("password", ""))
    if len(password) < 12 or len(password) > 128:
        return api_error("Le mot de passe doit contenir entre 12 et 128 caractères.")
    if not token:
        return api_error("Le lien de réinitialisation est invalide ou expiré.", 400)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with connect_db() as connection:
        result = connection.execute(
            """
            UPDATE students
            SET password_hash = ?, password_reset_token_hash = NULL, password_reset_expires_at = NULL
            WHERE password_reset_token_hash = ? AND password_reset_expires_at > ?
            """,
            (generate_password_hash(password), token_hash, now),
        )
    if result.rowcount != 1:
        return api_error("Le lien de réinitialisation est invalide ou expiré.", 400)
    return jsonify({"message": "Votre mot de passe a été réinitialisé. Vous pouvez maintenant vous connecter."})


@app.get("/api/student/account")
def get_student_account():
    student_id = student_session_id()
    if student_id is None:
        return jsonify({
            "authenticated": False,
            "studentDownloadSharingRequired": is_student_download_sharing_required(),
        })
    status = student_account_status(student_id)
    if not status["authenticated"]:
        session.pop("student_id", None)
    return jsonify(status)


@app.post("/api/student/session")
def create_student_session():
    values = request.get_json(silent=True) or request.form
    identifier = str(values.get("identifier") or values.get("email") or values.get("username") or "").strip()
    normalized_identifier = identifier.lower()
    password = str(values.get("password", ""))
    with connect_db() as connection:
        student = connection.execute(
            """
            SELECT id,email,password_hash,email_verified_at,is_blocked FROM students
            WHERE email = ? OR username = ? COLLATE NOCASE
            """,
            (normalized_identifier, identifier),
        ).fetchone()
    if not student or not check_password_hash(student["password_hash"], password):
        return api_error("Adresse e-mail ou mot de passe incorrect.", 401)
    if student["is_blocked"]:
        return api_error("Ce compte a été bloqué par l’administration.", 403)
    if not student["email_verified_at"]:
        return api_error("Vérifiez votre adresse e-mail avant de vous connecter.", 403)
    session.clear()
    session.permanent = True
    session["student_id"] = student["id"]
    admin_email = os.environ.get("MABIBLIO_ADMIN_EMAIL", "").strip().lower()
    if admin_email and student["email"].strip().lower() == admin_email:
        session["admin_role"] = "administrator"
    else:
        with connect_db() as connection:
            publisher = connection.execute(
                "SELECT 1 FROM official_publishers WHERE student_id = ?",
                (student["id"],),
            ).fetchone()
        if publisher:
            session["admin_role"] = "publisher"
    with connect_db() as connection:
        record_student_activity(connection, student["id"], "sign_in")
    return jsonify(student_account_status(student["id"]))


@app.delete("/api/student/session")
def destroy_student_session():
    student_id = student_session_id()
    if student_id is not None:
        with connect_db() as connection:
            record_student_activity(connection, student_id, "sign_out")
            connection.execute(
                "UPDATE students SET last_activity_ping_at = NULL WHERE id = ?",
                (student_id,),
            )
    session.clear()
    return jsonify({"authenticated": False})


@app.get("/api/student/resources")
def list_owned_resources():
    student_id = student_session_id()
    if student_id is None:
        return api_error("Connectez-vous pour consulter vos documents.", 401)
    if not student_account_status(student_id)["authenticated"]:
        session.pop("student_id", None)
        return api_error("La session étudiant est invalide. Connectez-vous de nouveau.", 401)

    with connect_db() as connection:
        rows = connection.execute(
            f"""
            SELECT MIN(id) AS id, title, academic_level, major, category, academic_year,
                   semester, module, document_type, exam_type, file_path, file_name,
                   correction_path, correction_name, status, visibility, viewer_count,
                   download_count, correction_download_count, owner_id, access_grant_id,
                   file_sha256, file_name_normalized, page_count, file_size, upload_group_id,
                   created_at, file_type, file_mime,
                   REPLACE(GROUP_CONCAT(DISTINCT NULLIF(major, '')), ',', ', ') AS major_names
            FROM resources
            WHERE owner_id = ?
            GROUP BY {resource_group_key_sql()}
            ORDER BY created_at DESC, id DESC
            """,
            (student_id,),
        ).fetchall()

    resources = []
    for row in rows:
        resource = serialize_resource(row, include_status=True)
        resource["previewUrl"] = f"/api/student/resources/{row['id']}/preview"
        resource["pagesUrl"] = (
            f"/api/student/resources/{row['id']}/pages"
            if resource["previewType"] == "pdf"
            else None
        )
        resource["thumbnailUrl"] = (
            f"/api/student/resources/{row['id']}/thumbnail"
            if resource["previewType"] == "pdf"
            else resource["previewUrl"]
            if resource["previewType"] == "image"
            else None
        )
        resource["downloadUrl"] = f"/api/student/resources/{row['id']}/download"
        resource["correctionPreviewUrl"] = (
            f"/api/student/resources/{row['id']}/correction/preview"
            if row["correction_path"] else None
        )
        resource["correctionDownloadUrl"] = (
            f"/api/student/resources/{row['id']}/correction/download"
            if row["correction_path"] else None
        )
        resources.append(resource)
    return jsonify({"resources": resources})


@app.put("/api/student/resources/<int:resource_id>/visibility")
def update_owned_resource_visibility(resource_id):
    student_id = student_session_id()
    if student_id is None:
        return api_error("Connectez-vous pour modifier le partage de vos documents.", 401)
    if not student_account_status(student_id)["authenticated"]:
        session.pop("student_id", None)
        return api_error("La session étudiant est invalide. Connectez-vous de nouveau.", 401)

    visibility = (request.get_json(silent=True) or {}).get("visibility")
    if visibility not in ("public", "private"):
        return api_error("La visibilité doit être public ou private.")

    with connect_db() as connection:
        sharing_setting = connection.execute(
            "SELECT value FROM site_settings WHERE key = 'student_sharing_enabled'"
        ).fetchone()
        if visibility == "public" and sharing_setting and sharing_setting["value"] != "1":
            return api_error("Le partage de documents étudiants est temporairement désactivé par l’administration.", 403)
        resource = connection.execute(
            """
            SELECT owner_id, status, upload_group_id
            FROM resources WHERE id = ?
            """,
            (resource_id,),
        ).fetchone()
        if not resource or resource["owner_id"] != student_id:
            return api_error("Ressource introuvable.", 404)
        if resource["status"] != "approved":
            return api_error("Seuls les documents approuvés peuvent être partagés ou retirés du partage.", 409)
        connection.execute(
            "UPDATE resources SET visibility = ? WHERE upload_group_id = ? AND owner_id = ?",
            (visibility, resource["upload_group_id"], student_id),
        )
    return jsonify({"id": resource_id, "visibility": visibility})


@app.get("/api/filters")
def get_filters():
    level = request.args.get("academicLevel", "")
    major = request.args.get("major", "")
    category = normalize_category(request.args.get("category")) if request.args.get("category") else ""
    if request.args.get("category") and not category:
        return api_error("Catégorie de ressource inconnue.")
    clauses = ["status = 'approved'", "visibility = 'public'"]
    parameters = []
    for column, value in (
        ("academic_level", level),
        ("major", major),
        ("category", category),
        ("academic_year", request.args.get("academicYear", "")),
        ("semester", request.args.get("semester", "")),
        ("module", request.args.get("module", "")),
        ("document_type", request.args.get("documentType", "")),
        ("exam_type", request.args.get("examType", "")),
    ):
        if value:
            clauses.append(f"{column} = ?")
            parameters.append(value)
    where = " AND ".join(clauses)
    with connect_db() as connection:
        rows = connection.execute(
            f"SELECT DISTINCT academic_year, semester, module, document_type, exam_type FROM resources WHERE {where}",
            parameters,
        ).fetchall()
    return jsonify({
        "academicYears": sorted({row["academic_year"] for row in rows}, reverse=True),
        "semesters": sorted({row["semester"] for row in rows}),
        "modules": sorted({row["module"] for row in rows}, key=str.casefold),
        "documentTypes": sorted({row["document_type"] for row in rows}, key=str.casefold),
        "examTypes": sorted({row["exam_type"] for row in rows if row["exam_type"]}, key=str.casefold),
    })


@app.get("/api/resources")
def list_resources():
    category = request.args.get("category", "")
    normalized = normalize_category(category) if category else ""
    if category and not normalized:
        return api_error("Catégorie de ressource inconnue.")
    filters = (
        ("academic_level", "academicLevel"),
        ("major", "major"),
        ("academic_year", "academicYear"),
        ("semester", "semester"),
        ("module", "module"),
        ("document_type", "documentType"),
        ("exam_type", "examType"),
    )
    clauses = ["status = 'approved'", "visibility = 'public'"]
    parameters = []
    student_contributions_feed = request.args.get("studentContributions", "").strip().lower() in ("1", "true")
    if normalized:
        clauses.append("category = ?")
        parameters.append(normalized)
    for column, key in filters:
        value = request.args.get(key, "").strip()
        if value:
            clauses.append(f"{column} = ?")
            parameters.append(value)
    search = request.args.get("search", "").strip()
    if search:
        clauses.append("(title LIKE ? OR module LIKE ? OR major LIKE ?)")
        search_pattern = f"%{search[:100]}%"
        parameters.extend((search_pattern, search_pattern, search_pattern))

    try:
        limit = min(max(int(request.args.get("limit", "8")), 1), 100)
        offset = max(int(request.args.get("offset", "0")), 0)
    except ValueError:
        return api_error("La limite et le décalage doivent être des nombres entiers.")

    where = " AND ".join(clauses)
    document_key = resource_group_key_sql()
    prioritize_exams = (
        student_contributions_feed
        and request.args.get("prioritizeExams", "").strip().lower() in ("1", "true")
    )
    if prioritize_exams:
        order_by = (
            "CASE WHEN resources.category = 'Exams' OR resources.document_type = 'Exam' "
            "THEN 0 ELSE 1 END, resources.created_at DESC, resources.id DESC"
        )
    elif student_contributions_feed:
        order_by = (
            "resources.download_count DESC, resources.viewer_count DESC, "
            "resources.created_at DESC, resources.id DESC"
        )
    else:
        order_by = "resources.created_at DESC, resources.id DESC"
    with connect_db() as connection:
        total = connection.execute(
            f"SELECT COUNT(DISTINCT {document_key}) FROM resources WHERE {where}",
            parameters,
        ).fetchone()[0]
        rows = connection.execute(
            f"""
            WITH filtered AS (
                SELECT id, major, {document_key} AS document_key
                FROM resources
                WHERE {where}
            ),
            grouped AS (
                SELECT MIN(id) AS id, REPLACE(GROUP_CONCAT(DISTINCT major), ',', ', ') AS major_names
                FROM filtered
                GROUP BY document_key
            )
            SELECT resources.*, grouped.major_names,
                (SELECT username FROM students WHERE students.id = resources.owner_id) AS student_username
            FROM grouped
            JOIN resources ON resources.id = grouped.id
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            (*parameters, limit, offset),
        ).fetchall()
    student_id = student_session_id()
    student_signed_in = student_id is not None and student_account_status(student_id)["authenticated"]
    if student_id is not None and not student_signed_in:
        session.pop("student_id", None)
    can_download_student_resources = False
    if not is_student_download_sharing_required():
        can_download_student_resources = True
    if student_id is not None and student_signed_in:
        can_download_student_resources = (
            can_download_student_resources or has_student_download_access(student_id)
        )
    resources = []
    for row in rows:
        resource = serialize_resource(row)
        resource["studentContribution"] = row["owner_id"] is not None
        resource["downloadLocked"] = (
            (student_contributions_feed or row["owner_id"] is not None)
            and not can_download_student_resources
        )
        resource["requiresSignIn"] = not student_signed_in
        resources.append(resource)
    return jsonify({"resources": resources, "total": total, "limit": limit, "offset": offset})


@app.post("/api/resources")
def upload_resource():
    stored_paths = []
    try:
        student_id = student_session_id()
        if student_id is None:
            return api_error("Connectez-vous avec un compte étudiant vérifié pour proposer un document.", 401)
        if not student_account_status(student_id)["authenticated"]:
            session.pop("student_id", None)
            return api_error("La session étudiant est invalide. Connectez-vous de nouveau.", 401)
        if not is_student_sharing_enabled():
            return api_error("Le partage de documents étudiants est temporairement désactivé par l’administration.", 403)
        selected_majors = list(dict.fromkeys(
            major.strip()
            for major in request.form.getlist("majors")
            if major.strip()
        ))
        general_document = request.form.get("generalDocument", "").strip().lower() in ("1", "true", "on")
        if general_document and selected_majors:
            return api_error("Retirez les filières sélectionnées pour envoyer un document général.")
        if not selected_majors:
            major = request.form.get("major", "").strip()
            selected_majors = [major] if major else []
        if not selected_majors and not general_document:
            return api_error("Sélectionnez au moins une filière.")

        correction_file = request.files.get("correction")
        camera_pages = [
            upload for upload in request.files.getlist("cameraPages")
            if upload.filename
        ]
        uploads = [
            upload for upload in request.files.getlist("files")
            if upload.filename
        ]
        if not uploads:
            single_file = request.files.get("file")
            uploads = [single_file] if single_file and single_file.filename else []
        if camera_pages and uploads:
            return api_error("Choisissez soit des fichiers, soit des photos prises avec l’appareil.")
        if camera_pages:
            camera_pdf = create_camera_pages_pdf(camera_pages)
            uploads = [FileStorage(
                stream=io.BytesIO(camera_pdf),
                filename="camera-pages.pdf",
                content_type="application/pdf",
            )]
        if not uploads:
            return api_error("Sélectionnez au moins un document.")
        correction_uploads = {}
        if len(uploads) > 1:
            if correction_file and correction_file.filename:
                return api_error("En envoi groupé, ajoutez une correction séparée pour chaque examen concerné.")
            for index in range(len(uploads)):
                indexed_corrections = [
                    item for item in request.files.getlist(f"correction_{index}")
                    if item.filename
                ]
                if len(indexed_corrections) > 1:
                    return api_error("Une seule correction PDF peut être ajoutée par examen.")
                if indexed_corrections:
                    correction_uploads[index] = indexed_corrections[0]
        elif correction_file and correction_file.filename:
            correction_uploads[0] = correction_file

        form = request.form.copy()
        form["major"] = selected_majors[0] if selected_majors else ""
        if len(uploads) > 1:
            form["bulk"] = "1"
            form["title"] = ""
        values = validate_resource_form(form)
        if correction_uploads and values["category"] != "Exams":
            return api_error("Une correction PDF supplémentaire n’est acceptée que pour les examens.")
        resource_majors = [""] if general_document else selected_majors

        correction_details = {}
        for index, correction_upload in correction_uploads.items():
            correction_path, correction_name, _, _, correction_created = store_pdf(correction_upload)
            if correction_created:
                stored_paths.append(correction_path)
            correction_size = (UPLOAD_DIR / correction_path).stat().st_size
            correction_details[index] = (correction_path, correction_name, correction_size)

        created_at = datetime.now(timezone.utc).isoformat()
        resource_ids = []
        page_counts = []
        access_until_values = []
        try:
            with connect_db() as connection:
                connection.execute("BEGIN IMMEDIATE")
                for major in selected_majors:
                    known_major = connection.execute(
                        "SELECT 1 FROM majors WHERE academic_level = ? AND name = ?",
                        (values["academic_level"], major),
                    ).fetchone()
                    if not known_major:
                        raise ValueError("Sélectionnez uniquement des filières configurées pour ce niveau.")
                if selected_majors:
                    placeholders = ",".join("?" for _ in selected_majors)
                    existing_modules = {
                        row["module"]
                        for row in connection.execute(
                            f"""
                            SELECT DISTINCT module FROM resources
                            WHERE status = 'approved' AND academic_level = ?
                              AND major IN ({placeholders})
                            """,
                            (values["academic_level"], *selected_majors),
                        ).fetchall()
                    }
                    if existing_modules and values["module"] not in existing_modules:
                        raise ValueError("Choisissez un module existant dans les filières sélectionnées.")
                total_upload_bytes = 0
                for upload in uploads:
                    upload_index = len(page_counts)
                    correction_path, correction_name, correction_size = correction_details.get(
                        upload_index,
                        (None, None, 0),
                    )
                    (
                        file_path, file_name, file_sha256, page_count, file_type, file_mime,
                        file_created,
                    ) = store_document(upload, connection)
                    if file_created:
                        stored_paths.append(file_path)
                    file_size = (UPLOAD_DIR / file_path).stat().st_size
                    total_upload_bytes += file_size + correction_size
                    if total_upload_bytes > MAX_BATCH_UPLOAD_BYTES:
                        raise ValueError("La taille totale des fichiers ne doit pas dépasser 40 Mo.")

                    file_title = values["title"] or Path(file_name).stem[:180]
                    upload_group_id = uuid.uuid4().hex
                    file_resource_ids = []
                    for major in resource_majors:
                        cursor = connection.execute(
                            """
                            INSERT INTO resources (
                                title, academic_level, major, category, academic_year, semester,
                                module, document_type, exam_type, file_path, file_name,
                                correction_path, correction_name, owner_id, file_sha256,
                                file_name_normalized, page_count, file_size, file_type, file_mime,
                                upload_group_id, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                file_title, values["academic_level"], major, values["category"],
                                values["academic_year"], values["semester"], values["module"],
                                values["document_type"], values["exam_type"], file_path, file_name,
                                correction_path, correction_name, student_id, file_sha256,
                                normalized_filename(file_name), page_count, file_size, file_type, file_mime,
                                upload_group_id, created_at,
                            ),
                        )
                        file_resource_ids.append(cursor.lastrowid)
                    resource_ids.extend(file_resource_ids)
                    access_until_values.append(
                        grant_submission_access(connection, student_id, file_resource_ids[0])
                    )
                    page_counts.append(page_count)
        except Exception:
            for relative_path in stored_paths:
                unlink_upload_if_unreferenced(relative_path)
            raise

        document_count = len(uploads)
        access_until = max(access_until_values)
        document_label = "document" if document_count == 1 else "documents"
        received_label = "reçu" if document_count == 1 else "reçus"
        if general_document:
            placement_message = "sans filière ni module."
        else:
            placement_message = f"dans {len(selected_majors)} filière(s)."
        return jsonify({
            "message": (
                f"{document_count} {document_label} {received_label} {placement_message} "
                "Votre accès aux téléchargements est activé pendant 72 heures. "
                "Les documents restent privés jusqu’à leur approbation par l’administrateur."
            ),
            "status": "pending",
            "id": resource_ids[0],
            "resourceIds": resource_ids,
            "count": document_count,
            "placementCount": len(resource_ids),
            "majorCount": len(selected_majors),
            "pageCount": page_counts[0] if document_count == 1 else None,
            "pageCounts": page_counts,
            "accessUntil": access_until,
        }), 201
    except ValueError as error:
        for relative_path in stored_paths:
            unlink_upload_if_unreferenced(relative_path)
        return api_error(str(error))


@app.get("/api/resources/<int:resource_id>")
def resource_details(resource_id):
    resource_key = resource_group_key_sql("resources")
    related_resource_key = resource_group_key_sql("related")
    with connect_db() as connection:
        row = connection.execute(
            f"""
            SELECT resources.*
            FROM resources
            WHERE resources.id = ? AND resources.status = 'approved'
              AND resources.visibility = 'public'
            """,
            (resource_id,),
        ).fetchone()
        if not row:
            return api_error("Ressource introuvable.", 404)
        connection.execute(
            "UPDATE resources SET viewer_count = viewer_count + 1 WHERE upload_group_id = ?",
            (row["upload_group_id"],),
        )
        row = connection.execute(
            f"""
            SELECT resources.*,
                (SELECT username FROM students WHERE students.id = resources.owner_id) AS student_username,
                (
                    SELECT REPLACE(GROUP_CONCAT(DISTINCT related.major), ',', ', ')
                    FROM resources AS related
                    WHERE related.status = 'approved'
                      AND related.visibility = 'public'
                      AND {related_resource_key} = {resource_key}
                ) AS major_names
            FROM resources
            WHERE resources.id = ?
            """,
            (resource_id,),
        ).fetchone()
    resource = serialize_resource(row)
    student_id = student_session_id()
    student_signed_in = student_id is not None and student_account_status(student_id)["authenticated"]
    if student_id is not None and not student_signed_in:
        session.pop("student_id", None)
    can_download = False
    if not is_student_download_sharing_required():
        can_download = True
    if student_id is not None and student_signed_in:
        can_download = can_download or has_student_download_access(student_id)
    resource["studentContribution"] = row["owner_id"] is not None
    student_contributions_feed = request.args.get("studentContributions", "").strip().lower() in ("1", "true")
    resource["downloadLocked"] = (
        (student_contributions_feed or row["owner_id"] is not None)
        and not can_download
    )
    resource["requiresSignIn"] = not student_signed_in
    return jsonify({"resource": resource})


def send_resource_file(
    resource_id,
    field,
    filename_field,
    as_attachment,
    require_student_access=False,
    owner_only=False,
    as_thumbnail=False,
    as_pdf_page=None,
):
    row = get_resource(
        resource_id,
        approved_only=not owner_only,
        public_only=not owner_only,
    )
    if not row:
        abort(404)
    student_id = student_session_id()
    student_signed_in = student_id is not None and student_account_status(student_id)["authenticated"]
    if student_id is not None and not student_signed_in:
        session.pop("student_id", None)
    if owner_only:
        if not student_signed_in:
            return api_error("Connectez-vous avec le compte étudiant propriétaire du document.", 401)
        if row["owner_id"] != student_id:
            abort(404)
    if as_attachment and not student_signed_in:
        return api_error("Connectez-vous avec un compte étudiant vérifié pour télécharger un document.", 401)
    if (
        not owner_only
        and as_attachment
        and is_student_download_sharing_required()
        and (
            row["owner_id"] is not None or require_student_access
        )
    ):
        if student_id is None or not student_signed_in:
            return api_error("Connectez-vous pour accéder aux documents partagés par les étudiants.", 401)
        if not has_student_download_access(student_id):
            return api_error(
                "Partagez un document pour accéder à tous les téléchargements étudiants pendant 3 jours.",
                403,
            )
    relative_path = row[field]
    if not relative_path:
        abort(404)
    path = UPLOAD_DIR / relative_path
    if not path.is_file():
        abort(404)
    if as_thumbnail or as_pdf_page is not None:
        file_type, _ = resource_file_metadata(row)
        if field != "file_path" or file_type != "PDF":
            abort(404)
        if as_pdf_page is not None and row["page_count"] and as_pdf_page > row["page_count"]:
            abort(404)
        page_path = (
            render_pdf_page(path, as_pdf_page)
            if as_pdf_page is not None
            else render_pdf_thumbnail(path)
        )
        if page_path is None:
            return api_error("L’aperçu de cette page PDF est indisponible.", 422)
        response = send_file(
            page_path,
            mimetype="image/png",
            as_attachment=False,
            conditional=True,
        )
        response.headers["Cache-Control"] = "private, max-age=3600"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    if as_attachment:
        with connect_db() as connection:
            count_column = "correction_download_count" if field == "correction_path" else "download_count"
            if row["status"] == "approved" and row["visibility"] == "public":
                connection.execute(
                    f"UPDATE resources SET {count_column} = {count_column} + 1 WHERE upload_group_id = ? AND status = 'approved' AND visibility = 'public'",
                    (row["upload_group_id"],),
                )
            record_student_activity(
                connection,
                student_id,
                "correction_download" if field == "correction_path" else "download",
                row["title"],
            )
    file_type, file_mime = resource_file_metadata(row)
    mime_type = file_mime if field == "file_path" else "application/pdf"
    previewable = field == "correction_path" or file_type == "PDF" or mime_type in INLINE_IMAGE_MIMES
    response = send_file(
        path,
        mimetype=mime_type if previewable else "application/octet-stream",
        as_attachment=as_attachment or not previewable,
        download_name=row[filename_field],
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/api/resources/<int:resource_id>/preview")
def preview_resource(resource_id):
    return send_resource_file(resource_id, "file_path", "file_name", False)


@app.get("/api/resources/<int:resource_id>/thumbnail")
def thumbnail_resource(resource_id):
    return send_resource_file(
        resource_id, "file_path", "file_name", False, as_thumbnail=True
    )


@app.get("/api/resources/<int:resource_id>/pages/<int:page_number>")
def preview_resource_pdf_page(resource_id, page_number):
    return send_resource_file(
        resource_id, "file_path", "file_name", False, as_pdf_page=page_number
    )


@app.get("/api/resources/<int:resource_id>/download")
def download_resource(resource_id):
    return send_resource_file(resource_id, "file_path", "file_name", True)


@app.get("/api/resources/<int:resource_id>/student-download")
def download_student_feed_resource(resource_id):
    return send_resource_file(
        resource_id, "file_path", "file_name", True, require_student_access=True
    )


@app.get("/api/resources/<int:resource_id>/correction/preview")
def preview_correction(resource_id):
    return send_resource_file(resource_id, "correction_path", "correction_name", False)


@app.get("/api/resources/<int:resource_id>/correction/download")
def download_correction(resource_id):
    return send_resource_file(resource_id, "correction_path", "correction_name", True)


@app.get("/api/resources/<int:resource_id>/student-correction/download")
def download_student_feed_correction(resource_id):
    return send_resource_file(
        resource_id, "correction_path", "correction_name", True, require_student_access=True
    )


@app.get("/api/student/resources/<int:resource_id>/preview")
def preview_owned_resource(resource_id):
    return send_resource_file(
        resource_id, "file_path", "file_name", False, owner_only=True
    )


@app.get("/api/student/resources/<int:resource_id>/thumbnail")
def thumbnail_owned_resource(resource_id):
    return send_resource_file(
        resource_id, "file_path", "file_name", False,
        owner_only=True, as_thumbnail=True,
    )


@app.get("/api/student/resources/<int:resource_id>/pages/<int:page_number>")
def preview_owned_pdf_page(resource_id, page_number):
    return send_resource_file(
        resource_id, "file_path", "file_name", False,
        owner_only=True, as_pdf_page=page_number,
    )


@app.get("/api/student/resources/<int:resource_id>/download")
def download_owned_resource(resource_id):
    return send_resource_file(
        resource_id, "file_path", "file_name", True, owner_only=True
    )


@app.get("/api/student/resources/<int:resource_id>/correction/preview")
def preview_owned_correction(resource_id):
    return send_resource_file(
        resource_id, "correction_path", "correction_name", False, owner_only=True
    )


@app.get("/api/student/resources/<int:resource_id>/correction/download")
def download_owned_correction(resource_id):
    return send_resource_file(
        resource_id, "correction_path", "correction_name", True, owner_only=True
    )


@app.errorhandler(413)
def request_too_large(_error):
    return api_error("La requête dépasse la limite de 40 Mo au total (20 Mo maximum par fichier).", 413)


@app.get("/api/admin/resources")
def admin_list_resources():
    error = require_admin_response()
    if error:
        return error
    status = request.args.get("status", "pending")
    if status not in ("pending", "approved", "rejected", "all"):
        return api_error("Statut de document inconnu.")
    resource_key = resource_group_key_sql("resources")
    related_resource_key = resource_group_key_sql("related")
    with connect_db() as connection:
        rows = connection.execute(
            f"""
            SELECT resources.*, students.email AS student_email,
                (
                    SELECT REPLACE(GROUP_CONCAT(DISTINCT related.major), ',', ', ')
                    FROM resources AS related
                    WHERE {related_resource_key} = {resource_key}
                ) AS major_names
            FROM resources
            LEFT JOIN students ON students.id = resources.owner_id
            """ + ("" if status == "all" else " WHERE resources.status = ?") + " ORDER BY resources.created_at DESC",
            () if status == "all" else (status,),
        ).fetchall()
    resources = []
    group_majors = {}
    for row in rows:
        group_majors.setdefault(row["upload_group_id"], []).append(row["major"])
    for row in rows:
        resource = serialize_resource(row, include_status=True)
        resource["majors"] = group_majors[row["upload_group_id"]]
        resource["previewUrl"] = f"/api/admin/resources/{row['id']}/preview"
        resource["pagesUrl"] = (
            f"/api/admin/resources/{row['id']}/pages"
            if resource["previewType"] == "pdf"
            else None
        )
        resource["thumbnailUrl"] = (
            f"/api/admin/resources/{row['id']}/thumbnail"
            if resource["previewType"] == "pdf"
            else resource["previewUrl"]
            if resource["previewType"] == "image"
            else None
        )
        if row["correction_path"]:
            resource["correctionPreviewUrl"] = f"/api/admin/resources/{row['id']}/correction/preview"
            resource["correctionDownloadUrl"] = f"/api/admin/resources/{row['id']}/correction/download"
        resources.append(resource)
    return jsonify({"resources": resources})


@app.put("/api/admin/resources/<int:resource_id>/metadata")
def update_student_submission_metadata(resource_id):
    error = require_admin_response()
    if error:
        return error

    data = request.get_json(silent=True) or {}
    selected_majors = data.get("majors")
    if not isinstance(selected_majors, list) or any(
        not isinstance(major, str) or not major.strip() for major in selected_majors
    ):
        return api_error("Les filières sélectionnées doivent être valides.")
    selected_majors = list(dict.fromkeys(major.strip() for major in selected_majors))
    general_document = not selected_majors

    form = {
        "title": str(data.get("title", "")),
        "academicLevel": str(data.get("academicLevel", "")),
        "major": selected_majors[0] if selected_majors else "",
        "generalDocument": "1" if general_document else "",
        "category": str(data.get("category", "")),
        "academicYear": str(data.get("academicYear", "")),
        "semester": str(data.get("semester", "")),
        "module": str(data.get("module", "")),
        "documentType": str(data.get("documentType", "")),
        "examType": str(data.get("examType", "")),
    }
    try:
        values = validate_resource_form(form)
    except ValueError as validation_error:
        return api_error(str(validation_error))

    with connect_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        resource = connection.execute(
            "SELECT owner_id, status, visibility, upload_group_id FROM resources WHERE id = ?",
            (resource_id,),
        ).fetchone()
        if not resource:
            return api_error("Ressource introuvable.", 404)
        if not resource["owner_id"]:
            return api_error("Seules les soumissions étudiantes peuvent être modifiées.", 403)
        if resource["status"] not in ("pending", "approved"):
            return api_error("Les informations ne peuvent être modifiées que pour une soumission en attente ou approuvée.", 409)

        resource_majors = [""] if general_document else selected_majors
        for major in selected_majors:
            known_major = connection.execute(
                "SELECT 1 FROM majors WHERE academic_level = ? AND name = ?",
                (values["academic_level"], major),
            ).fetchone()
            if not known_major:
                return api_error("Sélectionnez uniquement des filières configurées pour ce niveau.")

        existing_rows = connection.execute(
            "SELECT id, major FROM resources WHERE upload_group_id = ? ORDER BY id",
            (resource["upload_group_id"],),
        ).fetchall()
        rows_by_major = {}
        for existing in existing_rows:
            rows_by_major.setdefault(existing["major"], []).append(existing["id"])

        kept_ids = []
        for major in resource_majors:
            existing_ids = rows_by_major.get(major, [])
            if existing_ids:
                kept_ids.append(existing_ids.pop(0))
                connection.execute(
                    """
                    UPDATE resources SET
                        title = ?, academic_level = ?, major = ?, category = ?,
                        academic_year = ?, semester = ?, module = ?, document_type = ?,
                        exam_type = ?
                    WHERE id = ?
                    """,
                    (
                        values["title"], values["academic_level"], major, values["category"],
                        values["academic_year"], values["semester"], values["module"],
                        values["document_type"], values["exam_type"], kept_ids[-1],
                    ),
                )
            else:
                source = existing_rows[0]
                source_row = connection.execute(
                    "SELECT * FROM resources WHERE id = ?",
                    (source["id"],),
                ).fetchone()
                cursor = connection.execute(
                    """
                    INSERT INTO resources (
                        title, academic_level, major, category, academic_year, semester,
                        module, document_type, exam_type, file_path, file_name,
                        correction_path, correction_name, viewer_count, download_count,
                        correction_download_count, status, owner_id, access_grant_id,
                        file_sha256, file_name_normalized, page_count, file_size, file_type,
                        file_mime, visibility, upload_group_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        values["title"], values["academic_level"], major, values["category"],
                        values["academic_year"], values["semester"], values["module"],
                        values["document_type"], values["exam_type"], source_row["file_path"],
                        source_row["file_name"], source_row["correction_path"],
                        source_row["correction_name"], source_row["viewer_count"],
                        source_row["download_count"], source_row["correction_download_count"],
                        source_row["status"], source_row["owner_id"],
                        source_row["access_grant_id"], source_row["file_sha256"],
                        source_row["file_name_normalized"], source_row["page_count"],
                        source_row["file_size"], source_row["file_type"], source_row["file_mime"],
                        source_row["visibility"], resource["upload_group_id"], source_row["created_at"],
                    ),
                )
                kept_ids.append(cursor.lastrowid)

        removed_ids = [
            existing["id"] for existing in existing_rows if existing["id"] not in kept_ids
        ]
        if removed_ids:
            removed_placeholders = ",".join("?" for _ in removed_ids)
            connection.execute(
                f"DELETE FROM resources WHERE id IN ({removed_placeholders})",
                removed_ids,
            )
            connection.execute(
                f"""
                UPDATE student_access_grants SET source_resource_id = ?
                WHERE grant_type = 'submission' AND source_resource_id IN ({removed_placeholders})
                """,
                (kept_ids[0], *removed_ids),
            )

        resource_ids = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM resources WHERE upload_group_id = ? ORDER BY id",
                (resource["upload_group_id"],),
            ).fetchall()
        ]

    return jsonify({
        "id": resource_id,
        "resourceIds": resource_ids,
        "majorCount": len(selected_majors),
        "updated": True,
    })


@app.post("/api/admin/resources")
def admin_upload_resource():
    error = require_publisher_response()
    if error:
        return error
    is_administrator = session.get("admin_role") == "administrator"
    stored_paths = []
    try:
        selected_majors = list(dict.fromkeys(
            major.strip()
            for major in request.form.getlist("majors")
            if major.strip()
        ))
        if not selected_majors:
            selected_majors = [request.form.get("major", "").strip()]
        selected_majors = [major for major in selected_majors if major]
        if not selected_majors:
            return api_error("Sélectionnez au moins une filière.")

        correction_file = request.files.get("correction")
        uploads = request.files.getlist("files")
        if not uploads:
            single_file = request.files.get("file")
            uploads = [single_file] if single_file and single_file.filename else []
        if not uploads:
            return api_error("Sélectionnez au moins un fichier.")

        form = request.form.copy()
        form["bulk"] = "1"
        form["major"] = selected_majors[0]
        values = validate_resource_form(form)

        if correction_file and correction_file.filename and values["category"] != "Exams":
            return api_error("Une correction PDF supplémentaire n’est acceptée que pour les examens.")
        correction_name = None
        correction_path = None
        correction_created = False
        if correction_file and correction_file.filename:
            correction_path, correction_name, _, _, correction_created = store_pdf(correction_file)
            if correction_created:
                stored_paths.append(correction_path)

        created_resource_ids = []
        created_at = datetime.now(timezone.utc).isoformat()
        with connect_db() as connection:
            for upload in uploads:
                (
                    file_path, file_name, file_sha256, page_count, file_type, file_mime,
                    file_created,
                ) = store_document(upload, connection)
                if file_created:
                    stored_paths.append(file_path)
                file_size = (UPLOAD_DIR / file_path).stat().st_size
                base_title = values["title"].strip() or Path(file_name).stem
                if not is_administrator:
                    duplicate = connection.execute(
                        """
                        SELECT id FROM resources
                        WHERE file_sha256 = ?
                        LIMIT 1
                        """,
                        (file_sha256,),
                    ).fetchone()
                    if duplicate:
                        raise ValueError(
                            f"Un fichier identique à {file_name} existe déjà sur le site."
                        )
                upload_group_id = uuid.uuid4().hex
                for major in selected_majors:
                    known_major = connection.execute(
                        "SELECT 1 FROM majors WHERE academic_level = ? AND name = ?",
                        (values["academic_level"], major),
                    ).fetchone()
                    if not known_major:
                        raise ValueError("Sélectionnez uniquement des filières configurées pour ce niveau.")
                    cursor = connection.execute(
                        """
                        INSERT INTO resources (
                            title, academic_level, major, category, academic_year, semester,
                            module, document_type, exam_type, file_path, file_name,
                            correction_path, correction_name, file_sha256, file_name_normalized,
                            page_count, file_size, file_type, file_mime, upload_group_id,
                            status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'approved', ?)
                        """,
                        (
                            base_title,
                            values["academic_level"],
                            major,
                            values["category"],
                            values["academic_year"],
                            values["semester"],
                            values["module"],
                            values["document_type"],
                            values["exam_type"],
                            file_path,
                            file_name,
                            correction_path,
                            correction_name,
                            file_sha256,
                            normalized_filename(file_name),
                            page_count,
                            file_size,
                            file_type,
                            file_mime,
                            upload_group_id,
                            created_at,
                        ),
                    )
                    created_resource_ids.append(cursor.lastrowid)
        return jsonify({
            "id": created_resource_ids[0] if len(created_resource_ids) == 1 else created_resource_ids,
            "resourceIds": created_resource_ids,
            "count": len(uploads),
            "placementCount": len(created_resource_ids),
            "majorCount": len(selected_majors),
            "status": "approved",
            "message": f"{len(uploads)} document(s) publié(s) dans {len(selected_majors)} filière(s).",
        }), 201
    except (ValueError, sqlite3.IntegrityError) as validation_error:
        for relative_path in stored_paths:
            unlink_upload_if_unreferenced(relative_path)
        if isinstance(validation_error, sqlite3.IntegrityError):
            return api_error("Un document existe déjà ou les données sont invalides.", 409)
        return api_error(str(validation_error))


@app.get("/api/admin/session")
def get_admin_session():
    if require_admin():
        return jsonify({
            "authenticated": True,
            "role": "administrator",
            "studentId": student_session_id(),
        })
    if require_publisher():
        return jsonify({"authenticated": True, "role": "publisher"})
    return jsonify({"authenticated": False, "role": None})


@app.get("/api/admin/settings")
def get_admin_settings():
    error = require_admin_response()
    if error:
        return error
    return jsonify({
        "studentSharingEnabled": is_student_sharing_enabled(),
        "studentDownloadSharingRequired": is_student_download_sharing_required(),
    })


@app.get("/api/admin/visitor-stats")
def get_admin_visitor_stats():
    error = require_admin_response()
    if error:
        return error
    today = datetime.now(timezone.utc).date()
    month_start = today.replace(day=1)
    year_start = today.replace(month=1, day=1)
    retention_start = today - timedelta(days=180)
    year_data_start = max(year_start, retention_start)
    with connect_db() as connection:
        stats = connection.execute(
            """
            SELECT
                COUNT(DISTINCT CASE WHEN visit_date = ? THEN visitor_hash END) AS today,
                COUNT(DISTINCT CASE WHEN visit_date BETWEEN ? AND ? THEN visitor_hash END) AS this_month,
                COUNT(DISTINCT visitor_hash) AS this_year
            FROM site_visitors
            WHERE visit_date BETWEEN ? AND ?
            """,
            (
                today.isoformat(),
                month_start.isoformat(),
                today.isoformat(),
                year_data_start.isoformat(),
                today.isoformat(),
            ),
        ).fetchone()
    return jsonify({
        "uniqueVisitorsToday": stats["today"],
        "uniqueVisitorsThisMonth": stats["this_month"],
        "uniqueVisitorsThisYear": stats["this_year"],
        "yearToDateIsPartial": year_start < retention_start,
    })


@app.put("/api/admin/settings/student-sharing")
def set_student_sharing():
    error = require_admin_response()
    if error:
        return error
    enabled = (request.get_json(silent=True) or {}).get("enabled")
    if not isinstance(enabled, bool):
        return api_error("La valeur enabled doit être vraie ou fausse.")
    with connect_db() as connection:
        connection.execute(
            "UPDATE site_settings SET value = ? WHERE key = 'student_sharing_enabled'",
            ("1" if enabled else "0",),
        )
    return jsonify({"studentSharingEnabled": enabled})


@app.put("/api/admin/settings/download-contribution-required")
def set_download_contribution_required():
    error = require_admin_response()
    if error:
        return error
    required = (request.get_json(silent=True) or {}).get("required")
    if not isinstance(required, bool):
        return api_error("La valeur required doit être vraie ou fausse.")
    with connect_db() as connection:
        connection.execute(
            "UPDATE site_settings SET value = ? WHERE key = 'student_download_sharing_required'",
            ("1" if required else "0",),
        )
    return jsonify({"studentDownloadSharingRequired": required})


@app.put("/api/admin/students/<int:student_id>/publisher-role")
def set_publisher_role(student_id):
    error = require_admin_response()
    if error:
        return error
    enabled = (request.get_json(silent=True) or {}).get("enabled")
    if not isinstance(enabled, bool):
        return api_error("La valeur enabled doit être vraie ou fausse.")

    admin_id = student_session_id()
    admin_email = os.environ.get("MABIBLIO_ADMIN_EMAIL", "").strip().lower()
    with connect_db() as connection:
        student = connection.execute(
            "SELECT email, email_verified_at FROM students WHERE id = ?",
            (student_id,),
        ).fetchone()
        if not student:
            return api_error("Ce compte étudiant est introuvable.", 404)
        if student["email"].strip().lower() == admin_email:
            return api_error("Le compte administrateur principal ne peut pas être modifié ici.")
        if enabled and not student["email_verified_at"]:
            return api_error("Seuls les comptes étudiants vérifiés peuvent devenir responsables.")
        if enabled:
            connection.execute(
                """
                INSERT OR IGNORE INTO official_publishers (student_id, granted_by, granted_at)
                VALUES (?, ?, ?)
                """,
                (student_id, admin_id, datetime.now(timezone.utc).isoformat()),
            )
        else:
            connection.execute(
                "DELETE FROM official_publishers WHERE student_id = ?",
                (student_id,),
            )
    return jsonify({"studentId": student_id, "publisher": enabled})


@app.put("/api/admin/students/<int:student_id>/blocked")
def set_student_blocked(student_id):
    error = require_admin_response()
    if error:
        return error
    blocked = (request.get_json(silent=True) or {}).get("blocked")
    if not isinstance(blocked, bool):
        return api_error("La valeur blocked doit être vraie ou fausse.")

    admin_id = student_session_id()
    admin_email = os.environ.get("MABIBLIO_ADMIN_EMAIL", "").strip().lower()
    with connect_db() as connection:
        student = connection.execute(
            "SELECT email FROM students WHERE id = ?",
            (student_id,),
        ).fetchone()
        if not student:
            return api_error("Ce compte étudiant est introuvable.", 404)
        if student_id == admin_id or student["email"].strip().lower() == admin_email:
            return api_error("Le compte administrateur principal ne peut pas être bloqué.")
        connection.execute(
            """
            UPDATE students
            SET is_blocked = ?, last_activity_ping_at = NULL
            WHERE id = ?
            """,
            (int(blocked), student_id),
        )
    return jsonify({"studentId": student_id, "blocked": blocked})


@app.get("/api/admin/public-info")
def get_admin_public_info():
    contact_email = (
        os.environ.get("MABIBLIO_CONTACT_EMAIL")
        or os.environ.get("MABIBLIO_FROM_EMAIL")
        or os.environ.get("MABIBLIO_ADMIN_EMAIL")
        or "mabibliocontactteam@gmail.com"
    ).strip()
    return jsonify({
        "contactEmail": contact_email,
        "termsAvailable": True,
        "privacyAvailable": True,
    })


@app.delete("/api/admin/session")
def destroy_admin_session():
    session.pop("admin_role", None)
    return jsonify({"authenticated": False})


def send_admin_file(
    resource_id, field, filename_field, as_thumbnail=False, as_pdf_page=None
):
    error = require_admin_response()
    if error:
        return error
    row = get_resource(resource_id, approved_only=False, public_only=False)
    if not row or not row[field]:
        abort(404)
    path = UPLOAD_DIR / row[field]
    if not path.is_file():
        abort(404)
    file_type, file_mime = resource_file_metadata(row)
    if as_thumbnail or as_pdf_page is not None:
        if field != "file_path" or file_type != "PDF":
            abort(404)
        if as_pdf_page is not None and row["page_count"] and as_pdf_page > row["page_count"]:
            abort(404)
        page_path = (
            render_pdf_page(path, as_pdf_page)
            if as_pdf_page is not None
            else render_pdf_thumbnail(path)
        )
        if page_path is None:
            return api_error("L’aperçu de cette page PDF est indisponible.", 422)
        response = send_file(
            page_path,
            mimetype="image/png",
            as_attachment=False,
            conditional=True,
        )
        response.headers["Cache-Control"] = "private, max-age=3600"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    mime_type = file_mime if field == "file_path" else "application/pdf"
    previewable = field == "correction_path" or file_type == "PDF" or mime_type in INLINE_IMAGE_MIMES
    response = send_file(
        path,
        mimetype=mime_type if previewable else "application/octet-stream",
        as_attachment=not previewable,
        download_name=row[filename_field],
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/api/admin/resources/<int:resource_id>/preview")
def preview_admin_resource(resource_id):
    return send_admin_file(resource_id, "file_path", "file_name")


@app.get("/api/admin/resources/<int:resource_id>/thumbnail")
def thumbnail_admin_resource(resource_id):
    return send_admin_file(
        resource_id, "file_path", "file_name", as_thumbnail=True
    )


@app.get("/api/admin/resources/<int:resource_id>/pages/<int:page_number>")
def preview_admin_pdf_page(resource_id, page_number):
    return send_admin_file(
        resource_id, "file_path", "file_name", as_pdf_page=page_number
    )


@app.get("/api/admin/resources/<int:resource_id>/correction/preview")
def preview_admin_correction(resource_id):
    return send_admin_file(resource_id, "correction_path", "correction_name")


@app.post("/api/admin/resources/<int:resource_id>/review")
def review_resource(resource_id):
    error = require_admin_response()
    if error:
        return error
    status = (request.get_json(silent=True) or {}).get("status")
    if status not in ("approved", "rejected"):
        return api_error("Le statut de vérification doit être approuvé ou rejeté.")
    with connect_db() as connection:
        row = connection.execute(
            "SELECT owner_id, status, upload_group_id FROM resources WHERE id = ?",
            (resource_id,),
        ).fetchone()
        if not row:
            return api_error("Ressource introuvable.", 404)
        access_revoked = False
        if status == "rejected" and row["owner_id"]:
            revoked_grant = connection.execute(
                """
                DELETE FROM student_access_grants
                WHERE grant_type = 'submission' AND source_resource_id IN (
                    SELECT id FROM resources WHERE upload_group_id = ?
                )
                """,
                (row["upload_group_id"],),
            )
            access_revoked = revoked_grant.rowcount > 0
        connection.execute(
            "UPDATE resources SET status = ? WHERE upload_group_id = ?",
            (status, row["upload_group_id"]),
        )
        grants = grant_eligible_student_access(connection, row["owner_id"]) if status == "approved" and row["owner_id"] else []
    return jsonify({
        "id": resource_id,
        "status": status,
        "accessGrants": grants,
        "accessRevoked": access_revoked,
    })


@app.post("/api/admin/resources/<int:resource_id>/correction")
def add_correction(resource_id):
    error = require_admin_response()
    if error:
        return error
    row = get_resource(resource_id, approved_only=False, public_only=False)
    if not row:
        return api_error("Ressource introuvable.", 404)
    if row["category"] != "Exams":
        return api_error("Les corrections PDF ne peuvent être jointes qu’à des examens.")
    try:
        file_path, file_name, _, _, file_created = store_pdf(request.files.get("correction"))
    except ValueError as validation_error:
        return api_error(str(validation_error))
    try:
        with connect_db() as connection:
            connection.execute(
                "UPDATE resources SET correction_path = ?, correction_name = ? WHERE upload_group_id = ?",
                (file_path, file_name, row["upload_group_id"]),
            )
    except Exception:
        if file_created:
            unlink_upload_if_unreferenced(file_path)
        raise
    if row["correction_path"]:
        unlink_upload_if_unreferenced(row["correction_path"])
    return jsonify({"id": resource_id, "hasCorrection": True}), 201


def unlink_upload_if_unreferenced(relative_path):
    with connect_db() as connection:
        referenced = connection.execute(
            "SELECT 1 FROM resources WHERE file_path = ? OR correction_path = ? LIMIT 1",
            (relative_path, relative_path),
        ).fetchone()
    if not referenced:
        path = UPLOAD_DIR / relative_path
        path.unlink(missing_ok=True)
        path.with_name(f"{path.name}.thumbnail.png").unlink(missing_ok=True)
        for page_path in path.parent.glob(f"{path.name}.page-*.png"):
            page_path.unlink(missing_ok=True)


@app.delete("/api/admin/resources/<int:resource_id>")
def delete_resource(resource_id):
    error = require_admin_response()
    if error:
        return error
    row = get_resource(resource_id, approved_only=False, public_only=False)
    if not row:
        return api_error("Ressource introuvable.", 404)
    with connect_db() as connection:
        if row["owner_id"]:
            replacement = connection.execute(
                """
                SELECT id FROM resources
                WHERE upload_group_id = ? AND id != ?
                ORDER BY id
                LIMIT 1
                """,
                (row["upload_group_id"], resource_id),
            ).fetchone()
            if replacement:
                connection.execute(
                    """
                    UPDATE student_access_grants SET source_resource_id = ?
                    WHERE grant_type = 'submission' AND source_resource_id = ?
                    """,
                    (replacement["id"], resource_id),
                )
            else:
                connection.execute(
                    """
                    DELETE FROM student_access_grants
                    WHERE grant_type = 'submission' AND source_resource_id = ?
                    """,
                    (resource_id,),
                )
        connection.execute("DELETE FROM resources WHERE id = ?", (resource_id,))
    unlink_upload_if_unreferenced(row["file_path"])
    if row["correction_path"]:
        unlink_upload_if_unreferenced(row["correction_path"])
    return jsonify({"id": resource_id, "deleted": True})


@app.post("/api/admin/majors")
def add_major():
    error = require_admin_response()
    if error:
        return error
    values = request.get_json(silent=True) or {}
    level = str(values.get("academicLevel", "")).strip()
    name = str(values.get("name", "")).strip()
    if level not in LEVELS or not name or len(name) > 120:
        return api_error("Indiquez un niveau académique valide et un nom de filière.")
    try:
        with connect_db() as connection:
            connection.execute("INSERT INTO majors (academic_level, name) VALUES (?, ?)", (level, name))
    except sqlite3.IntegrityError:
        return api_error("Cette filière existe déjà pour ce niveau académique.", 409)
    return jsonify({"academicLevel": level, "name": name}), 201


@app.post("/api/admin/academic-years")
def add_academic_year():
    error = require_admin_response()
    if error:
        return error
    year = str((request.get_json(silent=True) or {}).get("year", "")).strip().replace("-", "–")
    if not re.fullmatch(r"\d{4}–\d{4}", year):
        return api_error("Saisissez une année académique telle que 2025–2026.")
    try:
        with connect_db() as connection:
            connection.execute("INSERT INTO academic_years (year) VALUES (?)", (year,))
    except sqlite3.IntegrityError:
        return api_error("Cette année académique existe déjà.", 409)
    return jsonify({"year": year}), 201


app.register_blueprint(
    create_student_activity_blueprint(connect_db, require_admin_response, student_session_id)
)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), debug=False)
