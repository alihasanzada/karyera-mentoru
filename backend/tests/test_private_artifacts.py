from pathlib import Path
import subprocess
import sys

import pytest

from check_private_artifacts import populated_secret_settings, private_path


@pytest.mark.parametrize("path", [
    ".env.production", "backend/.env", "backend/.ENV.LOCAL", "tmp/data.sqlite-wal",
    "profiles.sqlite3-shm", "private.key", "backups/db.pgDump", "backend/uploads/cv.docx",
    "backend/.venv/Scripts/python.exe", ".pgpass", "keys/id_ed25519",
])
def test_private_artifact_paths(path):
    assert private_path(path)


@pytest.mark.parametrize("path", [".env.example", "backend/app/db/database.py", "docs/schema.sql", "site/public.svg"])
def test_ordinary_repo_paths(path):
    assert not private_path(path)


def test_template_values_are_checked_without_returning_secret_text():
    template = 'export\tGEMINI_API_KEY=made-up-value\nOTP_SECRET=""\n# DATABASE_URL=illustration\nSMTP_PORT=587'
    assert populated_secret_settings(template) == ["GEMINI_API_KEY"]


def test_scanner_reads_the_staged_version_and_reports_no_secret(tmp_path):
    script = Path(__file__).resolve().parents[1] / "check_private_artifacts.py"

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, check=True, timeout=10)

    def check():
        return subprocess.run([sys.executable, str(script)], cwd=tmp_path, capture_output=True,
                              text=True, timeout=10)

    git("init", "--quiet")
    template = tmp_path / ".env.example"
    template.write_text("GEMINI_API_KEY=synthetic-secret-marker\n", encoding="utf-8")
    git("add", ".env.example")
    template.write_text("GEMINI_API_KEY=\n", encoding="utf-8")
    report = check()
    assert report.returncode == 1
    assert "GEMINI_API_KEY" in report.stdout
    assert "synthetic-secret-marker" not in report.stdout + report.stderr
    git("add", ".env.example")
    assert check().returncode == 0

    database = tmp_path / "private.sqlite3"
    database.write_bytes(b"synthetic database")
    git("add", database.name)
    report = check()
    assert report.returncode == 1
    assert database.name in report.stdout
    assert "synthetic database" not in report.stdout + report.stderr
