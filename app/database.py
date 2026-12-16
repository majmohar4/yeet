import aiosqlite
from app.config import settings

_db: aiosqlite.Connection | None = None


async def get_db() -> aiosqlite.Connection:
    global _db
    if _db is None:
        _db = await aiosqlite.connect(str(settings.DB_PATH))
        _db.row_factory = aiosqlite.Row
        await _db.execute("PRAGMA journal_mode=WAL")
        await _db.execute("PRAGMA foreign_keys=ON")
        await _db.execute("PRAGMA busy_timeout=5000")
    return _db


async def init_db() -> None:
    db = await get_db()
    await db.executescript("""
        CREATE TABLE IF NOT EXISTS files (
            id          TEXT PRIMARY KEY,
            filename    TEXT NOT NULL,
            orig_name   TEXT NOT NULL,
            file_hash   TEXT NOT NULL,
            file_size   INTEGER NOT NULL,
            mime_type   TEXT,
            password_hash TEXT,
            created_at  TEXT NOT NULL DEFAULT (datetime('now')),
            expires_at  TEXT NOT NULL,
            download_count INTEGER NOT NULL DEFAULT 0,
            max_downloads  INTEGER,
            archived_at TEXT,
            client_ip   TEXT,
            scan_status TEXT NOT NULL DEFAULT 'pending',
            uploader_session TEXT
        );

        -- count-based download rate limit (per hour)
        CREATE TABLE IF NOT EXISTS rate_limits (
            ip        TEXT NOT NULL,
            action    TEXT NOT NULL,
            ts        TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- byte-based upload bandwidth tracking (24h rolling window)
        CREATE TABLE IF NOT EXISTS upload_bandwidth (
            ip    TEXT NOT NULL,
            bytes INTEGER NOT NULL,
            ts    TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- single-use bypass codes (skip all limits)
        CREATE TABLE IF NOT EXISTS bypass_codes (
            code       TEXT PRIMARY KEY,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            expires_at TEXT NOT NULL,
            used       INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS audit_log (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            action    TEXT NOT NULL,
            file_id   TEXT,
            client_ip TEXT,
            user_agent TEXT,
            ts        TEXT NOT NULL DEFAULT (datetime('now')),
            details   TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_files_expires     ON files(expires_at);
        CREATE INDEX IF NOT EXISTS idx_rate_ip_action    ON rate_limits(ip, action, ts);
        CREATE INDEX IF NOT EXISTS idx_bandwidth_ip_ts   ON upload_bandwidth(ip, ts);
        CREATE INDEX IF NOT EXISTS idx_bypass_expires    ON bypass_codes(expires_at);
        CREATE INDEX IF NOT EXISTS idx_audit_ts          ON audit_log(ts);
        CREATE INDEX IF NOT EXISTS idx_audit_action      ON audit_log(action, ts);

        CREATE TABLE IF NOT EXISTS clipboard_items (
            id          TEXT PRIMARY KEY,
            type        TEXT NOT NULL,
            content     TEXT NOT NULL,
            preview     TEXT NOT NULL DEFAULT '',
            encrypted   INTEGER NOT NULL DEFAULT 0,
            pinned      INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT NOT NULL DEFAULT (datetime('now')),
            expires_at  TEXT NOT NULL,
            session_id  TEXT,
            client_ip   TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_clipboard_expires ON clipboard_items(expires_at);
        CREATE INDEX IF NOT EXISTS idx_clipboard_session ON clipboard_items(session_id, created_at);

        -- Bundles: a folder of files uploaded under a single share URL (/b/{id})
        CREATE TABLE IF NOT EXISTS bundles (
            id          TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            password_hash TEXT,
            created_at  TEXT NOT NULL DEFAULT (datetime('now')),
            expires_at  TEXT NOT NULL,
            archived_at TEXT,
            download_count INTEGER NOT NULL DEFAULT 0,
            file_count  INTEGER NOT NULL DEFAULT 0,
            total_size  INTEGER NOT NULL DEFAULT 0,
            client_ip   TEXT,
            uploader_session TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_bundles_expires ON bundles(expires_at);
        CREATE INDEX IF NOT EXISTS idx_bundles_session ON bundles(uploader_session, created_at);

        -- Resumable chunked uploads. Bytes land in PARTIAL_DIR/<id> (preallocated)
        -- and only become a `files` row once every chunk arrived and the scan passed.
        CREATE TABLE IF NOT EXISTS uploads (
            id            TEXT PRIMARY KEY,
            status        TEXT NOT NULL DEFAULT 'uploading',
            orig_name     TEXT NOT NULL,
            file_size     INTEGER NOT NULL,
            chunk_size    INTEGER NOT NULL,
            chunk_count   INTEGER NOT NULL,
            password_hash TEXT,
            max_downloads INTEGER,
            burn_after_read INTEGER NOT NULL DEFAULT 0,
            expiry_hours  INTEGER NOT NULL,
            bypass_code   TEXT,
            client_ip     TEXT,
            user_agent    TEXT,
            uploader_session TEXT,
            bundle_id     TEXT,
            bundle_path   TEXT,
            result        TEXT,
            created_at    TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS upload_chunks (
            upload_id TEXT NOT NULL,
            idx       INTEGER NOT NULL,
            PRIMARY KEY (upload_id, idx)
        );

        CREATE INDEX IF NOT EXISTS idx_uploads_ip     ON uploads(client_ip, status);
        CREATE INDEX IF NOT EXISTS idx_uploads_bundle ON uploads(bundle_id);
    """)
    # Idempotent migrations for existing databases
    for stmt in (
        "ALTER TABLE files ADD COLUMN uploader_session TEXT",
        "ALTER TABLE files ADD COLUMN bundle_id TEXT",
        "ALTER TABLE files ADD COLUMN bundle_path TEXT",
        "ALTER TABLE files ADD COLUMN burn_after_read INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE files ADD COLUMN claimed_at TEXT",
        # Bundles assembled through the chunked API stay hidden until complete.
        "ALTER TABLE bundles ADD COLUMN pending INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE bundles ADD COLUMN upload_token TEXT",
        "ALTER TABLE uploads ADD COLUMN tier TEXT",
        # Shown in the Public tab. Off by default: a link is the only way in.
        "ALTER TABLE files ADD COLUMN public INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE bundles ADD COLUMN public INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE uploads ADD COLUMN public INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE clipboard_items ADD COLUMN public INTEGER NOT NULL DEFAULT 0",
        "CREATE INDEX IF NOT EXISTS idx_audit_ip ON audit_log(client_ip, ts)",
    ):
        try:
            await db.execute(stmt)
        except Exception:
            pass
    try:
        await db.execute("CREATE INDEX IF NOT EXISTS idx_files_bundle ON files(bundle_id)")
    except Exception:
        pass
    await db.commit()


async def close_db() -> None:
    global _db
    if _db is not None:
        await _db.close()
        _db = None
