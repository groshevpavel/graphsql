# Streaming

Use `fetch_all` for one bounded page. For incremental consumption,
iterate `stream` inside the lifetime of the asynchronous session.

```python
from contextlib import aclosing

async with aclosing(graph.stream(session, partition_size=100)) as items:
    async for item in items:
        await write_item(item)
        if should_stop():
            break
```

`aclosing` finalizes the generator after an early break. The generator
closes the underlying cursor. Your application still owns the session,
transactions and engine.

A partition contains root rows. Selected child collections can be larger.
The SQL page limit still applies while streaming. To read more, issue
successive ordered pages. Check driver support for server-side cursors and
concurrent relationship loads before using streaming in a long export.
