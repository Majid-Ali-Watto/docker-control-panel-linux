#!/usr/bin/env python3
"""
Docker GUI - Modular Version
A graphical user interface for managing Docker containers, images, and volumes.

This is the refactored main entry point following DRY and SOC patterns.
"""

import sys
import os
import glob
import webbrowser

from src.utils import platform_utils

# Before the first Tk call: opt out of X input methods (they made first paint ~11 s)
platform_utils.prepare_environment()

# Prefer venv packages so ttkbootstrap uses the correct Pillow version
_venv_pkgs = glob.glob(
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 '.venv', 'lib', 'python*', 'site-packages')
)
for _p in _venv_pkgs:
    if _p not in sys.path:
        sys.path.insert(0, _p)

import tkinter as tk
from tkinter import ttk, messagebox
import ttkbootstrap as ttkbs

# Import configuration modules
from src.config.config_themes import themes, DEFAULT_THEME
from src.config.config_tooltips import (
    SIDEBAR_TOOLTIPS,
    CATEGORY_TOOLTIPS,
    SIDEBAR_BOTTOM_TOOLTIPS,
)
from src.help.commands_view import build_commands_tab
from src.help.creator_view import build_creator_tab
from src.help.help_view import build_help_tab
from src.config.config_menu import get_menu_structure, VIEW_BUTTONS

# Import utility modules
from src.utils import terminals
from src.utils.utils import (
    check_docker_installed, is_docker_running, check_terminal_installed, docker_needs_sudo, notify,
    set_ui_dispatcher, set_error_reporter,
)
from src.config.config_manager import (
    has_saved_password, load_selected_theme, save_selected_theme, password_storage,
)
from src.ui.ui_components import (
    prompt_password_dialog,
    prompt_docker_installation,
    change_password_dialog,
    delete_password_dialog,
    Tooltip,
)

from src.ui.ui_display import DisplayManager
from src.ui.terminal_panel import TerminalPanel
from src.ui.landing_page import LandingPage
from src.ui.legal_view import ask_first_run, needs_acceptance, show_legal_dialog
from src.ui.rounded import apply_rounded_styles, RoundedPanel, make, readable, surface_palette, stripe_rows
from src.ui.keyboard_navigation import (
    setup_keyboard_navigation,
    enable_button_enter_key,
    create_navigation_handlers,
    bind_global_navigation
)

# Import Docker action modules
from src.docker.actions import (
    update_docker_status, start_docker_service, stop_docker_service,
    restart_docker_service, clean_all_resources,
)
from src.containers.actions import (
    start_all_containers, stop_all_containers, restart_all_containers, delete_all_containers,
    prune_containers,
)
from src.containers.tables import (
    show_running_containers, show_all_containers, show_stopped_containers, show_paused_containers,
    show_problem_containers,
)
from src.containers.health import HealthMonitor
from src.containers.dialogs import (
    open_container_terminal_dialog, view_container_logs_dialog,
)
from src.images.actions import delete_all_images, prune_images
from src.images.tables import (
    show_images, show_unused_images, show_used_images, show_dangling_images, check_image_updates,
)
from src.images.dialogs import (
    pull_image_dialog, push_image_dialog, search_hub_dialog, build_image_dialog,
    reopen_latest_build_status_window, reopen_latest_pull_status_window, load_image_dialog,
    import_image_dialog, registry_dialog,
)
from src.volumes.actions import prune_volumes, delete_used_volumes, delete_all_volumes
from src.volumes.tables import show_volumes, show_used_volumes, show_unused_volumes
from src.volumes.dialogs import create_volume_dialog
from src.networks.actions import prune_networks
from src.networks.tables import show_networks, show_ports
from src.networks.dialogs import create_network_dialog
from src.compose.tables import show_compose_projects
from src.compose.dialogs import compose_up_from_file_dialog
from src.stats.tables import show_containers_with_stats, show_docker_disk_storage_simple
from src.stats.dialogs import docker_disk_usage_view
from src.system.actions import show_system_info, show_builders, prune_build_cache
from src.system.dialogs import events_dialog
from src.system.tables import show_contexts
from src.system.cleanup import schedule_cleanup
from src.ui.settings_dialog import settings_dialog
from src.shared.context_menus import setup_table_context_menu, setup_text_context_menu
from src.shared.item_actions import create_selected_item_actions


# Navigation buttons (sidebar categories, toolbar views) in every theme: the selected one filled,
# the others outlined — the same pairing as the table's tab strip and Filters button
ACTIVE_STYLE = "primary.TButton"
NEUTRAL_STYLE = "secondary.Outline.TButton"


# X11 window class + instance of the main window. Tk's default is "Tk", which no menu entry can claim,
# so the dock / Alt-Tab showed "Tk" and a generic gear. Must equal StartupWMClass in the desktop entries
# (install.sh, packaging/deb/docker-gui.desktop) and the entry's file name (docker-gui.desktop).
WM_CLASS = "docker-gui"


def create_main_window(**options):
    """ttkbootstrap's Window, created with WM_CLASS = (WM_CLASS, Docker-gui) instead of ("tk", "Tk").

    Tk fixes its class when the interpreter is created and ttkbootstrap offers no parameter for it,
    so the default of tkinter.Tk.__init__ is swapped only while the window is being built.
    """
    original = tk.Tk.__init__

    def init(self, screenName=None, baseName=WM_CLASS, className=WM_CLASS, useTk=True, sync=False, use=None):
        original(self, screenName, baseName, className, useTk, sync, use)

    tk.Tk.__init__ = init
    try:
        return ttkbs.Window(**options)
    finally:
        tk.Tk.__init__ = original


class DockerGUI:
    """Main Docker GUI Application"""
    
    def __init__(self):
        saved_theme = load_selected_theme()
        self.initial_theme = saved_theme if saved_theme in themes else DEFAULT_THEME

        self.root = create_main_window(
            title="Docker Control Panel",
            themename=themes[self.initial_theme]["ttkbs_theme"]
        )
        # async_run results (table loads, command output) are applied on the Tk thread
        set_ui_dispatcher(lambda fn: self.root.after(0, fn))
        set_error_reporter(self._show_load_error)

        self._set_window_icon()

        # Setup window geometry
        self.root.update_idletasks()
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        self.screen_width = screen_width

        window_width = min(int(screen_width * 0.85), 1920)
        window_height = min(int(screen_height * 0.75), 1080)
        min_width = int(screen_width * 0.6)
        min_height = min(int(screen_height * 0.4), 600)

        self.root.geometry(f"{window_width}x{window_height}")
        self.root.minsize(min_width, min_height)
        self._maximize()
        
        # References to manually themed widgets (updated on theme change)
        self.sidebar = None
        self._separators = []
        
        # State variables
        self.docker_status_var = tk.StringVar()
        self.active_sidebar_button = None
        self.active_button = None
        self.sidebar_buttons = {}
        self.sidebar_indicators = {}
        self.sidebar_row_frames = {}
        self.sidebar_icon_labels = {}
        self.active_category = None
        self.category_buttons = {}
        self.active_sidebar_button_ref = {'button': None}
        
        # Setup UI
        self.setup_styles()
        self.create_widgets()
        self.setup_keyboard_nav()
        
        # First start (or the Privacy Policy / Terms changed): ask the user to read and accept them
        if needs_acceptance() and not ask_first_run(self.root):
            self.root.destroy()
            sys.exit(0)

        # Check Docker installation
        if not check_docker_installed():
            prompt_docker_installation()
            messagebox.showinfo("Application Closed", "Please install Docker and restart the application.")
            self.root.destroy()
            sys.exit(0)

        # Check for a terminal emulator (needed for the Container Terminal feature)
        if not check_terminal_installed():
            proceed = messagebox.askyesno(
                "No Terminal Emulator Found",
                "The Container Terminal feature requires a terminal emulator,\n"
                "but none was found on your system.\n\n"
                "Install one with:\n"
                f"    {terminals.install_hint()}\n\n"
                "Continue without terminal support?",
                icon="warning",
            )
            if not proceed:
                self.root.destroy()
                sys.exit(0)

        # Prompt for the sudo password, unless this user can already talk to Docker directly
        # (member of the docker group): then commands run without sudo and nothing is asked
        if docker_needs_sudo() and not prompt_password_dialog(self.root, None):
            messagebox.showerror("Error", "Sudo password is required to run this application")
            self.root.destroy()
            sys.exit(1)
        
        # Initialize status (checked off the Tk thread: `docker info` can take seconds)
        self.docker_status_var.set("Docker Status: Checking…")
        self._poll_docker_status()
        
        # Auto-select Docker category
        self.select_initial_category()

        # Background checks: problem containers (sidebar badge + notice), scheduled cleanup
        self.health_monitor = HealthMonitor(self.root, self._on_container_health)
        self.health_monitor.start()
        schedule_cleanup(self.root, self._on_auto_cleanup)

    def _poll_docker_status(self):
        """Keep the sidebar status true when Docker is started or stopped outside the app."""
        update_docker_status(self.root, self.docker_status_var)
        self.root.after(60_000, self._poll_docker_status)

    def _show_load_error(self, result):
        self.display_manager.show_text_output(f"Docker could not load this list\n\n{result}")
        self.display_manager.set_status("✖ Loading failed — details shown above", "error")

    def _reload(self, category, show):
        """Reload callback for work that ends later (pull, build, load …): only while `category` is
        still open, so a finished pull never replaces the screen the user moved on to."""
        def run():
            if self.active_category == category:
                show(self.display_manager.show_table, self.show_loading)
        return run

    def _report(self, category):
        """Output callback for such work: the text area while `category` is open, else the status bar."""
        def run(text):
            if self.active_category == category:
                self.display_manager.show_text_output(text)
            else:
                self.display_manager.set_status(" ".join(text.split())[:160])
        return run

    def _on_container_health(self, problems, newly_bad):
        """Badge the sidebar's Containers button with the number of problem containers."""
        btn = self.sidebar_buttons.get("Containers")
        if btn is not None and btn.winfo_exists():
            btn.configure(text=f" Containers  ⚠ {len(problems)}" if problems else " Containers")
        if newly_bad:
            notify("Container needs attention",
                   "\n".join(f"{name}: {problems[name]}" for name in newly_bad[:5]), self.root)

    def _on_auto_cleanup(self, ok, output):
        if ok:
            self.display_manager.set_status("✔ Automatic cleanup removed dangling images and build cache", "success")
        else:
            self.display_manager.set_status("✖ Automatic cleanup failed — run Images → Prune to see why", "error")
    
    def _landing_action(self, callback):
        """Run a Docker service action from the landing page; its output gets a Back button."""
        def run():
            self.display_manager.view_refresh = self._show_landing
            callback()
        return run

    def _show_landing(self):
        dm = self.display_manager
        dm.view_refresh = None
        dm.current_table_type = None
        for widget in dm.output_container.winfo_children():
            widget.pack_forget()
        dm.update_action_buttons()
        self.landing.pack(fill=tk.BOTH, expand=True)

    def _set_window_icon(self):
        """The whale in the title bar / taskbar / Alt-Tab (assets/docker-icon.png)."""
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "docker-icon.png")
        try:
            self._window_icon = tk.PhotoImage(file=path)      # keep a reference or Tk drops it
            self.root.iconphoto(True, self._window_icon)
        except (tk.TclError, OSError):
            pass

    def _maximize(self):
        """Open maximised (title bar kept); the geometry above is the restored size."""
        try:
            self.root.attributes("-zoomed", True)      # X11 / Wayland (XWayland)
        except tk.TclError:
            self.root.state("zoomed")                  # window managers without the -zoomed attribute

    def setup_styles(self):
        """Setup TTK styles via ttkbootstrap"""
        self.style = ttkbs.Style()  # returns the singleton created by Window
        self.current_theme = self.initial_theme
        self._style_theme()

    def _style_theme(self):
        """Settings of the app's own ttk styles. ttk keeps styles per theme, so this runs again
        after every theme switch (a theme visited later would otherwise miss them)."""
        apply_rounded_styles(self.style, self.root)     # also builds every button style first
        for style_name in (
            "TButton", "primary.TButton", "secondary.TButton", "success.TButton",
            "danger.TButton", "warning.TButton", "info.TButton",
            "primary.Outline.TButton", "secondary.Outline.TButton",
            "success.Outline.TButton", "danger.Outline.TButton",
            "warning.Outline.TButton", "info.Outline.TButton",
        ):
            self.style.configure(style_name, padding=(6, 2))
        self._configure_treeview_grid()

    def _configure_treeview_grid(self):
        """Apply cell-border / grid-line styling to the Treeview widget."""
        border_color = surface_palette()["line"]

        # fieldbackground is the "canvas" behind rows; row tags paint their own
        # background, so the 1–2 px gap between rows exposes this border color
        # → horizontal grid lines.
        self.style.configure(
            "Treeview",
            background=border_color,
            fieldbackground=border_color,
            rowheight=28,
            font=("JetBrains Mono", 9),
            borderwidth=1,
            relief="flat",
        )
        # Headings: groove relief gives a raised look that doubles as a vertical
        # column separator visible in the header band.
        self.style.configure(
            "Treeview.Heading",
            font=("Arial", 9, "bold"),
            relief="groove",
            borderwidth=1,
            padding=(6, 7),
        )
    
    def create_widgets(self):
        """Create all UI widgets"""
        # Main container fills the whole window
        main_container = ttk.Frame(self.root)
        main_container.pack(fill=tk.BOTH, expand=True)

        # Create sidebar
        self.create_sidebar(main_container)
        self._separator(main_container, width=1).pack(side=tk.LEFT, fill=tk.Y)

        # Create main content area
        self.create_main_content(main_container)
    
    def create_sidebar(self, parent):
        """Create left sidebar with menu"""
        # The sidebar uses the theme's own surface: the ttk widgets inside it (buttons, theme
        # selector, bottom area) paint that colour, so any other shade would show around them
        palette = surface_palette()
        self.sidebar = tk.Frame(parent, width=210, bg=palette["surface"])
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y)
        self.sidebar.pack_propagate(False)
        sidebar = self.sidebar

        # App title in sidebar
        self.sidebar_title_label = tk.Label(
            sidebar, text="🐳 Docker Control Panel",
            bg=palette["surface"],
            font=("Arial", 10, "bold")
        )
        self.sidebar_title_label.pack(pady=(14, 2), padx=14, anchor=tk.W)

        # Docker status badge
        self.sidebar_status_label = tk.Label(
            sidebar,
            textvariable=self.docker_status_var,
            bg=palette["surface"],
            font=("Arial", 8),
        )
        self.sidebar_status_label.pack(padx=14, pady=(0, 6), anchor=tk.W)
        self._apply_sidebar_text_colors(palette)

        # Thin separator line
        self._separator(sidebar, height=1).pack(fill=tk.X, padx=14, pady=(0, 8))
        
        # Menu structure
        menu_structure = get_menu_structure(
            lambda: start_docker_service(self.root, self.docker_status_var, 
                                        self.show_loading, self.display_manager.show_text_output),
            lambda: stop_docker_service(self.root, self.docker_status_var, 
                                       self.show_loading, self.display_manager.show_text_output),
            lambda: restart_docker_service(self.root, self.docker_status_var, 
                                          self.show_loading, self.display_manager.show_text_output),
            lambda: clean_all_resources(self._report("Docker"), self.root, self.show_loading),
            lambda: show_all_containers(self.display_manager.show_table, self.show_loading),
            lambda: show_running_containers(self.display_manager.show_table, self.show_loading),
            lambda: show_stopped_containers(self.display_manager.show_table, self.show_loading),
            lambda: show_paused_containers(self.display_manager.show_table, self.show_loading),
            lambda: start_all_containers(self.display_manager.show_text_output, self.show_loading),
            lambda: stop_all_containers(self.display_manager.show_text_output, self.show_loading),
            lambda: restart_all_containers(self.display_manager.show_text_output, self.show_loading),
            lambda: delete_all_containers(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: show_images(self.display_manager.show_table, self.show_loading),
            lambda: show_used_images(self.display_manager.show_table, self.show_loading),
            lambda: show_unused_images(self.display_manager.show_table, self.show_loading),
            lambda: pull_image_dialog(self.root, self._reload("Images", show_images)),
            lambda: search_hub_dialog(self.root, self._reload("Images", show_images), self.display_manager.show_text_output),
            lambda: reopen_latest_pull_status_window(self.root),
            lambda: build_image_dialog(
                self.root,
                self._report("Images"),
                self._reload("Images", show_images),
            ),
            lambda: reopen_latest_build_status_window(self.root),
            lambda: load_image_dialog(
                self.root,
                self._report("Images"),
                self._reload("Images", show_images),
            ),
            lambda: prune_images(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: delete_all_images(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: show_volumes(self.display_manager.show_table, self.show_loading),
            lambda: show_used_volumes(self.display_manager.show_table, self.show_loading),
            lambda: show_unused_volumes(self.display_manager.show_table, self.show_loading),
            lambda: create_volume_dialog(
                self.root,
                self._report("Volumes"),
                self._reload("Volumes", show_volumes),
            ),
            lambda: prune_volumes(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: delete_used_volumes(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: delete_all_volumes(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: show_networks(self.display_manager.show_table, self.show_loading),
            lambda: create_network_dialog(
                self.root,
                self._report("Networks"),
                self._reload("Networks", show_networks),
            ),
            lambda: prune_networks(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: show_compose_projects(self.display_manager.show_table, self.show_loading),
            lambda: compose_up_from_file_dialog(
                self.root,
                self._report("Compose"),
                self._reload("Compose", show_compose_projects),
                self.show_loading,
            ),
            lambda: show_containers_with_stats(self.display_manager.show_table, self.show_loading, self.display_manager),
            lambda: docker_disk_usage_view(self.display_manager, self.show_loading),
            lambda: show_docker_disk_storage_simple(self.display_manager.show_table, self.show_loading),
            lambda: show_dangling_images(self.display_manager.show_table, self.show_loading),
            lambda: import_image_dialog(
                self.root,
                self._report("Images"),
                self._reload("Images", show_images),
            ),
            lambda: registry_dialog(self.root),
            lambda: show_system_info(self.display_manager.show_text_output, self.show_loading),
            lambda: show_contexts(self.display_manager.show_table, self.show_loading),
            lambda: events_dialog(self.root),
            lambda: show_builders(self.display_manager.show_text_output, self.show_loading),
            lambda: prune_build_cache(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: show_problem_containers(self.display_manager.show_table, self.show_loading),
            lambda: prune_containers(self.display_manager.show_text_output, self.root, self.show_loading),
            lambda: check_image_updates(self.display_manager.show_table, self.show_loading),
            lambda: show_ports(self.display_manager.show_table, self.show_loading),
        )
        
        self.menu_structure = menu_structure
        
        # Create sidebar menu buttons
        icons = {
            "Docker": "🐳",
            "Containers": "📦",
            "Images": "🖼",
            "Volumes": "💾",
            "Networks": "🕸",
            "Compose": "🧩",
            "Terminal": "🖥",
            "Stats": "📊",
            "System": "⚙",
        }
        palette = surface_palette()
        for category in menu_structure.keys():
            icon = icons.get(category, "•")

            # Row frame holds the accent indicator + the button side-by-side
            row_frame = tk.Frame(sidebar, bg=palette["surface"])
            row_frame.pack(pady=2, padx=10, fill=tk.X)

            # Left accent strip — always present, color shows active state
            indicator = tk.Frame(row_frame, width=4, bg=palette["surface"])
            indicator.pack(side=tk.LEFT, fill=tk.Y)

            # Fixed-width icon cell so all category labels start at the same X
            icon_cell = tk.Frame(row_frame, width=28, bg=palette["surface"])
            icon_cell.pack(side=tk.LEFT, fill=tk.Y, padx=(4, 0))
            icon_cell.pack_propagate(False)
            icon_lbl = tk.Label(icon_cell, text=icon, font=("Arial", 11),
                                bg=palette["surface"], fg=palette["text"],
                                anchor="center")
            icon_lbl.pack(fill=tk.BOTH, expand=True)

            btn = ttk.Button(
                row_frame, text=f" {category}", style=NEUTRAL_STYLE,
                command=self.make_sidebar_command(category),
            )
            btn.pack(side=tk.LEFT, fill=tk.X, expand=True)

            # Forward icon clicks to the button
            cmd = self.make_sidebar_command(category)
            icon_cell.bind("<Button-1>", lambda e, c=cmd: c())
            icon_lbl.bind("<Button-1>", lambda e, c=cmd: c())

            self.sidebar_buttons[category] = btn
            self.sidebar_indicators[category] = indicator
            self.sidebar_row_frames[category] = row_frame
            self.sidebar_icon_labels[category] = icon_lbl
            if category in SIDEBAR_TOOLTIPS:
                Tooltip(btn, SIDEBAR_TOOLTIPS[category])
        
        # Separator before bottom area
        self._separator(sidebar, height=1).pack(fill=tk.X, padx=14, pady=(12, 8))
        
        # Theme selector
        self.create_theme_selector(sidebar)
        
        # Password management and status at bottom
        self.create_sidebar_bottom(sidebar)
    
    def _separator(self, parent, **size):
        """Thin line in the theme's line colour (repainted by apply_theme). The colour is set after
        construction: ttkbootstrap discards a bg passed to a tk widget's constructor."""
        line = tk.Frame(parent, **size)
        line.configure(bg=surface_palette()["line"])
        self._separators.append(line)
        return line

    def _apply_sidebar_text_colors(self, palette):
        """Title and status text keep their hue but are adjusted to be legible on this sidebar."""
        bg = palette["surface"]
        self.sidebar_title_label.configure(fg=readable("#4ea8f7", bg))
        self.sidebar_status_label.configure(fg=readable("#888888", bg))

    def create_theme_selector(self, parent):
        """Create theme selector"""
        theme_frame = ttk.Frame(parent)
        theme_frame.pack(pady=5, padx=10, fill=tk.X)
        
        ttk.Label(theme_frame, text="🎨 Theme", font=("Arial", 9)).pack(anchor=tk.W, pady=(0, 4))
        
        self.theme_var = tk.StringVar(value=self.current_theme)
        theme_combo = ttk.Combobox(theme_frame, textvariable=self.theme_var,
                                   values=list(themes.keys()), state="readonly", width=17)
        theme_combo.pack(fill=tk.X)
        theme_combo.bind("<<ComboboxSelected>>", lambda e: self.apply_theme(self.theme_var.get()))
    
    def create_sidebar_bottom(self, parent):
        """Create bottom section of sidebar with password and status"""
        bottom_frame = ttk.Frame(parent)
        bottom_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=10)
        
        # Password management
        password_frame = ttk.LabelFrame(bottom_frame, text="🔑 Password", padding=5)
        password_frame.pack(fill=tk.X, pady=(0, 8))
        
        password_status = ttk.Label(
            password_frame,
            text=(f"● Saved ({password_storage()})" if has_saved_password() else "○ Not Saved"),
            font=("Arial", 8)
        )
        password_status.pack(pady=2)
        
        pw_btn_row = ttk.Frame(password_frame)
        pw_btn_row.pack()
        btn_change = ttk.Button(pw_btn_row, text="Change", style="secondary.TButton",
                                command=lambda: change_password_dialog(self.root), width=8)
        btn_change.pack(side=tk.LEFT, padx=2, pady=2)
        Tooltip(btn_change, SIDEBAR_BOTTOM_TOOLTIPS["change_password"])

        btn_del_pw = ttk.Button(pw_btn_row, text="Delete", style="danger.Outline.TButton",
                                command=delete_password_dialog, width=8)
        btn_del_pw.pack(side=tk.LEFT, padx=2, pady=2)
        Tooltip(btn_del_pw, SIDEBAR_BOTTOM_TOOLTIPS["delete_password"])

        # Settings button
        btn_settings = ttk.Button(bottom_frame, text="⚙ Settings", style="secondary.TButton",
                                  command=lambda: settings_dialog(self.root))
        btn_settings.pack(fill=tk.X, pady=(6, 0))
        Tooltip(btn_settings, SIDEBAR_BOTTOM_TOOLTIPS["settings"])

        # Relaunch app button
        btn_relaunch = ttk.Button(bottom_frame, text="🔄 Relaunch App", style="secondary.TButton",
                                  command=self.relaunch_app)
        btn_relaunch.pack(fill=tk.X, pady=(6, 0))
        Tooltip(btn_relaunch, SIDEBAR_BOTTOM_TOOLTIPS["relaunch_app"])
    
    def create_main_content(self, parent):
        """Create main content area"""
        main_frame = ttk.Frame(parent, padding=(10, 8, 10, 8))
        main_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        
        # Action toolbar frame
        self.btn_frame = ttk.LabelFrame(main_frame, text="Select a category from the sidebar", padding=(10, 8))
        self.btn_frame.pack(fill=tk.X, pady=(0, 6))
        self.btn_frame.bind("<Configure>", self._layout_toolbar)

        # Status bar: result of the last action (packed before the content so it stays visible)
        self.status_label = ttk.Label(main_frame, text="Ready", style="Muted.TLabel",
                                      font=("Arial", 9), anchor=tk.W)
        self.status_label.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))

        # Content area with output and help
        content_area = ttk.Frame(main_frame)
        content_area.pack(fill=tk.BOTH, expand=True)
        self._content_area = content_area
        
        # Help panel (create and pack first on the right side)
        self.help_panel = self.create_help_panel(content_area)
        # Don't pack it initially, let show_category_buttons control it
        
        # Output container (pack after help panel is created)
        output_container = ttk.Frame(content_area)
        output_container.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        
        # Create display widgets
        text_frame, text_widget = self.create_text_widget(output_container)
        table_frame, table_widget, action_frame = self.create_table_widget(output_container)
        
        # Initialize display manager
        self.display_manager = DisplayManager(output_container, table_frame, text_frame,
                                              table_widget, text_widget, action_frame)

        # Terminal panel — lives inside output_container, shown only when Terminal is active
        self._terminal_panel = TerminalPanel(output_container)

        # Landing page of the Docker category (packed by show_category_buttons)
        self.landing = LandingPage(
            output_container, self.docker_status_var,
            [(label, self._landing_action(callback)) for label, callback in self.menu_structure["Docker"]],
            lambda category: self.make_sidebar_command(category)(),
            available=self.menu_structure.keys(),
            button_tips=CATEGORY_TOOLTIPS.get("Docker", {}),
            category_tips=SIDEBAR_TOOLTIPS,
            open_legal=lambda kind: show_legal_dialog(self.root, kind),
        )

        # Setup action buttons
        self.setup_action_buttons(action_frame)

        # Setup context menus
        setup_text_context_menu(text_widget, self.root)
        setup_table_context_menu(self.display_manager, self.root)
    
    def create_help_panel(self, parent):
        """Create help panel with tabs"""
        help_panel_width = int(self.screen_width * 0.4)
        help_panel = ttk.Frame(parent, width=help_panel_width)
        help_panel.pack_propagate(False)
        
        help_notebook = ttk.Notebook(help_panel)
        help_notebook.pack(fill=tk.BOTH, expand=True)
        help_notebook.enable_traversal()

        # Creator tab (profile card, link cards, about)
        build_creator_tab(help_notebook, self.open_external_link)

        # Commands tab (copyable / downloadable reference)
        build_commands_tab(help_notebook)

        # Help tab (collapsible topic cards)
        build_help_tab(help_notebook)

        return help_panel

    def open_external_link(self, url):
        """Open an external link (http, or mailto: in the mail app) with the desktop's default handler."""
        try:
            if not webbrowser.open_new_tab(url):
                raise RuntimeError("no handler")
        except Exception:
            messagebox.showerror("Open Link", f"Could not open link:\n{url}")
    
    def create_text_widget(self, parent):
        """Create text output widget"""
        palette = surface_palette()
        text_frame = ttk.Frame(parent)
        text_widget = tk.Text(
            text_frame, wrap=tk.NONE,
            font=("JetBrains Mono", 10),
            bg=palette["field"], fg=palette["field_text"],
            insertbackground=palette["field_text"],
            relief=tk.FLAT, borderwidth=0, padx=8, pady=6
        )

        scroll_y = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=text_widget.yview)
        scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
        scroll_x = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=text_widget.xview)
        scroll_x.pack(side=tk.BOTTOM, fill=tk.X)
        text_widget.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        text_widget.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)     # last: it takes what the scrollbars leave
        
        return text_frame, text_widget
    
    def create_table_widget(self, parent):
        """Create table widget"""
        table_frame = ttk.Frame(parent)
        table_container = ttk.Frame(table_frame)
        table_container.pack(fill=tk.BOTH, expand=True)
        
        table_scroll_y = ttk.Scrollbar(table_container, orient=tk.VERTICAL)
        table_scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
        table_scroll_x = ttk.Scrollbar(table_container, orient=tk.HORIZONTAL)
        table_scroll_x.pack(side=tk.BOTTOM, fill=tk.X)
        
        table = ttk.Treeview(table_container, yscrollcommand=table_scroll_y.set, 
                            xscrollcommand=table_scroll_x.set)
        table.pack(fill=tk.BOTH, expand=True)
        table_scroll_y.config(command=table.yview)
        table_scroll_x.config(command=table.xview)
        
        # Action frame
        action_frame = ttk.Frame(table_frame)
        action_frame.pack(fill=tk.X, pady=5)
        
        return table_frame, table, action_frame
    
    def setup_action_buttons(self, action_frame):
        """Setup action buttons for selected items"""
        action_buttons, action_label = create_selected_item_actions(
            action_frame, self.root, self.display_manager,
            self._reload("Images", show_images),
            self.show_loading,
        )
        self.display_manager.set_action_buttons(action_buttons, action_label)
        self.display_manager.status_label = self.status_label
    
    def setup_keyboard_nav(self):
        """Setup keyboard navigation"""
        setup_keyboard_navigation(self.root)
        bind_global_navigation(self.root)
        
        # Create and bind navigation handlers
        move_to_main, move_to_sidebar = create_navigation_handlers(
            self.btn_frame, self.active_sidebar_button_ref
        )
        self.root.bind("<Control-Right>", move_to_main)
        self.root.bind("<Control-Left>", move_to_sidebar)
    
    _SPINNER_FRAMES = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏']

    def show_loading(self, visible):
        """Show or hide loading overlay (thread-safe: schedules UI work on main thread)."""
        if visible:
            self.root.after(0, self._show_loading_overlay)
        else:
            self.root.after(0, self._hide_loading_overlay)

    def _show_loading_overlay(self):
        if getattr(self, '_loading_active', False):
            return
        self._loading_active = True
        self._spinner_frame_idx = 0
        self._spinner_job = None

        overlay = RoundedPanel(
            self.display_manager.output_container, '#1c2333',
            radius=16, outline='#2f3b52', padding=2, fit_width=True,
        )
        overlay.place(relx=0.5, rely=0.5, anchor='center')

        self._spinner_lbl = make(
            tk.Label, overlay.body, text=self._SPINNER_FRAMES[0],
            font=('JetBrains Mono', 32), bg='#1c2333', fg='#4ea8f7'
        )
        self._spinner_lbl.pack(padx=40, pady=(20, 6))

        make(
            tk.Label, overlay.body, text='Loading…',
            font=('Arial', 11), bg='#1c2333', fg='#9ab0cc'
        ).pack(padx=40, pady=(0, 20))

        self._loading_overlay = overlay
        self._tick_spinner()

    def _tick_spinner(self):
        if not getattr(self, '_loading_active', False):
            return
        overlay = getattr(self, '_loading_overlay', None)
        if not overlay or not overlay.winfo_exists():
            return
        self._spinner_frame_idx = (self._spinner_frame_idx + 1) % len(self._SPINNER_FRAMES)
        self._spinner_lbl.config(text=self._SPINNER_FRAMES[self._spinner_frame_idx])
        self._spinner_job = self.root.after(100, self._tick_spinner)

    def _hide_loading_overlay(self):
        self._loading_active = False
        job = getattr(self, '_spinner_job', None)
        if job:
            self.root.after_cancel(job)
            self._spinner_job = None
        overlay = getattr(self, '_loading_overlay', None)
        if overlay and overlay.winfo_exists():
            overlay.destroy()
        self._loading_overlay = None
    
    def apply_theme(self, theme_name):
        """Apply selected ttkbootstrap theme"""
        if theme_name not in themes:
            theme_name = DEFAULT_THEME

        self.current_theme = theme_name
        self.theme_var.set(theme_name)

        # Switch ttkbootstrap theme (updates all ttk widgets automatically)
        self.style.theme_use(themes[theme_name]["ttkbs_theme"])
        # The app's own style settings (rounded corners, padding, table grid) for this theme
        self._style_theme()

        # Update manually-coloured tk widgets: every colour comes from the theme's palette, so
        # a theme looks the same however often it is selected
        palette = surface_palette()
        self.root.configure(bg=palette["surface"])

        if self.sidebar and self.sidebar.winfo_exists():
            self.sidebar.configure(bg=palette["surface"])
            for child in self.sidebar.winfo_children():
                if isinstance(child, (tk.Frame, tk.Label)):
                    child.configure(bg=palette["surface"])
        for separator in self._separators:
            if separator.winfo_exists():
                separator.configure(bg=palette["line"])

        # Repaint sidebar row frames, accent indicators, and icon labels for the new theme
        for cat in self.sidebar_buttons:
            if cat in self.sidebar_row_frames and self.sidebar_row_frames[cat].winfo_exists():
                self.sidebar_row_frames[cat].configure(bg=palette["surface"])
            if cat in self.sidebar_indicators and self.sidebar_indicators[cat].winfo_exists():
                is_active = (cat == self.active_category)
                self.sidebar_indicators[cat].configure(
                    bg=palette["accent"] if is_active else palette["surface"]
                )
            if cat in self.sidebar_icon_labels and self.sidebar_icon_labels[cat].winfo_exists():
                self.sidebar_icon_labels[cat].configure(bg=palette["surface"], fg=palette["text"])
        if hasattr(self, 'sidebar_status_label') and self.sidebar_status_label.winfo_exists():
            self.sidebar_status_label.configure(bg=palette["surface"])
            self.sidebar_title_label.configure(bg=palette["surface"])
            self._apply_sidebar_text_colors(palette)

        self.display_manager.text_widget.configure(
            bg=palette["field"], fg=palette["field_text"],
            insertbackground=palette["field_text"]
        )

        # Commands / Help tabs are built from ttk widgets and follow the theme on their own;
        # table row stripes follow it through stripe_rows
        self.display_manager.apply_status_colors()

        save_selected_theme(theme_name)

    def make_sidebar_command(self, category):
        """Create sidebar button command"""
        def wrapper():
            palette = surface_palette()
            # Reset all sidebar buttons and indicators
            for cat, btn in self.sidebar_buttons.items():
                btn.configure(style=NEUTRAL_STYLE)
                if cat in self.sidebar_indicators:
                    self.sidebar_indicators[cat].configure(bg=palette["surface"])

            # Highlight the selected button with fill style + left accent strip
            if category in self.sidebar_buttons:
                self.sidebar_buttons[category].configure(style=ACTIVE_STYLE)
                self.sidebar_indicators[category].configure(bg=palette["accent"])
                self.active_sidebar_button = self.sidebar_buttons[category]
                self.active_sidebar_button_ref['button'] = self.active_sidebar_button
                self.active_category = category

            # Show category buttons
            self.show_category_buttons(category)
        return wrapper
    
    def show_category_buttons(self, category):
        """Show buttons for selected category"""
        # Cancel any running operations when switching categories
        self.display_manager.cancel_running_operations()
        
        # Clear current buttons
        for widget in self.btn_frame.winfo_children():
            widget.destroy()
        
        # Clear output area
        for widget in self.display_manager.output_container.winfo_children():
            widget.pack_forget()
        
        # Reset state
        self.display_manager.current_table_type = None
        self.display_manager.view_refresh = None
        self.display_manager.set_status("Ready")
        self.active_button = None
        self.category_buttons = {}
        self.display_manager.update_action_buttons()
        
        # Show/hide help panel BEFORE creating buttons
        self.help_panel.pack_forget()
        if category == "Docker":
            self.help_panel.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))

        # The Docker category opens on the landing page (which has its own service buttons), so
        # the toolbar is hidden there; any other category shows it again
        if category == "Docker":
            self.btn_frame.pack_forget()
            self.landing.pack(fill=tk.BOTH, expand=True)
        elif not self.btn_frame.winfo_manager():
            self.btn_frame.pack(fill=tk.X, pady=(0, 6), before=self._content_area)

        # Show/hide terminal panel
        self._terminal_panel.pack_forget()
        if category == "Terminal":
            self._terminal_panel.pack(fill=tk.BOTH, expand=True)
            self._terminal_panel.focus_input()
            self.btn_frame.config(text="Terminal — Shell")
            ttk.Button(
                self.btn_frame, text="🗑 Clear",
                style="secondary.TButton",
                command=self._terminal_panel.clear,
            ).grid(row=0, column=0, padx=2, pady=1)
            return

        # Update label
        self.btn_frame.config(text=f"{category} - Actions")

        # Show buttons
        buttons = self.menu_structure.get(category, [])
        # Semantic style map: keywords in button text → ttkbootstrap style
        _DANGER_WORDS = ("delete", "clean", "prune", "remove")
        _WARN_WORDS = ("stop",)
        _SUCCESS_WORDS = ("start", "run", "pull")

        self._toolbar_buttons = []
        self._toolbar_cols = None
        for i, (text, cmd) in enumerate(buttons):
            def make_command(command, btn_text):
                def wrapper():
                    self.display_manager.set_status("Ready")     # the last result belongs to the last action
                    # A dialog or bulk action leaves the list that stays on screen highlighted
                    is_view = btn_text in VIEW_BUTTONS.get(category, ()) or category == "System"
                    if self.active_button and is_view:
                        self.active_button.state(['!pressed'])
                        t_lower = self.active_button.cget('text').lower()
                        if any(w in t_lower for w in _DANGER_WORDS):
                            self.active_button.configure(style='danger.Outline.TButton')
                        elif any(w in t_lower for w in _WARN_WORDS):
                            self.active_button.configure(style='warning.Outline.TButton')
                        elif any(w in t_lower for w in _SUCCESS_WORDS):
                            self.active_button.configure(style='success.Outline.TButton')
                        else:
                            self.active_button.configure(style=NEUTRAL_STYLE)

                    # Highlight current button
                    btn = self.category_buttons.get(btn_text)
                    if btn and is_view:
                        btn.configure(style=ACTIVE_STYLE)
                        self.active_button = btn
                    
                    # Remember list-switching buttons so row actions can reload the list
                    if btn_text in VIEW_BUTTONS.get(category, ()):
                        self.display_manager.view_refresh = command

                    # Execute command
                    if command:
                        command()
                return wrapper
            
            # Choose initial button style based on label text
            text_lower = text.lower()
            if any(w in text_lower for w in _DANGER_WORDS):
                init_style = 'danger.Outline.TButton'
            elif any(w in text_lower for w in _WARN_WORDS):
                init_style = 'warning.Outline.TButton'
            elif any(w in text_lower for w in _SUCCESS_WORDS):
                init_style = 'success.Outline.TButton'
            else:
                init_style = NEUTRAL_STYLE
            
            btn = ttk.Button(self.btn_frame, text=text, style=init_style,
                             command=make_command(cmd, text))
            self._toolbar_buttons.append(btn)
            self.category_buttons[text] = btn
            enable_button_enter_key(btn)
            tip_text = CATEGORY_TOOLTIPS.get(category, {}).get(text)
            if tip_text:
                Tooltip(btn, tip_text)
            
            # Execute first command automatically for non-Docker categories
            if i == 0 and cmd and category not in ["Docker"]:
                btn.configure(style=ACTIVE_STYLE)
                self.active_button = btn
                if text in VIEW_BUTTONS.get(category, ()):
                    self.display_manager.view_refresh = cmd
                cmd()
        
        self._layout_toolbar()
    
    def _layout_toolbar(self, _event=None):
        """Grid the toolbar buttons with as many columns as fit the width (each column as wide as
        its widest button), wrapping onto further rows only when the window is too narrow."""
        buttons = [b for b in getattr(self, '_toolbar_buttons', []) if b.winfo_exists()]
        if not buttons:
            return
        available = self.btn_frame.winfo_width() - 24          # frame border and padding
        widths = [b.winfo_reqwidth() + 8 for b in buttons]     # + padx on both sides
        cols = len(buttons)
        if available > 1:
            while cols > 1 and sum(max(widths[c::cols]) for c in range(cols)) > available:
                cols -= 1
        if (cols, len(buttons)) == self._toolbar_cols:
            return
        self._toolbar_cols = (cols, len(buttons))
        for i, btn in enumerate(buttons):
            btn.grid(row=i // cols, column=i % cols, padx=4, pady=1)
        for c in range(len(buttons)):
            self.btn_frame.columnconfigure(c, weight=0)
    
    def select_initial_category(self):
        """Select Docker category on startup"""
        if "Docker" in self.sidebar_buttons:
            self.sidebar_buttons["Docker"].configure(style=ACTIVE_STYLE)
            if "Docker" in self.sidebar_indicators:
                self.sidebar_indicators["Docker"].configure(bg=surface_palette()["accent"])
            self.active_sidebar_button = self.sidebar_buttons["Docker"]
            self.active_sidebar_button_ref['button'] = self.active_sidebar_button
            self.active_category = "Docker"
        self.show_category_buttons("Docker")
        # Ensure help panel is visible for Docker category
        self.help_panel.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        # Apply initial theme colours to treeview
        stripe_rows(self.display_manager.table_widget)
        self.display_manager.apply_status_colors()

    def relaunch_app(self):
        """Relaunch the application"""
        import os
        import subprocess
        
        # Get the path to the current script
        script_path = os.path.abspath(sys.argv[0])
        
        # Close the current window
        self.root.destroy()
        
        # Relaunch the application
        subprocess.Popen([sys.executable, script_path])
        sys.exit(0)
    
    def run(self):
        """Run the application"""
        self.root.mainloop()


def main():
    """Main entry point"""
    app = DockerGUI()
    app.run()


if __name__ == "__main__":
    main()
