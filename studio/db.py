"""The database: accounts, sign-in sessions, notifications and the record of AI use.

PostgreSQL on a server (DATABASE_URL=postgresql+psycopg://...). With no DATABASE_URL it uses a SQLite file,
which is fine for one machine."""
import time

import sqlalchemy as sa

from . import config

_SQLITE = config.DATABASE_URL.startswith("sqlite")
engine = sa.create_engine(config.DATABASE_URL, pool_pre_ping=not _SQLITE, future=True, pool_size=20, max_overflow=40,
                          **({"connect_args": {"timeout": 30}} if _SQLITE else {}))

if _SQLITE:
    @sa.event.listens_for(engine, "connect")
    def _fast_sqlite(conn, _record):
        # WAL: people reading are never held up by someone writing. NORMAL: safe against crashes of the app,
        # without waiting for the disk on every single write.
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()
meta = sa.MetaData()

users = sa.Table(
    "users", meta,
    sa.Column("id", sa.String(40), primary_key=True),
    sa.Column("email", sa.String(254), nullable=False, unique=True),          # always lower case
    sa.Column("name", sa.String(120), nullable=False, server_default=""),
    sa.Column("password_hash", sa.String(300)),                               # empty for Google-only accounts
    sa.Column("google_sub", sa.String(64), unique=True),
    sa.Column("is_admin", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("disabled", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("last_seen", sa.Float),
)
sessions = sa.Table(
    "sessions", meta,
    sa.Column("token_hash", sa.String(64), primary_key=True),                 # sha256 of the cookie; the cookie itself is never stored
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("expires_at", sa.Float, nullable=False),
    sa.Column("ip", sa.String(64)),
    sa.Column("agent", sa.String(300)),
)
usage = sa.Table(                                                             # one row per AI call
    "usage", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("t", sa.Float, nullable=False),
    sa.Column("tokens_in", sa.Integer, nullable=False, server_default="0"),   # text sent to the AI
    sa.Column("tokens_out", sa.Integer, nullable=False, server_default="0"),  # text it wrote back
    sa.Column("purpose", sa.String(60), nullable=False),
    sa.Column("creator", sa.String(80)),
    sa.Column("place", sa.String(200)),
    sa.Index("usage_user_t", "user_id", "t"),
)


email_ok = sa.Table(                                                          # addresses proven to belong to the account
    "email_ok", meta,
    sa.Column("user_id", sa.String(40), primary_key=True),                    # "_existing" marks that older accounts were counted
    sa.Column("verified_at", sa.Float, nullable=False),
)
email_tokens = sa.Table(                                                      # one-time links: verify an email, reset a password
    "email_tokens", meta,
    sa.Column("token_hash", sa.String(64), primary_key=True),                 # sha256 of the link token; the token itself is never stored
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    sa.Column("purpose", sa.String(10), nullable=False),                      # verify | reset
    sa.Column("expires_at", sa.Float, nullable=False),
    sa.Column("used_at", sa.Float),
)


feedback = sa.Table(                                                          # bug reports and ideas, read by admins
    "feedback", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="SET NULL")),
    sa.Column("t", sa.Float, nullable=False, index=True),
    sa.Column("kind", sa.String(10), nullable=False),                         # bug | idea | other
    sa.Column("message", sa.Text, nullable=False),
    sa.Column("page", sa.String(200), nullable=False, server_default=""),     # where in the app they were
    sa.Column("context", sa.String(1000), nullable=False, server_default=""), # e.g. the error they were looking at
    sa.Column("status", sa.String(10), nullable=False, server_default="new", index=True),  # new | seen | done
    sa.Column("updated_at", sa.Float, nullable=False),
)
notices = sa.Table(                                                           # the bell: things worth telling someone about
    "notices", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("t", sa.Float, nullable=False),
    sa.Column("kind", sa.String(20), nullable=False),                         # live | clips | post | account | feedback
    sa.Column("title", sa.String(160), nullable=False),
    sa.Column("body", sa.String(400), nullable=False, server_default=""),
    sa.Column("link", sa.String(200), nullable=False, server_default=""),
    sa.Column("ref", sa.String(80)),                                          # set when it must only be sent once
    sa.Column("read_at", sa.Float),
    sa.Index("notices_user_t", "user_id", "t"),
)


admin_log = sa.Table(                                                         # what admins did, never edited
    "admin_log", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("t", sa.Float, nullable=False, index=True),
    sa.Column("admin_id", sa.String(40), nullable=False),
    sa.Column("action", sa.String(30), nullable=False),                       # disable | enable | delete | role:admin | role:user
    sa.Column("target_id", sa.String(40)),
    sa.Column("detail", sa.String(300), nullable=False, server_default=""),
)

job_records = sa.Table(
    "job_records", meta,
    sa.Column("id", sa.String(80), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("creator_id", sa.String(64), default=""),
    sa.Column("kind", sa.String(24), default="video"),
    sa.Column("title", sa.String(256), default=""),
    sa.Column("status", sa.String(32), default="queued"),
    sa.Column("campaign_key", sa.String(64), default=""),
    sa.Column("captions_enabled", sa.Boolean, default=True),
    sa.Column("options_json", sa.Text, default="{}"),
    sa.Column("created_at", sa.Float, default=0.0),
    sa.Column("updated_at", sa.Float, default=0.0),
)

campaign_requirements = sa.Table(
    "campaign_requirements", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("scope_type", sa.String(24), nullable=False, index=True),
    sa.Column("scope_id", sa.String(80), nullable=False, index=True),
    sa.Column("req_type", sa.String(40), nullable=False),
    sa.Column("title", sa.String(160), nullable=False),
    sa.Column("description", sa.Text, default=""),
    sa.Column("rule_json", sa.Text, default="{}"),
    sa.Column("mandatory", sa.Boolean, default=True),
    sa.Column("validation_method", sa.String(32), default="transcript"),
    sa.Column("sort_order", sa.Integer, default=0),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("updated_at", sa.Float, nullable=False),
)

campaign_compliance = sa.Table(
    "campaign_compliance", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("job_id", sa.String(80), nullable=False, index=True),
    sa.Column("clip_id", sa.String(64), nullable=False, index=True),
    sa.Column("user_id", sa.String(64), nullable=False),
    sa.Column("req_id", sa.String(64), nullable=False, index=True),
    sa.Column("req_type", sa.String(40), default=""),
    sa.Column("title", sa.String(160), default=""),
    sa.Column("status", sa.String(32), default="needs_manual_review"),
    sa.Column("evidence", sa.Text, default=""),
    sa.Column("timestamp_sec", sa.Float, nullable=True),
    sa.Column("checked_method", sa.String(32), default=""),
    sa.Column("checked_at", sa.Float, nullable=False),
)

mobile_devices = sa.Table(
    "mobile_devices", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("device_name", sa.String(120), nullable=False),
    sa.Column("platform", sa.String(32), default="android"),
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True, index=True),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("last_seen_at", sa.Float, nullable=False),
    sa.Column("revoked_at", sa.Float, nullable=True),
)

pairing_tokens = sa.Table(
    "pairing_tokens", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("code", sa.String(16), nullable=False, index=True),
    sa.Column("token_hash", sa.String(64), nullable=False, unique=True, index=True),
    sa.Column("device_label", sa.String(120), default=""),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("expires_at", sa.Float, nullable=False),
    sa.Column("redeemed_at", sa.Float, nullable=True),
)

caption_instruction_profiles = sa.Table(
    "caption_instruction_profiles", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("creator_name", sa.String(120), default=""),
    sa.Column("instagram_handle", sa.String(80), default=""),
    sa.Column("youtube_channel", sa.String(120), default=""),
    sa.Column("youtube_url", sa.String(300), default=""),
    sa.Column("instagram_url", sa.String(300), default=""),
    sa.Column("instructions", sa.Text, default=""),
    sa.Column("include_creator_mention", sa.Boolean, default=True),
    sa.Column("include_youtube_name", sa.Boolean, default=True),
    sa.Column("include_instagram_handle", sa.Boolean, default=True),
    sa.Column("include_hashtags", sa.Boolean, default=True),
    sa.Column("custom_hashtags", sa.Text, default=""),
    sa.Column("max_hashtags", sa.Integer, default=5),
    sa.Column("tone", sa.String(32), default="automatic"),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("updated_at", sa.Float, nullable=False),
)

video_sources = sa.Table(
    "video_sources", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("url", sa.String(600), nullable=False, index=True),
    sa.Column("title", sa.String(300), default=""),
    sa.Column("platform", sa.String(40), default=""),
    sa.Column("thumbnail_url", sa.String(600), default=""),
    sa.Column("local_file_path", sa.Text, default=""),
    sa.Column("duration", sa.Float, default=0.0),
    sa.Column("transcript_path", sa.Text, default=""),
    sa.Column("words_path", sa.Text, default=""),
    sa.Column("imported_at", sa.Float, nullable=False),
    sa.Column("last_used_at", sa.Float, nullable=False),
    sa.Column("clip_count", sa.Integer, default=0),
    sa.Column("notes", sa.Text, default=""),
    sa.Column("file_size_bytes", sa.BigInteger, default=0),
    sa.Column("original_deleted", sa.Boolean, default=False),
    sa.Column("original_deleted_at", sa.Float, nullable=True),
    sa.Column("keep_forever", sa.Boolean, default=False),
    sa.Column("exclude_auto_delete", sa.Boolean, default=False),
    sa.Column("retention_policy", sa.String(32), default="inherit"),
    sa.Column("retention_anchor", sa.String(24), default=""),
    sa.Column("retention_custom_value", sa.Integer, default=0),
    sa.Column("retention_custom_unit", sa.String(16), default="days"),
    sa.Column("retention_reset_at", sa.Float, nullable=True),
    sa.Column("drive_file_id", sa.String(140), default="", index=True),
    sa.Column("drive_modified_at", sa.String(64), default=""),
)

deletion_history = sa.Table(
    "deletion_history", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("source_id", sa.String(64), default="", index=True),
    sa.Column("title", sa.String(300), default=""),
    sa.Column("file_path", sa.Text, default=""),
    sa.Column("file_size_bytes", sa.BigInteger, default=0),
    sa.Column("deleted_at", sa.Float, nullable=False, index=True),
    sa.Column("mode", sa.String(20), default="manual"),         # manual | auto
    sa.Column("action", sa.String(32), default="delete_original"),  # delete_original | remove_source | remove_with_clips | auto_retention
    sa.Column("policy_used", sa.String(64), default=""),
    sa.Column("status", sa.String(32), default="deleted"),     # deleted | failed | skipped_active | missing
    sa.Column("reclaimed_bytes", sa.BigInteger, default=0),
    sa.Column("error", sa.Text, default=""),
)

clip_batches = sa.Table(
    "clip_batches", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("source_id", sa.String(64), nullable=False, index=True),
    sa.Column("job_id", sa.String(80), nullable=False, index=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("batch_num", sa.Integer, default=1),
    sa.Column("clip_count", sa.Integer, default=0),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("options_json", sa.Text, default="{}"),
    sa.Column("intervals_json", sa.Text, default="[]"),
)

bulk_batches = sa.Table(
    "bulk_batches", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("batch_num", sa.Integer, default=1),
    sa.Column("name", sa.String(160), default=""),
    sa.Column("status", sa.String(24), default="running", index=True),  # running | paused | done | cancelled
    sa.Column("total_count", sa.Integer, default=0),
    sa.Column("client_token", sa.String(80), default="", index=True),
    sa.Column("options_json", sa.Text, default="{}"),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("updated_at", sa.Float, nullable=False),
)

bulk_batch_items = sa.Table(
    "bulk_batch_items", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("batch_id", sa.String(64), nullable=False, index=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("raw_url", sa.String(600), nullable=False),
    sa.Column("canonical_url", sa.String(600), nullable=False),
    sa.Column("platform", sa.String(40), default=""),
    sa.Column("title", sa.String(300), default=""),
    sa.Column("action", sa.String(24), default="import"),  # import | more_clips | skip
    sa.Column("validation_status", sa.String(40), default="Ready to Import"),
    sa.Column("source_id", sa.String(64), default="", index=True),
    sa.Column("job_id", sa.String(80), default="", index=True),
    sa.Column("status", sa.String(32), default="queued"),   # queued | downloading | transcribing | analyzing | rendering | done | error | paused | cancelled | skipped
    sa.Column("error", sa.Text, default=""),
    sa.Column("sort_order", sa.Integer, default=0),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("updated_at", sa.Float, nullable=False),
)

clip_fingerprints = sa.Table(
    "clip_fingerprints", meta,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False, index=True),
    sa.Column("creator_id", sa.String(64), default="", index=True),
    sa.Column("source_url", sa.String(600), default="", index=True),
    sa.Column("job_id", sa.String(80), default="", index=True),
    sa.Column("clip_id", sa.String(64), default=""),
    sa.Column("title", sa.String(256), default=""),
    sa.Column("start_sec", sa.Float, default=0.0),
    sa.Column("end_sec", sa.Float, default=0.0),
    sa.Column("text_hash", sa.String(64), default="", index=True),
    sa.Column("shingles_json", sa.Text, default="[]"),
    sa.Column("audio_fp", sa.String(128), default=""),
    sa.Column("posted_accounts_json", sa.Text, default="[]"),
    sa.Column("created_at", sa.Float, nullable=False),
)


def init():
    meta.create_all(engine)
    # Backward-compatible column migrations for existing SQLite/Postgres databases
    try:
        insp = sa.inspect(engine)
        cols = {c["name"] for c in insp.get_columns("clip_batches")}
        if "intervals_json" not in cols:
            with engine.begin() as c:
                c.execute(sa.text("ALTER TABLE clip_batches ADD COLUMN intervals_json TEXT DEFAULT '[]'"))
        vs_cols = {c["name"] for c in insp.get_columns("video_sources")}
        vs_add = [
            ("file_size_bytes", "INTEGER DEFAULT 0"),
            ("original_deleted", "BOOLEAN DEFAULT 0"),
            ("original_deleted_at", "FLOAT"),
            ("keep_forever", "BOOLEAN DEFAULT 0"),
            ("exclude_auto_delete", "BOOLEAN DEFAULT 0"),
            ("retention_policy", "VARCHAR(32) DEFAULT 'inherit'"),
            ("retention_anchor", "VARCHAR(24) DEFAULT ''"),
            ("retention_custom_value", "INTEGER DEFAULT 0"),
            ("retention_custom_unit", "VARCHAR(16) DEFAULT 'days'"),
            ("retention_reset_at", "FLOAT"),
            ("drive_file_id", "VARCHAR(140) DEFAULT ''"),
            ("drive_modified_at", "VARCHAR(64) DEFAULT ''"),
        ]
        for cname, ctype in vs_add:
            if cname not in vs_cols:
                with engine.begin() as c:
                    c.execute(sa.text(f"ALTER TABLE video_sources ADD COLUMN {cname} {ctype}"))
    except Exception:
        pass


def sync_job_record(job: dict):
    """Best-effort upsert of job metadata into SQLite while preserving per-job JSON storage."""
    import json
    try:
        opts = job.get("options") or {}
        now_t = time.time()
        vals = {
            "id": str(job.get("id") or "")[:80],
            "user_id": str(job.get("user") or "u_local")[:64],
            "creator_id": str(job.get("creator") or "")[:64],
            "kind": str(job.get("kind") or "video")[:24],
            "title": str(job.get("title") or "")[:256],
            "status": str(job.get("status") or "queued")[:32],
            "campaign_key": str(job.get("campaign") or "")[:64],
            "captions_enabled": bool(opts.get("captions", True)),
            "options_json": json.dumps(opts, separators=(",", ":"))[:4000],
            "created_at": float(job.get("created") or now_t),
            "updated_at": now_t,
        }
        if not vals["id"]:
            return
        with engine.begin() as c:
            row = c.execute(sa.select(job_records.c.id).where(job_records.c.id == vals["id"])).first()
            if row:
                c.execute(job_records.update().where(job_records.c.id == vals["id"]).values(**vals))
            else:
                c.execute(job_records.insert().values(**vals))
    except Exception:
        pass


def now() -> float:
    return time.time()
