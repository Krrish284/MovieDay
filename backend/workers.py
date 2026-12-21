"""Background workers (threads inside the API process; can be split into their own process later).

  expiry     releases seat holds whose 5 minutes are up
  notify     sends queued emails with retries
  reconcile  settles payments whose outcome we never saw
"""
import logging
import threading

from .config import settings
from .services import booking, notifications, payment, refunds

log = logging.getLogger("MovieDay.workers")


class Workers:
    def __init__(self):
        self.stop = threading.Event()
        self.threads: list[threading.Thread] = []

    def _loop(self, name, interval, fn):
        while not self.stop.wait(interval):
            try:
                fn()
            except Exception:  # noqa: BLE001 - a worker must never die
                log.exception("worker %s iteration failed", name)

    def start(self):
        jobs = [
            ("expiry", settings.EXPIRY_SWEEP_SECONDS, lambda: (booking.sweep_expired(), refunds.process_pending_refunds())),
            ("notify", settings.NOTIFY_POLL_SECONDS, notifications.process_due),
            ("reconcile", 15.0, payment.reconcile_pending),
        ]
        for name, interval, fn in jobs:
            t = threading.Thread(target=self._loop, args=(name, interval, fn), daemon=True, name=f"worker-{name}")
            t.start()
            self.threads.append(t)
        log.info("Background workers started")

    def shutdown(self):
        self.stop.set()


workers = Workers()
