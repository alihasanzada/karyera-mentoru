# Karyera Mentoru

AI career mentor for the Azerbaijani market. Upload a CV (PDF), get an explainable score from Gemini, compare it with your specialty (122 specialties in 7 groups, the same list as the site design) and receive a 7/14/21 day roadmap.

## Local beta on Windows

From the repository root in PowerShell with Python 3.12:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8679
```

Open [the canonical beta](http://127.0.0.1:8679/dizayn/). The root URL redirects to `/dizayn/`. The signed-in dashboard is at `/dizayn/#kabinet` and the API docs are at `/docs`. On other platforms create the virtual environment with `python3.12 -m venv .venv` and use `.venv/bin/python` for the same commands.

In VS Code, press **Ctrl+Shift+B** or select **Tasks: Run Task → Start Karyera Mentoru Beta**. The workspace task uses `.venv`, starts FastAPI on port 8679 and opens `/dizayn/`. If a matching beta is already running, it opens that server. If a different service occupies the port, the task reports the conflict. Use **Tasks: Terminate Task** to stop a server started by the task.

For live AI features, set the existing approved `GEMINI_API_KEY` and `GEMINI_MODEL` in the ignored `.env` file. If setting `GEMINI_MODELS`, its list takes precedence over `GEMINI_MODEL`. Use a fictional text PDF for the demonstration. Profiles and saved history work independently of Gemini after sign-in. An optional `DATABASE_PATH` points to a separate SQLite file for a clean demo. The default database is `karyera.db` at the repository root. Reuse the same database path on restarts to keep the same accounts and data.

The [Gemini evaluation guide](backend/evaluations/README.md) describes the offline request budget and how to run the synthetic suite with a separate credential after the API owner approves.

### Email verification

The website uses the backend's `AUTH_MODE`. The default `password` mode preserves existing beta sign-in. Configure the following variables for a separate test instance, set `AUTH_MODE=email-otp`, and verify delivery and sign-in with an authorized inbox. After validation, set `AUTH_MODE=email-otp` in the intended deployment and restart the server. In that mode, missing configuration or failed delivery blocks sign-in.

| Variable | Value |
| --- | --- |
| `OTP_SECRET` | A dedicated random secret at least 32 bytes long. Generate it locally with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and keep it stable across restarts. |
| `SMTP_HOST` | Your provider's SMTP hostname. For Gmail use `smtp.gmail.com`. |
| `SMTP_SECURITY` and `SMTP_PORT` | `starttls` with port `587` or `ssl` with port `465`. Set the port explicitly when your provider uses another TLS port. |
| `SMTP_FROM` | The sender's email address authorized by the provider. |
| `SMTP_USERNAME` and `SMTP_PASSWORD` | Provider SMTP credentials. For Gmail use the full email address and an eligible Google App Password after enabling 2-Step Verification. Some organizational accounts restrict App Passwords. A trusted SMTP relay can leave both variables empty. |

Codes expire after 5 minutes, can be tried 5 times, and can be resent after 60 seconds. A successful resend replaces the earlier code. Selecting email OTP requires users with older password-only sessions to sign in again. Serve production deployments over HTTPS for secure cookies. The file-opened design preview supports anonymous demo analysis only.

[Google App Passwords](https://support.google.com/accounts/answer/185833)

## Cloud beta on Render

Create a Python Web Service from the deployment branch and leave the root directory
blank. Use `pip install -r backend/requirements.txt` to build and
`uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT --workers 1`
to start. Set the health check to `/health` and open `/dizayn/` for the redesigned site.
Run `python backend/check_private_artifacts.py` before committing. CI checks the same Git index for private file paths and populated credential fields in `.env.example`. Keep real credentials in the local ignored `.env` or the deployment secret store. This check complements [GitHub push protection](https://docs.github.com/en/code-security/concepts/secret-security/push-protection) for credentials embedded in code.

See [Admin access](ADMIN-ACCESS.md) for support permissions and audit controls.

See [Database backup and recovery](DATABASE-RECOVERY.md) for local snapshots and the isolated Neon restore procedure.

Use one worker for the beta's in-process request limits. Password sign-in also allows eight attempts per normalized email in a two-minute window across IP addresses. A verified password clears the window. Password recovery keeps its own limits and remains available while password sign-in is throttled. Gemini has separate database-backed limits of 8 provider attempts per minute and 40 per UTC day per account, and 300 attempts per UTC day across the app. Set `GEMINI_ACCOUNT_ATTEMPTS_PER_MINUTE`, `GEMINI_ACCOUNT_ATTEMPTS_PER_DAY`, or `GEMINI_GLOBAL_ATTEMPTS_PER_DAY` to override these defaults. The counters survive restarts. Each fallback attempt counts, and a CV evaluation can dispatch more than one attempt. Cached results do not spend budget. These are request-count limits, separate from Gemini billing and token limits.

Set these values in the Render Environment tab:

| Variable | Value |
| --- | --- |
| `PYTHON_VERSION` | `3.12.10` |
| `DATABASE_URL` | The cloud beta's pooled Neon Postgres URL, including its TLS options |
| `AUTH_MODE` | `email-otp` |
| `OTP_SECRET` | A new randomly generated secret of at least 32 bytes |
| `EMAIL_PROVIDER` | `brevo` |
| `BREVO_API_KEY` | The Brevo API key scoped to transactional email |
| `BREVO_FROM_EMAIL` | The registered Brevo sender address |

Generate a new OTP secret with `python -c "import secrets; print(secrets.token_urlsafe(48))"`
in your own terminal. Enter the values directly in Render. Use a fresh cloud database
and keep the local database and `.env` on your laptop. On first startup the app
creates missing tables. Local development still defaults to SQLite and SMTP.

The site and OTP can be checked independently of AI features. Set `GEMINI_API_KEY`
only when you have an approved key for the cloud deployment. After deployment, test
a synthetic account and OTP login, then redeploy and verify the account still works.

## Account security

- Render requires signup email verification. For local testing, enable `VERIFY_SIGNUP_EMAIL=true` with the existing email provider and `OTP_SECRET`. No account is created until the browser confirms the delivery code.
- The account settings support changing the email address, uploading or removing a profile picture, and permanently deleting the account. Email changes verify the new inbox and revoke existing sessions. Deletion requires the current password and confirmation of the current address.
- Google sign-in is optional. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI` with the exact registered `/api/auth/google/callback` URL. Users first link their Google account after signing in with their password. Google sign-in still follows the configured email OTP and authenticator policy. See [Google's OpenID Connect documentation](https://developers.google.com/identity/openid-connect/openid-connect).
- Set `AUTHENTICATOR_KEY` to a dedicated Fernet key kept in the backend environment. The app encrypts authenticator seeds and shows backup codes only when generated. Backup codes are single-use and substitute only for the authenticator step. Preserve this key across deploys so enrolled users can still sign in.
- Set `PASSKEY_ORIGIN` to the exact canonical origin, such as `https://karyera-mentoru.onrender.com` or a local test origin such as `http://localhost:8000`. Passkeys are bound to that domain, and the existing email OTP and authenticator requirements still apply when enabled. Account security controls live in `/dizayn/`.

## CV privacy

The redesigned CV form accepts PDF and DOCX files up to 5 MB, or up to 60,000
characters of pasted CV text. DOCX extraction reads paragraphs and table text
from the document body. The length check uses text volume for DOCX and pasted
text, which do not have a reliable page count. The preview shows extraction order and the first
15,000 usable characters without saving a result or calling Gemini. Analysis
prompts for confirmation when text is truncated or the same effective CV text
is already in the signed-in user's history for that specialty. Private mode
skips the history duplicate check. Use **Tam hesabatı PDF kimi saxla** and
the browser's **Save as PDF** option for scores, criteria, skill gaps,
recommendations, and the attached roadmap when one exists.

For scanned PDFs, install [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html)
on the application host, install the language packs for that host, and set
`CV_OCR_COMMAND=tesseract` (or the full executable path on Windows) and
`CV_OCR_LANGUAGES=aze+eng` in the backend runtime environment. The application
renders and recognizes up to five scanned pages locally. OCR is off when the
command is unset and does not send images to an OCR provider. It works best
with clear printed text. Review the extracted text before analyzing a scan,
especially when it contains handwriting.

The redesigned CV form offers a private run. Its result bypasses the analysis
history and result cache. CV text is still processed by Gemini after per-upload
consent. The account privacy panel can block future CV requests, mask email
addresses, recognized Azerbaijani phone numbers and the account profile's full
name, or enforce a 7-, 30-, or 90-day retention window. Masking is limited to
these patterns and is not general anonymization.

Saving a retention limit deletes older results immediately. The running
application checks for new expirations hourly. Deleting selected account data
does not delete information from external services or close the account.

## Support queue

The support, bug report, and feedback forms write directly to the private
`support_requests` table. They do not send outbound email. A designated
operator with database access must review the queue and reply through an
approved support address when the sender requested a reply. Do not treat form
submission as delivery of an email or publish the queue.

For triage, start with the metadata only:

```sql
SELECT id, kind, created_at FROM support_requests ORDER BY created_at DESC;
```

Read the message and optional callback address only for the request being
handled. No public read or admin UI is provided.

## Tests
```bash
cd backend && pytest -q
```
Frontend request-flow tests (Node.js 22 or newer, from the repository root):
```bash
node --test frontend/tests/*.test.cjs
```
Backend tests isolate SQLite during collection, overriding any configured database path, and use mocked SMTP and Gemini.

## Add a specialty
Specialties live in `backend/app/data/specialties.json` (group → specialty `id`, `name`, `profile`). Each specialty points to a skill profile in `backend/app/data/profiles/<profile>.json` (`role`, `required_skills`, `preferred_skills`, `ats_keywords`). Both lists mirror `PROFILES` and `SPECIALTY_GROUPS` in `dizayn/js/script.js`; change them together, then restart the server. The ids `frontend`, `cybersecurity` and `data_science` are kept for earlier history entries.

## Notes
- The original PDF and full extracted CV text are not stored. Analysis results, including quoted CV excerpts and filenames, are saved in the local SQLite database (`karyera.db`). The evaluation cache also stores excerpts, with filenames removed.
- Signup requires an 8-character password, first name, surname, specialty, email and consent. Sign in after creating the account. The design and dashboard UIs use one profile store. Existing design account fields are copied only when there is no saved profile. Legacy columns are left intact.
- CV analysis sends text to Gemini. Mentor context uses selected profile fields, scores, role skills, roadmap progress and up to three recent turns. Successful mentor turns are saved to the account in SQLite and the chat shows up to 50 recent turns. Use fictional CVs for the beta.
- **Söhbətlər** in AI Mentor lets signed-in users create, rename, search, download, and delete conversations. The first conversation retains existing messages. Clearing context keeps those messages visible and omits them from future requests. Each conversation can use an automatically chosen CV, a specific saved analysis, or no CV.
- Users can copy, rate, report, regenerate, or resend edited questions. Reports save the user's explanation in the support queue. Stop cancels the browser request and the server's in-flight generation where possible. A request already sent to Gemini may still consume provider usage.
- The catalog covers 122 specialties mapped to shared skills profiles. Scores are beta estimates; coverage and scoring accuracy have not been individually validated for every specialty.
- The applications tracker is available in the dashboard. Pricing, Google sign-in, partnership, newsletter and listings are previews. The payment preview cannot collect card information.
- The local beta uses per-IP limits for login, signup and AI calls. Existing anonymous browser history is not transferred automatically. Public hosting needs account recovery, persistent storage and a complete data deletion policy.
- `/api/evaluate` returns `evaluation_id` for the exact saved result. Use that ID for `/api/roadmap/{evaluation_id}` instead of inferring it from the newest history entry.
- In the redesigned roadmap, resetting progress clears completion marks across the whole saved plan. Regenerating a 7/14/21-day plan requests a fresh Gemini result and replaces the plan and checkmarks only after success. The compatibility reader continues to handle older stored formats.
- **Saxlanmış planlar** lists active and completed roadmaps from the account dashboard. Open a 7/14/21-day plan and select **Planı idarə et** to edit and add tasks, keep private notes, skip and restore tasks, or pause and resume completion tracking.
- Set the calendar start date and daily study time to move overdue unfinished tasks into available slots within the 21-day plan. This can run when the plan opens if enabled, or from a selected day manually. If the remaining days lack capacity, the current schedule is kept.
- Bookmark suggested learning resources or send a broken/outdated report to the support queue for review. **Planı PDF kimi saxla** opens the browser's print dialog. Choose Save as PDF to export the dated task list without private notes.
- The career score starts from role match and is adjusted by CV quality (structure, ATS and impact). It never exceeds the selected role's match score. A match below 35 displays a low-fit warning. Previous history scores are snapshots; upload the CV again to apply a new scoring version.
- New evaluations reuse results only within the same account. Deleting or pruning a history entry removes its saved roadmap and checkmarks. Cached CV excerpts need a separate retention and deletion policy before use with real CVs.
- Existing weekly plans keep their 30/60/90-day labels. The 7, 14 and 21 day views show successive phases of one plan and share saved checkmarks.
