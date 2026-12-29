from __future__ import annotations

import os
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BACKUP_SCRIPT = ROOT / "scripts" / "backup-postgres.sh"
RESTORE_SCRIPT = ROOT / "scripts" / "restore-postgres.sh"


def _executable(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(0o700)


def test_backup_and_restore_scripts_use_encrypted_streams(tmp_path):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    capture = tmp_path / "restore-input"
    docker = fake_bin / "docker"
    age = fake_bin / "age"

    _executable(
        docker,
        """#!/usr/bin/env bash
set -euo pipefail
args="$*"
case "$args" in
  "compose version") exit 0 ;;
  *pg_dump*)
    printf 'CUSTOM-POSTGRES-ARCHIVE'
    ;;
  *"pg_restore --list"*)
    input="$(cat)"
    [[ "$input" == "CUSTOM-POSTGRES-ARCHIVE" ]]
    ;;
  *"pg_restore --clean"*)
    cat > "$FAKE_RESTORE_CAPTURE"
    ;;
  "compose stop api"|"compose start api")
    printf '%s\\n' "$args" >> "$FAKE_DOCKER_LOG"
    ;;
  *)
    echo "Unexpected fake docker invocation: $args" >&2
    exit 90
    ;;
esac
""",
    )
    _executable(
        age,
        """#!/usr/bin/env bash
set -euo pipefail
case "$1" in
  -r)
    shift 2
    printf 'AGE-TEST:'
    cat
    ;;
  -d)
    shift 3
    sed 's/^AGE-TEST://' "$1"
    ;;
  *)
    echo "Unexpected fake age invocation" >&2
    exit 91
    ;;
esac
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}{os.pathsep}{env['PATH']}",
            "BACKUP_AGE_RECIPIENT": "age1testrecipient",
            "BACKUP_DIR": str(tmp_path / "backups"),
            "AGE_IDENTITY_FILE": str(tmp_path / "identity.txt"),
            "FAKE_RESTORE_CAPTURE": str(capture),
            "FAKE_DOCKER_LOG": str(tmp_path / "docker.log"),
            "CONFIRM_DATABASE_RESTORE": "YES",
        }
    )
    Path(env["AGE_IDENTITY_FILE"]).write_text("AGE-SECRET-KEY-TEST")
    Path(env["AGE_IDENTITY_FILE"]).chmod(0o644)

    backup = subprocess.run(
        ["bash", str(BACKUP_SCRIPT)],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert backup.returncode == 0, backup.stderr
    backups = list((tmp_path / "backups").glob("*.dump.age"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == b"AGE-TEST:CUSTOM-POSTGRES-ARCHIVE"
    assert backups[0].stat().st_mode & 0o777 == 0o600

    restore = subprocess.run(
        ["bash", str(RESTORE_SCRIPT), str(backups[0])],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert restore.returncode == 0, restore.stderr
    assert capture.read_bytes() == b"CUSTOM-POSTGRES-ARCHIVE"
    assert Path(env["AGE_IDENTITY_FILE"]).stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "docker.log").read_text().splitlines() == [
        "compose stop api",
        "compose start api",
    ]


def test_restore_requires_explicit_confirmation_before_stopping_api(tmp_path):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _executable(
        fake_bin / "docker",
        """#!/usr/bin/env bash
if [[ "$*" == "compose version" ]]; then exit 0; fi
echo "Docker must not be used before explicit restore confirmation" >&2
exit 90
""",
    )
    _executable(
        fake_bin / "age",
        """#!/usr/bin/env bash
echo "age must not decrypt before explicit restore confirmation" >&2
exit 91
""",
    )
    identity = tmp_path / "identity.txt"
    identity.write_text("AGE-SECRET-KEY-TEST")
    backup = tmp_path / "backup.dump.age"
    backup.write_text("ciphertext")
    result = subprocess.run(
        ["bash", str(RESTORE_SCRIPT), str(backup)],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "AGE_IDENTITY_FILE": str(identity),
            "CONFIRM_DATABASE_RESTORE": "NO",
        },
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 2
    assert "CONFIRM_DATABASE_RESTORE=YES" in result.stderr
    assert identity.stat().st_mode & 0o777 == 0o644
    assert "Docker must not be used" not in result.stderr
    assert "age must not decrypt" not in result.stderr



def test_failed_backup_removes_partial_encrypted_output(tmp_path):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _executable(
        fake_bin / "docker",
        """#!/usr/bin/env bash
set -euo pipefail
if [[ "$*" == "compose version" ]]; then exit 0; fi
if [[ "$*" == *pg_dump* ]]; then
  printf 'PARTIAL-POSTGRES-ARCHIVE'
  exit 7
fi
echo "Unexpected fake docker invocation: $*" >&2
exit 90
""",
    )
    _executable(
        fake_bin / "age",
        """#!/usr/bin/env bash
set -euo pipefail
shift 2
printf 'AGE-TEST:'
cat
""",
    )
    backup_dir = tmp_path / "backups"
    result = subprocess.run(
        ["bash", str(BACKUP_SCRIPT)],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "BACKUP_AGE_RECIPIENT": "age1testrecipient",
            "BACKUP_DIR": str(backup_dir),
        },
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert list(backup_dir.glob("*.dump.age")) == []
