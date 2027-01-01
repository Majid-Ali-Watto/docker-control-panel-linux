import threading

def startThreadForTask(task):
    """Start a thread for a given task"""
    return threading.Thread(target=task, daemon=True).start()


def line_batcher(schedule, deliver, delay_ms=80):
    """(on_line, flush) for a stream's reader thread: lines are collected and handed to
    deliver(lines) on the Tk thread at most every `delay_ms`, so a chatty stream cannot starve the
    window. `schedule(ms, fn)` is the window's `after`; call flush() on the Tk thread at the end."""
    pending, lock = [], threading.Lock()

    def flush():
        with lock:
            lines, pending[:] = pending[:], []
        if lines:
            deliver(lines)

    def on_line(line):
        with lock:
            pending.append(line)
            first = len(pending) == 1
        if first:
            schedule(delay_ms, flush)

    return on_line, flush
