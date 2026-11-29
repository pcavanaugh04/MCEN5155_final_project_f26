"""
console_log.py (adds a time stamp and elapsed times to every console line)

    import console_log
    console_log.install()

After install(), every line printed to the console (by this program and everything it calls,
e.g. flexure_pipeline.py and geometry_generator.py) starts with

    [2026-11-30 10:15:02 | +0:12:34 | +63.2s]  ...the original text...

  date and time    when the line was printed
  +h:mm:ss         time since install() (the start of the run)
  +N.Ns            time since the previous line (how long that step took)

Abaqus itself writes to its own log files, so its output is not affected. Text written
directly by compiled libraries (not through Python's print) is also not stamped.
"""
import sys
import threading
import time

_state = {"start": None, "last": None}
_lock = threading.Lock()


def _stamp():
    now = time.time()
    elapsed = int(now - _state["start"])
    step = now - _state["last"]
    _state["last"] = now
    hours, rest = divmod(elapsed, 3600)
    minutes, seconds = divmod(rest, 60)
    return (f"[{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))} | "
            f"+{hours}:{minutes:02d}:{seconds:02d} | +{step:.1f}s]  ")


class TimestampedStream:
    """Wraps sys.stdout / sys.stderr and puts a stamp at the start of every line."""

    def __init__(self, stream):
        self.stream = stream
        self.at_line_start = True

    def write(self, text):
        if not text:
            return 0
        with _lock:
            out = []
            for piece in text.splitlines(keepends=True):
                if self.at_line_start and piece.strip("\r\n"):
                    out.append(_stamp())
                out.append(piece)
                self.at_line_start = piece.endswith(("\n", "\r"))
            self.stream.write("".join(out))
        return len(text)

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):          # encoding, isatty, fileno, ... come from the real stream
        return getattr(self.stream, name)


def start_time():
    """When install() was called (None if it was not)."""
    return _state["start"]


def install(start=None):
    """Start stamping console output (safe to call more than once). start: the time the run
    began, so worker processes show the same elapsed time as the main process."""
    if isinstance(sys.stdout, TimestampedStream):
        return
    _state["start"] = start or time.time()
    _state["last"] = time.time()
    sys.stdout = TimestampedStream(sys.stdout)
    sys.stderr = TimestampedStream(sys.stderr)
