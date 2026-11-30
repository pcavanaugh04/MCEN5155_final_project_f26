"""
keep_awake.py (stops Windows from going to sleep while a long run is going)

    with keep_awake.KeepAwake(display=True):
        ...long run...

Uses SetThreadExecutionState, the standard Windows call that media players and installers
use. While it is on, Windows will not sleep because the computer looks idle. It is undone
automatically when the run ends (or the program closes or crashes).

  display=True   also keeps the screen on. Needed on laptops with "Modern Standby", which
                 go to sleep as soon as the screen turns off, whatever the program asks.
  display=False  lets the screen turn off (enough on desktops with classic sleep).

It cannot stop sleep that you ask for: closing the lid, pressing the power button or
choosing Sleep still put the computer to sleep. On battery, Windows may also sleep when the
battery runs low, so keep the computer plugged in for long runs. Does nothing on other
operating systems.
"""
import sys

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


class KeepAwake:
    def __init__(self, display=True, log=print):
        self.display = display
        self.log = log
        self.active = False

    def __enter__(self):
        if sys.platform != "win32":
            return self
        import ctypes
        flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | (ES_DISPLAY_REQUIRED if self.display else 0)
        if ctypes.windll.kernel32.SetThreadExecutionState(flags):
            self.active = True
            screen = "and the screen on " if self.display else ""
            self.log(f"Keeping the computer awake {screen}during this run "
                     "(closing the lid or choosing Sleep still sleeps it; keep it plugged in).")
        else:
            self.log("WARNING: could not ask Windows to stay awake; check the sleep settings.")
        return self

    def __exit__(self, *exc):
        if self.active:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)   # back to normal
            self.active = False
        return False
