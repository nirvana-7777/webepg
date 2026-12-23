"""
Migration v12 -> v13.

Adds programs.provider_vod_id (magenta2: the GN_ id of the VOD version) and
puts upcoming magenta2 programmes back into the detail backlog so they get it.
"""

import logging

from .v12_av_attributes import _requeue_magenta2

logger = logging.getLogger(__name__)


def migrate_v12_to_v13(conn):
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(programs)")
    if "provider_vod_id" not in {row[1] for row in cursor.fetchall()}:
        cursor.execute("ALTER TABLE programs ADD COLUMN provider_vod_id TEXT")
    conn.commit()

    requeued = _requeue_magenta2(conn)
    logger.info(
        f"Migration to version 13 completed "
        f"({requeued} upcoming magenta2 programmes requeued for enrichment)"
    )
