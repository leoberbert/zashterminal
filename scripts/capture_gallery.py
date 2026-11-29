#!/usr/bin/env python3
"""Capture raw README screenshots via GTK render (no Spectacle focus races).

  PYTHONPATH=src python3 scripts/capture_gallery.py   # raw 2x captures
  python3 scripts/compose_gallery.py                  # marketing cards -> docs/gallery

Tiling compositors resize the window. For consistent 1280x720 shots run it in
a headless nested compositor:

  WLR_BACKENDS=headless WLR_RENDERER=pixman GDK_BACKEND=wayland \\
    env -u WAYLAND_DISPLAY cage -- env PYTHONPATH=src python3 scripts/capture_gallery.py

Uses an isolated HOME (/tmp/demo) and fictional hosts so no personal data is
captured. Raw captures go to RAW_DIR (default /tmp/zash-gallery-raw).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("RAW_DIR", "/tmp/zash-gallery-raw"))
SCALE = 2  # render at 2x so the composed cards stay crisp

# Fictional fleet shown in the Sessions panel, History and tabs.
# (name, host, user, folder, favorite, tab_color)
DEMO_SESSIONS = [
    ("prod-api", "10.0.1.10", "deploy", "/Production", True, "#e5484d"),
    ("prod-web-01", "10.0.1.21", "deploy", "/Production", False, None),
    ("prod-web-02", "10.0.1.22", "deploy", "/Production", False, None),
    ("prod-db", "10.0.2.5", "postgres", "/Production", True, "#8e4ec6"),
    ("k8s-bastion", "10.0.1.2", "ops", "/Production", False, "#30a46c"),
    ("stg-api", "10.1.1.10", "deploy", "/Staging", False, "#f5a524"),
    ("stg-web", "10.1.1.21", "deploy", "/Staging", False, None),
    ("lab-db", "192.168.1.40", "dba", "/Lab", False, None),
    ("raspberry-pi", "192.168.1.50", "pi", "/Lab", False, None),
    ("homelab-nas", "192.168.1.60", "admin", "/Lab", False, None),
    ("bastion", "203.0.113.7", "ops", "", True, None),
    ("jump-host", "203.0.113.8", "ops", "", False, None),
]
OPEN_TABS = ["prod-api", "prod-db", "k8s-bastion", "stg-api"]


def pump(seconds: float = 0.4) -> None:
    from gi.repository import GLib

    deadline = time.monotonic() + seconds
    ctx = GLib.MainContext.default()
    while time.monotonic() < deadline:
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.01)


def capture_widget(widget, path: Path) -> None:
    from gi.repository import Gdk, Graphene, Gsk, Gtk

    pump(0.35)
    width = max(int(widget.get_width()), 1)
    height = max(int(widget.get_height()), 1)
    paintable = Gtk.WidgetPaintable.new(widget)
    snapshot = Gtk.Snapshot()
    snapshot.scale(SCALE, SCALE)
    # Solid backdrop: translucent regions (tab strip) would render white.
    found, bg = widget.get_style_context().lookup_color("window_bg_color")
    rect = Graphene.Rect().init(0, 0, width, height)
    snapshot.append_color(bg if found else Gdk.RGBA(0.12, 0.12, 0.14, 1.0), rect)
    paintable.snapshot(snapshot, float(width), float(height))
    node = snapshot.to_node()
    if node is None:
        raise RuntimeError(f"Failed to render widget for {path.name}")
    renderer = Gsk.CairoRenderer()
    renderer.realize_for_display(Gdk.Display.get_default())
    viewport = Graphene.Rect().init(0, 0, width * SCALE, height * SCALE)
    texture = renderer.render_texture(node, viewport)
    renderer.unrealize()
    path.parent.mkdir(parents=True, exist_ok=True)
    texture.save_to_png(str(path))
    print(f"wrote {path.name} ({path.stat().st_size} bytes, {width}x{height})")


def seed_history(config_dir: Path) -> None:
    """Recent connections for the History panel screenshot."""
    now = time.time()
    hosts = {n: h for n, h, *_ in DEMO_SESSIONS}
    entries = [
        ("prod-api", "ssh", 120, 38),
        ("SFTP-nas", "sftp", 1_800, 9),
        ("prod-db", "ssh", 3_600, 21),
        ("k8s-bastion", "ssh", 2 * 3_600, 17),
        ("stg-api", "ssh", 5 * 3_600, 12),
        ("Local", "local", 86_400, 64),
        ("lab-db", "ssh", 86_400 + 7_200, 6),
        ("homelab-nas", "ssh", 2 * 86_400, 4),
        ("bastion", "ssh", 3 * 86_400, 8),
        ("raspberry-pi", "ssh", 6 * 86_400, 3),
    ]
    hosts["SFTP-nas"] = hosts["homelab-nas"]
    app_dir = config_dir / "zashterminal"
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "connection_history.json").write_text(
        json.dumps(
            [
                {
                    "session_name": n,
                    "host": hosts.get(n, ""),
                    "kind": k,
                    "last_used": now - age,
                    "count": c,
                }
                for n, k, age, c in entries
            ],
            indent=2,
        ),
        encoding="utf-8",
    )


def seed_sessions(config_dir: Path) -> None:
    key = str(Path.home() / ".ssh" / "id_ed25519")
    payload = {
        "sessions": [
            {
                "name": name,
                "session_type": "ssh",
                "host": host,
                "user": user,
                "auth_type": "key",
                "auth_value": key,
                "folder_path": folder,
                "port": 22,
                "source": "user",
                "favorite": favorite,
                "tab_color": color,
            }
            for name, host, user, folder, favorite, color in DEMO_SESSIONS
        ],
        "folders": [
            {"name": "Production", "path": "/Production", "parent_path": ""},
            {"name": "Staging", "path": "/Staging", "parent_path": ""},
            {"name": "Lab", "path": "/Lab", "parent_path": ""},
        ],
    }
    app_dir = config_dir / "zashterminal"
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "sessions.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


def demo_metrics(step: int):
    """Deterministic, fictional host metrics for screenshots."""
    import math

    from zashterminal.utils.system_metrics import DiskInfo, ProcInfo, SystemMetrics

    wave = math.sin(step / 3.0)
    return SystemMetrics(
        os_name="Ubuntu 24.04 LTS",
        kernel="6.8.0-45-generic",
        arch="x86_64",
        hostname="prod-api",
        cpu_model="AMD EPYC 7763 64-Core Processor",
        cores=8,
        cpu_percent=32 + 18 * wave + (step % 5) * 3,
        mem_used=int(5.4 * 2**30),
        mem_total=16 * 2**30,
        swap_used=0,
        swap_total=4 * 2**30,
        disk_percent=43.0,
        disk_mount="/",
        uptime_seconds=1_067_220,
        load=(0.82, 0.64, 0.51),
        latency_ms=23.0,
        net_rx_bps=180_000 + 90_000 * wave,
        net_tx_bps=40_000 + 25_000 * math.cos(step / 2.0),
        core_percents=tuple(20 + (i * 9 + step * 7) % 60 for i in range(8)),
        disks=(
            DiskInfo("/", 43.0, 100 * 2**30),
            DiskInfo("/var/lib/docker", 71.0, 200 * 2**30),
            DiskInfo("/boot", 18.0, 2**30),
        ),
        procs_total=214,
        top_cpu=(
            ProcInfo("nginx", 12.4, 1.2),
            ProcInfo("python3", 8.1, 4.6),
            ProcInfo("postgres", 5.3, 9.8),
            ProcInfo("node", 2.2, 3.1),
            ProcInfo("sshd", 0.4, 0.1),
        ),
        top_mem=(
            ProcInfo("postgres", 5.3, 9.8),
            ProcInfo("python3", 8.1, 4.6),
            ProcInfo("node", 2.2, 3.1),
            ProcInfo("redis-server", 0.9, 2.4),
            ProcInfo("nginx", 12.4, 1.2),
        ),
    )


def show_demo_metrics(window, terminal) -> None:
    """Stop live collection and fill the status bar and monitor with demo data."""
    window.status_controller.shutdown()
    ui = window.ui_builder
    ui.monitor_panel.set_terminal(getattr(terminal, "terminal_id", None))
    ui.monitor_panel.set_title("prod-api")
    for step in range(45):
        metrics = demo_metrics(step)
        ui.monitor_panel.set_metrics(metrics)
    ui.status_bar.set_connection(ui.status_bar.CONNECTED, "prod-api · SSH connected")
    ui.status_bar.set_metrics(metrics)
    ui.status_bar.set_terminal_info("UTF-8", "bash", 12)


# --- Terminal scenes (fed straight to VTE, no shell involved) -----------------

G, B, C, Y, R, M, D, X = (
    "\x1b[1;32m",
    "\x1b[1;34m",
    "\x1b[36m",
    "\x1b[33m",
    "\x1b[31m",
    "\x1b[35m",
    "\x1b[2m",
    "\x1b[0m",
)


def prompt(user_host: str, path: str, cmd: str = "") -> str:
    return f"{G}{user_host}{X}:{B}{path}{X}$ {cmd}\r\n"


def feed(terminal, text: str) -> None:
    terminal.feed(("\x1b[2J\x1b[3J\x1b[H" + text.replace("\n", "\r\n")).encode())


def scene_api() -> str:
    uh = "deploy@prod-api"
    return (
        prompt(uh, "~", "systemctl status api --no-pager")
        + f"{G}●{X} api.service - Zash API\n"
        f"     Loaded: loaded (/etc/systemd/system/api.service; enabled)\n"
        f"     Active: {G}active (running){X} since Mon 2026-11-16 09:12:41 UTC; 13 days ago\n"
        f"   Main PID: 2214 (gunicorn)\n"
        f"      Tasks: 9 (limit: 18954)\n"
        f"     Memory: 412.6M\n\n"
        + prompt(uh, "~", "kubectl get pods -n prod")
        + f"{B}NAME                        READY   STATUS    RESTARTS   AGE{X}\n"
        f"api-7d9c5b6f4-4kq2v         1/1     {G}Running{X}   0          13d\n"
        f"api-7d9c5b6f4-9xw8m         1/1     {G}Running{X}   0          13d\n"
        f"worker-5c8d7f9b6-jh7tn      1/1     {G}Running{X}   1          6d\n"
        f"redis-0                     1/1     {G}Running{X}   0          41d\n"
        f"migrate-28391-x7pl2         0/1     {C}Completed{X} 0          2h\n\n"
        + prompt(uh, "~", "curl -s localhost:8080/health")
        + f'{{"status":"{G}ok{X}","version":"2.14.3","uptime":"13d 2h","db":"{G}up{X}"}}\n\n'
        + prompt(uh, "~", "")
    ).rstrip("\n") + "\n"


def scene_db() -> str:
    uh = "postgres@prod-db"
    return (
        prompt(uh, "~", "psql -c 'SELECT state, count(*) FROM pg_stat_activity GROUP BY 1;'")
        + f"{B}  state  | count{X}\n"
        "--------+-------\n"
        f" {G}active{X} |     7\n"
        f" idle   |    42\n"
        f" {Y}idle in transaction{X} |     1\n"
        "(3 rows)\n\n"
        + prompt(uh, "~", "df -h /var/lib/postgresql")
        + f"{B}Filesystem      Size  Used Avail Use% Mounted on{X}\n"
        f"/dev/nvme1n1    500G  212G  288G  {G}43%{X} /var/lib/postgresql\n\n"
        + prompt(uh, "~", "pg_isready")
        + f"/var/run/postgresql:5432 - {G}accepting connections{X}\n\n"
        + prompt(uh, "~", "")
    )


def scene_k8s() -> str:
    uh = "ops@k8s-bastion"
    return (
        prompt(uh, "~", "kubectl top nodes")
        + f"{B}NAME      CPU(cores)   CPU%   MEMORY(bytes)   MEMORY%{X}\n"
        f"node-01   1240m        {G}31%{X}    6.1Gi           {G}38%{X}\n"
        f"node-02   2480m        {Y}62%{X}    9.8Gi           {Y}61%{X}\n"
        f"node-03   860m         {G}21%{X}    4.4Gi           {G}27%{X}\n\n"
        + prompt(uh, "~", "docker ps --format 'table {{.Names}}\\t{{.Status}}'")
        + f"{B}NAMES        STATUS{X}\n"
        f"traefik      Up 41 days\n"
        f"grafana      Up 41 days\n"
        f"prometheus   Up 41 days\n\n"
        + prompt(uh, "~", "")
    )


def scene_stg() -> str:
    uh = "deploy@stg-api"
    return (
        prompt(uh, "~/api", "git log --oneline --graph -6")
        + f"* {Y}a41f9c2{X} {C}(HEAD -> main, origin/main){X} Add rate limiting to /v2/orders\n"
        f"* {Y}7be03d1{X} Fix flaky healthcheck on cold start\n"
        f"* {Y}c92aa57{X} Bump gunicorn to 22.0\n"
        f"* {Y}1d6e8f0{X} Cache product catalog for 60s\n"
        f"* {Y}e5b7a13{X} Migrate sessions table to UUID keys\n\n"
        + prompt(uh, "~/api", "pytest -q")
        + f"{G}.....................................................{X} [ 96%]\n"
        f"{G}....{X}                                                  [100%]\n"
        f"{G}141 passed{X} in 8.42s\n\n"
        + prompt(uh, "~/api", "./deploy.sh staging")
        + f"{C}==>{X} Building image... {G}done{X}\n"
        f"{C}==>{X} Rolling out to 3 replicas... {G}done{X}\n"
        + prompt(uh, "~/api", "")
    )


def scene_logs() -> str:
    lines = [
        f"{D}09:41:02{X} {G}200{X} GET  /v2/orders        12ms",
        f"{D}09:41:02{X} {G}200{X} GET  /v2/products      8ms",
        f"{D}09:41:03{X} {G}201{X} POST /v2/orders        41ms",
        f"{D}09:41:03{X} {Y}429{X} POST /v2/orders        1ms",
        f"{D}09:41:04{X} {G}200{X} GET  /v2/cart          6ms",
        f"{D}09:41:04{X} {R}500{X} POST /v2/payments      212ms",
        f"{D}09:41:05{X} {G}200{X} GET  /health           1ms",
        f"{D}09:41:06{X} {G}204{X} DELETE /v2/cart/881    9ms",
        f"{D}09:41:07{X} {G}200{X} GET  /v2/orders/4410   14ms",
    ]
    return prompt("deploy@prod-api", "~", "journalctl -fu api") + "\n".join(lines) + "\n"


def scene_dev() -> str:
    uh = "deploy@prod-api"
    return (
        prompt(uh, "~", "ls -lh --color=always")
        + f"-rw-r--r-- 1 deploy deploy  46M Nov 28 backup-2026-11-28.tar.gz\n"
        f"-rwxr-xr-x 1 deploy deploy   22 Nov 27 {G}deploy.sh{X}\n"
        f"-rw-r--r-- 1 deploy deploy   15 Nov 27 docker-compose.yml\n"
        f"-rw-r--r-- 1 deploy deploy   26 Nov 27 nginx.conf\n"
        f"drwxr-xr-x 4 deploy deploy 4.0K Nov 27 {B}projects{X}\n\n"
        + prompt(uh, "~", "")
    )


def scene_top() -> str:
    return (
        f"{B}  PID USER      %CPU %MEM COMMAND{X}\n"
        f" 2214 deploy    {R}38.2{X}  4.6 gunicorn: worker [api]\n"
        f" 2231 deploy    {Y}21.7{X}  4.1 gunicorn: worker [api]\n"
        f" 1187 postgres   {G}8.3{X}  9.8 postgres: checkpointer\n"
        f"  904 www-data   {G}5.1{X}  1.2 nginx: worker process\n"
        f"  611 redis      {G}2.4{X}  2.4 redis-server *:6379\n"
        f"  412 root       {G}0.4{X}  0.1 sshd: /usr/sbin/sshd -D\n"
    )


def seed_home(home: Path) -> None:
    for d in ("projects/api", "projects/infra", "Documents", "Downloads", ".ssh"):
        (home / d).mkdir(parents=True, exist_ok=True)
    (home / "README.md").write_text("# demo\n", encoding="utf-8")
    # Placeholder key so the demo sessions validate (never a real secret)
    key = home / ".ssh" / "id_ed25519"
    key.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\ndemo\n-----END OPENSSH PRIVATE KEY-----\n", encoding="utf-8")
    key.chmod(0o600)
    # Neutral prompt in every shell/pane (no real user or host name in shots)
    (home / ".bashrc").write_text(
        "PS1='\\[\\e[1;32m\\]deploy@prod-api\\[\\e[0m\\]:\\[\\e[1;34m\\]\\w\\[\\e[0m\\]$ '\n",
        encoding="utf-8",
    )
    (home / "deploy.sh").write_text("#!/bin/sh\necho deploy\n", encoding="utf-8")
    (home / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (home / "nginx.conf").write_text("worker_processes auto;\n", encoding="utf-8")
    (home / "backup-2026-11-28.tar.gz").write_bytes(b"\0" * 48_000_000)
    (home / "notes.txt").write_text("todo: rotate keys\n", encoding="utf-8")
    (home / "projects/api/main.py").write_text("print('ok')\n", encoding="utf-8")
    (home / "projects/infra/main.tf").write_text("# terraform\n", encoding="utf-8")


def main() -> int:
    os.environ.setdefault("LANG", "en_US.UTF-8")
    os.environ.setdefault("LC_MESSAGES", "en_US.UTF-8")
    os.environ["ZASHTERMINAL_DISABLE_AUTO_UPDATE"] = "1"

    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="zash-gallery-") as tmp:
        config_home = Path(tmp)
        os.environ["XDG_CONFIG_HOME"] = str(config_home)
        os.environ["XDG_CACHE_HOME"] = str(config_home / "cache")
        # Isolated HOME: no real ~/.ssh/config hosts or personal files in shots.
        demo_home = Path("/tmp/demo")
        shutil.rmtree(demo_home, ignore_errors=True)
        seed_home(demo_home)
        # `ls` shim: the file manager lists owners via ls; never show the real user
        shim = demo_home / ".bin"
        shim.mkdir()
        real_ls = shutil.which("ls")
        user = os.environ.get("USER", "user")
        (shim / "ls").write_text(
            f'#!/bin/sh\n{real_ls} "$@" | sed "s/{user}/deploy/g"\n', encoding="utf-8"
        )
        (shim / "ls").chmod(0o755)
        os.environ["PATH"] = f"{shim}:{os.environ['PATH']}"
        os.environ["HOME"] = str(demo_home)
        os.chdir(demo_home)
        seed_sessions(config_home)
        seed_history(config_home)
        sys.path.insert(0, str(ROOT / "src"))

        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Vte", "3.91")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Gsk", "4.0")
        gi.require_version("Graphene", "1.0")
        from gi.repository import Adw, Gio, GLib

        from zashterminal.app import ZashTerminalApp
        from zashterminal.sessions.models import SessionItem
        from zashterminal.settings.manager import SettingsManager
        from zashterminal.ui.color_scheme_dialog import ColorSchemeDialog
        from zashterminal.ui.dialogs import PreferencesDialog, ShortcutsDialog
        from zashterminal.ui.dialogs.ai_config_dialog import AIConfigDialog
        from zashterminal.ui.dialogs.highlight_dialog import HighlightDialog
        from zashterminal.ui.dialogs.session_edit_dialog import SessionEditDialog
        from zashterminal.window import ZashTerminalWindow

        Adw.init()
        app = ZashTerminalApp()
        # Do not forward to a running user instance.
        app.set_flags(app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)

        def on_activate(application):
            settings = SettingsManager(config_home / "zashterminal" / "settings.json")
            settings.set("auto_update_check", False)
            settings.set("ai_assistant_enabled", True)
            settings.set("ai_assistant_provider", "anthropic")
            settings.set("ai_assistant_model", "claude-sonnet-4-5")
            settings.set("ai_assistant_api_key", "sk-ant-demo-not-a-real-key")
            settings.set("search_all_tabs", True)
            settings.set("gtk_theme", "dark")
            settings.set("auto_hide_sidebar", False)
            settings.set("tree_expanded_folders", ["/Lab"])
            application.settings_manager = settings

            window = ZashTerminalWindow(
                application=application, settings_manager=settings
            )
            window.set_default_size(1360, 860)
            window.set_title("Zashterminal Gallery")
            window.present()
            pump(1.0)
            try:
                window.split_view.set_show_sidebar(True)
            except Exception:
                pass

            if window.tab_manager.get_selected_terminal() is None:
                window.create_local_tab(working_directory=str(Path.home()))
                pump(1.2)
            else:
                pump(0.6)

            # Open the demo fleet: local shells tagged as the saved SSH sessions,
            # so tabs, colors and the "Connected" section look like a real day.
            tm = window.tab_manager
            initial_tabs = list(tm.tabs)
            by_name = {s.name: s for s in window.session_store}
            terminals = {}
            for name in OPEN_TABS:
                terminals[name] = tm.create_local_tab(
                    session=by_name[name], working_directory=str(Path.home())
                )
                pump(0.6)
            for tab in initial_tabs:
                tm._close_tab_now(tab)
            pump(0.5)

            scenes = {
                "prod-api": scene_api(),
                "prod-db": scene_db(),
                "k8s-bastion": scene_k8s(),
                "stg-api": scene_stg(),
            }
            live = {}  # terminal -> scene text, re-fed after every layout change

            def show(terminal, text):
                live[terminal] = text
                feed(terminal, text)

            def refeed():
                """A resize makes bash redraw its prompt; repaint the scenes last."""
                pump(0.5)
                for term, text in live.items():
                    feed(term, text)
                pump(0.3)

            for name, text in scenes.items():
                show(terminals[name], text)
            pump(0.4)

            def activate(name):
                tm.set_active_tab(
                    next(t for t in tm.tabs if t.session_item.name == name)
                )
                pump(0.5)
                return terminals[name]

            terminal = activate("prod-api")
            window.refresh_tree()
            pump(0.4)
            show_demo_metrics(window, terminal)
            refeed()

            capture_widget(window, OUT / "01-main-terminal.png")

            try:
                from zashterminal.ui.dialogs.command_palette_dialog import (
                    CommandPalette,
                )

                palette = CommandPalette(window)
                palette.present(window)
                pump(1.8)
                capture_widget(window, OUT / "14-command-palette.png")
                palette.close()
                pump(0.2)
            except Exception as exc:
                print(f"palette skipped: {exc}")

            # Multi-pane: a local "ops-console" tab (splitting an SSH-typed demo
            # tab would try a real ssh connection)
            terminal = tm.create_local_tab(
                session=SessionItem(name="ops", session_type="local"),
                working_directory=str(Path.home()),
            )
            pump(0.8)
            tm.split_vertical(terminal)
            pump(0.7)
            right = tm.get_selected_terminal()
            tm.split_horizontal(right or terminal)
            pump(0.7)
            bottom = tm.get_selected_terminal()
            show(terminal, scene_api())
            if right:
                show(right, scene_logs())
            if bottom:
                show(bottom, scene_top())
            refeed()
            capture_widget(window, OUT / "02-multipane.png")

            # Local "dev-laptop" tab: the file manager browses the demo home
            dev = tm.create_local_tab(
                session=SessionItem(name="dev", session_type="local"),
                working_directory=str(Path.home()),
            )
            pump(0.8)
            show(dev, scene_dev())
            window.file_manager_button.set_active(True)
            refeed()
            pump(0.6)
            tm.pages[next(t for t in tm.tabs if t.session_item.name == "dev")].content_paned.set_position(230)
            refeed()
            capture_widget(window, OUT / "03-file-manager.png")
            window.file_manager_button.set_active(False)
            activate("prod-api")
            refeed()
            window.search_button.set_active(True)
            window.search_all_tabs_switch.set_active(True)
            refeed()
            window.terminal_search_entry.set_text("api")
            pump(0.5)
            capture_widget(window, OUT / "04-search-all-tabs.png")
            window.search_button.set_active(False)
            window.file_manager_button.set_active(False)
            pump(0.25)

            window.broadcast_button.set_active(True)
            window.broadcast_entry.set_text("systemctl status nginx --no-pager")
            refeed()
            capture_widget(window, OUT / "05-broadcast.png")
            window.broadcast_button.set_active(False)

            try:
                colors = ColorSchemeDialog(window, settings, window)
                colors.present()
                pump(0.7)
                capture_widget(colors, OUT / "06-color-schemes.png")
                colors.close()
                pump(0.2)

                prefs = PreferencesDialog(window, settings)
                prefs.present()
                pump(0.7)
                capture_widget(prefs, OUT / "07-preferences.png")
                prefs.close()
                pump(0.2)

                ai = AIConfigDialog(window, settings)
                ai.set_default_size(750, 470)
                ai.present()
                pump(0.7)
                capture_widget(ai, OUT / "08-ai-config.png")
                ai.close()
                pump(0.2)

                from zashterminal.settings.highlights import get_highlight_manager

                hl_manager = get_highlight_manager()
                hl_manager.enabled_for_local = True
                hl_manager.enabled_for_ssh = True
                hl = HighlightDialog(window)
                hl.present()
                hl.set_visible_page(hl._global_page)
                pump(0.7)
                capture_widget(hl, OUT / "09-highlight.png")
                hl.close()
                pump(0.2)

                session = SessionItem(
                    name="prod-api",
                    session_type="ssh",
                    host="10.0.1.10",
                    user="deploy",
                    port=22,
                    auth_type="key",
                    auth_value=str(Path.home() / ".ssh" / "id_ed25519"),
                    folder_path="/Production",
                    post_login_command_enabled=True,
                    post_login_command="sudo -i",
                    tab_color="#e5484d",
                    favorite=True,
                )
                edit = SessionEditDialog(
                    window,
                    session,
                    window.session_store,
                    -1,
                    folder_store=window.folder_store,
                    settings_manager=settings,
                )
                edit.present()
                pump(0.7)
                capture_widget(edit, OUT / "10-session-edit.png")
                edit.close()
                pump(0.2)

                shortcuts = ShortcutsDialog(window)
                shortcuts.present()
                pump(0.6)
                capture_widget(shortcuts, OUT / "11-shortcuts.png")
                shortcuts.close()
                pump(0.2)

                try:
                    window._show_command_manager_dialog()
                    pump(0.8)
                    dlg = window.command_manager_dialog
                    dlg.set_content_height(450)
                    pump(0.5)
                    dlg.command_textview.get_buffer().set_text(
                        "docker compose logs -f --tail=50 api"
                    )
                    pump(0.4)
                    capture_widget(dlg or window, OUT / "12-command-manager.png")
                    if dlg:
                        dlg.close()
                except Exception as exc:
                    print(f"command manager skipped: {exc}")

                try:
                    # Back to the single-pane tab for the side panels
                    for t in list(tm.tabs):
                        if t.session_item.name == "k8s-bastion":
                            tm.set_active_tab(t)
                    pump(0.5)
                    ui = window.ui_builder
                    ui._on_rail_page_toggled("sessions", True)
                    pump(0.4)
                    capture_widget(window, OUT / "13-sessions-sidebar.png")

                    activate("prod-api")
                    refeed()
                    show_demo_metrics(window, terminals["prod-api"])
                    ui._on_rail_page_toggled("monitor", True)
                    pump(0.5)
                    capture_widget(window, OUT / "15-monitor-panel.png")
                    ui.monitor_panel._on_expand_clicked(None)
                    pump(0.8)
                    monitor_window = ui.monitor_panel._window
                    capture_widget(monitor_window, OUT / "16-monitor-window.png")
                    monitor_window.close()
                    pump(0.2)
                    ui._on_rail_page_toggled("history", True)
                    refeed()
                    capture_widget(window, OUT / "17-history.png")
                except Exception as exc:
                    traceback.print_exc()
                    print(f"side panels skipped: {exc}")
            except Exception:
                traceback.print_exc()
            finally:
                GLib.timeout_add(200, application.quit)

        app.connect("activate", on_activate)
        return int(app.run([]) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
