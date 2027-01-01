"""
Container dialogs: file browser, terminal, logs, run / duplicate / recreate, limits, prune.
"""

from src.ui.rounded import stripe_rows
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import threading
import subprocess
import os
import posixpath
import re
import shlex
import tempfile

from src.docker.actions import check_docker_running
from src.config.config_manager import get_sudo_password
from src.docker.commands import (
    DOCKER_CONTAINER_LOGS, DOCKER_CONTAINER_LOGS_FOLLOW, DOCKER_RUN_DETACHED, DOCKER_NETWORK_NAMES,
    DOCKER_CONTAINER_INSPECT, DOCKER_CONTAINER_UPDATE, DOCKER_CONTAINER_REPLACE,
)
from src.containers.details import current_limits
from src.docker.operations import stream_docker_cmd, cancel_stream
from src.utils import terminals
from src.utils.utils import run_cmd, clean_subprocess_env, check_terminal_installed, engine
from src.utils.threads import startThreadForTask, line_batcher
from src.shared.helpers import (
    _quote, owned_by_user, _join_flag_values, _split_csv_lines, _split_lines, _center_dialog,
    is_error_output,
)


def browse_container_files_dialog(root, display_manager):
    """Browse the filesystem of a running container with download/upload support."""
    if not check_docker_running(): return

    selection = display_manager.get_selected_items()
    if not selection:
        messagebox.showwarning("No Selection", "Please select a container from the table")
        return
    if len(selection) > 1:
        messagebox.showwarning("Multiple Selection", "Please select only one container")
        return

    values = display_manager.get_item_values(selection[0])
    container_id = values[1]
    container_name = values[2]

    dialog = tk.Toplevel(root)
    dialog.title(f"File Browser — {container_name} ({container_id[:12]})")
    dialog.transient(root)
    dialog.grab_set()

    # Nav bar
    nav_frame = ttk.Frame(dialog)
    nav_frame.pack(fill=tk.X, padx=10, pady=(10, 4))

    ttk.Label(nav_frame, text="Path:", font=("Arial", 10)).pack(side=tk.LEFT)
    path_var = tk.StringVar(value="/")
    path_entry = ttk.Entry(nav_frame, textvariable=path_var, font=("JetBrains Mono", 10))
    path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 4))
    btn_go = ttk.Button(nav_frame, text="Go", width=5)
    btn_go.pack(side=tk.LEFT, padx=(0, 3))
    btn_up = ttk.Button(nav_frame, text="⬆ Up", width=7)
    btn_up.pack(side=tk.LEFT, padx=(0, 3))
    btn_refresh = ttk.Button(nav_frame, text="🔄", width=4)
    btn_refresh.pack(side=tk.LEFT)

    # File table
    table_frame = ttk.Frame(dialog)
    table_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 4))

    columns = ("name", "perms", "size", "date", "owner")
    table = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
    stripe_rows(table)
    for col, lbl, w, anchor in [
        ("name",  "Name",        240, "w"),
        ("perms", "Permissions", 110, "w"),
        ("size",  "Size",         80, "e"),
        ("date",  "Date",        130, "w"),
        ("owner", "Owner",        90, "w"),
    ]:
        table.heading(col, text=lbl)
        table.column(col, width=w, minwidth=max(50, w // 2), anchor=anchor)

    scroll_y = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=table.yview)
    scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
    scroll_x = ttk.Scrollbar(table_frame, orient=tk.HORIZONTAL, command=table.xview)
    scroll_x.pack(side=tk.BOTTOM, fill=tk.X)
    table.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
    table.pack(fill=tk.BOTH, expand=True)

    # Footer
    footer = ttk.Frame(dialog)
    footer.pack(fill=tk.X, padx=10, pady=(0, 10))

    btn_download = ttk.Button(footer, text="⬇ Download", style="success.TButton", width=13,
                              state=tk.DISABLED)
    btn_download.pack(side=tk.LEFT, padx=(0, 4))
    btn_upload = ttk.Button(footer, text="⬆ Upload", style="info.TButton", width=11)
    btn_upload.pack(side=tk.LEFT)
    status_var = tk.StringVar(value="Loading…")
    ttk.Label(footer, textvariable=status_var, font=("Arial", 9),
              style="Muted.TLabel").pack(side=tk.LEFT, padx=10)
    ttk.Button(footer, text="Close", width=9, command=dialog.destroy).pack(side=tk.RIGHT)

    # State
    current_path = ["/"]
    _row_meta = {}  # iid -> {'type': 'd'/'f'/'l', 'name': str}

    def _parse_ls(output):
        entries = []
        for line in output.split('\n'):
            line = line.rstrip()
            if not line or line.startswith('total'):
                continue
            parts = line.split(None, 8)
            if len(parts) < 9:
                continue
            perms = parts[0]
            owner = parts[2]
            size = parts[4]
            date_str = f"{parts[5]} {parts[6]} {parts[7]}"
            name = parts[8]
            if name in ('.', '..'):
                continue
            etype = 'd' if perms.startswith('d') else ('l' if perms.startswith('l') else 'f')
            icon = '📁' if etype == 'd' else ('🔗' if etype == 'l' else '📄')
            entries.append({
                'type': etype,
                'name': name,
                'display': f"{icon} {name}",
                'perms': perms,
                'size': '' if etype == 'd' else size,
                'date': date_str,
                'owner': owner,
            })
        entries.sort(key=lambda e: (0 if e['type'] == 'd' else 1, e['name'].lower()))
        return entries

    def _load_path(path, on_not_dir=None):
        """List `path` (made absolute: ls in the container would resolve a relative one against
        its WORKDIR). `on_not_dir` runs instead when it turns out to be a file (a symlink target)."""
        path = posixpath.normpath(posixpath.join("/", path))
        if path.startswith("//"):
            path = path[1:]
        current_path[0] = path
        path_var.set(path)
        status_var.set(f"Loading {path}…")
        btn_download.config(state=tk.DISABLED)
        for row in table.get_children():
            table.delete(row)
        _row_meta.clear()
        dialog.update()

        def task():
            # trailing '/': a symlink to a directory lists the directory, not the link
            listed = path if path == "/" else path + "/"
            result = run_cmd(f"docker exec {container_id} ls -la {_quote(listed)}", sudo=True, sudo_password=get_sudo_password())
            if on_not_dir and "Not a directory" in result:
                dialog.after(0, lambda: (_load_path(posixpath.dirname(path)), on_not_dir()))
                return
            dialog.after(0, lambda: _on_loaded(result, path))

        startThreadForTask(task)

    def _on_loaded(result, path):
        if any(k in result for k in ('Error response from daemon', 'No such container',
                                      'OCI runtime exec failed', 'executable file not found')):
            status_var.set(f"❌ {result.split(chr(10))[0][:100]}")
            return

        entries = _parse_ls(result)
        if not entries and is_error_output(result):
            status_var.set(f"❌ {(result.splitlines() or ['Could not list this path'])[0][:100]}")
            return
        for i, e in enumerate(entries):
            tag = 'oddrow' if i % 2 else 'evenrow'
            iid = table.insert("", tk.END,
                               values=(e['display'], e['perms'], e['size'], e['date'], e['owner']),
                               tags=(tag,))
            _row_meta[iid] = {'type': e['type'], 'name': e['name']}

        count = len(entries)
        status_var.set(f"{count} item(s)  —  {path}")

    def _go_to(event=None):
        _load_path(path_var.get().strip() or "/")

    def _navigate_up():
        path = current_path[0].rstrip('/')
        parent = path.rsplit('/', 1)[0] or '/'
        _load_path(parent)

    def _on_select(event):
        btn_download.config(state=tk.NORMAL if table.selection() else tk.DISABLED)

    def _on_double_click(event):
        sel = table.selection()
        if not sel:
            return
        meta = _row_meta.get(sel[0])
        if not meta:
            return
        base = current_path[0].rstrip('/')
        if meta['type'] == 'd':
            _load_path(f"{base}/{meta['name']}")
        elif meta['type'] == 'l':   # open it if it points at a directory (/bin, /lib …), else download
            name = meta['name'].split(' -> ')[0].strip()
            _load_path(f"{base}/{name}", on_not_dir=lambda: _download_file(name, base))
        else:
            _do_download()

    def _do_download():
        sel = table.selection()
        if not sel:
            return
        meta = _row_meta.get(sel[0])
        if not meta:
            return
        _download_file(meta['name'].split(' -> ')[0].strip(), current_path[0].rstrip('/'))

    def _download_file(raw_name, base):
        src_path = f"{base}/{raw_name}"
        local_dest = filedialog.asksaveasfilename(
            parent=dialog, title="Save to host",
            initialfile=raw_name.rsplit('/', 1)[-1],
        )
        if not local_dest:
            return
        status_var.set(f"⏳ Copying {raw_name}…")
        dialog.update()

        def task():
            command = owned_by_user(f"docker cp {container_id}:{_quote(src_path)} {_quote(local_dest)}", local_dest)
            result = run_cmd(command, sudo=True, sudo_password=get_sudo_password())
            msg = (f"✅ Saved → {local_dest}" if not result.strip() or result.strip().lower().startswith('successfully')
                   else f"❌ {result[:120]}")
            dialog.after(0, lambda: status_var.set(msg))

        startThreadForTask(task)

    def _do_upload():
        src = filedialog.askopenfilename(parent=dialog, title="Choose file to upload to container")
        if not src:
            return
        dest_path = current_path[0].rstrip('/') + '/'
        fname = src.rsplit('/', 1)[-1]
        status_var.set(f"⏳ Uploading {fname}…")
        dialog.update()

        def task():
            result = run_cmd(f"docker cp {_quote(src)} {container_id}:{_quote(dest_path)}", sudo=True, sudo_password=get_sudo_password())
            dialog.after(0, lambda: (_load_path(current_path[0])
                                     if not result.strip() or result.strip().lower().startswith('successfully')
                                     else status_var.set(f"❌ {result[:120]}")))

        startThreadForTask(task)

    # Wire up
    btn_go.config(command=_go_to)
    btn_up.config(command=_navigate_up)
    btn_refresh.config(command=lambda: _load_path(current_path[0]))
    btn_download.config(command=_do_download)
    btn_upload.config(command=_do_upload)
    table.bind("<<TreeviewSelect>>", _on_select)
    table.bind("<Double-1>", _on_double_click)
    path_entry.bind("<Return>", _go_to)

    dialog.update_idletasks()
    w, h = 780, 500
    x = (dialog.winfo_screenwidth() - w) // 2
    y = (dialog.winfo_screenheight() - h) // 2
    dialog.geometry(f"{w}x{h}+{x}+{y}")

    _load_path("/")


def open_container_terminal_dialog(root, display_manager):
    """Open external interactive terminal for selected container"""
    if not check_docker_running(): return

    selection = display_manager.get_selected_items()
    if not selection:
        messagebox.showwarning("No Selection", "Please select a container from the table")
        return
    if len(selection) > 1:
        messagebox.showwarning("Multiple Selection", "Please select only one container for terminal access")
        return

    values = display_manager.get_item_values(selection[0])
    container_id = values[1]
    container_name = values[2]

    import shutil

    sudo_pw = get_sudo_password()

    # Verify the container can accept exec before launching the terminal.
    state = run_cmd(
        f"docker inspect --format='{{{{.State.Status}}}}' {_quote(container_id)}",
        sudo=True, sudo_password=sudo_pw,
    ).strip().strip("'")
    if state != 'running':
        messages = {
            'restarting': (
                f"'{container_name}' is currently restarting.\n\n"
                "It will appear in the running list while it restarts, but a terminal\n"
                "cannot be opened until the container has fully started.\n\n"
                "Wait a few seconds, then try Terminal again."
            ),
            'paused': (
                f"'{container_name}' is paused.\n\nUnpause it first, then try Terminal again."
            ),
            'exited': (
                f"'{container_name}' has stopped.\n\nStart it first, then try Terminal again."
            ),
            'dead': (
                f"'{container_name}' is in a dead state.\n\nRemove and recreate the container."
            ),
            'created': (
                f"'{container_name}' exists but has never been started.\n\nStart it first."
            ),
            'removing': (
                f"'{container_name}' is being removed."
            ),
        }
        msg = messages.get(
            state,
            f"'{container_name}' is not ready for terminal access (state: {state or 'unknown'})."
        )
        messagebox.showwarning("Terminal Unavailable", msg)
        return

    askpass_path = None
    if sudo_pw:
        with tempfile.NamedTemporaryFile(mode='w', suffix='.sh', delete=False) as ap:
            ap.write('#!/usr/bin/env bash\n')
            ap.write(f'echo {_quote(sudo_pw)}\n')
            askpass_path = ap.name
        os.chmod(askpass_path, 0o700)
        docker_prefix = f'SUDO_ASKPASS={_quote(askpass_path)} sudo -A '
    else:
        docker_prefix = ''

    cid_q = _quote(container_id)
    title = f'{container_name} ({container_id[:12]})'
    prompt = f'{container_name}({container_id[:12]})# '
    script_lines = [
        f'echo -ne "\\033]0;{container_name} ({container_id[:12]})\\007"',
        # pick the shell first: `bash … || sh …` would also start sh whenever bash exits non-zero
        f'if {docker_prefix}{engine()} exec {cid_q} /bin/bash -c true >/dev/null 2>&1; then',
        f'  {docker_prefix}{engine()} exec -it {cid_q} /bin/bash -c \'PS1="{prompt}" exec /bin/bash\'',
        'else',
        f'  {docker_prefix}{engine()} exec -it {cid_q} /bin/sh -c \'PS1="{prompt}" exec /bin/sh\'',
        'fi',
    ]
    if askpass_path:
        script_lines.append(f'rm -f {_quote(askpass_path)}')
        # also when the terminal window is closed: the file holds the password
        script_lines.insert(0, f"trap {_quote('rm -f ' + _quote(askpass_path))} EXIT")
    script_lines += ['echo ""', 'echo "Press Enter to close..."', 'read']
    script_path = terminals.write_script(script_lines)

    success, last_error = terminals.launch(script_path, title, preferred=check_terminal_installed())

    if success:
        def cleanup_script():
            import time
            # long enough for a slow emulator to start the script (and its sudo calls to read the
            # askpass file); the script also removes the askpass file itself when the shell ends
            time.sleep(60)
            for path in (script_path, askpass_path):
                if path:
                    try:
                        os.unlink(path)
                    except Exception:
                        pass
        threading.Thread(target=cleanup_script, daemon=True).start()
    elif askpass_path:
        try:
            os.unlink(askpass_path)
        except OSError:
            pass

    if not success:
        try:
            os.unlink(script_path)
        except OSError:
            pass

        fallback_cmd = f"{engine()} exec -it {cid_q} /bin/sh"

        cmd_dialog = tk.Toplevel(root)
        cmd_dialog.title("Terminal Access")
        cmd_dialog.geometry("650x300")
        cmd_dialog.transient(root)
        cmd_dialog.grab_set()

        ttk.Label(cmd_dialog, text="⚠️ Could not launch external terminal",
                 font=("Arial", 12, "bold")).pack(pady=10)

        if last_error:
            error_frame = ttk.Frame(cmd_dialog)
            error_frame.pack(pady=5, padx=20, fill=tk.X)
            ttk.Label(error_frame, text="Error:", font=("Arial", 9, "bold")).pack(anchor='w')
            ttk.Label(error_frame, text=last_error,
                     font=("Arial", 8), style="Danger.TLabel", wraplength=600).pack(anchor='w')

            ttk.Label(error_frame, text="\n💡 Install a terminal emulator:",
                     font=("Arial", 9, "bold"), style="Info.TLabel").pack(anchor='w', pady=(10, 0))
            install_cmd = terminals.install_hint()
            install_text = tk.Text(error_frame, height=1, font=("Courier New", 9), wrap=tk.NONE,
                                  bg="#f0f0f0", relief=tk.FLAT)
            install_text.pack(fill=tk.X, pady=2)
            install_text.insert(1.0, install_cmd)
            install_text.config(state=tk.DISABLED)

        ttk.Label(cmd_dialog, text="Copy and run this command in your terminal:",
                 font=("Arial", 10)).pack(pady=5)

        cmd_text = tk.Text(cmd_dialog, height=2, font=("Courier New", 10), wrap=tk.WORD)
        cmd_text.pack(padx=20, pady=10, fill=tk.X)
        cmd_text.insert(1.0, fallback_cmd)
        cmd_text.config(state=tk.DISABLED)

        def copy_to_clipboard():
            cmd_dialog.clipboard_clear()
            cmd_dialog.clipboard_append(fallback_cmd)
            copy_btn.config(text="✓ Copied!")
            cmd_dialog.after(2000, lambda: copy_btn.config(text="Copy Command"))

        copy_btn = ttk.Button(cmd_dialog, text="Copy Command", command=copy_to_clipboard)
        copy_btn.pack(pady=10)

        ttk.Button(cmd_dialog, text="Close", command=cmd_dialog.destroy).pack(pady=5)


def view_container_logs_dialog(root, display_manager):
    """View logs of selected container"""
    if not check_docker_running(): return

    selection = display_manager.get_selected_items()
    if not selection:
        messagebox.showwarning("No Selection", "Please select a container from the table")
        return
    if len(selection) > 1:
        messagebox.showwarning("Multiple Selection", "Please select only one container to view logs")
        return

    values = display_manager.get_item_values(selection[0])
    container_id = values[1]
    container_name = values[2]

    show_logs_window(
        root,
        f"Container Logs - {container_name} ({container_id[:12]})",
        container_name,
        lambda lines, timestamps_flag: DOCKER_CONTAINER_LOGS.format(
            timestamps_flag=timestamps_flag, lines=lines, container=_quote(container_id)),
        lambda lines, timestamps_flag: DOCKER_CONTAINER_LOGS_FOLLOW.format(
            timestamps_flag=timestamps_flag, lines=lines, container=_quote(container_id)),
    )


_MAX_FOLLOW_LINES = 20_000


def show_logs_window(root, title, save_name, fetch_command, follow_command, timestamps=True):
    """Log viewer shared by containers and Compose projects: line count, follow (live), search,
    save and clear. `fetch_command(lines, timestamps_flag)` and `follow_command(lines,
    timestamps_flag)` build the docker commands; `timestamps=False` hides the timestamps option."""
    logs_window = tk.Toplevel(root)
    logs_window.title(title)
    logs_window.geometry("1000x600")

    control_frame = ttk.Frame(logs_window)
    control_frame.pack(fill=tk.X, padx=10, pady=(10, 5))

    ttk.Label(control_frame, text="Lines:", font=("Arial", 10)).pack(side=tk.LEFT, padx=(0, 5))

    lines_var = tk.StringVar(value="100")
    lines_entry = ttk.Entry(control_frame, textvariable=lines_var, width=10)
    lines_entry.pack(side=tk.LEFT, padx=5)

    follow_var = tk.BooleanVar(value=False)
    follow_check = ttk.Checkbutton(control_frame, text="Follow (Live)", variable=follow_var)
    follow_check.pack(side=tk.LEFT, padx=10)

    timestamps_var = tk.BooleanVar(value=timestamps)
    if timestamps:
        ttk.Checkbutton(control_frame, text="Show Timestamps", variable=timestamps_var).pack(side=tk.LEFT, padx=10)

    search_frame = ttk.Frame(logs_window)
    search_frame.pack(fill=tk.X, padx=10, pady=(0, 5))

    ttk.Label(search_frame, text="Search:", font=("Arial", 10)).pack(side=tk.LEFT, padx=(0, 5))

    search_var = tk.StringVar()
    search_entry = ttk.Entry(search_frame, textvariable=search_var, width=30)
    search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))

    search_count_label = ttk.Label(search_frame, text="0 matches", font=("Arial", 9))
    search_count_label.pack(side=tk.RIGHT)

    logs_frame = ttk.Frame(logs_window)
    logs_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

    logs_text = tk.Text(logs_frame, wrap=tk.NONE, font=("Courier New", 9),
                       bg="#1e1e1e", fg="#d4d4d4")

    logs_scroll_y = ttk.Scrollbar(logs_frame, orient=tk.VERTICAL, command=logs_text.yview)
    logs_scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
    logs_scroll_x = ttk.Scrollbar(logs_frame, orient=tk.HORIZONTAL, command=logs_text.xview)
    logs_scroll_x.pack(side=tk.BOTTOM, fill=tk.X)
    logs_text.configure(yscrollcommand=logs_scroll_y.set, xscrollcommand=logs_scroll_x.set)
    logs_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)      # last: it takes what the scrollbars leave
    logs_text.tag_configure("search_match", background="#3f3f46", foreground="#ffffff")
    logs_text.tag_configure("search_current", background="#facc15", foreground="#111827")

    status_label = ttk.Label(logs_window, text="", font=("Arial", 9))
    status_label.pack(fill=tk.X, padx=10, pady=(0, 5))

    button_frame = ttk.Frame(logs_window)
    button_frame.pack(fill=tk.X, padx=10, pady=(0, 10))

    follow_thread = {'running': False, 'controller': None, 'token': None}
    search_state = {'matches': [], 'current_index': -1}
    search_job = {'id': None}

    def update_search_count():
        matches = len(search_state['matches'])
        if matches == 0:
            search_count_label.config(text="0 matches")
        else:
            search_count_label.config(
                text=f"{search_state['current_index'] + 1}/{matches} matches"
            )

    def clear_search_tags():
        logs_text.tag_remove("search_match", "1.0", tk.END)
        logs_text.tag_remove("search_current", "1.0", tk.END)

    def focus_current_match():
        if not search_state['matches']:
            update_search_count()
            return

        start, end = search_state['matches'][search_state['current_index']]
        logs_text.tag_remove("search_current", "1.0", tk.END)
        logs_text.tag_add("search_current", start, end)
        logs_text.mark_set(tk.INSERT, start)
        logs_text.see(start)
        update_search_count()

    def perform_log_search(*_args):
        query = search_var.get().strip()
        previous_match = None

        if search_state['matches'] and 0 <= search_state['current_index'] < len(search_state['matches']):
            previous_match = search_state['matches'][search_state['current_index']][0]

        clear_search_tags()
        search_state['matches'] = []
        search_state['current_index'] = -1

        if not query:
            update_search_count()
            return

        start_pos = "1.0"
        query_length = len(query)

        while True:
            match_start = logs_text.search(query, start_pos, stopindex=tk.END, nocase=True)
            if not match_start:
                break

            match_end = f"{match_start}+{query_length}c"
            search_state['matches'].append((match_start, match_end))
            logs_text.tag_add("search_match", match_start, match_end)
            start_pos = match_end

        if not search_state['matches']:
            update_search_count()
            return

        if previous_match:
            for idx, (match_start, _match_end) in enumerate(search_state['matches']):
                if match_start == previous_match:
                    search_state['current_index'] = idx
                    break

        if search_state['current_index'] == -1:
            search_state['current_index'] = 0

        focus_current_match()

    def schedule_search_refresh():
        if search_job['id'] is not None:
            logs_window.after_cancel(search_job['id'])
        search_job['id'] = logs_window.after(120, _run_scheduled_search)

    def _run_scheduled_search():
        search_job['id'] = None
        perform_log_search()

    def go_to_search_match(step):
        if not search_state['matches']:
            perform_log_search()
            return

        search_state['current_index'] = (search_state['current_index'] + step) % len(search_state['matches'])
        focus_current_match()

    def set_logs_content(content, status_text=None, status_style="Success.TLabel", show_empty_message=True):
        logs_text.config(state=tk.NORMAL)
        logs_text.delete("1.0", tk.END)
        if content:
            logs_text.insert(tk.END, content)
        elif show_empty_message:
            logs_text.insert(tk.END, "(No logs available)")
        logs_text.see("end-1c linestart")
        logs_text.config(state=tk.DISABLED)
        schedule_search_refresh()

        if status_text is not None:
            status_label.config(text=status_text, style=status_style)

    def append_log_lines(lines):
        logs_text.config(state=tk.NORMAL)
        logs_text.insert(tk.END, ''.join(lines))
        excess = int(logs_text.index("end-1c").split(".")[0]) - _MAX_FOLLOW_LINES
        if excess > 0:      # a log followed for hours must not fill the memory
            logs_text.delete("1.0", f"{excess + 1}.0")
        logs_text.see("end-1c linestart")
        logs_text.config(state=tk.DISABLED)
        if search_var.get().strip():
            schedule_search_refresh()

    def line_count():
        lines = lines_var.get().strip()
        return lines if lines.isdigit() else "100"

    def fetch_logs():
        lines = line_count()
        timestamps_flag = "--timestamps" if timestamps_var.get() else ""

        status_label.config(text="⏳ Fetching logs...", style="Warning.TLabel")
        logs_text.config(state=tk.NORMAL)
        logs_text.delete(1.0, tk.END)
        logs_text.config(state=tk.DISABLED)
        logs_window.update()

        def fetch_task():
            # 2>&1: a container's stderr lines are part of its log (docker logs replays them on stderr)
            result = run_cmd(f"{fetch_command(lines, timestamps_flag)} 2>&1",
                             sudo=True, sudo_password=get_sudo_password())

            logs_window.after(
                0,
                lambda: set_logs_content(
                    result,
                    status_text=f"✓ Logs loaded ({lines} lines)",
                ),
            )

        startThreadForTask(fetch_task)

    def start_follow():
        if follow_thread['running']:
            return

        follow_thread['running'] = True
        follow_var.set(True)
        follow_check.config(state=tk.DISABLED)
        refresh_btn.config(state=tk.DISABLED)
        status_label.config(text="📡 Following logs (live)...", style="Info.TLabel")

        timestamps_flag = "--timestamps" if timestamps_var.get() else ""

        def ui(callback, delay_ms=0):
            """Run on the Tk thread; the stream's reader thread may outlive the window."""
            try:
                logs_window.after(delay_ms, lambda: logs_window.winfo_exists() and callback())
            except (tk.TclError, RuntimeError):
                pass     # the window (or the app) closed while the stream was still delivering

        on_line, flush = line_batcher(lambda ms, fn: ui(fn, ms), append_log_lines)

        token = follow_thread['token'] = object()

        def on_done(_output, _code, _cancelled):
            def finish():
                flush()
                if follow_thread['token'] is token and follow_thread['running']:
                    # the stream ended by itself (e.g. the container stopped): release the controls
                    follow_thread['running'] = False
                    follow_var.set(False)
                    follow_check.config(state=tk.NORMAL)
                    refresh_btn.config(state=tk.NORMAL)
                status_label.config(text="✓ Stopped following logs", style="Muted.TLabel")
            ui(finish)

        set_logs_content("", show_empty_message=False)
        follow_thread['controller'] = stream_docker_cmd(
            follow_command(line_count(), timestamps_flag),
            sudo=True, sudo_password=get_sudo_password(),
            output_callback=on_line, complete_callback=on_done,
        )

    def stop_follow():
        if follow_thread['running']:
            follow_thread['running'] = False
            cancel_stream(follow_thread['controller'])
            follow_var.set(False)
            follow_check.config(state=tk.NORMAL)
            refresh_btn.config(state=tk.NORMAL)
            status_label.config(text="✓ Stopped following logs", style="Muted.TLabel")

    def toggle_follow():
        if follow_var.get():
            start_follow()
        else:
            stop_follow()

    def clear_logs():
        logs_text.config(state=tk.NORMAL)
        logs_text.delete(1.0, tk.END)
        logs_text.config(state=tk.DISABLED)
        schedule_search_refresh()
        status_label.config(text="Logs cleared", style="Muted.TLabel")

    def clear_search():
        search_var.set("")
        perform_log_search()

    def save_logs():
        filename = filedialog.asksaveasfilename(
            parent=logs_window,
            defaultextension=".log",
            filetypes=[("Log files", "*.log"), ("Text files", "*.txt"), ("All files", "*.*")],
            initialfile=f"{save_name}_logs.log"
        )
        if filename:
            try:
                with open(filename, 'w') as f:
                    f.write(logs_text.get(1.0, tk.END))
                status_label.config(text=f"✓ Logs saved to {filename}", style="Success.TLabel")
            except Exception as e:
                messagebox.showerror("Save Failed", f"Failed to save logs: {str(e)}", parent=logs_window)

    refresh_btn = ttk.Button(button_frame, text="🔄 Refresh", command=fetch_logs, width=15)
    refresh_btn.pack(side=tk.LEFT, padx=5)

    ttk.Button(search_frame, text="◀ Prev", command=lambda: go_to_search_match(-1), width=10).pack(side=tk.RIGHT, padx=(8, 0))
    ttk.Button(search_frame, text="Next ▶", command=lambda: go_to_search_match(1), width=10).pack(side=tk.RIGHT, padx=(8, 0))
    ttk.Button(search_frame, text="Clear Search", command=clear_search, width=12).pack(side=tk.RIGHT)

    ttk.Button(button_frame, text="📡 Follow/Stop", command=toggle_follow, width=15).pack(side=tk.LEFT, padx=5)
    ttk.Button(button_frame, text="💾 Save to File", command=save_logs, width=15).pack(side=tk.LEFT, padx=5)
    ttk.Button(button_frame, text="🗑 Clear", command=clear_logs, width=15).pack(side=tk.LEFT, padx=5)
    ttk.Button(button_frame, text="Close", command=lambda: (stop_follow(), logs_window.destroy()),
              width=15).pack(side=tk.RIGHT, padx=5)

    search_entry.bind("<KeyRelease>", lambda e: schedule_search_refresh())
    search_entry.bind("<Return>", lambda e: go_to_search_match(1))
    search_entry.bind("<Shift-Return>", lambda e: go_to_search_match(-1))
    logs_window.bind("<Control-f>", lambda e: search_entry.focus_set() or "break")
    logs_window.bind("<F3>", lambda e: go_to_search_match(1) or "break")
    logs_window.bind("<Shift-F3>", lambda e: go_to_search_match(-1) or "break")

    fetch_logs()
    logs_window.protocol("WM_DELETE_WINDOW", lambda: (stop_follow(), logs_window.destroy()))


# ---- Run / Duplicate / Recreate -------------------------------------------------------------

_RESTART_POLICIES = ["unless-stopped", "always", "on-failure", "no"]


def build_run_command(image, name="", restart="unless-stopped", network="", ports=(), envs=(),
                      volumes=(), command="", extra=""):
    """The `docker run -d` command for the Run dialog's values. Every value is shell-quoted;
    `command` and `extra` (more docker flags) are split like a shell would. ValueError when they
    cannot be parsed."""
    try:
        command_args = shlex.split(command or "")
        extra_args = shlex.split(extra or "")
    except ValueError as exc:
        raise ValueError(f"Could not parse the command or extra options: {exc}")
    return DOCKER_RUN_DETACHED.format(
        restart_policy=_quote(restart.strip() or "unless-stopped"),
        name=f" --name {_quote(name.strip())}" if name.strip() else "",
        ports=_join_flag_values("-p", ports),
        envs=_join_flag_values("-e", envs),
        volumes=_join_flag_values("-v", volumes),
        network=f" --network {_quote(network.strip())}" if network.strip() else "",
        extra_args="".join(f" {_quote(arg)}" for arg in extra_args),
        image=f" {_quote(image)}",
        command="".join(f" {_quote(arg)}" for arg in command_args),
    )


def replace_container_command(old, run_command, was_running):
    """Recreate `old` with `run_command`: the old container is stopped and renamed out of the way,
    removed once the new one runs, and renamed back (and restarted if it was running) when the new
    one fails to start."""
    backup = f"{old}-old"
    return DOCKER_CONTAINER_REPLACE.format(
        old=_quote(old), backup=_quote(backup), run=run_command,
        restart=f" && docker start {_quote(old)}" if was_running else "")


def run_container_dialog(root, image, on_command, initial=None, title="Run Container", action="Run",
                         note=None):
    """Run dialog: name, restart policy, network, ports, environment, volumes, command and extra
    docker flags. `initial` pre-fills it (see details.run_settings); `on_command(command)` gets
    the finished `docker run` command."""
    initial = initial or {}
    dialog = tk.Toplevel(root)
    dialog.title(title)
    dialog.transient(root)
    dialog.grab_set()

    ttk.Label(dialog, text=f"Image: {image}", font=("Arial", 10, "bold")).grid(
        row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(16, 4))
    if note:
        ttk.Label(dialog, text=note, font=("Arial", 9), style="Muted.TLabel", wraplength=600,
                  justify=tk.LEFT).grid(row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 6))

    name_var = tk.StringVar(value=initial.get("name", ""))
    restart_var = tk.StringVar(value=initial.get("restart", "unless-stopped"))
    network_var = tk.StringVar(value=initial.get("network", ""))
    command_var = tk.StringVar(value=initial.get("command", ""))
    extra_var = tk.StringVar(value=initial.get("extra", ""))

    def label(row, text, columnspan=1):
        ttk.Label(dialog, text=text, font=("Arial", 10)).grid(
            row=row, column=0, columnspan=columnspan, sticky="w", padx=16, pady=(8 if columnspan > 1 else 4, 4))

    label(2, "Container name:")
    ttk.Entry(dialog, textvariable=name_var, width=42).grid(row=2, column=1, sticky="ew", padx=16, pady=4)

    label(3, "Restart policy:")
    restart_values = _RESTART_POLICIES + ([restart_var.get()] if restart_var.get() not in _RESTART_POLICIES else [])
    ttk.Combobox(dialog, textvariable=restart_var, values=restart_values, state="readonly",
                 width=42).grid(row=3, column=1, sticky="ew", padx=16, pady=4)

    label(4, "Network:")
    network_box = ttk.Combobox(dialog, textvariable=network_var, values=[""], state="readonly", width=42)
    network_box.grid(row=4, column=1, sticky="ew", padx=16, pady=4)

    def load_networks():   # off the Tk thread; error text must not turn into network names
        result = run_cmd(DOCKER_NETWORK_NAMES, sudo=True, sudo_password=get_sudo_password())
        names = [] if is_error_output(result) else [n for n in result.splitlines() if n.strip()]
        current = network_var.get()
        values = [""] + names + ([current] if current and current not in names else [])
        dialog.after(0, lambda: dialog.winfo_exists() and network_box.config(values=values))
    startThreadForTask(load_networks)

    def text_box(row, caption, lines):
        label(row, caption, columnspan=2)
        box = tk.Text(dialog, height=3, width=50, font=("JetBrains Mono", 9))
        box.grid(row=row + 1, column=0, columnspan=2, sticky="ew", padx=16, pady=4)
        box.insert("1.0", "\n".join(lines))
        return box

    ports_text = text_box(5, "Ports (one per line, e.g. 8080:80):", initial.get("ports", []))
    env_text = text_box(7, "Environment (KEY=VALUE, one per line):", initial.get("envs", []))
    volume_text = text_box(9, "Volumes (source:/target):", initial.get("volumes", []))

    label(11, "Command override (optional):")
    ttk.Entry(dialog, textvariable=command_var, width=42).grid(row=11, column=1, sticky="ew", padx=16, pady=4)
    label(12, "Extra options (e.g. --memory 512m):")
    ttk.Entry(dialog, textvariable=extra_var, width=42).grid(row=12, column=1, sticky="ew", padx=16, pady=4)

    dialog.columnconfigure(1, weight=1)

    def on_run():
        try:
            command = build_run_command(
                image, name=name_var.get(), restart=restart_var.get(), network=network_var.get(),
                ports=_split_csv_lines(ports_text.get("1.0", tk.END)),
                envs=_split_lines(env_text.get("1.0", tk.END)),
                volumes=_split_csv_lines(volume_text.get("1.0", tk.END)),
                command=command_var.get(), extra=extra_var.get())
        except ValueError as exc:
            messagebox.showwarning("Invalid Input", str(exc), parent=dialog)
            return
        dialog.destroy()
        on_command(command)

    btn_frame = ttk.Frame(dialog)
    btn_frame.grid(row=13, column=0, columnspan=2, pady=(12, 16))
    ttk.Button(btn_frame, text=action, style="primary.TButton", command=on_run, width=12).pack(side=tk.LEFT, padx=5)
    ttk.Button(btn_frame, text="Cancel", command=dialog.destroy, width=12).pack(side=tk.LEFT, padx=5)
    dialog.bind("<Escape>", lambda e: dialog.destroy())

    _center_dialog(dialog, min_width=640)
    return dialog


# ---- Limits (docker update) -----------------------------------------------------------------

_MEMORY = re.compile(r"^\d+(\.\d+)?[bkmg]?$", re.IGNORECASE)
_RESTART = re.compile(r"^(no|always|unless-stopped|on-failure(:\d+)?)$")


def build_update_options(restart="", memory="", cpus=""):
    """The `docker update` flags for the Limits dialog ('' leaves a setting as it is). A memory limit
    also sets --memory-swap -1 (unlimited swap): docker refuses a memory limit above an existing
    swap limit otherwise. ValueError naming the first invalid value."""
    restart, memory, cpus = restart.strip(), memory.strip(), cpus.strip()
    options = ""
    if restart:
        if not _RESTART.match(restart):
            raise ValueError("Restart policy must be no, always, unless-stopped or on-failure[:N].")
        options += f" --restart {_quote(restart)}"
    if memory:
        if not _MEMORY.match(memory):
            raise ValueError("Memory must be a size such as 512m or 2g.")
        options += f" --memory {_quote(memory)} --memory-swap -1"
    if cpus:
        try:
            if float(cpus) <= 0:
                raise ValueError
        except ValueError:
            raise ValueError("CPUs must be a number above 0, such as 1.5.")
        options += f" --cpus {_quote(cpus)}"
    return options


def update_container_dialog(root, container, name, on_command):
    """Edit a container's restart policy, memory and CPU limits; the current values are filled in
    from `docker inspect`. `on_command(command)` gets the `docker update` command."""
    dialog = tk.Toplevel(root)
    dialog.title(f"Limits - {name}")
    dialog.transient(root)
    dialog.grab_set()

    form = ttk.Frame(dialog)
    form.pack(padx=20, pady=(18, 6), fill=tk.X)
    form.columnconfigure(1, weight=1)
    restart_var, memory_var, cpus_var = tk.StringVar(), tk.StringVar(), tk.StringVar()

    rows = (("Restart policy:", ttk.Combobox(form, textvariable=restart_var, width=24,
                                              values=_RESTART_POLICIES + ["on-failure:3"])),
            ("Memory limit:", ttk.Entry(form, textvariable=memory_var, width=26)),
            ("CPUs:", ttk.Entry(form, textvariable=cpus_var, width=26)))
    for i, (text, widget) in enumerate(rows):
        ttk.Label(form, text=text, font=("Arial", 10)).grid(row=i, column=0, sticky="w", pady=4)
        widget.grid(row=i, column=1, sticky="ew", padx=(12, 0), pady=4)
    ttk.Label(dialog, text="Sizes such as 512m or 2g; CPUs such as 0.5 or 2. A field left empty is "
                           "not changed. Setting memory also allows unlimited swap.",
              font=("Arial", 8), style="Muted.TLabel", wraplength=380, justify=tk.LEFT).pack(padx=20, anchor="w")

    original = {}

    def load_current():
        result = run_cmd(DOCKER_CONTAINER_INSPECT.format(container=_quote(container)),
                         sudo=True, sudo_password=get_sudo_password())
        if is_error_output(result):
            return

        def fill():
            if not dialog.winfo_exists():
                return
            restart, memory, cpus = current_limits(result)
            original.update(restart=restart, memory=memory, cpus=cpus)
            for var, value in ((restart_var, restart), (memory_var, memory), (cpus_var, cpus)):
                if not var.get():
                    var.set(value)
        dialog.after(0, fill)
    startThreadForTask(load_current)

    def on_save():
        values = {"restart": restart_var.get(), "memory": memory_var.get(), "cpus": cpus_var.get()}
        changed = {k: v for k, v in values.items() if v.strip() != original.get(k, "")}
        try:
            options = build_update_options(**changed)
        except ValueError as exc:
            messagebox.showwarning("Invalid Value", str(exc), parent=dialog)
            return
        dialog.destroy()
        if options:
            on_command(DOCKER_CONTAINER_UPDATE.format(options=options, container=_quote(container)))

    buttons = ttk.Frame(dialog)
    buttons.pack(pady=(14, 18))
    ttk.Button(buttons, text="Apply", style="primary.TButton", command=on_save, width=12).pack(side=tk.LEFT, padx=5)
    ttk.Button(buttons, text="Cancel", command=dialog.destroy, width=12).pack(side=tk.LEFT, padx=5)
    dialog.bind("<Escape>", lambda e: dialog.destroy())
    _center_dialog(dialog, min_width=420)
    return dialog


# ---- Prune stopped containers ---------------------------------------------------------------

PRUNE_AGES = {"Any age": 0, "Older than 1 hour": 1, "Older than 24 hours": 24,
              "Older than 7 days": 168, "Older than 30 days": 720}


def ask_prune_age(parent):
    """Ask which stopped containers to remove; their minimum age in hours (0: all), or None."""
    dialog = tk.Toplevel(parent)
    dialog.title("Prune Stopped Containers")
    dialog.transient(parent)
    dialog.grab_set()
    result = {"hours": None}

    ttk.Label(dialog, text="Remove stopped containers. Running ones are never touched;\n"
                           "removed containers cannot be recovered.",
              font=("Arial", 10), justify=tk.LEFT).pack(padx=20, pady=(18, 8), anchor="w")
    age_var = tk.StringVar(value="Any age")
    ttk.Combobox(dialog, textvariable=age_var, values=list(PRUNE_AGES), state="readonly",
                 width=30).pack(padx=20, anchor="w")

    def on_ok():
        result["hours"] = PRUNE_AGES[age_var.get()]
        dialog.destroy()

    buttons = ttk.Frame(dialog)
    buttons.pack(pady=(14, 18))
    ttk.Button(buttons, text="Prune", style="danger.TButton", command=on_ok, width=12).pack(side=tk.LEFT, padx=5)
    ttk.Button(buttons, text="Cancel", command=dialog.destroy, width=12).pack(side=tk.LEFT, padx=5)
    dialog.bind("<Escape>", lambda e: dialog.destroy())
    _center_dialog(dialog, min_width=380)
    dialog.wait_window()
    return result["hours"]
