"""A/V attributes end to end: migration v12, enrichment, JSON API, XMLTV."""
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.database import connection as connection_module  # noqa: E402
from src.database.connection import initialize_db  # noqa: E402
from src.database.migrations.v12_av_attributes import migrate_v11_to_v12  # noqa: E402
from src.database.models import Program  # noqa: E402
from src.database.schema import SchemaManager  # noqa: E402
from src.parsers.xmltv_serializer import XMLTVSerializer  # noqa: E402
from src.services.epg_service import EPGService  # noqa: E402
from src.services.ultimate_backend_detail_enrichment_service import (  # noqa: E402
    UltimateBackendDetailEnrichmentService as Enrichment,
)

AV_COLUMNS = {"video_aspect_ratio", "video_color", "audio_codec", "audio_channels"}

# What the Ultimate Backend returns in "details" for telekom.de-0334c361
DETAILS = {
    "description": "Betty verweigert ihrer Halbschwester jede Entschuldigung.",
    "audio_languages": ["de"],
    "subtitle_languages": ["deu"],
    "video_aspect_ratio": "16:9",
    "video_color": "color",
    "audio_codec": "ac3",
    "audio_channels": 2,
}


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "epg.db")
    SchemaManager.initialize_database(path)
    connection_module._db_instance = None
    conn = initialize_db(path)
    yield conn
    conn.close_all()
    connection_module._db_instance = None


def _columns(conn):
    return {r[1] for r in conn.execute("PRAGMA table_info(programs)").fetchall()}


def _add_program(db, provider_id, channel_id, start, schedule_id, has_details=0):
    db.execute(
        "INSERT INTO programs (channel_id, provider_id, start_time, end_time, title, "
        "import_source, has_details, schedule_id, detail_fetch_attempts) "
        "VALUES (?, ?, ?, ?, 'T', 'ultimate_grid', ?, ?, 2)",
        (
            channel_id,
            provider_id,
            start.isoformat(),
            (start + timedelta(minutes=50)).isoformat(),
            has_details,
            schedule_id,
        ),
    )


def _seed(db, provider_name="magenta2"):
    db.execute(
        "INSERT INTO providers (name, xmltv_url) VALUES (?, 'x')", (provider_name,)
    )
    db.execute("INSERT OR IGNORE INTO channels (name, display_name) VALUES ('c', 'C')")
    pid = db.fetchone("SELECT id FROM providers WHERE name = ?", (provider_name,))[0]
    cid = db.fetchone("SELECT id FROM channels WHERE name = 'c'")[0]
    return pid, cid


def test_fresh_database_is_v12_with_av_columns(db):
    assert SchemaManager.SCHEMA_VERSION >= 12
    assert AV_COLUMNS <= {r[1] for r in db.fetchall("PRAGMA table_info(programs)")}


def test_v11_to_v12_adds_columns_and_requeues_future_magenta2_only(tmp_path):
    path = str(tmp_path / "old.db")
    SchemaManager.initialize_database(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    for col in AV_COLUMNS:
        conn.execute(f"ALTER TABLE programs DROP COLUMN {col}")
    assert not (AV_COLUMNS & _columns(conn))

    conn.execute("INSERT INTO providers (name, xmltv_url) VALUES ('magenta2', 'x')")
    conn.execute("INSERT INTO providers (name, xmltv_url) VALUES ('joyn', 'x')")
    conn.execute("INSERT INTO channels (name, display_name) VALUES ('c', 'C')")
    now = datetime.now(timezone.utc)
    rows = [
        (1, now + timedelta(hours=2), "future-m2"),
        (1, now - timedelta(hours=2), "past-m2"),
        (2, now + timedelta(hours=5), "future-joyn"),
    ]
    for provider_id, start, sid in rows:
        conn.execute(
            "INSERT INTO programs (channel_id, provider_id, start_time, end_time, "
            "title, import_source, has_details, schedule_id, detail_fetch_attempts) "
            "VALUES (1, ?, ?, ?, 'T', 'ultimate_grid', 1, ?, 2)",
            (provider_id, start.isoformat(),
             (start + timedelta(minutes=50)).isoformat(), sid),
        )
    conn.commit()

    migrate_v11_to_v12(conn)
    migrate_v11_to_v12(conn)  # idempotent

    assert AV_COLUMNS <= _columns(conn)
    state = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            "SELECT schedule_id, has_details, detail_fetch_attempts FROM programs"
        )
    }
    assert state["future-m2"] == (0, 0)  # requeued
    assert state["past-m2"] == (1, 2)  # untouched
    assert state["future-joyn"] == (1, 2)  # other provider untouched
    conn.close()


def test_apply_details_stores_av_attributes(db):
    pid, cid = _seed(db)
    _add_program(db, pid, cid, datetime.now(timezone.utc), "s1")

    assert Enrichment._apply_details(pid, "s1", DETAILS) == 1

    row = db.fetchone(
        "SELECT video_aspect_ratio, video_color, audio_codec, audio_channels, "
        "audio_languages, subtitle_languages FROM programs WHERE schedule_id='s1'"
    )
    assert tuple(row)[:4] == ("16:9", "color", "ac3", 2)
    # language codes stay raw
    assert row["subtitle_languages"] == '["deu"]'


def test_apply_details_ignores_bad_channels_and_keeps_existing(db):
    pid, cid = _seed(db)
    _add_program(db, pid, cid, datetime.now(timezone.utc), "s2")
    db.execute("UPDATE programs SET audio_codec = 'aac' WHERE schedule_id = 's2'")

    Enrichment._apply_details(
        pid, "s2", {"audio_channels": 0, "audio_codec": None, "video_color": ""}
    )

    row = db.fetchone(
        "SELECT audio_channels, audio_codec, video_color FROM programs "
        "WHERE schedule_id='s2'"
    )
    assert tuple(row) == (None, "aac", None)


def test_json_api_exposes_av_attributes(db):
    pid, cid = _seed(db)
    start = datetime.now(timezone.utc)
    _add_program(db, pid, cid, start, "s3")
    Enrichment._apply_details(pid, "s3", DETAILS)
    _add_program(db, pid, cid, start + timedelta(hours=3), "s4")  # not enriched

    programs = EPGService.get_programs(
        cid, start - timedelta(hours=1), start + timedelta(hours=5)
    )
    enriched, plain = [p.to_dict() for p in programs]
    assert enriched["video_aspect_ratio"] == "16:9"
    assert enriched["video_color"] == "color"
    assert enriched["audio_codec"] == "ac3"
    assert enriched["audio_channels"] == 2
    assert not AV_COLUMNS & set(plain)  # omitted when unknown


def test_program_from_row_without_av_columns_is_tolerated():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT 1 AS id, 1 AS channel_id, 1 AS provider_id, NULL AS start_time, "
        "NULL AS end_time, 't' AS title, NULL AS subtitle, NULL AS description, "
        "NULL AS category, NULL AS episode_num, NULL AS rating, NULL AS actors, "
        "NULL AS directors, NULL AS icon_url, NULL AS created_at"
    ).fetchone()
    assert Program.from_db_row(row).audio_channels is None


def _xml(program):
    base = {
        "start_time": datetime(2026, 12, 1, 18, tzinfo=timezone.utc),
        "end_time": datetime(2026, 12, 1, 18, 50, tzinfo=timezone.utc),
        "title": "T",
        "rating": "12",
        "has_episode_info": 1,
    }
    el = XMLTVSerializer().serialize_program({**base, **program}, "ch")
    return el, [c.tag for c in el]


def test_xmltv_video_audio_elements_and_dtd_order():
    el, tags = _xml(
        {"video_aspect_ratio": "16:9", "video_color": "color",
         "audio_codec": "ac3", "audio_channels": 2}
    )
    assert el.find("video/colour").text == "yes"
    assert el.find("video/aspect").text == "16:9"
    assert el.find("audio/stereo").text == "stereo"
    assert tags.index("video") < tags.index("audio") < tags.index("new") < tags.index("rating")
    assert [c.tag for c in el.find("video")] == ["colour", "aspect"]


@pytest.mark.parametrize(
    "codec,channels,expected",
    [
        ("aac", 1, "mono"),
        ("aac", 2, "stereo"),
        ("ac3", 6, "dolby digital"),
        ("aac", 6, "surround"),
        ("ac3", None, None),
        ("ac3", 0, None),
    ],
)
def test_xmltv_stereo_mapping(codec, channels, expected):
    el, _ = _xml({"audio_codec": codec, "audio_channels": channels})
    audio = el.find("audio")
    assert (audio.find("stereo").text if audio is not None else None) == expected


def test_xmltv_omits_unknown_av_and_maps_bw():
    el, tags = _xml({"video_color": "weird"})
    assert "video" not in tags and "audio" not in tags
    el, _ = _xml({"video_color": "blackandwhite"})
    assert el.find("video/colour").text == "no"
    assert el.find("video/aspect") is None
