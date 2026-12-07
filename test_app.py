import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image
from pypdf import PdfReader, PdfWriter
from werkzeug.security import generate_password_hash

import app as campus_app


class MaBiblioApiTests(unittest.TestCase):
    def test_session_secret_is_stable_without_an_environment_override(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            instance_directory = Path(temporary_directory)
            with patch.dict(os.environ, {"MABIBLIO_SESSION_SECRET": ""}):
                first_secret = campus_app.load_session_secret(instance_directory)
                second_secret = campus_app.load_session_secret(instance_directory)

        self.assertEqual(first_secret, second_secret)
        self.assertEqual(len(first_secret), 64)

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.original_database = campus_app.DATABASE_PATH
        self.original_uploads = campus_app.UPLOAD_DIR
        self.original_admin_email = os.environ.get("MABIBLIO_ADMIN_EMAIL")
        self.original_admin_token = os.environ.get("MABIBLIO_ADMIN_TOKEN")
        self.original_public_url = os.environ.get("MABIBLIO_PUBLIC_URL")
        os.environ.pop("MABIBLIO_PUBLIC_URL", None)
        os.environ["MABIBLIO_ADMIN_EMAIL"] = "admin@example.com"
        os.environ.pop("MABIBLIO_ADMIN_TOKEN", None)
        campus_app.DATABASE_PATH = Path(self.temporary_directory.name) / "test.sqlite3"
        campus_app.UPLOAD_DIR = Path(self.temporary_directory.name) / "uploads"
        campus_app.UPLOAD_DIR.mkdir()
        campus_app.initialize_db()
        campus_app.app.config.update(TESTING=True)
        self.client = campus_app.app.test_client()
        self.admin_client = campus_app.app.test_client()
        with campus_app.connect_db() as connection:
            connection.execute(
                "INSERT INTO majors (academic_level, name) VALUES (?, ?)",
                ("Licence", "Computer Science"),
            )
            now = datetime.now(timezone.utc).isoformat()
            connection.execute(
                """
                INSERT INTO students (email, password_hash, email_verified_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    "admin@example.com",
                    generate_password_hash("secure-student-password"),
                    now,
                    now,
                ),
            )
        admin_login = self.admin_client.post(
            "/api/student/session",
            json={"email": "admin@example.com", "password": "secure-student-password"},
        )
        self.assertEqual(admin_login.status_code, 200)

    def tearDown(self):
        campus_app.DATABASE_PATH = self.original_database
        campus_app.UPLOAD_DIR = self.original_uploads
        if self.original_admin_email is None:
            os.environ.pop("MABIBLIO_ADMIN_EMAIL", None)
        else:
            os.environ["MABIBLIO_ADMIN_EMAIL"] = self.original_admin_email
        if self.original_admin_token is None:
            os.environ.pop("MABIBLIO_ADMIN_TOKEN", None)
        else:
            os.environ["MABIBLIO_ADMIN_TOKEN"] = self.original_admin_token
        if self.original_public_url is None:
            os.environ.pop("MABIBLIO_PUBLIC_URL", None)
        else:
            os.environ["MABIBLIO_PUBLIC_URL"] = self.original_public_url
        self.temporary_directory.cleanup()

    @staticmethod
    def make_pdf(width=72, page_count=1, password=None):
        writer = PdfWriter()
        for index in range(page_count):
            writer.add_blank_page(width=width + index, height=72)
        if password:
            writer.encrypt(user_password=password)
        output = io.BytesIO()
        writer.write(output)
        return output.getvalue()

    def test_student_login_sets_a_persistent_session_cookie(self):
        response = self.client.post(
            "/api/student/session",
            json={"email": "admin@example.com", "password": "secure-student-password"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Expires=", response.headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", response.headers["Set-Cookie"])
        self.assertTrue(self.client.get("/api/student/account").get_json()["authenticated"])

    def test_student_can_remove_and_restore_public_sharing_without_losing_owner_access(self):
        student_id = self.create_verified_student()
        upload = self.upload_course()
        self.assertEqual(upload.status_code, 201)
        resource_id = upload.get_json()["id"]
        self.assertEqual(self.approve(resource_id).status_code, 200)

        before = self.client.get("/api/resources?studentContributions=1").get_json()
        self.assertIn(resource_id, [resource["id"] for resource in before["resources"]])
        hidden = self.client.put(
            f"/api/student/resources/{resource_id}/visibility",
            json={"visibility": "private"},
        )
        self.assertEqual(hidden.status_code, 200)
        self.assertEqual(hidden.get_json()["visibility"], "private")

        public_list = self.client.get("/api/resources?studentContributions=1").get_json()
        self.assertNotIn(resource_id, [resource["id"] for resource in public_list["resources"]])
        self.assertEqual(self.client.get(f"/api/resources/{resource_id}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/resources/{resource_id}/preview").status_code, 404)
        self.assertEqual(self.client.get(f"/api/resources/{resource_id}/download").status_code, 404)

        with campus_app.connect_db() as connection:
            connection.execute(
                "UPDATE student_access_grants SET expires_at = ? WHERE student_id = ?",
                ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(), student_id),
            )
        owned = self.client.get("/api/student/resources").get_json()["resources"]
        self.assertEqual(len(owned), 1)
        self.assertEqual(owned[0]["visibility"], "private")
        owner_preview = self.client.get(owned[0]["previewUrl"])
        owner_download = self.client.get(owned[0]["downloadUrl"])
        admin_preview = self.admin_client.get(f"/api/admin/resources/{resource_id}/preview")
        self.assertEqual(owner_preview.status_code, 200)
        self.assertEqual(owner_download.status_code, 200)
        self.assertEqual(admin_preview.status_code, 200)
        owner_preview.close()
        owner_download.close()
        admin_preview.close()
        self.assertEqual(
            self.admin_client.get(f"/api/student/resources/{resource_id}/preview").status_code,
            404,
        )

        restored = self.client.put(
            f"/api/student/resources/{resource_id}/visibility",
            json={"visibility": "public"},
        )
        self.assertEqual(restored.status_code, 200)
        after = self.client.get("/api/resources?studentContributions=1").get_json()
        self.assertIn(resource_id, [resource["id"] for resource in after["resources"]])

    def test_admin_can_pause_student_sharing_without_hiding_existing_public_documents(self):
        student_id = self.create_verified_student()
        upload = self.upload_course()
        self.assertEqual(upload.status_code, 201)
        resource_id = upload.get_json()["id"]
        self.assertEqual(self.approve(resource_id).status_code, 200)

        self.assertEqual(self.client.get("/api/admin/settings").status_code, 401)
        settings = self.admin_client.get("/api/admin/settings")
        self.assertEqual(settings.status_code, 200)
        self.assertTrue(settings.get_json()["studentSharingEnabled"])
        paused = self.admin_client.put(
            "/api/admin/settings/student-sharing",
            json={"enabled": False},
        )
        self.assertEqual(paused.status_code, 200)
        self.assertFalse(paused.get_json()["studentSharingEnabled"])

        public_resources = self.client.get(
            "/api/resources?studentContributions=1"
        ).get_json()["resources"]
        self.assertIn(resource_id, [resource["id"] for resource in public_resources])
        self.assertEqual(self.upload_course().status_code, 403)
        self.assertEqual(
            self.client.put(
                f"/api/student/resources/{resource_id}/visibility",
                json={"visibility": "private"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.put(
                f"/api/student/resources/{resource_id}/visibility",
                json={"visibility": "public"},
            ).status_code,
            403,
        )

        enabled = self.admin_client.put(
            "/api/admin/settings/student-sharing",
            json={"enabled": True},
        )
        self.assertEqual(enabled.status_code, 200)
        self.assertEqual(
            self.client.put(
                f"/api/student/resources/{resource_id}/visibility",
                json={"visibility": "public"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.admin_client.put(
                "/api/admin/settings/student-sharing",
                json={"enabled": "true"},
            ).status_code,
            400,
        )

    def test_admin_can_allow_downloads_without_student_contributions(self):
        self.create_verified_student()
        upload = self.upload_course()
        self.assertEqual(upload.status_code, 201)
        resource_id = upload.get_json()["id"]
        self.assertEqual(self.approve(resource_id).status_code, 200)

        self.client.delete("/api/student/session")
        self.create_verified_student(email="viewer@example.com")
        account = self.client.get("/api/student/account").get_json()
        self.assertTrue(account["studentDownloadSharingRequired"])
        self.assertFalse(account["canDownloadStudentContributions"])

        feed = self.client.get("/api/resources?studentContributions=1").get_json()
        resource = next(item for item in feed["resources"] if item["id"] == resource_id)
        self.assertTrue(resource["downloadLocked"])
        self.assertEqual(
            self.client.get(f"/api/resources/{resource_id}/student-download").status_code,
            403,
        )
        self.assertEqual(
            self.admin_client.put(
                "/api/admin/settings/download-contribution-required",
                json={"required": "false"},
            ).status_code,
            400,
        )

        enabled = self.admin_client.put(
            "/api/admin/settings/download-contribution-required",
            json={"required": False},
        )
        self.assertEqual(enabled.status_code, 200)
        self.assertFalse(enabled.get_json()["studentDownloadSharingRequired"])
        settings = self.admin_client.get("/api/admin/settings").get_json()
        self.assertFalse(settings["studentDownloadSharingRequired"])

        account = self.client.get("/api/student/account").get_json()
        self.assertFalse(account["studentDownloadSharingRequired"])
        self.assertTrue(account["canDownloadStudentContributions"])
        feed = self.client.get("/api/resources?studentContributions=1").get_json()
        resource = next(item for item in feed["resources"] if item["id"] == resource_id)
        self.assertFalse(resource["downloadLocked"])
        for endpoint in ("download", "student-download"):
            response = self.client.get(f"/api/resources/{resource_id}/{endpoint}")
            self.assertEqual(response.status_code, 200)
            response.close()
        self.assertFalse(
            self.client.get("/api/student/account").get_json()["studentDownloadSharingRequired"]
        )
        anonymous_client = campus_app.app.test_client()
        self.assertFalse(
            anonymous_client.get("/api/student/account").get_json()["studentDownloadSharingRequired"]
        )
        self.assertEqual(
            anonymous_client.get(
                f"/api/resources/{resource_id}/student-download"
            ).status_code,
            401,
        )

        disabled = self.admin_client.put(
            "/api/admin/settings/download-contribution-required",
            json={"required": True},
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertTrue(disabled.get_json()["studentDownloadSharingRequired"])
        self.assertEqual(
            self.client.get(f"/api/resources/{resource_id}/student-download").status_code,
            403,
        )

    def test_admin_can_view_daily_monthly_and_yearly_unique_site_visitors(self):
        self.assertEqual(
            self.client.get("/api/admin/visitor-stats").status_code,
            401,
        )
        self.assertEqual(
            self.admin_client.get("/api/admin/visitor-stats").get_json()["uniqueVisitorsToday"],
            0,
        )

        self.client.get("/").close()
        self.client.get("/library.html").close()
        self.assertEqual(
            self.admin_client.get("/api/admin/visitor-stats").get_json()["uniqueVisitorsToday"],
            1,
        )

        second_visitor = campus_app.app.test_client()
        response = second_visitor.get("/")
        self.assertIn("mabiblio_visitor=", response.headers["Set-Cookie"])
        response.close()
        self.assertEqual(
            self.admin_client.get("/api/admin/visitor-stats").get_json()["uniqueVisitorsToday"],
            2,
        )

        today = datetime.now(timezone.utc).date()
        month_start = today.replace(day=1)
        expected_monthly = 2
        expected_yearly = 2
        with campus_app.connect_db() as connection:
            existing_visitor_hash = connection.execute(
                "SELECT visitor_hash FROM site_visitors WHERE visit_date = ? LIMIT 1",
                (today.isoformat(),),
            ).fetchone()["visitor_hash"]
            connection.execute(
                "INSERT OR IGNORE INTO site_visitors (visitor_hash, visit_date) VALUES (?, ?)",
                (existing_visitor_hash, month_start.isoformat()),
            )
            if month_start < today:
                connection.execute(
                    "INSERT INTO site_visitors (visitor_hash, visit_date) VALUES (?, ?)",
                    ("month-only-visitor", month_start.isoformat()),
                )
                expected_monthly += 1
                expected_yearly += 1

            previous_month = month_start - timedelta(days=1)
            retention_start = today - timedelta(days=180)
            if previous_month.year == today.year and previous_month >= retention_start:
                connection.execute(
                    "INSERT INTO site_visitors (visitor_hash, visit_date) VALUES (?, ?)",
                    ("year-only-visitor", previous_month.isoformat()),
                )
                expected_yearly += 1

        stats = self.admin_client.get("/api/admin/visitor-stats").get_json()
        self.assertEqual(stats["uniqueVisitorsToday"], 2)
        self.assertEqual(stats["uniqueVisitorsThisMonth"], expected_monthly)
        self.assertEqual(stats["uniqueVisitorsThisYear"], expected_yearly)
        self.assertEqual(
            stats["yearToDateIsPartial"],
            today.replace(month=1, day=1) < today - timedelta(days=180),
        )

    def test_exam_search_without_academic_year_returns_all_years_for_major_and_semester(self):
        self.create_verified_student()
        first = self.upload_course(
            filename="exam-current.pdf",
            title="Current exam",
            category="Exams",
        )
        second = self.upload_course(
            filename="exam-previous.pdf",
            pdf_data=self.make_pdf(width=110),
            title="Previous exam",
            category="Exams",
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        first_id = first.get_json()["id"]
        second_id = second.get_json()["id"]
        with campus_app.connect_db() as connection:
            connection.execute(
                "UPDATE resources SET academic_year = ? WHERE id = ?",
                ("2024–2025", second_id),
            )
        self.assertEqual(self.approve(first_id).status_code, 200)
        self.assertEqual(self.approve(second_id).status_code, 200)

        result = self.client.get(
            "/api/resources?category=Exams&major=Computer%20Science&semester=S1"
        ).get_json()
        self.assertEqual(result["total"], 2)
        self.assertEqual(
            {resource["academicYear"] for resource in result["resources"]},
            {"2024–2025", "2025–2026"},
        )

    def test_favicon_is_served_to_browser_requests(self):
        response = self.client.get("/favicon.svg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/svg+xml")
        response.close()

    def test_public_student_documents_show_username_without_exposing_email(self):
        student_id = self.create_verified_student()
        with campus_app.connect_db() as connection:
            connection.execute(
                "UPDATE students SET username = ? WHERE id = ?",
                ("real_student", student_id),
            )
        upload = self.upload_course()
        self.assertEqual(upload.status_code, 201)
        resource_id = upload.get_json()["id"]
        self.assertEqual(self.approve(resource_id).status_code, 200)

        feed = self.client.get("/api/resources?studentContributions=1").get_json()
        resource = next(item for item in feed["resources"] if item["id"] == resource_id)
        self.assertEqual(resource["submitterName"], "real_student")
        self.assertNotIn("student@example.com", str(resource))

        details = self.client.get(f"/api/resources/{resource_id}").get_json()["resource"]
        self.assertEqual(details["submitterName"], "real_student")

    def test_pdf_thumbnail_endpoint_returns_the_first_page_as_a_png(self):
        self.create_verified_student()
        first_page = Image.new("RGB", (72, 72), color=(235, 25, 25))
        second_page = Image.new("RGB", (72, 72), color=(25, 25, 235))
        pdf_data = io.BytesIO()
        first_page.save(
            pdf_data,
            format="PDF",
            save_all=True,
            append_images=[second_page],
        )
        first_page.close()
        second_page.close()

        upload = self.upload_course(filename="colored-pages.pdf", pdf_data=pdf_data.getvalue())
        self.assertEqual(upload.status_code, 201)
        resource_id = upload.get_json()["id"]
        private_thumbnail = self.client.get(
            f"/api/student/resources/{resource_id}/thumbnail"
        )
        self.assertEqual(private_thumbnail.status_code, 200)
        private_thumbnail.close()
        private_page = self.client.get(
            f"/api/student/resources/{resource_id}/pages/2"
        )
        self.assertEqual(private_page.status_code, 200)
        private_page.close()
        anonymous_client = campus_app.app.test_client()
        self.assertEqual(
            anonymous_client.get(f"/api/resources/{resource_id}/thumbnail").status_code,
            404,
        )
        self.assertEqual(
            anonymous_client.get(f"/api/resources/{resource_id}/pages/1").status_code,
            404,
        )
        self.assertEqual(self.approve(resource_id).status_code, 200)

        resource = self.client.get(f"/api/resources/{resource_id}").get_json()["resource"]
        self.assertEqual(resource["thumbnailUrl"], f"/api/resources/{resource_id}/thumbnail")
        self.assertEqual(resource["pagesUrl"], f"/api/resources/{resource_id}/pages")
        self.assertEqual(resource["pageCount"], 2)
        thumbnail = self.client.get(resource["thumbnailUrl"])
        self.assertEqual(thumbnail.status_code, 200)
        self.assertEqual(thumbnail.mimetype, "image/png")
        with Image.open(io.BytesIO(thumbnail.data)) as rendered:
            rgb_image = rendered.convert("RGB")
            try:
                red, green, blue = rgb_image.getpixel(
                    (rendered.width // 2, rendered.height // 2)
                )
            finally:
                rgb_image.close()
        self.assertGreater(red, blue)
        thumbnail.close()

        for page_number, expect_blue in ((1, False), (2, True)):
            page = self.client.get(
                f"{resource['pagesUrl']}/{page_number}"
            )
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.mimetype, "image/png")
            with Image.open(io.BytesIO(page.data)) as rendered:
                rgb_image = rendered.convert("RGB")
                try:
                    red, _, blue = rgb_image.getpixel(
                        (rendered.width // 2, rendered.height // 2)
                    )
                finally:
                    rgb_image.close()
            if expect_blue:
                self.assertGreater(blue, red)
            else:
                self.assertGreater(red, blue)
            page.close()
        self.assertEqual(
            self.client.get(f"{resource['pagesUrl']}/3").status_code,
            404,
        )
        public_page = anonymous_client.get(f"{resource['pagesUrl']}/2")
        self.assertEqual(public_page.status_code, 200)
        public_page.close()

        admin_thumbnail = self.admin_client.get(
            f"/api/admin/resources/{resource_id}/thumbnail"
        )
        self.assertEqual(admin_thumbnail.status_code, 200)
        self.assertEqual(admin_thumbnail.mimetype, "image/png")
        admin_thumbnail.close()
        admin_page = self.admin_client.get(
            f"/api/admin/resources/{resource_id}/pages/2"
        )
        self.assertEqual(admin_page.status_code, 200)
        admin_page.close()
        pdf_data.close()

    def test_encrypted_pdf_thumbnail_reports_that_preview_is_unavailable(self):
        self.create_verified_student()
        upload = self.upload_course(
            filename="encrypted.pdf",
            pdf_data=self.make_pdf(password="secret"),
        )
        self.assertEqual(upload.status_code, 201)
        thumbnail = self.client.get(
            f"/api/student/resources/{upload.get_json()['id']}/thumbnail"
        )
        self.assertEqual(thumbnail.status_code, 422)
        self.assertIn("aperçu", thumbnail.get_json()["error"].lower())

    def test_admin_can_block_and_reactivate_students_without_hiding_approved_documents(self):
        student_id = self.create_verified_student()
        upload = self.upload_course()
        self.assertEqual(upload.status_code, 201)
        resource_id = upload.get_json()["id"]
        self.assertEqual(self.approve(resource_id).status_code, 200)

        self.assertEqual(
            self.admin_client.put(
                f"/api/admin/students/{student_id}/publisher-role",
                json={"enabled": True},
            ).status_code,
            200,
        )
        self.client.delete("/api/student/session")
        login = self.client.post(
            "/api/student/session",
            json={"email": "student@example.com", "password": "secure-student-password"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/session").get_json()["role"], "publisher")

        blocked = self.admin_client.put(
            f"/api/admin/students/{student_id}/blocked",
            json={"blocked": True},
        )
        self.assertEqual(blocked.status_code, 200)
        self.assertTrue(blocked.get_json()["blocked"])
        account = self.client.get("/api/student/account").get_json()
        self.assertFalse(account["authenticated"])
        self.assertTrue(account["blocked"])
        self.assertFalse(self.client.get("/api/admin/session").get_json()["authenticated"])
        self.assertEqual(
            self.client.post(
                "/api/student/session",
                json={"email": "student@example.com", "password": "secure-student-password"},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.post("/api/student/activity").status_code, 401)

        public_list = self.client.get("/api/resources?studentContributions=1").get_json()
        self.assertIn(resource_id, [resource["id"] for resource in public_list["resources"]])
        self.assertEqual(self.client.get(f"/api/resources/{resource_id}").status_code, 200)

        admin_id = self.admin_client.get("/api/admin/session").get_json()["studentId"]
        self.assertEqual(
            self.admin_client.put(
                f"/api/admin/students/{admin_id}/blocked",
                json={"blocked": True},
            ).status_code,
            400,
        )
        unblocked = self.admin_client.put(
            f"/api/admin/students/{student_id}/blocked",
            json={"blocked": False},
        )
        self.assertEqual(unblocked.status_code, 200)
        login_after_reactivation = self.client.post(
            "/api/student/session",
            json={"email": "student@example.com", "password": "secure-student-password"},
        )
        self.assertEqual(login_after_reactivation.status_code, 200)

    def create_verified_student(self, email="student@example.com"):
        now = datetime.now(timezone.utc).isoformat()
        with campus_app.connect_db() as connection:
            cursor = connection.execute(
                """
                INSERT INTO students (email, password_hash, email_verified_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (email, generate_password_hash("secure-student-password"), now, now),
            )
            student_id = cursor.lastrowid
        response = self.client.post(
            "/api/student/session",
            json={"email": email, "password": "secure-student-password"},
        )
        self.assertEqual(response.status_code, 200)
        return student_id

    def upload_course(self, filename="notes.pdf", pdf_data=None, title="Linear algebra notes", category="Courses"):
        document_types = {"Exams": "Exam", "Courses": "Course", "TD & TP": "TD", "Others": "Other"}
        return self.client.post(
            "/api/resources",
            data={
                "title": title,
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": category,
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": document_types[category],
                "examType": "Normal Session" if category == "Exams" else "",
                "file": (io.BytesIO(pdf_data or self.make_pdf(width=72 + sum(filename.encode()) % 1000)), filename),
            },
            content_type="multipart/form-data",
        )

    def approve(self, resource_id):
        return self.admin_client.post(
            f"/api/admin/resources/{resource_id}/review",
            json={"status": "approved"},
        )

    def test_existing_access_grants_migrate_for_submission_grants(self):
        legacy_database = Path(self.temporary_directory.name) / "legacy.sqlite3"
        connection = campus_app.sqlite3.connect(legacy_database)
        try:
            connection.execute(
                """
                CREATE TABLE student_access_grants (
                    id INTEGER PRIMARY KEY,
                    student_id INTEGER NOT NULL,
                    starts_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.commit()
        finally:
            connection.close()

        original_database = campus_app.DATABASE_PATH
        campus_app.DATABASE_PATH = legacy_database
        try:
            campus_app.initialize_db()
        finally:
            campus_app.DATABASE_PATH = original_database

        connection = campus_app.sqlite3.connect(legacy_database)
        try:
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(student_access_grants)")
            }
        finally:
            connection.close()
        self.assertIn("grant_type", columns)
        self.assertIn("source_resource_id", columns)

    def test_tronc_commun_has_default_majors(self):
        response = self.client.get("/api/majors?level=Tronc%20Commun")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {major["name"] for major in response.get_json()["majors"]},
            {
                "Génie Informatique",
                "Génie Chimique",
                "Mathématiques et Sciences des Données",
                "Génie Électrique et Systèmes Embarqués",
                "Génie Mécanique et Systèmes Industriels",
                "Génie Biologie",
            },
        )

    def test_licence_has_requested_default_majors(self):
        response = self.client.get("/api/majors?level=Licence")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Génie Informatique", {major["name"] for major in response.get_json()["majors"]})

    def test_master_has_requested_default_majors(self):
        response = self.client.get("/api/majors?level=Master")

        self.assertEqual(response.status_code, 200)
        self.assertIn("MST Ingénierie Logicielle et Cybersécurité", {
            major["name"] for major in response.get_json()["majors"]
        })

    def test_cycle_ingenieur_has_requested_default_majors(self):
        response = self.client.get("/api/majors?level=Cycle%20Ing%C3%A9nieur")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Génie Informatique", {major["name"] for major in response.get_json()["majors"]})

    def test_public_base_url_uses_localhost_when_running_locally(self):
        with campus_app.app.test_request_context("/", base_url="http://127.0.0.1:8000"):
            self.assertEqual(
                campus_app.get_public_base_url(),
                "http://127.0.0.1:8000",
            )

    def test_public_base_url_uses_pythonanywhere_by_default(self):
        with campus_app.app.test_request_context("/", base_url="https://mabiblio.pythonanywhere.com"):
            self.assertEqual(
                campus_app.get_public_base_url(),
                "https://mabiblio.pythonanywhere.com",
            )

    def test_public_base_url_honors_explicit_environment_override(self):
        os.environ["MABIBLIO_PUBLIC_URL"] = "https://custom.example/"
        with campus_app.app.test_request_context("/", base_url="https://mabiblio.pythonanywhere.com"):
            self.assertEqual(
                campus_app.get_public_base_url(),
                "https://custom.example",
            )

    def test_verification_email_uses_configured_smtp_with_starttls(self):
        smtp = MagicMock()
        smtp_context = MagicMock()
        smtp_context.__enter__.return_value = smtp
        environment = {
            "MABIBLIO_SMTP_HOST": "smtp.gmail.com",
            "MABIBLIO_SMTP_PORT": "587",
            "MABIBLIO_SMTP_USERNAME": "smtp-user@example.com",
            "MABIBLIO_SMTP_PASSWORD": "fake-smtp-app-password",
            "MABIBLIO_FROM_EMAIL": "smtp-user@example.com",
            "MABIBLIO_PUBLIC_URL": "https://mabiblio.pythonanywhere.com",
        }
        with patch.dict(os.environ, environment, clear=True):
            with patch.object(campus_app.smtplib, "SMTP", return_value=smtp_context) as smtp_factory:
                campus_app.send_student_verification_email("student@example.com", "verification-token")

        smtp_factory.assert_called_once_with("smtp.gmail.com", 587, timeout=15)
        smtp.starttls.assert_called_once_with()
        smtp.login.assert_called_once_with("smtp-user@example.com", "fake-smtp-app-password")
        smtp.send_message.assert_called_once()
        message = smtp.send_message.call_args.args[0]
        self.assertEqual(message["To"], "student@example.com")
        self.assertIn(
            "https://mabiblio.pythonanywhere.com/api/student/verify?token=verification-token",
            message.get_content(),
        )

    def test_verification_email_logs_auth_failure_without_credentials(self):
        smtp = MagicMock()
        smtp.login.side_effect = campus_app.smtplib.SMTPAuthenticationError(
            535,
            b"5.7.8 Authentication Credentials Invalid",
        )
        smtp_context = MagicMock()
        smtp_context.__enter__.return_value = smtp
        environment = {
            "MABIBLIO_SMTP_HOST": "smtp.gmail.com",
            "MABIBLIO_SMTP_PORT": "587",
            "MABIBLIO_SMTP_USERNAME": "private-smtp-user@example.com",
            "MABIBLIO_SMTP_PASSWORD": "private-smtp-password",
            "MABIBLIO_FROM_EMAIL": "sender@example.com",
        }
        with patch.dict(os.environ, environment, clear=True):
            with patch.object(campus_app.smtplib, "SMTP", return_value=smtp_context):
                with self.assertLogs(campus_app.app.logger, level="ERROR") as captured:
                    with self.assertRaises(RuntimeError) as raised:
                        campus_app.send_student_verification_email("student@example.com", "token")

        self.assertEqual(
            str(raised.exception),
            "Impossible d’envoyer l’e-mail de vérification. Vérifiez la configuration SMTP.",
        )
        self.assertIn("SMTPAuthenticationError", captured.output[0])
        self.assertIn("535", captured.output[0])
        self.assertNotIn("private-smtp-user@example.com", captured.output[0])
        self.assertNotIn("private-smtp-password", captured.output[0])
        smtp.send_message.assert_not_called()

    def test_registration_requires_email_verification_before_login(self):
        invalid_username = self.client.post(
            "/api/student/register",
            json={"username": "ab", "email": "new@example.com", "password": "secure-student-password"},
        )
        self.assertEqual(invalid_username.status_code, 400)
        with patch.dict(os.environ, {
            "MABIBLIO_SMTP_HOST": "smtp.example.test",
            "MABIBLIO_FROM_EMAIL": "noreply@example.test",
        }):
            with patch.object(campus_app, "send_student_verification_email") as send_email:
                response = self.client.post(
                    "/api/student/register",
                    json={
                        "username": "newstudent",
                        "email": "new@example.com",
                        "password": "secure-student-password",
                    },
                )
        self.assertEqual(response.status_code, 202)
        token = send_email.call_args.args[1]
        before_verification = self.client.post(
            "/api/student/session",
            json={"email": "new@example.com", "password": "secure-student-password"},
        )
        self.assertEqual(before_verification.status_code, 403)

        verified = self.client.get(f"/api/student/verify?token={token}")
        self.assertIn("emailVerified=1", verified.location)
        login = self.client.post(
            "/api/student/session",
            json={"identifier": "newstudent", "password": "secure-student-password"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.get_json()["authenticated"])
        self.assertEqual(login.get_json()["username"], "newstudent")
        with patch.dict(os.environ, {
            "MABIBLIO_SMTP_HOST": "smtp.example.test",
            "MABIBLIO_FROM_EMAIL": "noreply@example.test",
        }):
            duplicate_username = self.client.post(
                "/api/student/register",
                json={
                    "username": "NEWSTUDENT",
                    "email": "another@example.com",
                    "password": "secure-student-password",
                },
            )
        self.assertEqual(duplicate_username.status_code, 409)

    def test_password_reset_returns_existing_verified_user_to_login(self):
        self.create_verified_student()
        with patch.dict(os.environ, {
            "MABIBLIO_SMTP_HOST": "smtp.example.test",
            "MABIBLIO_FROM_EMAIL": "noreply@example.test",
        }):
            with patch.object(campus_app, "send_student_password_reset_email") as send_email:
                response = self.client.post(
                    "/api/student/password/forgot",
                    json={"identifier": "student@example.com"},
                )

        self.assertEqual(response.status_code, 202)
        send_email.assert_called_once()
        token = send_email.call_args.args[1]
        reset = self.client.post(
            "/api/student/password/reset",
            json={"token": token, "password": "replacement-password"},
        )
        self.assertEqual(reset.status_code, 200)
        login = self.client.post(
            "/api/student/session",
            json={"email": "student@example.com", "password": "replacement-password"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.get_json()["authenticated"])

    def test_password_reset_does_not_reveal_unknown_account(self):
        response = self.client.post(
            "/api/student/password/forgot",
            json={"identifier": "missing@example.com"},
        )
        self.assertEqual(response.status_code, 202)
        self.assertIn("Si un compte vérifié", response.get_json()["message"])

    def test_three_approved_unique_pdfs_unlock_student_downloads(self):
        self.create_verified_student()
        ids = []
        for index in range(3):
            upload = self.upload_course(filename=f"notes-{index}.pdf", title=f"Notes {index}")
            self.assertEqual(upload.status_code, 201)
            resource_id = upload.get_json()["id"]
            ids.append(resource_id)
            self.assertEqual(self.client.get("/api/resources").get_json()["total"], index)
            review = self.approve(resource_id)
            self.assertEqual(review.status_code, 200)

        account = self.client.get("/api/student/account").get_json()
        self.assertTrue(account["canDownloadStudentContributions"])
        self.assertEqual(account["approvedForNextAccess"], 0)
        self.assertEqual(account["remainingContributions"], 3)
        expires = datetime.fromisoformat(account["accessUntil"])
        self.assertGreater(expires, datetime.now(timezone.utc) + timedelta(days=2, hours=23))
        preview = self.client.get(f"/api/resources/{ids[0]}/preview")
        self.assertEqual(preview.status_code, 200)
        preview.close()
        download = self.client.get(f"/api/resources/{ids[0]}/download")
        self.assertEqual(download.status_code, 200)
        download.close()

    def test_pending_student_submission_grants_access_but_stays_private_until_approval(self):
        self.create_verified_student()
        existing_upload = self.upload_course(filename="first-student.pdf", title="First student's notes")
        existing_id = existing_upload.get_json()["id"]
        self.assertEqual(self.approve(existing_id).status_code, 200)

        self.client.delete("/api/student/session")
        self.create_verified_student(email="another-student@example.com")
        self.assertFalse(self.client.get("/api/student/account").get_json()["canDownloadStudentContributions"])

        pending = self.upload_course(filename="second-student.pdf", title="Second student's notes")
        self.assertEqual(pending.status_code, 201)
        pending_id = pending.get_json()["id"]
        self.assertIn("accès aux téléchargements est activé", pending.get_json()["message"])
        self.assertGreater(
            datetime.fromisoformat(pending.get_json()["accessUntil"]),
            datetime.now(timezone.utc) + timedelta(days=2, hours=23),
        )
        self.assertTrue(self.client.get("/api/student/account").get_json()["canDownloadStudentContributions"])

        public_resources = self.client.get("/api/resources?limit=100").get_json()
        self.assertEqual(public_resources["total"], 1)
        self.assertEqual([resource["id"] for resource in public_resources["resources"]], [existing_id])
        self.assertEqual(self.client.get(f"/api/resources/{pending_id}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/resources/{pending_id}/preview").status_code, 404)
        self.assertEqual(self.client.get(f"/api/resources/{pending_id}/download").status_code, 404)
        existing_download = self.client.get(f"/api/resources/{existing_id}/download")
        self.assertEqual(existing_download.status_code, 200)
        existing_download.close()

        rejection = self.admin_client.post(
            f"/api/admin/resources/{pending_id}/review",
            json={"status": "rejected"},
        )
        self.assertEqual(rejection.status_code, 200)
        self.assertTrue(rejection.get_json()["accessRevoked"])
        self.assertFalse(self.client.get("/api/student/account").get_json()["canDownloadStudentContributions"])
        self.assertEqual(self.client.get(f"/api/resources/{existing_id}/download").status_code, 403)

        deleted_pending = self.upload_course(filename="third-student.pdf", title="Third student's notes")
        deleted_pending_id = deleted_pending.get_json()["id"]
        self.assertTrue(self.client.get("/api/student/account").get_json()["canDownloadStudentContributions"])
        deleted = self.admin_client.delete(f"/api/admin/resources/{deleted_pending_id}")
        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(self.client.get("/api/student/account").get_json()["canDownloadStudentContributions"])

    def test_student_upload_accepts_images_and_images_count_toward_access(self):
        self.create_verified_student()
        image_data = bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000d49444154789c636000020000050001a5f645400000000049454e44ae426082"
        )
        image_upload = self.client.post(
            "/api/resources",
            data={
                "title": "Lecture diagram",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "file": (io.BytesIO(image_data), "diagram.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(image_upload.status_code, 201)
        image_id = image_upload.get_json()["id"]
        self.assertEqual(self.approve(image_id).status_code, 200)

        with campus_app.connect_db() as connection:
            image = connection.execute(
                "SELECT file_type, file_mime FROM resources WHERE id = ?",
                (image_id,),
            ).fetchone()
        self.assertEqual(image["file_type"], "PNG")
        self.assertEqual(image["file_mime"], "image/png")

        with campus_app.connect_db() as connection:
            connection.execute(
                "UPDATE resources SET file_type = 'PDF', file_mime = 'application/pdf' WHERE id = ?",
                (image_id,),
            )
        image_metadata = self.client.get(f"/api/resources/{image_id}").get_json()["resource"]
        self.assertEqual(image_metadata["fileType"], "PNG")
        self.assertEqual(image_metadata["previewType"], "image")
        preview = self.client.get(f"/api/resources/{image_id}/preview")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.mimetype, "image/png")
        self.assertNotIn("attachment", preview.headers["Content-Disposition"])
        self.assertEqual(preview.data, image_data)
        preview.close()

        preview = self.admin_client.get(f"/api/admin/resources/{image_id}/preview")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.mimetype, "image/png")
        self.assertEqual(preview.data, image_data)
        preview.close()

        for index in range(2):
            upload = self.upload_course(filename=f"notes-{index}.pdf", title=f"Notes {index}")
            self.assertEqual(upload.status_code, 201)
            self.assertEqual(self.approve(upload.get_json()["id"]).status_code, 200)
        account = self.client.get("/api/student/account").get_json()
        self.assertTrue(account["canDownloadStudentContributions"])

    def test_student_contributions_can_be_previewed_without_download_access(self):
        self.create_verified_student()
        image_resources = []
        for image_format, extension, expected_mime in (
            ("PNG", "png", "image/png"),
            ("JPEG", "jpg", "image/jpeg"),
        ):
            image_buffer = io.BytesIO()
            Image.new("RGB", (4, 4), "white").save(image_buffer, format=image_format)
            upload = self.client.post(
                "/api/resources",
                data={
                    "title": f"Image {image_format}",
                    "academicLevel": "Licence",
                    "major": "Computer Science",
                    "category": "Courses",
                    "academicYear": "2025–2026",
                    "semester": "S1",
                    "module": "Linear Algebra",
                    "documentType": "Course",
                    "file": (io.BytesIO(image_buffer.getvalue()), f"diagram.{extension}"),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(upload.status_code, 201)
            resource_id = upload.get_json()["id"]
            self.assertEqual(self.approve(resource_id).status_code, 200)
            image_resources.append((resource_id, expected_mime))

        pdf_upload = self.upload_course(filename="shared-notes.pdf")
        self.assertEqual(pdf_upload.status_code, 201)
        pdf_id = pdf_upload.get_json()["id"]
        self.assertEqual(self.approve(pdf_id).status_code, 200)

        self.create_verified_student(email="viewer@example.com")
        for resource_id, expected_mime in image_resources:
            preview = self.client.get(f"/api/resources/{resource_id}/preview")
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(preview.mimetype, expected_mime)
            preview.close()
            self.assertEqual(
                self.client.get(f"/api/resources/{resource_id}/download").status_code,
                403,
            )

        thumbnail = self.client.get(f"/api/resources/{pdf_id}/thumbnail")
        self.assertEqual(thumbnail.status_code, 200)
        self.assertEqual(thumbnail.mimetype, "image/png")
        thumbnail.close()
        self.assertEqual(self.client.get(f"/api/resources/{pdf_id}/download").status_code, 403)

    def test_student_camera_pages_are_saved_as_one_multipage_pdf(self):
        self.create_verified_student()
        image_buffer = io.BytesIO()
        Image.new("RGB", (4, 4), "white").save(image_buffer, format="PNG")
        image_data = image_buffer.getvalue()
        response = self.client.post(
            "/api/resources",
            data={
                "title": "Photos de cours",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "cameraPages": [
                    (io.BytesIO(image_data), "page-1.png"),
                    (io.BytesIO(image_data), "page-2.png"),
                ],
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201, response.get_json())
        payload = response.get_json()
        self.assertEqual(payload["pageCount"], 2)
        with campus_app.connect_db() as connection:
            row = connection.execute(
                "SELECT file_path, file_name, file_type FROM resources WHERE id = ?",
                (payload["id"],),
            ).fetchone()
        self.assertEqual(row["file_name"], "camera-pages.pdf")
        self.assertEqual(row["file_type"], "PDF")
        stored_pdf = (campus_app.UPLOAD_DIR / row["file_path"]).read_bytes()
        self.assertEqual(len(PdfReader(io.BytesIO(stored_pdf)).pages), 2)

    def test_student_camera_pages_reject_more_than_ten_photos(self):
        self.create_verified_student()
        image_buffer = io.BytesIO()
        Image.new("RGB", (2, 2), "white").save(image_buffer, format="PNG")
        image_data = image_buffer.getvalue()
        response = self.client.post(
            "/api/resources",
            data={
                "title": "Too many pages",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "cameraPages": [
                    (io.BytesIO(image_data), f"page-{index}.png")
                    for index in range(11)
                ],
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("jusqu’à 10 photos", response.get_json()["error"])
        self.assertEqual(self.client.get("/api/resources").get_json()["total"], 0)

    def test_student_upload_rejects_video_files(self):
        self.create_verified_student()
        response = self.upload_course(
            filename="lecture.mp4",
            pdf_data=b"not a real video, but the extension identifies it",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("fichiers vidéo ne sont pas acceptés", response.get_json()["error"])
        self.assertEqual(self.client.get("/api/resources").get_json()["total"], 0)

    def test_student_can_upload_more_than_ten_files_in_one_batch(self):
        student_id = self.create_verified_student()
        uploads = [
            (io.BytesIO(self.make_pdf(width=80 + index)), f"chapter-{index}.pdf")
            for index in range(12)
        ]
        response = self.client.post(
            "/api/resources",
            data={
                "title": "",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "files": uploads,
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201, response.get_json())
        payload = response.get_json()
        self.assertEqual(payload["count"], 12)
        self.assertEqual(payload["placementCount"], 12)
        with campus_app.connect_db() as connection:
            resources = connection.execute(
                """
                SELECT title, file_name, status, upload_group_id
                FROM resources WHERE owner_id = ? ORDER BY id
                """,
                (student_id,),
            ).fetchall()
            grants = connection.execute(
                """
                SELECT COUNT(*) FROM student_access_grants
                WHERE student_id = ? AND grant_type = 'submission'
                """,
                (student_id,),
            ).fetchone()[0]
        self.assertEqual(len(resources), 12)
        self.assertEqual({row["status"] for row in resources}, {"pending"})
        self.assertEqual(
            {row["title"] for row in resources},
            {f"chapter-{index}" for index in range(12)},
        )
        self.assertEqual(len({row["upload_group_id"] for row in resources}), 12)
        self.assertEqual(grants, 12)

    def test_student_file_batch_is_rejected_atomically_when_it_contains_a_video(self):
        self.create_verified_student()
        response = self.client.post(
            "/api/resources",
            data={
                "title": "",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "files": [
                    (io.BytesIO(self.make_pdf()), "valid-notes.pdf"),
                    (io.BytesIO(b"video data"), "lecture.mp4"),
                ],
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("fichiers vidéo ne sont pas acceptés", response.get_json()["error"])
        with campus_app.connect_db() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM resources").fetchone()[0],
                0,
            )
        self.assertEqual(list(campus_app.UPLOAD_DIR.iterdir()), [])

    def test_student_exam_batch_accepts_a_separate_correction_for_each_file(self):
        self.create_verified_student()
        response = self.client.post(
            "/api/resources",
            data={
                "title": "",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Exams",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Exam",
                "examType": "Normal Session",
                "files": [
                    (io.BytesIO(self.make_pdf(width=80)), "exam-one.pdf"),
                    (io.BytesIO(self.make_pdf(width=90)), "exam-two.pdf"),
                ],
                "correction_0": (io.BytesIO(self.make_pdf(width=100)), "solution-one.pdf"),
                "correction_1": (io.BytesIO(self.make_pdf(width=110)), "solution-two.pdf"),
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201, response.get_json())
        payload = response.get_json()
        self.assertEqual(payload["count"], 2)
        with campus_app.connect_db() as connection:
            rows = connection.execute(
                """
                SELECT file_name, correction_name, correction_path
                FROM resources WHERE owner_id IS NOT NULL ORDER BY id
                """
            ).fetchall()
        self.assertEqual(
            [(row["file_name"], row["correction_name"]) for row in rows],
            [
                ("exam-one.pdf", "solution-one.pdf"),
                ("exam-two.pdf", "solution-two.pdf"),
            ],
        )
        self.assertNotEqual(rows[0]["correction_path"], rows[1]["correction_path"])
        for resource_id in payload["resourceIds"]:
            preview = self.admin_client.get(
                f"/api/admin/resources/{resource_id}/correction/preview"
            )
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(len(PdfReader(io.BytesIO(preview.data)).pages), 1)
            preview.close()

    def test_legacy_jpg_metadata_is_inferred_for_student_thumbnails(self):
        self.create_verified_student()
        upload = self.upload_course(
            filename="exam-scan.jpg",
            pdf_data=b"\xff\xd8\xfflegacy-jpeg-data",
            title="Scanned exam",
            category="Exams",
        )
        self.assertEqual(upload.status_code, 201)
        resource_id = upload.get_json()["id"]
        self.assertEqual(self.approve(resource_id).status_code, 200)

        with campus_app.connect_db() as connection:
            connection.execute(
                "UPDATE resources SET file_type = 'PDF', file_mime = 'application/pdf' WHERE id = ?",
                (resource_id,),
            )

        resource = self.client.get(
            "/api/resources?studentContributions=1&limit=10"
        ).get_json()["resources"][0]
        self.assertEqual(resource["id"], resource_id)
        self.assertEqual(resource["fileType"], "JPG")
        self.assertEqual(resource["previewType"], "image")
        preview = self.client.get(f"/api/resources/{resource_id}/preview")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.mimetype, "image/jpeg")
        self.assertNotIn("attachment", preview.headers["Content-Disposition"])
        preview.close()

    def test_student_multimajor_submission_is_moderated_as_one_listing(self):
        with campus_app.connect_db() as connection:
            connection.execute(
                "INSERT INTO majors (academic_level, name) VALUES (?, ?)",
                ("Licence", "Software Engineering"),
            )
        self.create_verified_student()
        document_data = self.make_pdf()
        upload = self.client.post(
            "/api/resources",
            data={
                "title": "Shared course",
                "academicLevel": "Licence",
                "majors": ["Computer Science", "Software Engineering"],
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "file": (io.BytesIO(document_data), "shared-course.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 201)
        payload = upload.get_json()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["placementCount"], 2)

        pending = self.admin_client.get("/api/admin/resources?status=pending").get_json()["resources"]
        self.assertEqual(len(pending), 2)
        self.assertEqual(set(pending[0]["majors"]), {"Computer Science", "Software Engineering"})
        self.assertEqual(self.approve(payload["resourceIds"][1]).status_code, 200)

        public = self.client.get("/api/resources?category=Courses&limit=100").get_json()
        self.assertEqual(public["total"], 1)
        self.assertEqual(len(public["resources"]), 1)
        for major in ("Computer Science", "Software Engineering"):
            listing = self.client.get(
                f"/api/resources?category=Courses&major={major.replace(' ', '%20')}&limit=100"
            ).get_json()
            self.assertEqual(listing["total"], 1)

        second = self.client.post(
            "/api/resources",
            data={
                "title": "Repeated submission",
                "academicLevel": "Licence",
                "majors": ["Computer Science"],
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "file": (io.BytesIO(document_data), "same-bytes.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(second.status_code, 201)
        self.assertEqual(
            self.admin_client.post(
                f"/api/admin/resources/{second.get_json()['id']}/review",
                json={"status": "rejected"},
            ).status_code,
            200,
        )
        with campus_app.connect_db() as connection:
            rows = connection.execute(
                "SELECT status, file_path, upload_group_id FROM resources ORDER BY id"
            ).fetchall()
            grants = connection.execute(
                "SELECT source_resource_id FROM student_access_grants WHERE grant_type = 'submission'"
            ).fetchall()
        self.assertEqual({row["status"] for row in rows[:2]}, {"approved"})
        self.assertEqual(rows[0]["file_path"], rows[2]["file_path"])
        self.assertNotEqual(rows[0]["upload_group_id"], rows[2]["upload_group_id"])
        self.assertEqual(len(grants), 1)
        self.assertEqual(grants[0]["source_resource_id"], payload["id"])

    def test_admin_can_edit_pending_and_approved_student_submission_metadata(self):
        student_id = self.create_verified_student()
        with campus_app.connect_db() as connection:
            connection.execute(
                "INSERT INTO majors (academic_level, name) VALUES (?, ?)",
                ("Licence", "Software Engineering"),
            )
            connection.execute(
                "INSERT INTO majors (academic_level, name) VALUES (?, ?)",
                ("Licence", "Data Science"),
            )
        upload = self.client.post(
            "/api/resources",
            data={
                "title": "Original title",
                "academicLevel": "Licence",
                "majors": ["Computer Science", "Software Engineering"],
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "file": (io.BytesIO(self.make_pdf()), "original.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 201)
        group_ids = upload.get_json()["resourceIds"]
        with campus_app.connect_db() as connection:
            original_path = connection.execute(
                "SELECT file_path FROM resources WHERE id = ?",
                (group_ids[0],),
            ).fetchone()["file_path"]

        updated = self.admin_client.put(
            f"/api/admin/resources/{group_ids[0]}/metadata",
            json={
                "title": "Corrected title",
                "academicLevel": "Licence",
                "majors": ["Software Engineering", "Data Science"],
                "category": "Others",
                "academicYear": "2025–2026",
                "semester": "S2",
                "module": "New module",
                "documentType": "Other",
                "examType": "",
            },
        )
        self.assertEqual(updated.status_code, 200)
        with campus_app.connect_db() as connection:
            rows = connection.execute(
                "SELECT id, title, major, category, semester, module, file_path FROM resources"
            ).fetchall()
            grant = connection.execute(
                "SELECT source_resource_id FROM student_access_grants WHERE student_id = ? AND grant_type = 'submission'",
                (student_id,),
            ).fetchone()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "Corrected title")
        self.assertEqual(rows[0]["major"], "Software Engineering")
        self.assertEqual({row["major"] for row in rows}, {"Software Engineering", "Data Science"})
        self.assertEqual(rows[0]["category"], "Others")
        self.assertEqual(rows[0]["semester"], "S2")
        self.assertEqual(rows[0]["module"], "New module")
        self.assertEqual(rows[0]["file_path"], original_path)
        self.assertTrue(all(row["file_path"] == original_path for row in rows))
        self.assertEqual(grant["source_resource_id"], rows[0]["id"])

        self.assertEqual(self.approve(rows[0]["id"]).status_code, 200)
        approved_edit = self.admin_client.put(
            f"/api/admin/resources/{rows[0]['id']}/metadata",
            json={
                "title": "Corrected after approval",
                "academicLevel": "Licence",
                "majors": ["Software Engineering", "Data Science"],
                "category": "Others",
                "academicYear": "2025–2026",
                "semester": "S2",
                "module": "New module",
                "documentType": "Other",
            },
        )
        self.assertEqual(approved_edit.status_code, 200)
        public = self.client.get(
            "/api/resources?studentContributions=1&category=Others&limit=100"
        ).get_json()
        self.assertEqual(public["total"], 1)
        self.assertEqual(public["resources"][0]["title"], "Corrected after approval")
        with campus_app.connect_db() as connection:
            statuses = connection.execute(
                "SELECT DISTINCT status FROM resources WHERE upload_group_id = "
                "(SELECT upload_group_id FROM resources WHERE id = ?)",
                (rows[0]["id"],),
            ).fetchall()
        self.assertEqual({row["status"] for row in statuses}, {"approved"})

        self.assertEqual(
            self.admin_client.post(
                f"/api/admin/resources/{rows[0]['id']}/review",
                json={"status": "rejected"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.admin_client.put(
                f"/api/admin/resources/{rows[0]['id']}/metadata",
                json={
                    "title": "Too late",
                    "academicLevel": "Licence",
                    "majors": ["Software Engineering"],
                    "category": "Others",
                    "academicYear": "2025–2026",
                    "semester": "S2",
                    "module": "New module",
                    "documentType": "Other",
                },
            ).status_code,
            409,
        )

    def test_student_upload_accepts_encrypted_pdf_for_admin_review(self):
        self.create_verified_student()
        upload = self.upload_course(
            filename="protected-notes.pdf",
            pdf_data=self.make_pdf(password="review-password"),
        )

        self.assertEqual(upload.status_code, 201)
        self.assertIsNone(upload.get_json()["pageCount"])
        pending = self.admin_client.get("/api/admin/resources?status=pending").get_json()["resources"]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["fileName"], "protected-notes.pdf")

    def test_student_upload_accepts_other_file_types_as_private_attachments(self):
        self.create_verified_student()
        document_data = b"PK\x03\x04sample word-processing document"
        upload = self.upload_course(
            filename="lecture-notes.docx",
            pdf_data=document_data,
            title="Lecture notes",
        )

        self.assertEqual(upload.status_code, 201)
        resource_id = upload.get_json()["id"]
        self.assertEqual(upload.get_json()["status"], "pending")
        pending = self.admin_client.get("/api/admin/resources?status=pending").get_json()["resources"]
        self.assertEqual(pending[0]["fileType"], "DOCX")
        self.assertEqual(pending[0]["previewType"], "download")
        self.assertEqual(
            self.client.get(f"/api/resources/{resource_id}/preview").status_code,
            404,
        )

        preview = self.admin_client.get(f"/api/admin/resources/{resource_id}/preview")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.mimetype, "application/octet-stream")
        self.assertIn("attachment", preview.headers["Content-Disposition"])
        self.assertEqual(preview.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(preview.data, document_data)
        preview.close()

    def test_student_module_selection_is_limited_to_existing_modules_per_major(self):
        official = self.admin_client.post(
            "/api/admin/resources",
            data={
                "title": "Existing module resource",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "file": (io.BytesIO(self.make_pdf()), "existing-module.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(official.status_code, 201)
        with campus_app.connect_db() as connection:
            connection.execute(
                "INSERT INTO majors (academic_level, name) VALUES (?, ?)",
                ("Licence", "Software Engineering"),
            )
        self.create_verified_student()

        invalid_module = self.client.post(
            "/api/resources",
            data={
                "title": "Unknown module",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Not an existing module",
                "documentType": "Course",
                "file": (io.BytesIO(self.make_pdf(width=80)), "unknown-module.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(invalid_module.status_code, 400)

        first_module = self.client.post(
            "/api/resources",
            data={
                "title": "First module",
                "academicLevel": "Licence",
                "major": "Software Engineering",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "First module in this major",
                "documentType": "Course",
                "file": (io.BytesIO(self.make_pdf(width=81)), "first-module.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(first_module.status_code, 201)

    def test_student_can_share_and_search_a_general_document_without_major_or_module(self):
        self.create_verified_student()

        upload = self.client.post(
            "/api/resources",
            data={
                "title": "Campus orientation guide",
                "academicLevel": "Licence",
                "generalDocument": "1",
                "category": "Others",
                "academicYear": "2025–2026",
                "semester": "S1",
                "documentType": "Other",
                "file": (io.BytesIO(self.make_pdf()), "orientation-guide.pdf"),
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(upload.status_code, 201, upload.get_json())
        self.assertIn("sans filière ni module", upload.get_json()["message"])
        self.assertEqual(upload.get_json()["placementCount"], 1)
        resource_id = upload.get_json()["id"]
        self.assertEqual(self.approve(resource_id).status_code, 200)

        shared_documents = self.client.get(
            "/api/resources?studentContributions=1&limit=100"
        ).get_json()
        self.assertEqual(shared_documents["total"], 1)
        self.assertEqual(shared_documents["resources"][0]["id"], resource_id)

        edit = self.admin_client.put(
            f"/api/admin/resources/{resource_id}/metadata",
            json={
                "title": "Campus orientation guide",
                "academicLevel": "Licence",
                "majors": [],
                "category": "Others",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "",
                "documentType": "Other",
                "examType": "",
            },
        )
        self.assertEqual(edit.status_code, 200, edit.get_json())

        results = self.client.get(
            "/api/resources?studentContributions=1&search=orientation&limit=100"
        ).get_json()
        self.assertEqual(results["total"], 1)
        self.assertEqual(results["resources"][0]["id"], resource_id)
        self.assertEqual(results["resources"][0]["major"], "")
        self.assertEqual(results["resources"][0]["module"], "")

    def test_student_categories_keep_their_sections_and_others_go_to_student_documents(self):
        self.create_verified_student()

        first_course = self.upload_course(filename="first-course.pdf", title="First course")
        self.assertEqual(first_course.status_code, 201)
        self.assertEqual(self.approve(first_course.get_json()["id"]).status_code, 200)

        second_course = self.upload_course(filename="second-course.pdf", title="Second course")
        self.assertEqual(second_course.status_code, 201)
        self.assertEqual(self.approve(second_course.get_json()["id"]).status_code, 200)

        other_document = self.upload_course(
            filename="student-handout.docx",
            pdf_data=b"student-uploaded-other-file",
            title="Student handout",
            category="Others",
        )
        self.assertEqual(other_document.status_code, 201)
        account = self.client.get("/api/student/account").get_json()
        self.assertTrue(account["canDownloadStudentContributions"])

        pending_id = other_document.get_json()["id"]
        self.assertEqual(
            self.client.get(f"/api/resources/{pending_id}").status_code,
            404,
        )
        self.assertEqual(
            self.client.get("/api/resources?studentContributions=1&category=Others").get_json()["total"],
            0,
        )

        self.assertEqual(self.approve(pending_id).status_code, 200)
        student_courses = self.client.get(
            "/api/resources?studentContributions=1&category=Courses"
        ).get_json()
        student_others = self.client.get(
            "/api/resources?studentContributions=1&category=Others"
        ).get_json()
        self.assertEqual(student_courses["total"], 2)
        self.assertEqual(student_others["total"], 1)
        self.assertEqual(student_others["resources"][0]["id"], pending_id)
        self.assertTrue(student_others["resources"][0]["studentContribution"])

    def test_student_documents_feed_includes_admin_files_and_gates_download_by_entry_point(self):
        publication = self.admin_client.post(
            "/api/admin/resources",
            data={
                "title": "Official algebra notes",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "files": (io.BytesIO(self.make_pdf()), "official-algebra.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(publication.status_code, 201, publication.get_json())
        resource_id = publication.get_json()["id"]

        self.client.delete("/api/student/session")
        feed = self.client.get("/api/resources?studentContributions=1&limit=100").get_json()
        self.assertEqual(feed["total"], 1)
        resource = feed["resources"][0]
        self.assertEqual(resource["id"], resource_id)
        self.assertFalse(resource["studentContribution"])
        self.assertTrue(resource["downloadLocked"])
        self.assertTrue(resource["requiresSignIn"])
        self.assertEqual(
            self.client.get(resource["studentDownloadUrl"]).status_code,
            401,
        )

        self.create_verified_student()
        feed_resource = self.client.get(
            "/api/resources?studentContributions=1&limit=100"
        ).get_json()["resources"][0]
        self.assertTrue(feed_resource["downloadLocked"])
        self.assertFalse(feed_resource["requiresSignIn"])
        self.assertEqual(self.client.get(feed_resource["studentDownloadUrl"]).status_code, 403)

        shared = self.upload_course(filename="shared-notes.pdf", title="Shared notes")
        self.assertEqual(shared.status_code, 201)
        downloaded = self.client.get(feed_resource["studentDownloadUrl"])
        self.assertEqual(downloaded.status_code, 200)
        downloaded.close()

    def test_student_documents_feed_sorts_by_downloads_then_document_views(self):
        published_ids = []
        for index in range(3):
            publication = self.admin_client.post(
                "/api/admin/resources",
                data={
                    "title": f"Popular course {index}",
                    "academicLevel": "Licence",
                    "major": "Computer Science",
                    "category": "Courses",
                    "academicYear": "2025–2026",
                    "semester": "S1",
                    "module": "Linear Algebra",
                    "documentType": "Course",
                    "files": (
                        io.BytesIO(self.make_pdf(width=72 + index)),
                        f"popular-course-{index}.pdf",
                    ),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(publication.status_code, 201, publication.get_json())
            published_ids.append(publication.get_json()["id"])

        with campus_app.connect_db() as connection:
            connection.executemany(
                "UPDATE resources SET download_count = ?, viewer_count = ? WHERE id = ?",
                [
                    (1, 50, published_ids[0]),
                    (8, 1, published_ids[1]),
                    (8, 5, published_ids[2]),
                ],
            )

        feed = self.client.get("/api/resources?studentContributions=1&limit=10").get_json()
        self.assertEqual(
            [resource["id"] for resource in feed["resources"]],
            [published_ids[2], published_ids[1], published_ids[0]],
        )

    def test_student_documents_feed_can_prioritize_latest_exams_with_a_five_item_limit(self):
        self.create_verified_student()
        documents = [
            ("Exam", "Newest exam", "2026-03-01T00:00:00+00:00"),
            ("Course", "Newest course", "2026-04-01T00:00:00+00:00"),
            ("Exam", "Older exam", "2026-02-01T00:00:00+00:00"),
            ("Course", "Older course", "2026-03-15T00:00:00+00:00"),
            ("Exam", "Oldest exam", "2026-01-01T00:00:00+00:00"),
            ("Course", "Oldest course", "2026-02-15T00:00:00+00:00"),
            ("Course", "Excluded course", "2026-01-15T00:00:00+00:00"),
        ]
        published_ids = []
        for index, (category, title, created_at) in enumerate(documents):
            upload = self.upload_course(
                filename=f"priority-{index}.pdf",
                title=title,
                category="Exams" if category == "Exam" else "Courses",
            )
            self.assertEqual(upload.status_code, 201, upload.get_json())
            resource_id = upload.get_json()["id"]
            self.assertEqual(self.approve(resource_id).status_code, 200)
            published_ids.append((resource_id, created_at))

        with campus_app.connect_db() as connection:
            connection.executemany(
                "UPDATE resources SET created_at = ? WHERE id = ?",
                [(created_at, resource_id) for resource_id, created_at in published_ids],
            )

        feed = self.client.get(
            "/api/resources?studentContributions=1&prioritizeExams=1&limit=5"
        ).get_json()
        self.assertEqual(feed["total"], len(documents))
        self.assertEqual(
            [resource["title"] for resource in feed["resources"]],
            ["Newest exam", "Older exam", "Oldest exam", "Newest course", "Older course"],
        )

    def test_repeated_student_uploads_keep_separate_submissions_and_reuse_file_storage(self):
        self.create_verified_student()
        original_data = self.make_pdf(width=72)
        first = self.upload_course(filename="same-name.pdf", pdf_data=original_data)
        self.assertEqual(first.status_code, 201)

        same_name_different_content = self.upload_course(
            filename="same-name.pdf",
            pdf_data=self.make_pdf(width=90),
        )
        self.assertEqual(same_name_different_content.status_code, 201)
        exact_duplicate = self.upload_course(filename="renamed-copy.pdf", pdf_data=original_data)
        self.assertEqual(exact_duplicate.status_code, 201)
        self.assertEqual(len(self.admin_client.get("/api/admin/resources?status=pending").get_json()["resources"]), 3)
        with campus_app.connect_db() as connection:
            rows = connection.execute(
                "SELECT file_path, upload_group_id FROM resources ORDER BY id"
            ).fetchall()
        self.assertEqual(rows[0]["file_path"], rows[2]["file_path"])
        self.assertNotEqual(rows[0]["upload_group_id"], rows[2]["upload_group_id"])
        self.assertEqual(len({row["file_path"] for row in rows}), 2)
        self.assertEqual(len(list(campus_app.UPLOAD_DIR.iterdir())), 2)

    def test_expired_access_can_be_renewed_with_three_new_approved_pdfs(self):
        student_id = self.create_verified_student()
        first_ids = []
        for index in range(3):
            upload = self.upload_course(filename=f"initial-{index}.pdf", title=f"Initial {index}")
            first_ids.append(upload.get_json()["id"])
            self.assertEqual(self.approve(first_ids[-1]).status_code, 200)

        with campus_app.connect_db() as connection:
            connection.execute(
                "UPDATE student_access_grants SET expires_at = ? WHERE student_id = ?",
                ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), student_id),
            )
        expired = self.client.get("/api/student/account").get_json()
        self.assertFalse(expired["canDownloadStudentContributions"])
        self.assertEqual(self.client.get(f"/api/resources/{first_ids[0]}/download").status_code, 403)

        for index in range(3):
            upload = self.upload_course(filename=f"renewal-{index}.pdf", title=f"Renewal {index}")
            self.assertEqual(upload.status_code, 201)
            review = self.approve(upload.get_json()["id"])
            self.assertEqual(review.status_code, 200)
        renewed = self.client.get("/api/student/account").get_json()
        self.assertTrue(renewed["canDownloadStudentContributions"])
        self.assertGreater(
            datetime.fromisoformat(renewed["accessUntil"]),
            datetime.now(timezone.utc) + timedelta(days=2, hours=23),
        )

    def test_admin_can_publish_the_same_file_twice_regardless_of_type(self):
        duplicate_files = [
            ("same-notes.pdf", self.make_pdf()),
            ("same-notes.docx", b"duplicate document bytes"),
        ]
        published_ids = []
        for filename, file_data in duplicate_files:
            for _ in range(2):
                response = self.admin_client.post(
                    "/api/admin/resources",
                    data={
                        "title": "Repeated publication",
                        "academicLevel": "Licence",
                        "major": "Computer Science",
                        "category": "Courses",
                        "academicYear": "2025–2026",
                        "semester": "S1",
                        "module": "Linear Algebra",
                        "documentType": "Course",
                        "file": (io.BytesIO(file_data), filename),
                    },
                    content_type="multipart/form-data",
                )
                self.assertEqual(response.status_code, 201)
                published_ids.extend(response.get_json()["resourceIds"])

        published = self.client.get(
            "/api/resources?category=Courses&limit=100"
        ).get_json()
        self.assertEqual(published["total"], 4)
        self.assertEqual(
            {resource["id"] for resource in published["resources"]},
            set(published_ids),
        )
        with campus_app.connect_db() as connection:
            rows = connection.execute(
                "SELECT DISTINCT file_path, upload_group_id FROM resources ORDER BY file_path, upload_group_id"
            ).fetchall()
        self.assertEqual(len(rows), 4)
        self.assertEqual(len({row["file_path"] for row in rows}), 2)
        self.assertEqual(len(list(campus_app.UPLOAD_DIR.iterdir())), 2)

    def test_admin_bulk_uploads_pdfs_and_images_across_selected_majors(self):
        with campus_app.connect_db() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO majors (academic_level, name) VALUES (?, ?)",
                ("Licence", "Software Engineering"),
            )

        response = self.admin_client.post(
            "/api/admin/resources",
            data={
                "bulk": "1",
                "title": "",
                "academicLevel": "Licence",
                "majors": ["Computer Science", "Software Engineering"],
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Digital Documents",
                "documentType": "Course",
                "files": [
                    (io.BytesIO(self.make_pdf()), "notes.pdf"),
                    (io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"image-data"), "diagram.png"),
                ],
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201)
        payload = response.get_json()
        self.assertEqual(payload["count"], 2)
        self.assertEqual(payload["placementCount"], 4)
        self.assertEqual(payload["majorCount"], 2)
        self.assertEqual(len(payload["resourceIds"]), 4)

        with campus_app.connect_db() as connection:
            rows = connection.execute(
                "SELECT title, major, file_type, file_mime FROM resources ORDER BY id"
            ).fetchall()
        self.assertEqual({row["title"] for row in rows}, {"notes", "diagram"})
        self.assertEqual({row["major"] for row in rows}, {"Computer Science", "Software Engineering"})
        self.assertEqual({row["file_type"] for row in rows}, {"PDF", "PNG"})
        public_resources = self.client.get("/api/resources?limit=100").get_json()
        self.assertEqual(public_resources["total"], 2)
        self.assertEqual(len(public_resources["resources"]), 2)
        self.assertTrue(all(
            "Computer Science" in resource["majorNames"]
            and "Software Engineering" in resource["majorNames"]
            for resource in public_resources["resources"]
        ))
        detail = self.client.get(
            f"/api/resources/{public_resources['resources'][0]['id']}"
        ).get_json()["resource"]
        self.assertIn("Computer Science", detail["majorNames"])
        self.assertIn("Software Engineering", detail["majorNames"])

        admin_resources = self.admin_client.get(
            "/api/admin/resources?status=approved"
        ).get_json()["resources"]
        self.assertEqual(len(admin_resources), 4)
        self.assertTrue(all(
            "Computer Science" in resource["majorNames"]
            and "Software Engineering" in resource["majorNames"]
            for resource in admin_resources
        ))

        computer_science = self.client.get(
            "/api/resources?major=Computer%20Science&limit=100"
        ).get_json()
        software_engineering = self.client.get(
            "/api/resources?major=Software%20Engineering&limit=100"
        ).get_json()
        self.assertEqual(computer_science["total"], 2)
        self.assertEqual(software_engineering["total"], 2)
        self.assertEqual(len(computer_science["resources"]), 2)
        self.assertEqual(len(software_engineering["resources"]), 2)

        with campus_app.connect_db() as connection:
            major_rows = connection.execute(
                "SELECT id, major, file_path FROM resources WHERE file_name = ? ORDER BY major",
                ("notes.pdf",),
            ).fetchall()
        computer_science_row = next(row for row in major_rows if row["major"] == "Computer Science")
        software_engineering_row = next(row for row in major_rows if row["major"] == "Software Engineering")
        delete = self.admin_client.delete(f"/api/admin/resources/{computer_science_row['id']}")
        self.assertEqual(delete.status_code, 200)
        self.assertTrue((campus_app.UPLOAD_DIR / computer_science_row["file_path"]).is_file())
        remaining_major = self.client.get(
            "/api/resources?major=Software%20Engineering&limit=100"
        ).get_json()
        self.assertEqual(remaining_major["total"], 2)
        remaining_preview = self.client.get(
            f"/api/resources/{software_engineering_row['id']}/preview"
        )
        self.assertEqual(remaining_preview.status_code, 200)
        remaining_preview.close()

    def test_admin_published_pdfs_are_immediately_public_and_ungated(self):
        self.create_verified_student()
        response = self.admin_client.post(
            "/api/admin/resources",
            data={
                "title": "Official course notes",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "file": (io.BytesIO(self.make_pdf()), "official.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 201)
        resource_id = response.get_json()["id"]
        public = self.client.get(f"/api/resources/{resource_id}").get_json()["resource"]
        self.assertFalse(public["downloadLocked"])
        self.assertFalse(public["requiresSignIn"])
        preview = self.client.get(f"/api/resources/{resource_id}/preview")
        self.assertEqual(preview.status_code, 200)
        preview.close()
        download = self.client.get(f"/api/resources/{resource_id}/download")
        self.assertEqual(download.status_code, 200)
        download.close()
        self.client.delete("/api/student/session")
        anonymous = self.client.get(f"/api/resources/{resource_id}").get_json()["resource"]
        self.assertTrue(anonymous["requiresSignIn"])
        public_preview = self.client.get(f"/api/resources/{resource_id}/preview")
        self.assertEqual(public_preview.status_code, 200)
        public_preview.close()
        self.assertEqual(self.client.get(f"/api/resources/{resource_id}/download").status_code, 401)

    def test_student_activity_and_download_history_are_admin_only(self):
        student_id = self.create_verified_student()
        self.assertEqual(self.client.get("/api/admin/students").status_code, 401)
        self.assertEqual(
            self.client.post("/api/student/activity").status_code,
            200,
        )

        with campus_app.connect_db() as connection:
            previous_ping = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
            connection.execute(
                "UPDATE students SET last_activity_ping_at = ? WHERE id = ?",
                (previous_ping, student_id),
            )
        heartbeat = self.client.post("/api/student/activity")
        self.assertEqual(heartbeat.status_code, 200)
        self.assertGreaterEqual(heartbeat.get_json()["activeSeconds"], 59)

        published = self.admin_client.post(
            "/api/admin/resources",
            data={
                "title": "Official activity notes",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "file": (io.BytesIO(self.make_pdf()), "activity-notes.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(published.status_code, 201)
        resource_id = published.get_json()["id"]
        download = self.client.get(f"/api/resources/{resource_id}/download")
        self.assertEqual(download.status_code, 200)
        download.close()

        students = self.admin_client.get("/api/admin/students")
        self.assertEqual(students.status_code, 200)
        student = students.get_json()["students"][0]
        self.assertEqual(student["email"], "student@example.com")
        self.assertTrue(student["emailVerified"])
        self.assertTrue(student["online"])
        self.assertEqual(student["downloadCount"], 1)
        self.assertNotIn("password_hash", student)
        self.assertNotIn("password", student)

        activity = self.admin_client.get(f"/api/admin/students/{student_id}/activity")
        self.assertEqual(activity.status_code, 200)
        event_types = [event["eventType"] for event in activity.get_json()["events"]]
        self.assertEqual(event_types[:2], ["download", "sign_in"])
        self.assertNotIn("password_hash", activity.get_json()["student"])

        self.assertEqual(self.client.delete("/api/student/session").status_code, 200)
        signed_out = self.admin_client.get("/api/admin/students").get_json()["students"][0]
        self.assertFalse(signed_out["online"])

    def test_admin_routes_require_the_configured_verified_student_account(self):
        self.assertEqual(self.client.get("/api/admin/resources").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/students").status_code, 401)
        self.assertEqual(
            self.client.get("/api/admin/resources", headers={"X-Admin-Token": "test-admin-token"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/admin/resources", headers={"X-Admin-Token": "test-admin-token"}).status_code,
            401,
        )
        self.create_verified_student()
        protected_requests = (
            ("GET", "/api/admin/resources"),
            ("POST", "/api/admin/resources"),
            ("GET", "/api/admin/students"),
            ("GET", "/api/admin/students/1/activity"),
            ("PUT", "/api/admin/students/1/publisher-role"),
            ("GET", "/api/admin/resources/1/preview"),
            ("GET", "/api/admin/resources/1/correction/preview"),
            ("POST", "/api/admin/resources/1/review"),
            ("PUT", "/api/admin/resources/1/metadata"),
            ("POST", "/api/admin/resources/1/correction"),
            ("DELETE", "/api/admin/resources/1"),
            ("POST", "/api/admin/majors"),
            ("POST", "/api/admin/academic-years"),
        )
        for method, path in protected_requests:
            response = self.client.open(path, method=method)
            self.assertEqual(response.status_code, 401, f"{method} {path} should require administrator access")

        invalid = self.client.post(
            "/api/resources",
            data={
                "title": "Not a PDF",
                "academicLevel": "Licence",
                "major": "Computer Science",
                "category": "Courses",
                "academicYear": "2025–2026",
                "semester": "S1",
                "module": "Linear Algebra",
                "documentType": "Course",
                "file": (io.BytesIO(b"not a pdf"), "notes.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.get("/api/resources").get_json()["total"], 0)

    def test_publisher_can_only_publish_official_documents(self):
        publisher_id = self.create_verified_student(email="publisher@example.com")
        now = datetime.now(timezone.utc).isoformat()
        with campus_app.connect_db() as connection:
            unverified_cursor = connection.execute(
                """
                INSERT INTO students (email, password_hash, created_at)
                VALUES (?, ?, ?)
                """,
                ("unverified-publisher@example.com", generate_password_hash("secure-student-password"), now),
            )
            unverified_id = unverified_cursor.lastrowid
        self.assertEqual(
            self.admin_client.put(
                f"/api/admin/students/{unverified_id}/publisher-role",
                json={"enabled": True},
            ).status_code,
            400,
        )
        grant = self.admin_client.put(
            f"/api/admin/students/{publisher_id}/publisher-role",
            json={"enabled": True},
        )
        self.assertEqual(grant.status_code, 200)

        publisher_login = self.client.post(
            "/api/student/session",
            json={"email": "publisher@example.com", "password": "secure-student-password"},
        )
        self.assertEqual(publisher_login.status_code, 200)
        role = self.client.get("/api/admin/session").get_json()
        self.assertEqual(role["role"], "publisher")

        publisher_pdf = self.make_pdf()
        publisher_upload = {
            "title": "Publisher document",
            "academicLevel": "Licence",
            "major": "Computer Science",
            "category": "Courses",
            "academicYear": "2025–2026",
            "semester": "S1",
            "module": "Linear Algebra",
            "documentType": "Course",
        }
        upload = self.client.post(
            "/api/admin/resources",
            data={**publisher_upload, "file": (io.BytesIO(publisher_pdf), "publisher-notes.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 201)
        duplicate = self.client.post(
            "/api/admin/resources",
            data={**publisher_upload, "file": (io.BytesIO(publisher_pdf), "publisher-notes.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(duplicate.status_code, 400)
        self.assertEqual(self.client.get("/api/admin/resources").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/students").status_code, 401)
        self.assertEqual(
            self.client.put(
                f"/api/admin/students/{publisher_id}/publisher-role",
                json={"enabled": False},
            ).status_code,
            401,
        )

        revoke = self.admin_client.put(
            f"/api/admin/students/{publisher_id}/publisher-role",
            json={"enabled": False},
        )
        self.assertEqual(revoke.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/session").get_json()["role"], None)
        self.assertEqual(
            self.client.post("/api/admin/resources").status_code,
            401,
        )

    def test_administration_roles_are_server_side_and_contact_email_does_not_grant_admin(self):
        with patch.dict(os.environ, {"MABIBLIO_CONTACT_EMAIL": "contact@example.com"}):
            public_info = self.client.get("/api/admin/public-info")
        self.assertEqual(public_info.status_code, 200)
        self.assertEqual(public_info.get_json()["contactEmail"], "contact@example.com")

        self.create_verified_student(email="contact@example.com")
        self.assertEqual(self.client.get("/api/admin/session").get_json()["role"], None)
        self.assertEqual(self.client.get("/api/admin/resources").status_code, 401)
        self.assertEqual(self.client.post("/api/admin/session").status_code, 405)
        self.assertEqual(self.admin_client.get("/api/admin/session").get_json()["role"], "administrator")
        self.assertEqual(self.admin_client.get("/api/admin/resources").status_code, 200)
        with patch.dict(os.environ, {"MABIBLIO_ADMIN_EMAIL": "other@example.com"}):
            self.assertEqual(self.admin_client.get("/api/admin/resources").status_code, 401)

        admin_logout = self.admin_client.delete("/api/admin/session")
        self.assertEqual(admin_logout.status_code, 200)
        self.assertFalse(self.admin_client.get("/api/admin/session").get_json()["authenticated"])
        self.assertEqual(self.admin_client.get("/api/student/account").status_code, 200)

    def test_unverified_configured_admin_account_cannot_access_admin_routes(self):
        now = datetime.now(timezone.utc).isoformat()
        with campus_app.connect_db() as connection:
            connection.execute(
                """
                INSERT INTO students (email, password_hash, created_at)
                VALUES (?, ?, ?)
                """,
                ("unverified-admin@example.com", generate_password_hash("secure-student-password"), now),
            )
        with patch.dict(os.environ, {"MABIBLIO_ADMIN_EMAIL": "unverified-admin@example.com"}):
            login = self.client.post(
                "/api/student/session",
                json={
                    "email": "unverified-admin@example.com",
                    "password": "secure-student-password",
                },
            )
            self.assertEqual(login.status_code, 403)
            self.assertEqual(self.client.get("/api/admin/resources").status_code, 401)

    def test_admin_logout_then_different_student_login_clears_all_privileges(self):
        self.assertEqual(self.admin_client.get("/api/admin/session").get_json()["role"], "administrator")
        self.assertEqual(self.admin_client.delete("/api/student/session").status_code, 200)
        self.assertEqual(self.admin_client.get("/api/admin/resources").status_code, 401)

        self.create_verified_student(email="another-student@example.com")
        login = self.admin_client.post(
            "/api/student/session",
            json={
                "email": "another-student@example.com",
                "password": "secure-student-password",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(self.admin_client.get("/api/admin/session").get_json()["role"], None)
        self.assertEqual(self.admin_client.get("/api/admin/resources").status_code, 401)


if __name__ == "__main__":
    unittest.main()
