"""Exercise encrypted migration and rollback using only fresh synthetic directories."""
from __future__ import annotations

import os
import secrets
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

MOUNTED = __file__ == '<stdin>'
if not MOUNTED:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))

import backup  # noqa: E402


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def seed(root: Path, generation: str, rows: list[int]) -> None:
    (root / 'astrbot').mkdir(parents=True)
    with closing(sqlite3.connect(root / 'astrbot/data_v4.db')) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE synthetic (value INTEGER)')
        db.executemany('INSERT INTO synthetic VALUES (?)', [(value,) for value in rows])
    (root / 'office').mkdir()
    (root / 'office' / f'{generation}.csv').write_text(f'version\n{generation}\n', encoding='utf-8')
    (root / 'office/empty.txt').touch()


def expect_data(root: Path, expected: dict, rows: list[int]) -> None:
    check(backup.inventory(root) == expected, 'Data inventory differs from frozen snapshot')
    db_path = root / 'astrbot/data_v4.db'
    with closing(sqlite3.connect(backup.sqlite_uri(db_path, 'ro') + '&immutable=1', uri=True)) as db:
        check(db.execute('PRAGMA integrity_check').fetchall() == [('ok',)], 'SQLite integrity check failed')
        check([value for value, in db.execute('SELECT value FROM synthetic ORDER BY value')] == rows,
              'SQLite rows differ after switch')
    check((root / 'office/empty.txt').stat().st_size == 0, 'Zero-byte document was not preserved')


def drill(source: Path, target: Path, archives: Path) -> None:
    seed(source, 'incoming', [17, 23])
    seed(target, 'previous', [101])
    incoming, original = backup.inventory(source), backup.inventory(target)
    log = target / 'logs/keep.txt'
    log.parent.mkdir()
    log.write_bytes(b'synthetic target log')
    password = secrets.token_urlsafe(32)

    with patch.multiple(backup, DATA=source, BACKUPS=archives, PLUGINS=source / 'unused-plugins'):
        check(backup.cmd_create(0, password) == 0, 'Encrypted backup failed')
        archive, = archives.iterdir()  # No plaintext staging folder should remain after success.
        check(archive.suffix == '.vlbak', 'No encrypted archive was published')
        initial_bytes = archive.read_bytes()
        check(backup.cmd_verify(archive.name, password) == 0, 'Archive verification failed')

    with patch.multiple(backup, DATA=target, BACKUPS=archives):
        try:
            backup.cmd_restore(archive.name, True, 'wrong-synthetic-password')
        except SystemExit as exc:
            check(exc.code == 1, 'Unexpected failure status for wrong password')
        else:
            raise AssertionError('Wrong password was accepted')
        expect_data(target, original, [101])
        check(list(archives.iterdir()) == [archive], 'Wrong password left staged data')

        check(backup.cmd_restore(archive.name, True, password) == 0, 'Candidate migration failed')
        expect_data(target, incoming, [17, 23])
        prior, = archives.glob('pre-restore-*')
        txn, = target.glob(backup.RESTORE_PREFIX + 'txn-*')
        expect_data(txn / 'original', original, [101])
        expect_data(prior / 'data', original, [101])
        check(backup.cmd_verify(prior.name) == 0, 'Pre-restore copy failed verification')

        check(backup.cmd_restore(prior.name, True) == 0, 'Rollback from pre-restore copy failed')
        expect_data(target, original, [101])
        expect_data(source, incoming, [17, 23])
        expect_data(txn / 'original', original, [101])
        check(archive.read_bytes() == initial_bytes, 'Migration changed the encrypted source archive')
        check(log.read_bytes() == b'synthetic target log', 'Migration replaced target logs')
        backup.require_no_restore(target)
    print('[OK] Encrypted backup, wrong-password rejection, checked migration, retained originals and verified rollback')


def main() -> None:
    if MOUNTED:
        check(os.environ.get('VL_COMPOSE_SMOKE') == 'synthetic-v1' and Path.cwd() == Path('/vl/scripts')
              and (backup.DATA / 'office/smoke.txt').read_bytes() == b'synthetic-office-document\n',
              'Mounted drill is restricted to the isolated Compose smoke test')
    with (tempfile.TemporaryDirectory(prefix='vl-live-smoke-', dir=backup.DATA if MOUNTED else None) as work,
          tempfile.TemporaryDirectory(prefix='vl-archive-smoke-', dir=backup.BACKUPS if MOUNTED else None) as archives):
        root = Path(work).resolve(strict=True)
        drill(root / 'source', root / 'destination', Path(archives).resolve(strict=True))


if __name__ == '__main__':
    main()
