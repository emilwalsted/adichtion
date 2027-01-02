"""Event-loop helpers for the headless viewer tests."""
import time

from adichtion.ui import lod


def pump(app, seconds: float = 0.1) -> None:
    """Run the event loop for a while (worker results arrive as queued signals)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def no_room(window) -> None:
    """The next file is opened as on a computer without the memory for it: what the view shows is decoded as it is needed, and
    the background decoding waits for the user to be quiet."""
    window.stack.memory = lambda: (0, 8 << 30)


def loaded(stack) -> bool:
    """Whether the background is through with the file, and every curve that had to wait for it has been made."""
    grid = stack._grid().over(*stack.view_range())
    return (stack.warmer.finished and not stack._timer.isActive()
            and not any(p.from_block_index and lod.at_hand(stack.file, stack.timeline, p.index, grid) for p in stack.plots))


def wait_until(app, cond, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    app.processEvents()
    return cond()


