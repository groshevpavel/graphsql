"""Record all eight selections for the interactive documentation."""

import json
import asyncio

from pathlib import Path

from quickstart import run


async def capture() -> str:
    """
    Record SQL and response data for all eight field selections.
    """

    records = []
    for mask in range(8):
        fields = ["id"]
        for bit, field in enumerate(
            ("title", "author { fullName }", "readingHours")
        ):
            if mask & (1 << bit):
                fields.append(field)
        query = "{ books { " + " ".join(fields) + " } }"
        data, statements = await run(query)
        assert len(statements) == 1 + bool(mask & 2)
        assert ("books.pages" in statements[0]) == bool(mask & 4)
        assert ("books.title" in statements[0]) == bool(mask & 1)
        assert data["books"][0] == {
            "id": 1,
            **({"title": "Low Tide"} if mask & 1 else {}),
            **({"author": {"fullName": "Ada Bell"}} if mask & 2 else {}),
            **({"readingHours": 4} if mask & 4 else {}),
        }
        records.append({"query": query, "sql": statements, "data": data})

    return json.dumps(records, indent=2) + "\n"


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    (root / "docs/assets/queries.json").write_text(
        asyncio.run(capture()), encoding="utf-8"
    )
