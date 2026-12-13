# HTTP interface

All routes live under `/api/v1` and answer with JSON.

## List loans

`GET /api/v1/loans` returns the loans of the signed-in reader, newest first. The handler is `list_loans`.
Each item carries the title, the due date and the number of renewals left.

## Renew a loan

`POST /api/v1/loans/{id}/renew` extends a loan. The handler is `renew_loan`; it answers 409 when the title is
reserved by somebody else and 422 when the loan is overdue. The rules are in `docs/lending.md`.

## Reserve a copy

`POST /api/v1/reservations` puts the reader in the queue for a title. The handler is `reserve_copy`; it
answers 409 when the reader already holds five reservations.
