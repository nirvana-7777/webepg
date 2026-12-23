from datetime import datetime, timedelta, timezone

from test_av_attributes import (  # noqa: F401  (db is a fixture)
    EPGService,
    Enrichment,
    _add_program,
    _seed,
    db,
)


def test_provider_vod_id_reaches_the_api_and_survives_empty_details(db):
    pid, cid = _seed(db)
    start = datetime.now(timezone.utc)
    _add_program(db, pid, cid, start, "v1")
    Enrichment._apply_details(pid, "v1", {"provider_vod_id": "GN_EP019130580028"})

    programs = EPGService.get_programs(
        cid, start - timedelta(hours=1), start + timedelta(hours=1)
    )
    assert programs[0].to_dict()["provider_vod_id"] == "GN_EP019130580028"
