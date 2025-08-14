from app.extract import parse_date, to_csv, to_json, MessageRow
from datetime import datetime, timezone
import os
import json


def test_parse_date_accepts_date_only():
    dt = parse_date("2024-01-01")
    assert dt.tzinfo is not None
    assert dt.year == 2024


def test_exporters_tmpdir(tmp_path):
    rows = [
        MessageRow(
            timestamp=datetime(2024, 1, 1, tzinfo=timezone.utc).isoformat(),
            guild_id=1,
            channel_id=2,
            channel_name="general",
            message_id=3,
            author_id=4,
            content="hello",
            attachments=["http://example.com/a.png"],
            jump_url="https://discord.com/channels/1/2/3",
        )
    ]

    csv_path = tmp_path / "messages.csv"
    json_path = tmp_path / "messages.json"

    to_csv(rows, str(csv_path))
    to_json(rows, str(json_path))

    assert csv_path.exists()
    assert json_path.exists()

    data = json.loads(json_path.read_text())
    assert data[0]["author_id"] == 4
