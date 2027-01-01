"""
Speed and memory check of the real app (`make bench`): prints each number and fails when one is over
its limit. Not part of the unit tests, because timings depend on the machine. It runs without a
Docker daemon and with a throw-away home folder, so the user's settings are neither read nor changed.
"""

import json
import os
import subprocess
import sys
import tempfile
import time

RUNS = 3        # the best of these counts: other programs can only make a run slower
# name -> (limit, unit). Each limit lies between the value of January 2027 and the one before the
# fixes of that month (in brackets), so undoing a fix fails here. A much slower PC needs higher ones.
LIMITS = {
    "start-up": (550, "ms"),                    # 350 (650-790)
    "memory after start": (80, "MB"),           # 73 (87)
    "show 1,000 rows": (45, "ms"),              # 25 (59)
    "reload 23 rows": (12, "ms"),               # 3 (21)
    "40 resize steps": (800, "ms"),             # 320 (1280)
    "memory added by resizing": (5, "MB"),      # 0 (17)
}


def _memory():
    with open("/proc/self/statm") as file:
        return int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6


def _measure():
    """One run of the app in this process; prints the numbers as JSON."""
    started = time.perf_counter()
    from src.utils.platform_utils import prepare_environment
    prepare_environment()
    import docker_gui_modular as gui
    gui.docker_needs_sudo = lambda: False       # never ask for a password
    gui.check_docker_installed = gui.check_terminal_installed = lambda: True
    numbers = {}

    def timed(name, action):
        begin = time.perf_counter()
        action()
        root.update_idletasks()
        numbers[name] = (time.perf_counter() - begin) * 1000

    app = gui.DockerGUI()
    root = app.root
    root.update_idletasks()
    numbers["start-up"] = (time.perf_counter() - started) * 1000

    def rest():
        numbers["memory after start"] = _memory()
        columns = ["CONTAINER ID", "NAME", "IMAGE", "STATUS", "PORTS", "SIZE", "CREATED"]
        rows = [[f"{i:012x}", f"name-{i}", f"image:{i}", "Up 2 hours", "80/tcp", "1MB", "2026-12-01 10:00:00 +0000 UTC"]
                for i in range(1000)]

        def show(count):
            app.display_manager.show_table(columns, rows[:count], "container", "Containers", False)

        show(5)         # the first table also builds its toolbar
        root.update_idletasks()
        timed("show 1,000 rows", lambda: show(1000))
        show(23)
        timed("reload 23 rows", lambda: show(23))

        app._show_landing()
        root.update()
        before = _memory()

        def resize():
            for step in range(40):
                root.geometry(f"{1200 + step * 6}x800")
                root.update()

        timed("40 resize steps", resize)
        numbers["memory added by resizing"] = max(_memory() - before, 0)
        print(json.dumps(numbers), flush=True)
        os._exit(0)     # background checks may still be running

    root.after(500, rest)
    root.mainloop()


def main():
    runs = []
    for _ in range(RUNS):
        with tempfile.TemporaryDirectory() as home:
            # no session bus: the saved password in the user's keyring stays out of reach
            env = {**os.environ, "HOME": home, "DOCKER_GUI_ACCEPT_TERMS": "yes",
                   "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent"}
            result = subprocess.run([sys.executable, "-m", "tests.benchmark", "--measure"], env=env,
                                    stdout=subprocess.PIPE, text=True, timeout=60, check=True)
            runs.append(json.loads(result.stdout.splitlines()[-1]))
    failed = False
    for name, (limit, unit) in LIMITS.items():
        best = min(run[name] for run in runs)
        failed |= best > limit
        print(f"{'TOO HIGH' if best > limit else 'ok':9} {name:26} {best:7.0f} {unit:3} (limit {limit})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_measure() if "--measure" in sys.argv else main())
