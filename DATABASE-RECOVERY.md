# Database backup and recovery

Karyera Mentoru uses SQLite locally and Neon PostgreSQL on Render. Backups can contain CV data, password hashes, encrypted authenticator seeds and session records. Store backups in a private encrypted directory outside the repository. Keep app keys in the existing secret store, separate from database archives.

## Local SQLite

From the repository root, run with the project's Python. Substitute your own private paths and use fresh destination names.

```powershell
.\.venv\Scripts\python.exe backend\sqlite_snapshot.py 'C:\Private\local.sqlite' 'C:\Private\beta-snapshot.sqlite'
.\.venv\Scripts\python.exe backend\sqlite_snapshot.py 'C:\Private\beta-snapshot.sqlite' 'C:\Private\beta-restore-drill.sqlite'
```

Use a local filesystem that supports hard links, such as NTFS. The utility captures committed WAL data through SQLite's backup API, runs `PRAGMA quick_check`, and publishes the copy only after validation. It refuses existing destinations and destination journal files.

Use a disposable app configuration pointing to the restored database. Keep cloud services disabled and check synthetic sign-in, saved records and isolation between accounts. Keep the original database and snapshot until recovery is verified.

## Neon rehearsal

1. Check the project's configured history window in Neon. Create a **new** branch from the source at a known good UTC timestamp or LSN. Use approved access controls and isolation if the source contains production data. Leave the production branch and Render connection settings in place.
2. Record the source and destination branch names, the recovery point, and the history window. Check the destination host and database in the Neon console before connecting. If rehearsing a logical backup, use compatible PostgreSQL client tools and direct connections with pooling disabled. Configure service names in a private PostgreSQL connection settings file and supply credentials through the approved secret store.
3. For logical recovery, create a custom-format dump, inspect its contents and restore into a fresh, empty database on the disposable branch.

```powershell
pg_dump --dbname 'service=karyera_backup_source' --format custom --file 'C:\Private\karyera.dump'
pg_restore --list 'C:\Private\karyera.dump'
pg_restore --dbname 'service=karyera_restore_drill' --single-transaction --exit-on-error --no-owner --no-privileges 'C:\Private\karyera.dump'
```

4. Verify schema and representative account, application, CV history, roadmap and mentor records. Record counts or synthetic test results. Verify account isolation. Before any production cutover, reconcile deletions made since the snapshot and revoke restored sessions, challenges and previously invalidated recovery credentials as appropriate. Review restored admin grants against the current access list. Confirm the restored authentication configuration can still use the approved authenticator keys.
5. Record the recovery time and data-loss window. Review production cutover separately from the rehearsal.

References

- [SQLite backup via Python](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup)
- [Neon branching](https://neon.com/docs/introduction/branching)
- [Neon instant restore](https://neon.com/docs/postgres/backup-restore/branch-restore)
- [Neon logical backup and restore](https://neon.com/docs/import/migrate-from-postgres)
