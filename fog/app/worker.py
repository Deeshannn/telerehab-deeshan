"""The background process of the fog node.

It watches connection 1 (every laptop separately), and from Phase 8 also
connection 2 (the cloud), and sends stored data to the cloud.
"""
import logging
import signal
import sys
import time

from .config import settings
from .db import init, pool, set_device_state

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("worker")
ALIVE_FILE = "/tmp/worker-alive"  # Kubernetes and Docker check the age of this file


def watch_devices() -> None:
    """A laptop that stops sending heartbeats becomes LATE and then OFFLINE."""
    with pool.connection() as con:
        quiet = con.execute(
            "SELECT device_id, extract(epoch FROM now()-last_seen)::int AS age FROM devices "
            "WHERE last_seen < now() - make_interval(secs => %s)", (settings.late_after_seconds,)).fetchall()
        for d in quiet:
            state = "OFFLINE" if d["age"] > settings.offline_after_seconds else "LATE"
            set_device_state(con, d["device_id"], state, f"no heartbeat for {d['age']} s")


def main() -> None:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # stop at once when Docker or Kubernetes asks
    init()
    cloud = None
    if settings.cloud_url:
        from .cloud_sync import CloudSync
        cloud = CloudSync()
    # Only one worker may be active. A second one waits here until the first one is gone.
    guard = pool.getconn()
    guard.autocommit = True
    guard.execute("SELECT pg_advisory_lock(2)")
    log.info("worker started, cloud %s", settings.cloud_url or "not configured")
    while True:
        guard.execute("SELECT 1")  # if the database went away we lost the lock: crash and be restarted
        watch_devices()
        if cloud:
            cloud.step()
        with open(ALIVE_FILE, "w") as f:
            f.write(str(time.time()))
        time.sleep(2)


if __name__ == "__main__":
    main()
