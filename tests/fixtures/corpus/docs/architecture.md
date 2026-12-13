# Architecture

The service is one web process, one background worker and one database.

## Web process

The web process serves the reader's pages and the HTTP interface described in `docs/api.md`. It keeps no
state of its own: every request reads the catalogue and the loans from the database.

## Background jobs

The worker runs `LoanScheduler`, which wakes every hour, finds loans that fall due the next day and queues a
reminder for each reader. It is configured in `worker/schedule.toml`. A second job, `purge_sessions`, removes
finished reader sessions every night.

```python
# This is a comment inside a code block, not a heading
scheduler = LoanScheduler(interval_minutes=60)
scheduler.start()
```

## Database

One relational database holds the catalogue, the readers, the loans and the sessions. Copies of a title are
rows of `book_copies`; a loan links a copy to a reader and carries the due date.

### Backups

A full copy of the database is taken every night and kept for thirty days. Restoring is tested once a
quarter by loading the latest copy into an empty server and comparing the number of loans.
