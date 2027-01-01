"""Check the Git index for private files and populated sample credentials."""

from fnmatch import fnmatchcase
import json
from pathlib import PurePosixPath
import re
import subprocess


EXAMPLE_ENV = ".env.example"
SECRET_SETTINGS = frozenset({
    "AUTHENTICATOR_KEY", "BREVO_API_KEY", "DATABASE_URL", "GEMINI_API_KEY", "GOOGLE_CLIENT_SECRET",
    "OTP_SECRET", "SECURITY_ALERT_WEBHOOK_URL", "SMTP_PASSWORD",
})
PRIVATE_DIRS = {"uploads", "backups", ".venv", "venv"}
PRIVATE_NAMES = {".pgpass", "id_rsa", "id_ed25519", "id_ecdsa"}
PRIVATE_PATTERNS = (
    "*.db", "*.db-*", "*.sqlite", "*.sqlite-*", "*.sqlite3", "*.sqlite3-*",
    "*.dump", "*.pgdump", "*.pem", "*.key", "*.pfx", "*.p12", "*.ppk",
)


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def private_path(path: str) -> bool:
    if path == EXAMPLE_ENV:
        return False
    parts = PurePosixPath(path.lower()).parts
    name = parts[-1]
    return (
        bool(PRIVATE_DIRS.intersection(parts[:-1]))
        or name in PRIVATE_NAMES
        or name == ".env"
        or name.startswith(".env.")
        or any(fnmatchcase(name, pattern) for pattern in PRIVATE_PATTERNS)
    )


def populated_secret_settings(template: str) -> list[str]:
    found = set()
    for line in template.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = re.sub(r"^export\s+", "", line).partition("=")
        key = key.strip().upper()
        if separator and key in SECRET_SETTINGS and value.strip() not in {'', '""', "''"}:
            found.add(key)
    return sorted(found)


def main() -> int:
    try:
        paths = git("ls-files", "-z", "--cached").decode("utf-8", errors="surrogateescape").split("\0")
        blocked = sorted({path for path in paths if path and private_path(path)})
        if EXAMPLE_ENV in paths:
            template = git("show", f":{EXAMPLE_ENV}").decode("utf-8-sig")
            populated = populated_secret_settings(template)
        else:
            populated = []
    except (OSError, subprocess.CalledProcessError, ValueError):
        print("Private artifact check could not read the Git index.")
        return 1
    for path in blocked:
        print(f"Private artifact in Git index: {json.dumps(path)}")
    for key in populated:
        print(f"Keep {key} empty in {EXAMPLE_ENV}.")
    if blocked or populated:
        return 1
    print("Private artifact and environment template checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
