"""Session-only desktop capture authorization."""
import threading


class ScreenCaptureBlocked(RuntimeError):
    """Safe, category-only explanation for blocking a screenshot."""


class ScreenAccess:
    def __init__(self):
        self._lock = threading.Lock()
        self._allowed = False
        self._generation = 0

    def set_from_dashboard(self, enabled):
        with self._lock:
            self._generation += 1
            self._allowed = bool(enabled)

    def ticket(self):
        with self._lock:
            return self._generation if self._allowed else None

    def permits(self, ticket):
        return ticket is not None and self.ticket() == ticket

    def require(self, ticket):
        if not self.permits(ticket):
            raise ScreenCaptureBlocked("Screen sharing is off or its permission changed. Use the dashboard screen button.")


access = ScreenAccess()

