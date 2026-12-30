---
title: GraphSQL for Strawberry and SQLAlchemy
hide:
  - toc
---

<div class="intro">
<p class="eyebrow">PYTHON &nbsp; / &nbsp; STRAWBERRY &nbsp; / &nbsp; SQLALCHEMY</p>
<h1>From GraphQL fields<br>to <em>SQL queries.</em></h1>
<p>Choose the fields your client needs. GraphSQL plans the columns and relationships, then maps the results back to Strawberry types.</p>
<div class="actions"><a href="quickstart/">Run the example &nbsp; →</a><a href="query/">Browse the API</a></div>
</div>

## Try it

Toggle fields to compare eight recorded SQLite runs of the same resolver.
The example returns two books by one author.

<div class="explorer" id="explorer">
  <fieldset><legend>Book fields</legend>
    <label><input type="checkbox" checked disabled> id</label>
    <label><input type="checkbox" data-bit="1" checked> title</label>
    <label><input type="checkbox" data-bit="2" checked> author</label>
    <label><input type="checkbox" data-bit="4"> readingHours</label>
  </fieldset>
  <div class="trace">
    <div class="bar">GraphQL <span id="count" aria-live="polite"></span></div>
    <pre id="query">{ books { id title author { fullName } } }</pre>
    <div class="bar"><button type="button" aria-pressed="true" data-panel="sql">SQL</button><button type="button" aria-pressed="false" data-panel="data">Response</button></div>
    <pre id="output">Loading the recorded queries…</pre>
  </div>
  <p id="reason"></p>
</div>

The [full example](quickstart.md) shows how the mapping works, including
the private column used to estimate reading time.

## Where to start

- [Map a type](mapping.md) and validate it at startup.
- [Load a relationship](relationships.md) or project just one related value.
- [Count matching rows](pagination.md) before applying page limits.
- [Inspect an unexpected query](errors.md) and trace its dependencies.

## When to use GraphSQL

Use it when several clients request different shapes of the same relational
data. For a fixed report, a handwritten query may be easier to review.
Keep authorization, session management and writes in your application.
