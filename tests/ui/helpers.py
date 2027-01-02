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


def at_rest(app, stack, timeout: float = 20.0) -> bool:
    """Run the event loop until the view has nothing left to do: no pass is due, the worker is through with what it was asked
    for, the axes have found their width and the picture is drawn.  One of these leads to the next, so it has to have been so
    for a moment."""
    calm = [0]

    def still() -> bool:
        busy = (stack._timer.isActive() or stack._axis_timer.isActive() or stack._held or stack._render_live is not None
                or stack.one_paint._held)
        calm[0] = 0 if busy else calm[0] + 1
        return calm[0] >= 5

    return wait_until(app, still, timeout)


def wait_until(app, cond, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    app.processEvents()
    return cond()


