"""Fixture code: only the code graph export next to it is read by the tests."""

from library.loans import renew_loan
from library.notify import send_reminder


class BaseJob:
    interval_minutes = 60


class LoanScheduler(BaseJob):
    def run(self) -> None:
        renew_loan("copy-1")
        send_reminder("reader-1")
