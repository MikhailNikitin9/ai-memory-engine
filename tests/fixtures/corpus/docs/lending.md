# Lending rules

These rules describe how readers borrow, renew and return books.

## Loan period

A reader can keep a borrowed book for 21 days. The period starts on the day the book leaves the desk, not on
the day it was reserved. The limit is set by `LENDING_MAX_DAYS` and applies to every branch of the library.

## Renewals

A loan can be renewed twice, each time for 14 more days, unless another reader has reserved the same title.
Renewal is refused once the book is overdue; the reader has to bring it back first.

## Late returns

When a book is returned late the reader pays a fee of ten cents for every day after the due date, capped at
the price of the book. Three late returns in a year suspend the reader's card for a month. Fees are recorded
by the `charge_late_fee` routine and can be waived by a librarian.

## Reservations

A reader may hold up to five reservations. When a reserved copy comes back, it waits on the hold shelf for
three working days; after that the reservation passes to the next reader in the queue.
