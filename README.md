# MaBiblio

MaBiblio is served by the Flask application in `app.py`. SQLite data and private document uploads are created in the ignored `instance/` directory the first time the server starts.

## Windows setup

Install Python 3.9 or newer, then open PowerShell in this folder:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:MABIBLIO_ADMIN_EMAIL = "your-existing-verified-student-email@example.com"
$env:MABIBLIO_CONTACT_EMAIL = "mabibliocontactteam@gmail.com"
$env:MABIBLIO_SESSION_SECRET = "replace-with-a-different-long-random-secret"
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:8000`. Keep the server running while using the site. Sign in through the normal student login using the verified account whose email matches `MABIBLIO_ADMIN_EMAIL`, then open `/admin.html` to manage documents and student accounts. No separate administrator password is used. These environment variables apply only to the current PowerShell session.

The session secret must stay the same across server restarts and workers. Set a strong `MABIBLIO_SESSION_SECRET` and keep using that same value, or let MaBiblio generate one in the ignored `instance/.session-secret` file. Do not delete that file while users have active sessions. Student sessions persist for 30 days and refresh while the student uses the site.

The admin dashboard also lists student accounts, verified-email status, recent sign-ins, document download events, approximate active time, and an online indicator based on activity in the last two minutes. Administrators can independently pause new student sharing and disable the contribution requirement for student-document downloads; verified student sign-in remains required. Active time is estimated from visible-site heartbeats, not exact attention tracking. Activity events are automatically deleted after 180 days. Passwords and IP addresses are not included in the activity dashboard.

The configured administrator can grant a verified student the limited “responsable” role from the student list. Responsible users can publish official documents but cannot manage accounts or roles, review/delete resources, or change majors and academic years. They sign in with their normal student account and reopen `/admin.html` after the role is granted. The administrator can remove this access from the same student list.

Students can manage their submissions from their account panel. An approved document can be removed from public sharing or shared again; private submissions remain accessible to their owner and administrators, but do not appear in public search, browsing, or download endpoints. The administrator can block or reactivate student accounts from the student list. Blocking prevents account sign-in and authenticated actions but does not change the visibility of already-approved documents. The configured administrator account cannot be blocked.

The administrator can pause student sharing from the administration dashboard. While paused, students cannot submit documents or make private approved documents public again; already-approved public documents remain visible. Public documents show the contributor's username when one is available; e-mail addresses and invented names are not shown. Exam browsing asks students to choose a semester and shows matching exams across academic years. PDF cards use a rendered first-page thumbnail that works on phones; the document page opens the full PDF for scrolling. Image previews show the complete image. The site favicon uses MaBiblio's book logo.

To enable student accounts, set SMTP delivery settings before starting the server. Email verification links are required before students can sign in or contribute:

```powershell
$env:MABIBLIO_SMTP_HOST = "smtp.example.com"
$env:MABIBLIO_SMTP_PORT = "587"
$env:MABIBLIO_SMTP_STARTTLS = "1"
$env:MABIBLIO_SMTP_USERNAME = "smtp-user"
$env:MABIBLIO_SMTP_PASSWORD = "smtp-password"
$env:MABIBLIO_FROM_EMAIL = "noreply@example.com"
$env:MABIBLIO_ADMIN_EMAIL = "your-existing-verified-student-email@example.com"
$env:MABIBLIO_CONTACT_EMAIL = "mabibliocontactteam@gmail.com"
$env:MABIBLIO_PUBLIC_URL = "https://mabiblio.pythonanywhere.com"
```

SMTP port defaults to `587`, and STARTTLS is enabled unless `MABIBLIO_SMTP_STARTTLS` is set to `0`. For Gmail, use `smtp.gmail.com`, port `587`, your full Gmail address as the SMTP username, and a Google app password when required; do not use your regular Google account password. `MABIBLIO_FROM_EMAIL` must be that account or an authorized sender alias. Set environment variables in PythonAnywhere's WSGI configuration before importing the Flask app, then reload the web app.

Students who forget their password can use “Mot de passe oublié ?” on the account panel. A verified account receives a one-hour reset link by e-mail; the new password must contain 12 to 128 characters.

Keep SMTP credentials private. A verified student account is required to download any document. Students can contribute multiple non-video files in one batch, sharing the same academic details; each filename becomes its title. Each file can be up to 20 MiB, with a combined batch limit of 40 MiB. Students select Exams, Courses, TD & TP, or Others and one or more configured majors. Exam batches can include a separate optional PDF correction for each exam. Up to 10 JPG/PNG camera photos can also be combined into one multi-page PDF, with a combined 20 MiB limit. Modules already used in the selected majors are offered for selection; if none exist, the student can name the first module. Approved submissions in the first three categories appear in their selected academic section; Others appears in the student-contributions section. PDFs are previewed as scrollable pages in the resource page, and PNG/JPG images are shown directly; other formats are downloaded as attachments for administrator review. Every student submission immediately grants 72 hours of download access, while the submitted file remains private until administrator approval. Administrators can edit a student submission's information while it is pending or approved; edits to an approved submission remain public. Repeated shares remain separate submissions/listings, but identical file contents reuse one stored file. Administrators may intentionally publish identical content more than once; each separate upload counts as its own document, while one upload placed in multiple majors counts once. If a submission is rejected, its access grant is revoked. Three unique, approved files also earn another 72 hours; further batches of three approved files queue additional access. Administrator-published documents are approved immediately and do not require contributions, but still require sign-in to download.

## One-time student account cleanup

Stop the app before running the cleanup script. It always creates and verifies a SQLite backup before checking account relationships. The default database is `instance/mabiblio.sqlite3`; pass a different database path as the first argument when needed. Run without `--confirm` first to perform the backup and preflight without deleting student rows:

```powershell
.\.venv\Scripts\python.exe cleanup_student_accounts.py
```

Deletion is allowed only when IDs 1–3 and their configured emails match the reviewed target, ID 2 is verified, and exactly 600 resources have `owner_id` set to NULL. The script refuses if a resource depends on an account's access grant and verifies resource metadata is unchanged. It never accesses or modifies uploaded files. Account activity and access grants are cascaded only when their counts are reviewed and `--delete-linked-account-data` is explicitly supplied:

```powershell
.\.venv\Scripts\python.exe cleanup_student_accounts.py --confirm
```

If preflight reports linked account data, review those counts before deciding whether to add `--delete-linked-account-data`. Each invocation creates a separate backup. The script does not change server environment settings; configure `MABIBLIO_ADMIN_EMAIL=mabibliocontactteam@gmail.com` in the deployed app environment separately.

Run all tests with `.\.venv\Scripts\python.exe -m unittest discover -v`.

The local Flask server is for development. Use a production WSGI server and HTTPS before deploying publicly. Back up `instance/mabiblio.sqlite3` and `instance/uploads/` together.

## API overview

- `GET /api/levels`, `/api/majors`, `/api/academic-years`, `/api/filters`
- `GET /api/resources` (approved, publicly shared documents only; supports academic filters, `studentContributions=1`, `limit`, `offset`, and `search`)
- `POST /api/resources` (one or more non-video files, 20 MiB each and 40 MiB combined; submissions are pending until approved)
- `GET /api/resources/<id>`, `/preview`, `/download`
- `POST /api/student/register`, `GET /api/student/verify`, `GET /api/student/account`, `POST`/`DELETE /api/student/session`
- `GET /api/student/resources` and owner-only preview/download endpoints; `PUT /api/student/resources/<id>/visibility` to stop or resume public sharing
- `POST /api/student/activity` (authenticated visible-page activity heartbeat)
- `GET /api/admin/resources` (requires the verified student session matching `MABIBLIO_ADMIN_EMAIL`)
- `GET /api/admin/students`, `/api/admin/students/<id>/activity`, `PUT /api/admin/students/<id>/blocked` (requires admin authentication)
- `GET`, `DELETE /api/admin/session`; `POST /api/admin/resources` (publish an official document immediately); `PUT /api/admin/resources/<id>/metadata` (edit a pending or approved student submission); `POST /api/admin/resources/<id>/review`, `/correction`; `DELETE /api/admin/resources/<id>`
- `POST /api/admin/majors`, `/api/admin/academic-years`

Multi-major uploads are counted once per file in library totals and upload confirmations, while remaining available through each selected major. The upload response's `placementCount` reports the number of major-specific listings.

`MABIBLIO_ADMIN_EMAIL` is an authorization identity and must match the email of an existing verified student account. `MABIBLIO_CONTACT_EMAIL` is displayed publicly and does not grant administrator access. The legacy `MABIBLIO_ADMIN_TOKEN` variable no longer authorizes admin actions.

View and download counts are stored in SQLite. Public endpoints return approved files only; unreviewed documents are kept outside the public web directory.
