"""File-based locking for scan_recent."""

import os
from datetime import UTC, datetime


class LockError(Exception):
    """Lock acquisition failed."""

    pass


class FileLock:
    """File-based lock for ensuring single scanner instance."""

    def __init__(self, lock_path: str, stale_hours: int = 6):
        """Initialize file lock.

        Args:
            lock_path: Path to lock file
            stale_hours: Hours after which a lock is considered stale
        """
        self.lock_path = lock_path
        self.stale_hours = stale_hours
        self._fd = None
        self._acquired = False

    def acquire(self) -> bool:
        """Acquire the lock.

        Returns:
            True if lock acquired successfully

        Raises:
            LockError: If another process holds the lock
        """
        # Check for existing lock
        if os.path.exists(self.lock_path):
            # Read lock info
            try:
                with open(self.lock_path) as f:
                    content = f.read().strip()
                    lines = content.split("\n")
                    if len(lines) >= 2:
                        lock_time_str = lines[0]
                        lock_pid = lines[1]

                        # Parse lock time
                        lock_time = datetime.fromisoformat(lock_time_str.replace("Z", "+00:00"))
                        now = datetime.now(UTC)
                        age_hours = (now - lock_time).total_seconds() / 3600

                        # Check if stale
                        if age_hours < self.stale_hours:
                            raise LockError(
                                f"Another scan is active (PID {lock_pid}, started {lock_time_str})"
                            )

                        # Stale lock - warn and replace
                        print(
                            f"WARNING: Replacing stale lock (age {age_hours:.1f}h, PID {lock_pid})"
                        )
                        os.remove(self.lock_path)
            except (OSError, ValueError) as e:
                # If we can't read the lock, try to remove it
                print(f"WARNING: Could not read lock file: {e}")
                try:
                    os.remove(self.lock_path)
                except OSError:
                    pass

        # Create lock file (exclusive)
        try:
            self._fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)

            # Write lock info
            lock_info = f"{datetime.now(UTC).isoformat()}\n{os.getpid()}\n"
            os.write(self._fd, lock_info.encode("utf-8"))

            self._acquired = True
            return True

        except OSError as e:
            raise LockError(f"Failed to acquire lock: {e}")

    def release(self):
        """Release the lock."""
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

        if self._acquired:
            try:
                os.remove(self.lock_path)
            except OSError:
                pass
            self._acquired = False

    def __enter__(self):
        """Context manager entry."""
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit."""
        self.release()
