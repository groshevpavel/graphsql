"""The installed distribution must be enough to run the guide with aiosqlite."""

import sys
import json
import subprocess

from pathlib import Path


def test_quick_start_from_outside_checkout(tmp_path: Path) -> None:
    """
    Run the quick start outside the repository and check its response and SQL.
    """

    example = Path(__file__).resolve().parents[1] / "examples/quickstart.py"
    result = subprocess.run(
        [sys.executable, "-I", str(example)],
        cwd=tmp_path,
        check=True,
        text=True,
        capture_output=True,
        timeout=30,
    )
    data, offset = json.JSONDecoder().raw_decode(result.stdout)
    assert data["books"] == [
        {
            "id": 1,
            "title": "Low Tide",
            "author": {"fullName": "Ada Bell"},
            "readingHours": 4,
        },
        {
            "id": 2,
            "title": "Night Ferry",
            "author": {"fullName": "Ada Bell"},
            "readingHours": 7,
        },
    ]
    assert result.stdout[offset:].count("SELECT ") == 2
