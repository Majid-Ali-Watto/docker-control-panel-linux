"""
Tests for container limits / duplicate / recreate, prune stopped containers, image update checks,
volume backup / restore, the compose file editor and per-service actions, the problem-container
view and health monitor, scheduled cleanup and the published-ports view. Docker is mocked.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch, MagicMock

from tests.test_buttons import _Base, FAKE_PW, _F_CONTAINER, _F_IMAGE, _F_VOLUME, _F_COMPOSE, _sync_thread, _fake_async
from tests.test_new_features import _ConfigDir
from src.utils.utils import CmdOutput


def _out(text, code=0):
    out = CmdOutput(text)
    out.returncode = code
    return out


_CONTAINER = json.dumps([{
    "Name": "/web", "Image": "sha256:abc",
    "State": {"Running": True},
    "Config": {"Image": "nginx:latest", "Env": ["PATH=/usr/bin", "MODE=prod"], "Cmd": ["nginx", "-g", "daemon off;"]},
    "HostConfig": {
        "RestartPolicy": {"Name": "on-failure", "MaximumRetryCount": 3},
        "PortBindings": {"80/tcp": [{"HostIp": "", "HostPort": "8080"}],
                         "53/udp": [{"HostIp": "127.0.0.1", "HostPort": "5353"}]},
        "NetworkMode": "mynet", "Memory": 536870912, "NanoCpus": 1500000000,
        "Privileged": False, "CapAdd": ["NET_ADMIN"],
    },
    "Mounts": [
        {"Type": "bind", "Source": "/srv/www", "Destination": "/usr/share/nginx/html", "RW": False},
        {"Type": "volume", "Name": "data", "Destination": "/data", "RW": True},
        {"Type": "volume", "Name": "a" * 64, "Destination": "/cache", "RW": True},
        {"Type": "tmpfs", "Destination": "/tmp"},
    ],
}])
_IMAGE = json.dumps([{"Config": {"Env": ["PATH=/usr/bin"], "Cmd": ["nginx", "-g", "daemon off;"]}}])


class TestRunSettings(unittest.TestCase):

    def test_settings_copied_from_inspect(self):
        from src.containers.details import run_settings
        s = run_settings(_CONTAINER, _IMAGE)
        self.assertEqual(s["image"], "nginx:latest")
        self.assertEqual(s["name"], "web")
        self.assertEqual(s["restart"], "on-failure:3")
        self.assertEqual(s["ports"], ["127.0.0.1:5353:53/udp", "8080:80"])
        self.assertEqual(s["envs"], ["MODE=prod"])                     # image defaults left out
        self.assertEqual(s["volumes"], ["/srv/www:/usr/share/nginx/html:ro", "data:/data"])
        self.assertEqual(s["network"], "mynet")
        self.assertEqual(s["command"], "")                             # same as the image's
        self.assertEqual(s["extra"], "--memory 536870912 --cpus 1.5 --cap-add NET_ADMIN")
        self.assertTrue(s["running"])

    def test_recreate_keeps_anonymous_volumes_and_custom_command(self):
        from src.containers.details import run_settings
        s = run_settings(_CONTAINER, json.dumps([{"Config": {"Cmd": ["other"]}}]), keep_anonymous_volumes=True)
        self.assertIn("a" * 64 + ":/cache", s["volumes"])
        self.assertEqual(s["command"], "nginx -g 'daemon off;'")

    def test_bad_json_gives_empty_settings(self):
        from src.containers.details import run_settings, current_limits
        self.assertEqual(run_settings("not json")["ports"], [])
        self.assertEqual(current_limits("[]"), ("no", "", ""))

    def test_current_limits_are_readable(self):
        from src.containers.details import current_limits
        self.assertEqual(current_limits(_CONTAINER), ("on-failure:3", "512m", "1.5"))


class TestCommandBuilders(unittest.TestCase):

    def test_run_command_quotes_everything(self):
        from src.containers.dialogs import build_run_command
        cmd = build_run_command("nginx:latest", name="web 2", restart="always", network="mynet",
                                ports=["8080:80"], envs=["A=b c"], volumes=["data:/data"],
                                command="sh -c 'echo hi'", extra="--memory 512m --cap-add NET_ADMIN")
        self.assertEqual(cmd, "docker run -d --restart always --name 'web 2' -p 8080:80 -e 'A=b c' "
                              "-v data:/data --network mynet --memory 512m --cap-add NET_ADMIN "
                              "nginx:latest sh -c 'echo hi'")

    def test_run_command_injection_is_quoted(self):
        from src.containers.dialogs import build_run_command
        cmd = build_run_command("img", extra="; rm -rf ~")
        self.assertIn("';' rm -rf '~'", cmd)

    def test_run_command_rejects_unparsable_input(self):
        from src.containers.dialogs import build_run_command
        with self.assertRaises(ValueError):
            build_run_command("img", command="echo 'unterminated")

    def test_replace_keeps_the_original_until_the_new_one_runs(self):
        from src.containers.dialogs import replace_container_command
        cmd = replace_container_command("web", "docker run -d nginx", was_running=True)
        self.assertEqual(cmd, "docker stop web && docker rename web web-old && if docker run -d nginx; "
                              "then docker rm web-old; else docker rm -f web >/dev/null 2>&1; "
                              "docker rename web-old web && docker start web; "
                              "false; fi")
        self.assertNotIn("docker start", replace_container_command("web", "x", was_running=False))

    def test_update_options(self):
        from src.containers.dialogs import build_update_options
        self.assertEqual(build_update_options("always", "512m", "1.5"),
                         " --restart always --memory 512m --memory-swap -1 --cpus 1.5")
        self.assertEqual(build_update_options(), "")
        self.assertEqual(build_update_options(restart="on-failure:5"), " --restart on-failure:5")
        for bad in ({"restart": "sometimes"}, {"memory": "lots"}, {"cpus": "0"}, {"cpus": "x"},
                    {"memory": "1g; reboot"}):
            with self.assertRaises(ValueError, msg=bad):
                build_update_options(**bad)

    def test_prune_command(self):
        from src.containers.actions import prune_command
        self.assertEqual(prune_command(0), "docker container prune -f")
        self.assertEqual(prune_command(24), "docker container prune -f --filter until=24h")

    def test_compose_check_reads_the_edit_from_stdin(self):
        from src.compose.dialogs import compose_check_command
        self.assertEqual(compose_check_command(["/p/a.yml", "/p/b.yml"], "/p/b.yml"),
                         "docker compose --project-directory /p -f /p/a.yml -f - config --quiet")


class TestHealth(_Base):

    def test_problem_statuses(self):
        from src.containers.health import is_problem, problem_containers
        for status in ("Up 2 hours (unhealthy)", "Restarting (1) 5 seconds ago", "Dead", "Exited (1) 1 hour ago", "Exited (3) 7 weeks ago"):
            self.assertTrue(is_problem(status), status)
        for status in ("Up 2 hours", "Up 1 hour (healthy)", "Exited (0) 3 days ago", "Up 1 hour (Paused)", "Created",
                       "Exited (137) 23 hours ago", "Exited (143) 6 days ago", "Exited (130) 1 hour ago"):
            self.assertFalse(is_problem(status), status)
        self.assertEqual(problem_containers("web\tUp 1 hour (unhealthy)\ndb\tUp 2 hours\n"),
                         {"web": "Up 1 hour (unhealthy)"})

    def test_monitor_notifies_only_new_problems(self):
        from src.containers import health
        seen = []
        monitor = health.HealthMonitor(self.root, lambda p, new: seen.append((dict(p), new)))
        monitor._reported = False
        monitor._report({"old": "Dead"})                   # already broken at start-up: badge, no notice
        monitor._report({"old": "Dead"})                   # unchanged: nothing
        monitor._report({"old": "Dead", "web": "Up (unhealthy)"})
        monitor._report({})
        self.assertEqual(seen, [({"old": "Dead"}, []), ({"old": "Dead", "web": "Up (unhealthy)"}, ["web"]),
                                ({}, [])])

    def test_monitor_ignores_failed_checks(self):
        from src.containers import health
        monitor = health.HealthMonitor(self.root, MagicMock())
        with patch.object(health, "run_cmd", return_value=_out("Cannot connect", 1)), \
                patch.object(self.root, "after") as after:
            monitor._check()
        after.assert_not_called()

    @patch('src.containers.tables.check_docker_running', return_value=True)
    def test_problems_view_filters_rows(self, _running):
        from src.containers import tables
        shown = []
        output = "c1\tweb\tnginx\tUp 1 hour (unhealthy)\t\t1B\t2026\nc2\tdb\tpg\tUp 2 hours\t\t1B\t2026\n"
        with patch.object(tables, "async_run", side_effect=lambda cmd, cb, **kw: cb(output)):
            tables.show_problem_containers(lambda *a: shown.append(a), MagicMock())
        columns, rows, table_type = shown[0][:3]
        self.assertEqual([r[1] for r in rows], ["web"])
        self.assertEqual(table_type, "container")
        self.assertEqual(columns[-1], "CREATED")


class TestImageUpdates(_Base):

    LOCAL = json.dumps([{"RepoDigests": ["nginx@sha256:aaa"]}])

    def test_update_states(self):
        from src.images.tables import update_state, UP_TO_DATE, UPDATE_AVAILABLE
        self.assertEqual(update_state(self.LOCAL, _out('{"digest": "sha256:aaa"}')), UP_TO_DATE)
        self.assertEqual(update_state(self.LOCAL, _out('{"digest": "sha256:bbb"}')), UPDATE_AVAILABLE)
        self.assertIn("built locally", update_state(json.dumps([{"RepoDigests": []}]), _out("{}")))
        self.assertIn("buildx is not installed",
                      update_state(self.LOCAL, _out("docker: unknown command: docker buildx", 1)))
        self.assertIn("cannot check: denied", update_state(self.LOCAL, _out("denied: requested access", 1)))
        self.assertIn("no digest", update_state(self.LOCAL, _out("{}")))

    @patch('src.images.tables.check_docker_running', return_value=True)
    def test_check_lists_updates_first_and_skips_untagged(self, _running):
        from src.images import tables
        listing = "nginx\tlatest\tid1\t10MB\t2026\nredis\t7\tid2\t5MB\t2026\n<none>\t<none>\tid3\t1MB\t2026\n"
        remote = {"'nginx:latest'": '{"digest": "sha256:aaa"}', "'redis:7'": '{"digest": "sha256:new"}'}

        def fake_run(cmd, **_kw):
            ref = cmd.split()[-1]
            if "imagetools" in cmd:
                return _out(remote.get(ref, remote.get(f"'{ref}'", "")))
            return _out(json.dumps([{"RepoDigests": [f"x@sha256:{'aaa' if 'nginx' in ref else 'old'}"]}]))

        shown = []
        with patch.object(tables, "async_run", side_effect=_fake_async(listing)), \
                patch.object(tables, "run_cmd", side_effect=fake_run):
            tables.check_image_updates(lambda *a: shown.append(a), MagicMock())
        columns, rows, table_type, title = shown[0][:4]
        self.assertEqual(columns, ["REPOSITORY", "TAG", "IMAGE ID", "SIZE", "UPDATE", "CREATED"])
        self.assertEqual([(r[0], r[4]) for r in rows], [("redis", "update available"), ("nginx", "up to date")])
        self.assertEqual((table_type, title), ("image", "Image Updates"))


class TestPorts(_Base):

    def test_parse_and_merge(self):
        from src.networks.tables import parse_published_ports
        rows = parse_published_ports("c1", "web", "0.0.0.0:8080->80/tcp, :::8080->80/tcp, 5432/tcp, "
                                                  "127.0.0.1:5353->53/udp, 0.0.0.0:9000-9001->9000-9001/tcp")
        self.assertEqual(rows, [["8080", "80", "tcp", "0.0.0.0, ::", "web", "c1"],
                                ["5353", "53", "udp", "127.0.0.1", "web", "c1"],
                                ["9000-9001", "9000-9001", "tcp", "0.0.0.0", "web", "c1"]])
        self.assertEqual(parse_published_ports("c1", "db", ""), [])

    def test_urls(self):
        from src.networks.tables import port_url
        self.assertEqual(port_url("8080", "0.0.0.0, [::]"), "http://localhost:8080")
        self.assertEqual(port_url("9000-9001", "0.0.0.0"), "http://localhost:9000")
        self.assertEqual(port_url("5000", "127.0.0.1"), "http://127.0.0.1:5000")
        self.assertEqual(port_url("5000", "::1"), "http://[::1]:5000")

    @patch('src.networks.tables.check_docker_running', return_value=True)
    def test_view(self, _running):
        from src.networks import tables
        shown = []
        output = "c2\tdb\t0.0.0.0:5432->5432/tcp\nc1\tweb\t0.0.0.0:80->80/tcp\nc3\tworker\t\n"
        with patch.object(tables, "async_run", side_effect=lambda cmd, cb, **kw: cb(output)):
            tables.show_ports(lambda *a: shown.append(a), MagicMock())
        _cols, rows, table_type = shown[0][:3]
        self.assertEqual([r[0] for r in rows], ["80", "5432"])
        self.assertEqual(table_type, "port")


class TestCleanup(_ConfigDir, _Base):

    def setUp(self):
        _ConfigDir.setUp(self)
        _Base.setUp(self)

    def tearDown(self):
        _Base.tearDown(self)
        _ConfigDir.tearDown(self)

    def test_due(self):
        from src.system.cleanup import cleanup_due
        self.assertFalse(cleanup_due(10 ** 9, 0, 0))                    # off
        self.assertTrue(cleanup_due(10 ** 9, 0, 7))                     # never ran
        self.assertFalse(cleanup_due(10 ** 9, 10 ** 9 - 86400, 7))
        self.assertTrue(cleanup_due(10 ** 9, 10 ** 9 - 7 * 86400, 7))

    def test_run_records_success_only(self):
        from src.system import cleanup
        from src.config import config_manager as cm
        cm.set_setting("auto_cleanup_days", 1)
        done = []
        scheduled = []
        with patch.object(cleanup, "run_cmd", return_value=_out("Total reclaimed space: 0B")) as run, \
                patch.object(cleanup, "is_docker_running", return_value=True), \
                patch.object(cleanup, "startThreadForTask", _sync_thread), \
                patch.object(self.root, "after", side_effect=lambda ms, fn: scheduled.append((ms, fn))):
            cleanup.schedule_cleanup(self.root, lambda ok, out: done.append(ok))
            scheduled.pop(0)[1]()          # the first check
            for ms, fn in list(scheduled):
                if ms == 0:
                    fn()
        self.assertEqual([c[0][0] for c in run.call_args_list], ["docker image prune -f", "docker builder prune -f"])
        self.assertEqual(done, [True])
        self.assertGreater(cm.get_setting("last_cleanup"), 0)

        with patch.object(cleanup, "run_cmd", return_value=_out("permission denied", 1)):
            ok, _ = cleanup.run_cleanup()
        self.assertFalse(ok)

    def test_settings_dialog_saves_the_choice(self):
        from src.ui import settings_dialog as sd
        from src.config import config_manager as cm
        with patch.object(sd, "installed_terminals", return_value=[]), \
                patch.object(sd, "docker_needs_sudo", return_value=False):
            sd.settings_dialog(self.root)
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            combos = [w for w in _walk(dialog) if isinstance(w, ttk.Combobox)]
            combos[-1].set("Every 7 days")
            next(b for b in _walk(dialog) if isinstance(b, ttk.Button) and b.cget("text") == "Save").invoke()
        self.assertEqual(cm.get_setting("auto_cleanup_days"), 7)


def _walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from _walk(child)


class TestRowActions(_Base):

    def setUp(self):
        super().setUp()
        self._patches = [
            patch('src.config.config_manager.get_sudo_password', return_value=FAKE_PW),
            patch('src.shared.item_actions.get_sudo_password', return_value=FAKE_PW),
            patch('src.shared.item_actions.check_docker_running', return_value=True),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        super().tearDown()

    def _build(self, table_type, row, rows=1):
        from src.shared.item_actions import create_selected_item_actions
        dm = MagicMock()
        dm.get_selected_items.return_value = [MagicMock() for _ in range(rows)]
        dm.get_item_values.return_value = row
        dm.current_table_type = table_type
        buttons, _ = create_selected_item_actions(ttk.Frame(self.root), self.root, dm, MagicMock(), MagicMock())
        return buttons, dm

    @patch('src.shared.item_actions.run_docker_cmd')
    def test_limits_runs_docker_update_with_only_changed_values(self, run):
        buttons, _dm = self._build('container', _F_CONTAINER)
        from src.containers import dialogs
        with patch.object(dialogs, "run_cmd", return_value=_out(_CONTAINER)), \
                patch.object(dialogs, "startThreadForTask", _sync_thread):
            buttons['limits'].invoke()
            self.root.update()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            entries = [w for w in _walk(dialog) if isinstance(w, ttk.Entry) and not isinstance(w, ttk.Combobox)]
            self.assertEqual(entries[0].get(), "512m")
            entries[1].delete(0, "end")
            entries[1].insert(0, "2")
            next(b for b in _walk(dialog) if isinstance(b, ttk.Button) and b.cget("text") == "Apply").invoke()
        self.assertEqual(run.call_args[0][0], "docker update --cpus 2 c1a2b3c4d5e6")

    @patch('src.shared.item_actions.run_docker_cmd')
    def test_recreate_wraps_the_run_command(self, run):
        buttons, _dm = self._build('container', _F_CONTAINER)
        captured = {}
        outputs = iter([_out(_CONTAINER), _out(_IMAGE)])
        with patch('src.shared.item_actions.run_cmd', side_effect=lambda *a, **k: next(outputs)), \
                patch('src.shared.item_actions.startThreadForTask', _sync_thread), \
                patch.object(self.root, "after", side_effect=lambda ms, fn: fn()), \
                patch('src.containers.dialogs.run_container_dialog',
                      side_effect=lambda root, image, on_command, **kw: captured.update(kw, image=image, on=on_command)):
            buttons['recreate'].invoke()
        self.assertEqual(captured["image"], "nginx:latest")
        self.assertIn("a" * 64 + ":/cache", captured["initial"]["volumes"])
        captured["on"]("docker run -d nginx:latest")
        self.assertTrue(run.call_args[0][0].startswith("docker stop mycontainer && docker rename mycontainer mycontainer-old"))
        self.assertIn("docker start mycontainer", run.call_args[0][0])

    def test_duplicate_drops_ports_and_renames(self):
        buttons, _dm = self._build('container', _F_CONTAINER)
        captured = {}
        outputs = iter([_out(_CONTAINER), _out(_IMAGE)])
        with patch('src.shared.item_actions.run_cmd', side_effect=lambda *a, **k: next(outputs)), \
                patch('src.shared.item_actions.startThreadForTask', _sync_thread), \
                patch.object(self.root, "after", side_effect=lambda ms, fn: fn()), \
                patch('src.containers.dialogs.run_container_dialog',
                      side_effect=lambda root, image, on_command, **kw: captured.update(kw)):
            buttons['duplicate'].invoke()
        self.assertEqual(captured["initial"]["name"], "web-copy")
        self.assertEqual(captured["initial"]["ports"], [])
        self.assertNotIn("a" * 64 + ":/cache", captured["initial"]["volumes"])

    @patch('src.shared.item_actions.run_docker_cmd')
    def test_update_image_pulls_tags(self, run):
        buttons, _dm = self._build('image', _F_IMAGE)
        buttons['update_image'].invoke()
        self.assertEqual(run.call_args[0][0], "docker pull nginx:latest")

    @patch('src.shared.item_actions.owned_by_user', side_effect=lambda cmd, path: cmd)
    @patch('src.shared.item_actions.run_docker_cmd')
    def test_volume_backup(self, run, _owned):
        buttons, _dm = self._build('volume', _F_VOLUME)
        with patch('src.shared.item_actions.filedialog.asksaveasfilename', return_value="/home/u/my backups/myvol.tar.gz"):
            buttons['backup_volume'].invoke()
        self.assertEqual(run.call_args[0][0], "docker run --rm -v myvol:/volume:ro -v '/home/u/my backups':/backup "
                                              "alpine tar czf /backup/myvol.tar.gz -C /volume .")

    @patch('src.shared.item_actions.confirm_action_dialog', return_value=True)
    @patch('src.shared.item_actions.run_docker_cmd')
    def test_volume_restore(self, run, confirm):
        buttons, _dm = self._build('volume', _F_VOLUME)
        with patch('src.shared.item_actions.filedialog.askopenfilename', return_value="/b/myvol.tar.gz"):
            buttons['restore_volume'].invoke()
        self.assertIn("Its current data is deleted", confirm.call_args[0][2])
        self.assertEqual(run.call_args[0][0], "docker run --rm -v myvol:/volume -v /b/myvol.tar.gz:/backup.tar.gz:ro "
                                              "alpine sh -c 'tar tzf /backup.tar.gz >/dev/null && find /volume -mindepth 1 -delete && tar xzf "
                                              "/backup.tar.gz -C /volume'")

    @patch('src.shared.item_actions.run_docker_cmd')
    def test_volume_paths_with_colons_are_refused(self, run):
        buttons, _dm = self._build('volume', _F_VOLUME)
        with patch('src.shared.item_actions.filedialog.asksaveasfilename', return_value="/a:b/x.tar.gz"), \
                patch('src.shared.item_actions.messagebox.showwarning') as warn:
            buttons['backup_volume'].invoke()
        warn.assert_called_once()
        run.assert_not_called()

    @patch('src.shared.item_actions.run_docker_cmd')
    def test_service_actions_use_the_listed_project(self, run):
        from src.shared import item_actions
        buttons, dm = self._build('compose', _F_COMPOSE)
        ps = '{"ID": "abc", "Name": "myapp-web-1", "Service": "web", "State": "running"}'
        with patch.object(item_actions, "async_run", side_effect=lambda cmd, cb, **kw: cb(ps)):
            buttons['compose_services'].invoke()
        self.assertEqual(dm.show_table.call_args[0][2], 'compose_service')
        dm.current_table_type = 'compose_service'
        dm.get_item_values.return_value = (1, 'abc', 'myapp-web-1', 'web', 'running', '')
        buttons['service_restart'].invoke()
        self.assertEqual(run.call_args[0][0], "docker compose -f /app/docker-compose.yml restart web")
        with patch.object(item_actions, "async_run") as reload:
            dm.view_refresh()                                        # reloads the services, not the projects
        self.assertIn("ps --all", reload.call_args[0][0])

    @patch('src.shared.item_actions.run_docker_cmd')
    def test_service_scale(self, run):
        from src.shared import item_actions
        buttons, dm = self._build('compose', _F_COMPOSE)
        with patch.object(item_actions, "async_run", side_effect=lambda cmd, cb, **kw: cb('{"Service": "web"}')):
            buttons['compose_services'].invoke()
        dm.current_table_type = 'compose_service'
        dm.get_item_values.return_value = (1, 'abc', 'myapp-web-1', 'web', 'running', '')
        with patch('tkinter.Toplevel.wait_window', lambda self_: next(
                w for w in list(_walk(self_)) if isinstance(w, ttk.Button) and w.cget("text") == "OK").invoke()):
            buttons['service_scale'].invoke()
        self.assertEqual(run.call_args[0][0],
                         "docker compose -f /app/docker-compose.yml up -d --no-recreate --scale web=2 web")

    def test_service_logs(self):
        from src.shared import item_actions
        buttons, dm = self._build('compose', _F_COMPOSE)
        with patch.object(item_actions, "async_run", side_effect=lambda cmd, cb, **kw: cb('{"Service": "web"}')):
            buttons['compose_services'].invoke()
        dm.current_table_type = 'compose_service'
        dm.get_item_values.return_value = (1, 'abc', 'myapp-web-1', 'web', 'running', '')
        with patch('src.containers.dialogs.show_logs_window') as viewer:
            buttons['service_logs'].invoke()
        fetch, follow = viewer.call_args[0][3], viewer.call_args[0][4]
        self.assertEqual(fetch("50", ""), "docker compose -f /app/docker-compose.yml logs --tail 50 web")
        self.assertEqual(follow("50", ""), "docker compose -f /app/docker-compose.yml logs --tail 50 --follow web")

    def test_open_port(self):
        buttons, _dm = self._build('port', (1, '8080', '80', 'tcp', '0.0.0.0, [::]', 'web', 'c1'))
        with patch('src.shared.item_actions.webbrowser.open_new_tab', return_value=True) as browser:
            buttons['open_port'].invoke()
        browser.assert_called_once_with("http://localhost:8080")

    def test_compose_edit_opens_the_project_files(self):
        buttons, _dm = self._build('compose', (1, 'myapp', 'running', '/app/a.yml,/app/b.yml'))
        with patch('src.compose.dialogs.edit_compose_file_dialog') as editor:
            buttons['compose_edit'].invoke()
        self.assertEqual(editor.call_args[0][1], ["/app/a.yml", "/app/b.yml"])


class TestComposeEditor(_Base):

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "compose.yml")
        with open(self.path, "w") as f:
            f.write("services:\n  web:\n    image: nginx\n")

    def tearDown(self):
        self._tmp.cleanup()
        super().tearDown()

    def _open(self, on_up=None):
        from src.compose import dialogs
        dialog = dialogs.edit_compose_file_dialog(self.root, [self.path], on_up)
        text = next(w for w in _walk(dialog) if w.winfo_class() == "Text")
        button = lambda label: next(b for b in _walk(dialog) if isinstance(b, ttk.Button) and b.cget("text") == label)
        return dialog, text, button

    def test_valid_edit_is_checked_from_stdin_saved_and_started(self):
        from src.compose import dialogs
        on_up = MagicMock()
        with patch.object(dialogs, "run_cmd", return_value=_out("")) as run, \
                patch.object(dialogs, "startThreadForTask", _sync_thread):
            dialog, text, button = self._open(on_up)
            text.insert("end", "    ports: ['80:80']\n")
            button("▶ Save & Up").invoke()
            self.root.update()
        self.assertEqual(run.call_args.kwargs["input_text"], Path(self.path).read_text())
        self.assertIn("-f - config --quiet", run.call_args[0][0])
        self.assertIn("ports", Path(self.path).read_text())
        on_up.assert_called_once()

    def test_invalid_edit_asks_before_saving(self):
        from src.compose import dialogs
        with patch.object(dialogs, "run_cmd", return_value=_out("yaml: line 2: bad", 1)), \
                patch.object(dialogs, "startThreadForTask", _sync_thread), \
                patch.object(dialogs.messagebox, "askyesno", return_value=False) as ask:
            dialog, text, button = self._open()
            text.insert("end", "  : nonsense\n")
            button("💾 Save").invoke()
            self.root.update()
        ask.assert_called_once()
        self.assertNotIn("nonsense", Path(self.path).read_text())


class TestDockerApi(unittest.TestCase):
    """Live Stats from the Engine API, against a small HTTP server on a real unix socket."""

    CID = "abcdef1234567890"

    def setUp(self):
        import http.server
        import socketserver
        import threading
        from src.docker import api
        self.api, self.cpu, case = api, 1_000_000_000, self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                case.cpu += 250_000_000          # a quarter of the 2 s of system CPU added per sample
                found = "/gone/" not in self.path
                body = json.dumps([{"Id": case.CID}, {"Id": "gone"}] if self.path == "/containers/json" else case.stats())
                self.send_response(200 if found else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())

            def address_string(self):
                return "unix"

            def log_message(self, *args):
                pass

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = folder.name + "/docker.sock"
        server = socketserver.ThreadingUnixStreamServer(self.path, Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for p in (patch.object(api, "_samples", {}), patch.object(api, "_SAMPLE_GAP", 0),
                  patch.object(api, "engine", return_value="docker"), patch.object(api, "get_sudo_password", return_value=None),
                  patch.object(api, "run_cmd", side_effect=lambda *a, **k: _out("unix://" + self.path))):
            p.start()
            self.addCleanup(p.stop)

    def stats(self):
        return {"name": "/web", "pids_stats": {"current": 3}, "networks": {"eth0": {"rx_bytes": 1234, "tx_bytes": 126}},
                "cpu_stats": {"cpu_usage": {"total_usage": self.cpu}, "system_cpu_usage": self.cpu * 8, "online_cpus": 4},
                "memory_stats": {"usage": 60 * 1024 ** 2, "limit": 100 * 1024 ** 2, "stats": {"inactive_file": 10 * 1024 ** 2}},
                "blkio_stats": {"io_service_bytes_recursive": [{"op": "read", "value": 41000}, {"op": "write", "value": 41900000}]}}

    def test_prints_what_docker_stats_prints(self):
        output = self.api.container_stats()
        self.assertEqual(output, "abcdef123456\tweb\t50.00%\t50MiB / 100MiB\t50.00%\t1.23kB / 126B\t41kB / 41.9MB\t3")
        self.assertEqual(output.returncode, 0)

    def test_containers_without_network_disk_or_memory_data(self):
        bare = {"name": "/x", "cpu_stats": {"cpu_usage": {"total_usage": 0}}, "memory_stats": {},
                "blkio_stats": {"io_service_bytes_recursive": None}}
        self.assertEqual(self.api._format("id", bare, (0, 0, 0), (0, 0, 0)), "id\tx\t0.00%\t0B / 0B\t0.00%\t0B / 0B\t0B / 0B\t0")

    def test_falls_back_to_the_command(self):
        for context in ("ssh://me@server", "unix:///nonexistent.sock"):
            with patch.object(self.api, "run_cmd", return_value=_out(context)):
                self.assertIsNone(self.api.container_stats())
        with patch.object(self.api, "engine", return_value="podman"):
            self.assertIsNone(self.api.container_stats())
        with patch.object(self.api, "get_sudo_password", return_value=FAKE_PW), \
                patch.object(self.api.os, "access", return_value=False):
            self.assertIsNone(self.api.container_stats())

    def test_async_run_uses_the_command_only_without_an_api_answer(self):
        from src.utils import utils
        got = []
        with patch.object(utils, "startThreadForTask", side_effect=_sync_thread), \
                patch.dict(utils._ui_dispatcher, {"run": None}), \
                patch.object(utils, "run_cmd", return_value=_out("cli")) as run:
            utils.async_run("docker stats", got.append, read=lambda: _out("api"))
            run.assert_not_called()
            utils.async_run("docker stats", got.append, read=lambda: None)
        self.assertEqual(got, ["api", "cli"])


class TestBackgroundWork(unittest.TestCase):
    """async_run ordering, load errors, stream batching, password check."""

    def setUp(self):
        from src.utils import utils
        self.utils = utils
        for p in (patch.object(utils, "startThreadForTask", side_effect=_sync_thread),
                  patch.dict(utils._current_operation, {"event": None}),
                  patch.dict(utils._error_reporter, {"show": None}), patch.dict(utils._ui_dispatcher, {"run": None})):
            p.start()
            self.addCleanup(p.stop)

    def test_callback_starting_another_run_does_not_leave_the_spinner_on(self):
        loading = []
        with patch.object(self.utils, "run_cmd", return_value=_out("x")):
            self.utils.async_run("a", lambda _r: self.utils.async_run("b", lambda _r: None),
                                 loading_callback=loading.append)
        self.assertEqual(loading, [True, False])

    def test_result_is_dropped_when_the_view_changed_before_delivery(self):
        queued, got = [], []
        self.utils._ui_dispatcher["run"] = queued.append
        with patch.object(self.utils, "run_cmd", return_value=_out("x")):
            self.utils.async_run("a", got.append)
        self.utils.cancel_current_operation()
        queued.pop()()
        self.assertEqual(got, [])

    def test_failed_list_goes_to_the_error_reporter(self):
        errors, rows = [], []
        self.utils.set_error_reporter(errors.append)
        with patch.object(self.utils, "run_cmd", return_value=_out("daemon is down", 1)):
            self.utils.async_run("a", rows.append, report_errors=True)
            self.utils.async_run("a", rows.append)
        self.assertEqual((errors, rows), (["daemon is down"], ["daemon is down"]))

        def prepare(_result):
            raise RuntimeError("containers unreadable")
        with patch.object(self.utils, "run_cmd", return_value=_out("ok")):
            self.utils.async_run("a", rows.append, prepare=prepare, report_errors=True)
        self.assertEqual(errors[-1], "containers unreadable")

    def test_lines_are_delivered_in_batches(self):
        from src.utils.threads import line_batcher
        scheduled, got = [], []
        on_line, flush = line_batcher(lambda ms, fn: scheduled.append(fn), got.append)
        for line in "abc":
            on_line(line)
        self.assertEqual(len(scheduled), 1)
        scheduled[0]()
        on_line("d")
        flush()
        self.assertEqual(got, [["a", "b", "c"], ["d"]])

    def test_sudo_password_is_checked_through_stdin(self):
        with patch.object(self.utils.subprocess, "run") as run:
            run.return_value = MagicMock(returncode=1, stderr="sudo: 1 incorrect password attempt\n")
            self.assertIn("incorrect", self.utils.sudo_password_error("nope"))
            self.assertNotIn("nope", run.call_args[0][0])
            run.return_value = MagicMock(returncode=0, stderr="")
            self.assertIsNone(self.utils.sudo_password_error("right"))

    def test_images_are_not_called_unused_when_containers_cannot_be_read(self):
        from src.images import tables
        with patch.object(tables, "run_cmd", return_value=_out("denied", 1)), self.assertRaises(RuntimeError):
            tables._split_used_images("nginx\tlatest\tid1\t10MB")


class TestWiring(unittest.TestCase):

    def test_menu_buttons_and_views(self):
        from src.config.config_menu import get_menu_structure, VIEW_BUTTONS
        from src.config.config_tooltips import CATEGORY_TOOLTIPS
        menu = get_menu_structure(*[MagicMock() for _ in range(50)])
        labels = {cat: [label for label, _ in items] for cat, items in menu.items()}
        self.assertIn("Problems", labels["Containers"])
        self.assertIn("Prune (Stopped)", labels["Containers"])
        self.assertIn("Check Updates", labels["Images"])
        self.assertIn("Ports", labels["Networks"])
        for cat, view in (("Containers", "Problems"), ("Images", "Check Updates"), ("Networks", "Ports")):
            self.assertIn(view, VIEW_BUTTONS[cat])
        for cat, items in labels.items():
            for label in items:
                self.assertIn(label, CATEGORY_TOOLTIPS.get(cat, {}), f"{cat}/{label}")

    def test_action_layout(self):
        from src.ui.ui_display import DisplayManager as DM
        from src.config.config_tooltips import ACTION_TOOLTIPS
        for name in ('limits', 'duplicate', 'recreate'):
            self.assertIn(name, DM._ACTION_LAYOUT['container'])
            self.assertIn(name, DM._SINGLE_ROW_ACTIONS)
        self.assertIn('update_image', DM._ACTION_LAYOUT['image'])
        self.assertIn('backup_volume', DM._ACTION_LAYOUT['volume'])
        self.assertIn('compose_edit', DM._ACTION_LAYOUT['compose'])
        self.assertEqual(DM._ACTION_LAYOUT['port'], ['open_port'])
        self.assertEqual(DM._DOUBLE_CLICK_ACTION['compose_service'], 'service_logs')
        for names in DM._ACTION_LAYOUT.values():
            for name in names:
                self.assertTrue(name)
        self.assertIn("open_port", ACTION_TOOLTIPS)

    def test_privacy_policy_mentions_the_new_network_use(self):
        from src.help.legal import as_markdown
        text = as_markdown("privacy")
        self.assertIn("Check Updates", text)
        self.assertIn("alpine", text)
        self.assertIn("automatic cleanup", text)


if __name__ == "__main__":
    unittest.main()
