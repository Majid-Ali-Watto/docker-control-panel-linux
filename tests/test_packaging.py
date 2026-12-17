"""Packaging: the Makefile targets, the .deb scripts, and that they stay in step with install.sh."""
import os
import re
import shutil
import sys
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEB_DIR = os.path.join(ROOT, "packaging", "deb")


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def _terminals(script):
    match = re.search(r"for t in ([^;]*?); do", script, re.S)
    return match.group(1).replace("\\", " ").split()


class MakefileTests(unittest.TestCase):
    def test_has_the_everyday_targets(self):
        makefile = _read("Makefile")
        for target in ("run", "start", "stop", "restart", "status", "install", "uninstall", "test", "lint",
                       "deb", "deb-install", "deb-remove", "bundle", "clean"):
            self.assertRegex(makefile, r"(?m)^%s:" % re.escape(target))

    def test_every_target_is_documented_for_make_help(self):
        makefile = _read("Makefile")
        for line in re.findall(r"(?m)^([a-z-]+):.*$", makefile):
            self.assertIn("##", re.search(r"(?m)^%s:.*$" % re.escape(line), makefile).group(0), line)


class DebScriptTests(unittest.TestCase):
    def test_scripts_are_valid_bash(self):
        for name in ("build.sh", "postinst", "postrm"):
            result = subprocess.run(["bash", "-n", os.path.join(DEB_DIR, name)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_terminal_list_matches_the_installer(self):
        self.assertEqual(_terminals(_read("packaging", "deb", "postinst")), _terminals(_read("install.sh")))

    def test_python_probe_matches_the_installer(self):
        for name in ("MIN_PY_MINOR=8", "import sys, tkinter, venv, ensurepip", "tkinter.TkVersion < 8.6",
                     "import tkinter, ttkbootstrap, PIL"):
            self.assertIn(name, _read("packaging", "deb", "postinst"))
            self.assertIn(name, _read("install.sh"))

    def test_control_depends_on_what_the_installer_installs(self):
        control = _read("packaging", "deb", "control.in")
        for package in ("python3-tk", "python3-venv", "python3-pip", "docker.io", "libsecret-tools", "sudo", "xterm",
                        "docker-compose-v2", "docker-buildx", "libnotify-bin"):
            self.assertIn(package, control)

    def test_docker_is_a_hard_dependency_and_optional_tools_are_not(self):
        control = _read("packaging", "deb", "control.in")
        depends = re.search(r"(?ms)^Depends:(.*?)^Recommends:", control).group(1)
        self.assertIn("docker.io", depends)
        for optional in ("trivy", "podman", "libsecret-tools", "xterm"):
            self.assertNotIn(optional, depends)
        self.assertRegex(control, r"(?m)^Suggests: .*trivy")

    def test_desktop_entry_uses_the_installed_icon_name(self):
        entry = _read("packaging", "deb", "docker-gui.desktop")
        self.assertIn("Icon=docker-control-panel", entry)
        self.assertIn("Exec=docker-gui", entry)

    def test_desktop_entries_claim_the_window_class_the_app_sets(self):
        wm_class = re.search(r'(?m)^WM_CLASS = "([^"]+)"', _read("docker_gui_modular.py")).group(1)
        for entry in (_read("packaging", "deb", "docker-gui.desktop"), _read("install.sh")):
            self.assertIn("StartupWMClass=%s\n" % wm_class, entry)

    def test_main_window_class_is_not_tk(self):
        # a subprocess: other tests replace ttkbootstrap / tkinter modules with mocks
        code = (
            "import sys, tkinter as tk\n"
            "sys.path.insert(0, %r)\n"
            "try:\n    tk.Tk().destroy()\nexcept tk.TclError:\n    print('NODISPLAY'); raise SystemExit\n"
            "import docker_gui_modular as app\n"
            "original = tk.Tk.__init__\n"
            "w = app.create_main_window(title='class test')\n"
            "print(w.winfo_class(), w.tk.call('tk', 'appname'), tk.Tk.__init__ is original)\n"
        ) % ROOT
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tempfile.gettempdir())
        if "NODISPLAY" in result.stdout:
            self.skipTest("no display")
        self.assertEqual(result.stdout.split(), ["Docker-gui", "docker-gui", "True"], result.stderr)


@unittest.skipUnless(shutil.which("dpkg-deb"), "dpkg-deb not installed")
class DebBuildTests(unittest.TestCase):
    def test_builds_a_package_with_the_app_and_without_dev_files(self):
        with tempfile.TemporaryDirectory() as out:
            built = subprocess.run([os.path.join(DEB_DIR, "build.sh"), "9.9.9", out],
                                   capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            deb = os.path.join(out, "docker-control-panel_9.9.9_all.deb")
            listing = subprocess.run(["dpkg-deb", "--contents", deb], capture_output=True, text=True).stdout
            for expected in ("opt/docker-control-panel/docker_gui_modular.py", "opt/docker-control-panel/requirements.txt",
                             "opt/docker-control-panel/docker-gui", "usr/bin/docker-gui",
                             "usr/share/applications/docker-gui.desktop",
                             "usr/share/icons/hicolor/scalable/apps/docker-control-panel.svg"):
                self.assertIn(expected, listing)
            for unwanted in ("/tests/", ".venv", "__pycache__", ".git/"):
                self.assertNotIn(unwanted, listing)
            info = subprocess.run(["dpkg-deb", "--field", deb, "Version", "Architecture"],
                                  capture_output=True, text=True).stdout
            self.assertIn("9.9.9", info)

    def test_rejects_an_invalid_version(self):
        result = subprocess.run([os.path.join(DEB_DIR, "build.sh"), "not a version"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
