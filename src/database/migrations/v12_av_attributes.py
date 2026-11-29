"""
Migration v11 -> v12.

Adds the A/V technical attributes delivered by the Ultimate Backend detail
path (``EPGProgramDetails``; for magenta2 taken from ThePlatform's
``dt$avAttributes`` / ``dt$audioCompression``):

  video_aspect_ratio  TEXT     -- e.g. "16:9"
  video_color         TEXT     -- e.g. "color", "blackandwhite"
  audio_codec         TEXT     -- first/primary codec, e.g. "ac3"
  audio_channels      INTEGER  -- e.g. 2, 6

Values are stored exactly as the provider sends them.

Re-enrichment: programmes that were enriched before this migration have
``has_details = 1`` and would never be fetched again, so they would never
get the new columns. Upcoming magenta2 programmes (start_time >= now) are
therefore put back into the detail backlog. This is safe: the enrichment
UPDATE uses COALESCE, and persons are registered with INSERT OR IGNORE.
Past programmes are left alone. Other providers are not requeued - they do
not deliver these attributes yet. Remove ``_requeue_magenta2`` to skip it.
"""

import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_NEW_COLUMNS = (
    ("video_aspect_ratio", "TEXT"),
    ("video_color", "TEXT"),
    ("audio_codec", "TEXT"),
    ("audio_channels", "INTEGER"),
)

_REQUEUE_PROVIDER = "magenta2"


def migrate_v11_to_v12(conn):
    cursor = conn.cursor()

    cursor.execute("PRAGMA table_info(programs)")
    existing = {row[1] for row in cursor.fetchall()}

    for column_name, column_type in _NEW_COLUMNS:
        if column_name not in existing:
            cursor.execute(
                f"ALTER TABLE programs ADD COLUMN {column_name} {column_type}"
            )
            logger.info(f"Added column {column_name} to programs table")
        else:
            logger.info(f"Column {column_name} already exists, skipping")

    conn.commit()

    requeued = _requeue_magenta2(conn)
    logger.info(
        f"Migration to version 12 completed "
        f"({requeued} upcoming {_REQUEUE_PROVIDER} programmes requeued for enrichment)"
    )


def _requeue_magenta2(conn) -> int:
    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        """
        UPDATE programs
        SET has_details = 0,
            detail_fetch_attempts = 0
        WHERE import_source = 'ultimate_grid'
          AND has_details = 1
          AND start_time >= ?
          AND provider_id IN (SELECT id FROM providers WHERE name = ?)
        """,
        (now, _REQUEUE_PROVIDER),
    )
    conn.commit()
    return cursor.rowcount if cursor.rowcount is not None else 0
