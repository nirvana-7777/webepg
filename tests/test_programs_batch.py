import sys
from pathlib import Path
from unittest.mock import MagicMock

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.api import ServiceRegistry  # noqa: E402
from src.api.channels import channels_bp  # noqa: E402

QUERY = "start=2026-01-01T00:00:00Z&end=2026-01-02T00:00:00Z"


def test_batch(monkeypatch):
    service = MagicMock()
    service.get_channel_by_id_or_alias.side_effect = lambda i: MagicMock(id=1) if i == "a" else None
    program = MagicMock()
    program.to_dict.return_value = {"title": "News"}
    service.get_programs.return_value = [program]
    monkeypatch.setattr(ServiceRegistry, "epg_service", service)
    app = Flask(__name__)
    app.register_blueprint(channels_bp)
    client = app.test_client()

    response = client.get(f"/programs?channel=a&channel=x&{QUERY}")
    assert response.get_json() == {"programs": {"a": [{"title": "News"}], "x": []}}
    assert client.get(f"/programs?{QUERY}").status_code == 400
