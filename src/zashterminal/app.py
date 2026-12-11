# zashterminal/app.py

import atexit
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
from typing import TYPE_CHECKING, Optional
from urllib.parse import unquote, urlparse

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .settings.config import (
    APP_ID,
    APP_TITLE,
    APP_VERSION,
    COPYRIGHT,
    DEVELOPER_NAME,
    DEVELOPER_TEAM,
    ISSUE_URL,
    LAYOUT_DIR,
    SESSIONS_FILE,
    SETTINGS_FILE,
    WEBSITE,
)
from .settings.manager import SettingsManager, get_settings_manager
# Lazy import: from .terminal.spawner import cleanup_spawner  # Only needed at shutdown
from .utils.cli_args import parse_launch_cli_args
from .utils.updater import UpdateManager
from .utils.exceptions import handle_exception
from .utils.logger import enable_debug_mode, get_logger, log_app_shutdown, log_app_start
from .helpers import normalize_accelerator
from .utils.translation_utils import _

# Lazy imports for startup performance - these are used infrequently
# from .utils.platform import get_platform_info  # Loaded on first access via property
# from .utils.security import create_security_auditor  # Loaded on first access via property

if TYPE_CHECKING:
    from .window import ZashTerminalWindow

_DESKTOP_WORKING_DIRECTORY_PLACEHOLDERS = {
    "%d",
    "%D",
    "%f",
    "%F",
    "%u",
    "%U",
}


class ZashTerminalApp(Adw.Application):
    """Main application class for Zashterminal."""

    def __init__(self):
        super().__init__(
            application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        )
        GLib.set_prgname(APP_ID)
        self.logger = get_logger("zashterminal.app")
        self.logger.info(f"Initializing {APP_TITLE} v{APP_VERSION}")

        self.settings_manager: Optional[SettingsManager] = None
        self._main_window: Optional["ZashTerminalWindow"] = None
        self._backup_manager = None
        self._security_auditor = None
        self._platform_info = None  # Lazy loaded via property
        self._update_manager: Optional[UpdateManager] = None
        self._update_check_started = False
        self._update_finish_handled_terminals: set[int] = set()
        self._initialized = False
        self._shutting_down = False
        self._background_requested = False
        self._resident_held = False

        self.connect("startup", self._on_startup)
        self.connect("activate", self._on_activate)
        self.connect("shutdown", self._on_shutdown)
        self.connect("command-line", self._on_command_line)
        atexit.register(self._cleanup_on_exit)

    @property
    def platform_info(self):
        """Lazy-load platform info on first access."""
        if self._platform_info is None:
            from .utils.platform import get_platform_info

            self._platform_info = get_platform_info()
        return self._platform_info

    @property
    def backup_manager(self):
        if self._backup_manager is None:
            try:
                from .utils.backup import get_backup_manager
                self._backup_manager = get_backup_manager()
            except Exception as e:
                self.logger.error(f"Failed to initialize backup manager on-demand: {e}")
        return self._backup_manager

    @property
    def security_auditor(self):
        if self._security_auditor is None:
            try:
                from .utils.security import create_security_auditor
                self._security_auditor = create_security_auditor()
            except Exception as e:
                self.logger.warning(
                    f"Security auditor initialization on-demand failed: {e}"
                )
        return self._security_auditor

    def _initialize_subsystems(self) -> bool:
        """Initialize all application subsystems."""
        try:
            self.logger.info("Initializing application subsystems")
            self.settings_manager = get_settings_manager()
            theme = self.settings_manager.get("gtk_theme", "dark")
            style_manager = Adw.StyleManager.get_default()

            if theme == "light":
                style_manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            elif theme == "dark" or theme == "terminal":
                style_manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            else:  # "default"
                style_manager.set_color_scheme(Adw.ColorScheme.DEFAULT)

            self.logger.info(f"Applied initial GTK theme: {theme}")

            if self.settings_manager.get("debug_mode", False):
                enable_debug_mode()
                self.logger.info("Debug mode enabled")

            # Defer crypto availability check to 1 second after startup
            # The check is just for logging, not critical for app operation
            GLib.timeout_add(1000, self._log_crypto_status)

            self._initialized = True
            self.settings_manager.add_change_listener(self._on_resident_setting_changed)
            self._update_resident_hold()
            self._update_manager = UpdateManager()
            self.logger.info("All essential subsystems initialized successfully")
            return True
        except Exception as e:
            self.logger.critical(f"Subsystem initialization failed: {e}")
            handle_exception(
                e, "application initialization", "zashterminal.app", reraise=True
            )
            return False

    def _on_resident_setting_changed(self, key: str, _old, _new) -> None:
        if key == "resident_mode":
            self._update_resident_hold()

    def _update_resident_hold(self) -> None:
        """Keep the process alive without windows while resident mode is wanted.

        Wanted by the "resident_mode" setting or by a ``--background`` launch.
        The next launch is then forwarded to this process instead of starting
        another one (see utils.instance_client).
        """
        wanted = self._background_requested or bool(
            self.settings_manager and self.settings_manager.get("resident_mode", False)
        )
        if wanted and not self._resident_held:
            self.hold()
            self._resident_held = True
            self.logger.info("Resident mode on: staying alive after the last window.")
        elif not wanted and self._resident_held:
            self.release()
            self._resident_held = False
            self.logger.info("Resident mode off.")

    def _prewarm_for_first_window(self) -> bool:
        """Do the one-time work of the first window while nobody is waiting.

        Importing the window modules and the first icon-theme lookup are most of
        what the first window costs; later windows reuse both.
        """
        try:
            from gi.repository import Gdk

            from .window import ZashTerminalWindow  # noqa: F401

            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.IconTheme.get_for_display(display).has_icon("window-close-symbolic")
        except Exception as e:
            self.logger.debug(f"Prewarm failed: {e}")
        return GLib.SOURCE_REMOVE

    def _log_crypto_status(self) -> bool:
        """Log crypto status after startup (deferred to avoid blocking startup)."""
        from .utils.crypto import is_encryption_available

        if is_encryption_available():
            self.logger.info(
                "Secure password storage (Secret Service API) is available."
            )
        else:
            self.logger.warning(
                "Secure password storage is not available - passwords will not be saved."
            )
        return False  # Don't repeat idle callback

    def _on_startup(self, app) -> None:
        """Handle application startup."""
        try:
            self.logger.info("Application startup initiated")
            log_app_start()
            if not self._initialize_subsystems():
                self.logger.critical("Failed to initialize application subsystems")
                self.quit()
                return

            # Configure icon strategy after settings are available, but still
            # before any UI is built.
            self._configure_icon_theme()

            self._setup_actions()
            self._setup_keyboard_shortcuts()
            self.logger.info("Application startup completed successfully")
        except Exception as e:
            self.logger.critical(f"Application startup failed: {e}")
            self._show_startup_error(str(e))
            self.quit()

    def _configure_icon_theme(self) -> None:
        """Configure icon theme strategy based on settings.

        When 'zashterminal' strategy is selected, icons are loaded directly from
        bundled SVG files. When 'system' is selected, icons come from the
        GTK IconTheme (follows desktop theme).

        Note: FileManager uses MIME-type icons from system theme regardless
        of this setting (see filemanager/manager.py).
        """
        try:
            icon_strategy = "zashterminal"
            if self.settings_manager:
                icon_strategy = self.settings_manager.get(
                    "icon_theme_strategy", "zashterminal"
                )

            # Configure icons module based on strategy
            from .utils import icons

            icons._use_bundled_icons = icon_strategy == "zashterminal"

            # Keep the heavy desktop icon theme off the start-up path (see
            # utils.icons); the file manager still shows MIME icons from it.
            gtk_settings = Gtk.Settings.get_default()
            if icon_strategy == "zashterminal":
                icons.defer_system_icon_theme(gtk_settings)
            else:
                icons.restore_system_icon_theme(gtk_settings)

            self.logger.info(
                f"Icon strategy: {'Zashterminal (bundled SVGs)' if icon_strategy == 'zashterminal' else 'System icons'}"
            )

        except Exception as e:
            self.logger.warning(f"Failed to configure icon theme: {e}")

    def _setup_actions(self) -> None:
        """Set up application-level actions."""
        try:
            actions = [
                ("quit", self._on_quit_action),
                ("preferences", self._on_preferences_action),
                ("about", self._on_about_action),
                ("backup-now", self._on_backup_now_action),
                ("restore-backup", self._on_restore_backup_action),
            ]
            for action_name, callback in actions:
                action = Gio.SimpleAction.new(action_name, None)
                action.connect("activate", callback)
                self.add_action(action)
        except Exception as e:
            self.logger.error(f"Failed to setup actions: {e}")

    def _setup_keyboard_shortcuts(self) -> None:
        """Set up application-level keyboard shortcuts."""
        try:
            self.set_accels_for_action("app.quit", ["<Control><Shift>q"])
            self.set_accels_for_action("app.preferences", ["<Control><Shift>comma"])
            self.apply_window_shortcuts()
        except Exception as e:
            self.logger.error(f"Failed to setup keyboard shortcuts: {e}")

    # Extra accelerators that mirror other terminals. They never replace the
    # configured shortcut and are skipped when another action already uses them.
    SHORTCUT_ALIASES = {
        "zoom-in": ["<Control>equal"],
        "copy": ["<Control><Shift>c"],
        "next-tab": ["<Control>Page_Down"],
        "previous-tab": ["<Control>Page_Up"],
    }

    WINDOW_SHORTCUT_ACTIONS = (
        "new-local-tab",
        "close-tab",
        "copy",
        "paste",
        "select-all",
        "clear-session",
        "toggle-sidebar",
        "toggle-rail",
        "toggle-file-manager",
        "toggle-search",
        "show-command-manager",
        "new-window",
        "zoom-in",
        "zoom-out",
        "zoom-reset",
        "split-horizontal",
        "split-vertical",
        "close-pane",
        "focus-pane-up",
        "focus-pane-down",
        "focus-pane-left",
        "focus-pane-right",
        "next-tab",
        "previous-tab",
        "toggle-broadcast",
        "reconnect-all",
        "ai-assistant",
        "command-palette",
    )

    def apply_window_shortcuts(self) -> None:
        """(Re)apply window-level keyboard shortcuts from settings plus aliases."""
        try:
            if not self.settings_manager:
                return
            primary = {
                name: self.settings_manager.get_shortcut(name)
                for name in self.WINDOW_SHORTCUT_ACTIONS
            }
            used = {normalize_accelerator(a) for a in primary.values() if a}
            for action_name, shortcut in primary.items():
                accels = [shortcut] if shortcut else []
                for alias in self.SHORTCUT_ALIASES.get(action_name, []):
                    if normalize_accelerator(alias) not in used:
                        accels.append(alias)
                self.set_accels_for_action(f"win.{action_name}", accels)
        except Exception as e:
            self.logger.error(f"Failed to update window shortcuts: {e}")

    # --- Configuration passphrase -------------------------------------

    _unlocked = False
    _unlock_pending: Optional[list] = None

    def _after_unlock(self, callback) -> None:
        """Run ``callback`` once the configuration passphrase (if any) is entered."""
        check = self.settings_manager.get("config_passphrase_check", "") if self.settings_manager else ""
        if self._unlocked or not check:
            callback()
            return
        if self._unlock_pending is not None:  # dialog already showing
            self._unlock_pending.append(callback)
            return
        self._unlock_pending = [callback]
        self.hold()  # keep the app alive while no window exists yet
        self._prompt_passphrase(check, error=False)

    def _prompt_passphrase(self, check: str, error: bool) -> None:
        from .utils import crypto

        dialog = Adw.MessageDialog(
            heading=_("Enter Configuration Passphrase"),
            body=_("The passphrase is not correct.")
            if error
            else _("Saved session passwords are protected by a passphrase."),
            close_response="quit",
        )
        entry = Gtk.PasswordEntry(placeholder_text=_("Passphrase"), show_peek_icon=True)
        entry.connect("activate", lambda _e: dialog.response("unlock"))
        dialog.set_extra_child(entry)
        dialog.add_response("quit", _("Quit"))
        dialog.add_response("skip", _("Continue Without Saved Passwords"))
        dialog.add_response("unlock", _("Unlock"))
        dialog.set_default_response("unlock")
        dialog.set_response_appearance("unlock", Adw.ResponseAppearance.SUGGESTED)

        def finish(unlocked: bool) -> None:
            pending, self._unlock_pending = self._unlock_pending or [], None
            self._unlocked = True
            self.release()
            if unlocked is None:
                self.quit()
                return
            for cb in pending:
                cb()

        def on_response(_dlg, response_id: str) -> None:
            if response_id == "unlock":
                passphrase = entry.get_text()
                if crypto.verify_passphrase(check, passphrase):
                    crypto.set_active_passphrase(passphrase)
                    finish(True)
                else:
                    self._prompt_passphrase(check, error=True)
            elif response_id == "skip":
                finish(False)
            else:
                finish(None)

        dialog.connect("response", on_response)
        dialog.present()

    def _on_activate(self, app) -> None:
        """Handle application activation when launched without command-line arguments."""
        if not self._unlocked and self.settings_manager and self.settings_manager.get(
            "config_passphrase_check", ""
        ):
            self._after_unlock(lambda: self._on_activate(app))
            return
        # Skip if we already presented the window during command-line processing
        if getattr(self, "_window_already_presented", False):
            self._window_already_presented = False
            self._schedule_update_check_once()
            return

        if not self.get_windows():
            self.logger.info("No windows found on activation, creating a new one.")
            window = self.create_new_window(defer_ui=True)
            self._present_window_and_request_focus(window)
        else:
            self._present_window_and_request_focus(self.get_active_window())

        self._schedule_update_check_once()

    def _schedule_update_check_once(self) -> None:
        if self._update_check_started:
            return
        if not self._update_manager:
            return
        self._update_check_started = True

        def _task():
            try:
                enabled = True
                if self.settings_manager:
                    enabled = bool(
                        self.settings_manager.get("auto_update_check", True)
                    )
                result = self._update_manager.check_for_updates(
                    APP_VERSION, enabled=enabled
                )
            except Exception as e:
                self.logger.warning(f"Update check failed: {e}")
                result = {"checked": False, "reason": "exception"}
            GLib.idle_add(self._handle_update_check_result, result)

        threading.Thread(target=_task, daemon=True).start()

    def _handle_update_check_result(self, result: dict) -> bool:
        try:
            if not result or not result.get("update_available", False):
                return False

            local_version = result.get("local_version", APP_VERSION)
            remote_version = result.get("remote_version", "")
            remote_ref = result.get("remote_ref", "main")

            if self._update_manager and self._update_manager.has_prompted_today(
                remote_version
            ):
                return False

            self._show_update_available_dialog(local_version, remote_version, remote_ref)
            return False
        except Exception as e:
            self.logger.warning(f"Failed to handle update result: {e}")
            return False

    def _show_update_available_dialog(
        self, local_version: str, remote_version: str, remote_ref: str
    ) -> None:
        if self._update_manager:
            self._update_manager.mark_prompted_today(remote_version)
        parent = self.get_active_window() or (self.get_windows()[0] if self.get_windows() else None)
        dialog = Adw.MessageDialog(
            transient_for=parent,
            heading=_("Update Available"),
            body=_(
                "A new Zashterminal version is available.\n\nCurrent: {local}\nLatest: {remote}\n\nDo you want to update now?"
            ).format(local=local_version, remote=remote_version),
            close_response="later",
        )
        dialog.add_response("later", _("Later"))
        dialog.add_response("update", _("Update Now"))
        dialog.set_default_response("update")
        dialog.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)

        def on_response(dlg, response_id):
            try:
                if response_id == "update":
                    self._trigger_update_install(remote_ref, remote_version)
            finally:
                dlg.close()

        dialog.connect("response", on_response)
        dialog.present()

    def _trigger_update_install(self, remote_ref: str, remote_version: str) -> None:
        if not self._update_manager:
            return
        try:
            raw_command = self._update_manager.build_update_command(remote_ref)
            # Keep the whole update flow inside bash so shells like fish do not
            # try to interpret POSIX assignment syntax from the wrapper.
            bash_command = (
                f"{raw_command}; "
                "__ZASH_UPDATE_RC=$?; "
                'echo "__ZASH_UPDATE_RC:${__ZASH_UPDATE_RC}"; '
                'exit "${__ZASH_UPDATE_RC}"'
            )
            command = f"bash -lc {shlex.quote(bash_command)}"
            window = self.get_active_window()
            if not window:
                window = self.create_new_window()
                self._present_window_and_request_focus(window)

            terminal = window.create_execute_tab(
                command=command, working_directory=None, close_after=False
            )
            if terminal:
                self._update_finish_handled_terminals.discard(id(terminal))
                terminal.connect(
                    "child-exited", self._on_update_command_finished, remote_version
                )
                terminal.connect("eof", self._on_update_terminal_eof, remote_version)
            self._update_manager.mark_update_triggered(remote_version)
        except Exception as e:
            self.logger.error(f"Failed to start update installation: {e}")

    def _decode_exit_status(self, status: int) -> int:
        """Decode process status from VTE child-exited signal."""
        try:
            if os.WIFEXITED(status):
                return os.WEXITSTATUS(status)
            if os.WIFSIGNALED(status):
                # 128 + signal is a common shell convention.
                return 128 + os.WTERMSIG(status)
            return status
        except Exception:
            return status

    def _on_update_command_finished(
        self, terminal: Gtk.Widget, status: int, remote_version: str
    ) -> None:
        term_id = id(terminal)
        if term_id in self._update_finish_handled_terminals:
            return
        self._update_finish_handled_terminals.add(term_id)
        exit_code = self._decode_exit_status(status)
        if exit_code == 0:
            self._show_update_restart_dialog(remote_version)
            return

        self._show_error_dialog(
            _("Update Failed"),
            _(
                "The update command finished with an error (exit code: {code}). Please check the update tab output."
            ).format(code=exit_code),
        )

    def _extract_update_exit_code_from_terminal(self, terminal: Gtk.Widget) -> Optional[int]:
        try:
            if not hasattr(terminal, "get_row_count"):
                return None
            col_count = terminal.get_column_count()
            row_count = terminal.get_row_count()
            if col_count <= 0 or row_count <= 0:
                return None
            start_row = max(0, row_count - 120)
            result = terminal.get_text_range_format(
                0,
                start_row,
                0,
                row_count - 1,
                col_count - 1,
            )
            if not result or not result[0]:
                return None
            text = result[0]
            match = re.search(r"__ZASH_UPDATE_RC:(\d+)", text)
            if not match:
                return None
            return int(match.group(1))
        except Exception:
            return None

    def _on_update_terminal_eof(self, terminal: Gtk.Widget, remote_version: str) -> None:
        term_id = id(terminal)
        if term_id in self._update_finish_handled_terminals:
            return

        exit_code = self._extract_update_exit_code_from_terminal(terminal)
        if exit_code is None:
            self.logger.warning("Update terminal EOF received without detectable exit code marker.")
            return

        self._update_finish_handled_terminals.add(term_id)
        if exit_code == 0:
            self._show_update_restart_dialog(remote_version)
            return

        self._show_error_dialog(
            _("Update Failed"),
            _(
                "The update command finished with an error (exit code: {code}). Please check the update tab output."
            ).format(code=exit_code),
        )

    def _show_update_restart_dialog(self, remote_version: str) -> None:
        parent = self.get_active_window() or (self.get_windows()[0] if self.get_windows() else None)
        self._update_restart_cancelled = False
        dialog = Adw.MessageDialog(
            transient_for=parent,
            heading=_("Update Installed"),
            body=_(
                "Zashterminal was updated to version {version}.\n\n"
                "The application will restart automatically in a few seconds to apply the changes."
            ).format(version=remote_version),
            close_response="later",
        )
        dialog.add_response("later", _("Later"))
        dialog.add_response("restart", _("Restart Now"))
        dialog.set_default_response("restart")
        dialog.set_response_appearance("restart", Adw.ResponseAppearance.SUGGESTED)

        def on_response(dlg, response_id):
            try:
                if response_id == "later":
                    self._update_restart_cancelled = True
                elif response_id == "restart":
                    self._update_restart_cancelled = True
                    self._restart_application()
            finally:
                dlg.close()

        def _auto_restart():
            if getattr(self, "_update_restart_cancelled", False):
                return False
            self.logger.info(
                f"Auto-restarting after successful update to {remote_version}."
            )
            self._restart_application()
            return False

        dialog.connect("response", on_response)
        dialog.present()
        # Give the user a short window to cancel; then restart into the new binary.
        GLib.timeout_add_seconds(3, _auto_restart)

    def _restart_application(self) -> None:
        """Restart the app process and quit the current instance.

        A short delay before exec avoids racing the single-instance D-Bus name:
        the new process starts after this instance has begun shutting down.
        """
        try:
            launcher = shutil.which("zashterminal")
            if launcher:
                shell_cmd = f"sleep 0.8; exec {shlex.quote(launcher)}"
            else:
                shell_cmd = (
                    f"sleep 0.8; exec {shlex.quote(sys.executable)} -m zashterminal"
                )
            subprocess.Popen(
                ["/bin/sh", "-c", shell_cmd],
                start_new_session=True,
            )
            self.quit()
        except Exception as e:
            self.logger.error(f"Failed to restart application: {e}")
            self._show_error_dialog(
                _("Restart Failed"),
                _("Could not restart automatically. Please close and open Zashterminal again."),
            )

    def do_command_line(self, command_line):
        """Handle command line arguments for both initial and subsequent launches."""
        arguments = command_line.get_arguments()
        cwd_uri = None
        try:
            cwd_uri = command_line.get_cwd()
        except Exception as e:
            self.logger.debug(f"Could not read command line cwd: {e}")
        self.logger.info(f"Processing command line: {arguments}, cwd={cwd_uri}")

        if parse_launch_cli_args(arguments)["background"]:
            # Service start: no window (and no passphrase prompt until one is needed).
            self._background_requested = True
            self._update_resident_hold()
            GLib.idle_add(self._prewarm_for_first_window, priority=GLib.PRIORITY_LOW)
        else:

            def run() -> None:
                self._process_and_execute_args(arguments, cwd_uri)
                # Mark that we've already presented window to avoid duplicate present() in _on_activate
                self._window_already_presented = True
                self.activate()

            self._after_unlock(run)
        return 0  # NOSONAR: the exit status Gio expects; the work is deferred

    def _convert_file_uri_to_path(self, path: Optional[str]) -> Optional[str]:
        """Convert local file:// URIs from desktop launchers into filesystem paths."""
        if isinstance(path, bytes):
            path = path.decode("utf-8", errors="replace")
        if not path:
            return path
        if not path.startswith("file://"):
            return path

        try:
            parsed = urlparse(path)
            if parsed.scheme != "file":
                return path
            return unquote(parsed.path)
        except Exception as e:
            self.logger.debug(f"Could not convert file URI '{path}': {e}")
            return path

    def _normalize_working_directory_arg(
        self, path: Optional[str]
    ) -> Optional[str]:
        path = self._convert_file_uri_to_path(path)
        if path in _DESKTOP_WORKING_DIRECTORY_PLACEHOLDERS:
            return None
        return path

    def _process_and_execute_args(self, arguments: list, cwd_uri: Optional[str] = None):
        """Parse arguments and decide what action to take."""
        parsed = parse_launch_cli_args(
            arguments,
            cwd_uri=cwd_uri,
            normalize_cwd=self._normalize_working_directory_arg,
        )
        working_directory = parsed["working_directory"]
        execute_command = parsed["execute_command"]
        ssh_target = parsed["ssh_target"]
        close_after_execute = parsed["close_after_execute"]
        force_new_window = parsed["force_new_window"]

        behavior = self.settings_manager.get("new_instance_behavior", "new_tab")

        windows = self.get_windows()
        target_window = windows[0] if windows else None

        # Check if there are explicit commands to run - these should always create tabs/windows
        has_explicit_command = ssh_target or execute_command or working_directory

        if force_new_window or behavior == "new_window" or not target_window:
            self.logger.info("Creating a new window for command line arguments.")
            window = self.create_new_window(
                initial_working_directory=working_directory,
                initial_execute_command=execute_command,
                close_after_execute=close_after_execute,
                initial_ssh_target=ssh_target,
                # The very first window is shown at once; its UI follows.
                defer_ui=not windows,
            )
            self._present_window_and_request_focus(window)
        elif behavior == "focus_existing" and not has_explicit_command:
            # Only focus existing window without creating new tabs
            self.logger.info("Focusing existing window without creating new tab.")
            self._present_window_and_request_focus(target_window)
        else:
            # Default: new_tab behavior or explicit command with focus_existing
            self.logger.info("Reusing existing window for a new tab.")
            self._present_window_and_request_focus(target_window)
            # The window may still be assembling its interface (start-up).
            def open_tab() -> None:
                if ssh_target:
                    target_window.create_ssh_tab(ssh_target)
                elif execute_command:
                    target_window.create_execute_tab(
                        execute_command, working_directory, close_after_execute
                    )
                else:
                    target_window.create_local_tab(working_directory)

            when_ready = getattr(target_window, "when_ready", None)
            if when_ready is not None:
                when_ready(open_tab)
            else:
                open_tab()

    def _present_window_and_request_focus(self, window: Gtk.Window):
        """Present the window and use a modal dialog hack to request focus if needed.

        The hack is deferred to run at low priority, allowing the main window
        to render and become interactive first. This improves perceived startup time.
        """
        window.present()

        def check_and_apply_hack():
            if not window.is_active():
                self.logger.info(
                    "Window not active after present(), applying modal window hack."
                )
                hack_window = Gtk.Window(transient_for=window, modal=True)

                hack_window.set_default_size(1, 1)
                hack_window.set_decorated(False)

                hack_window.present()
                GLib.idle_add(hack_window.destroy)

            return GLib.SOURCE_REMOVE

        # Run at low priority so it doesn't block the initial render
        GLib.idle_add(check_and_apply_hack, priority=GLib.PRIORITY_LOW)

    def _on_command_line(self, app, command_line):
        return self.do_command_line(command_line)

    def _on_quit_action(self, _action, _param) -> None:
        """Handle quit action with SSH session confirmation."""
        try:
            if self._has_active_ssh_sessions():
                self._show_ssh_close_confirmation()
            else:
                self.logger.info("Quit action triggered - no SSH sessions")
                self.quit()
        except Exception as e:
            self.logger.error(f"Quit action failed: {e}")
            self.quit()

    def _on_preferences_action(self, _action, _param) -> None:
        """Handle preferences action."""
        try:
            window = self.get_active_window()
            if not window:
                self._on_activate(self)
                window = self.get_active_window()
            if not window.get_visible():
                window.present()
            if window and hasattr(window, "activate_action"):
                window.activate_action("preferences", None)
        except Exception as e:
            self.logger.error(f"Failed to open preferences: {e}")
            self._show_error_dialog(
                _("Preferences Error"), _("Failed to open preferences: {}").format(e)
            )

    def _on_about_action(self, _action, _param) -> None:
        """Handle about action."""
        try:
            active_window = self.get_active_window()
            about_dialog = Adw.AboutWindow(
                transient_for=active_window,
                modal=True,
                application_name=APP_TITLE,
                application_icon="zashterminal",
                developer_name=DEVELOPER_NAME,
                version=APP_VERSION,
                developers=DEVELOPER_TEAM,
                copyright=COPYRIGHT,
                license_type=Gtk.License.GPL_3_0,
                issue_url=ISSUE_URL,
                comments=_(
                    "Terminal emulator for local and remote workflows on Linux."
                ),
            )

            # Keep About clean and professional with only essential metadata/actions.
            if hasattr(about_dialog, "set_website"):
                about_dialog.set_website(WEBSITE)
            if hasattr(about_dialog, "set_support_url"):
                about_dialog.set_support_url(ISSUE_URL)
            if hasattr(about_dialog, "add_link"):
                about_dialog.add_link(_("Source Code"), WEBSITE)
                about_dialog.add_link(_("Report an Issue"), ISSUE_URL)

            if self.settings_manager and self.settings_manager.get("debug_mode", False):
                gtk_version = (
                    f"{Gtk.get_major_version()}."
                    f"{Gtk.get_minor_version()}."
                    f"{Gtk.get_micro_version()}"
                )
                adw_version = (
                    f"{Adw.get_major_version()}."
                    f"{Adw.get_minor_version()}."
                    f"{Adw.get_micro_version()}"
                )
                debug_info = (
                    f"App ID: {APP_ID}\n"
                    f"Version: {APP_VERSION}\n"
                    f"Platform: Linux\n"
                    f"Architecture: {self.platform_info.architecture}\n"
                    f"Shell: {os.environ.get('SHELL', 'N/A')}\n"
                    f"GTK: {gtk_version}\n"
                    f"libadwaita: {adw_version}\n"
                    f"Sessions file: {SESSIONS_FILE}\n"
                    f"Settings file: {SETTINGS_FILE}\n"
                    f"Layouts dir: {LAYOUT_DIR}"
                )
                about_dialog.set_debug_info(debug_info)

            about_dialog.present()
        except Exception as e:
            self.logger.error(f"Failed to show about dialog: {e}")

    def _on_backup_now_action(self, _action, _param) -> None:
        """Handles the manual backup creation flow."""
        from datetime import datetime
        file_dialog = Gtk.FileDialog(title=_("Save Backup As..."), modal=True)
        timestamp = datetime.now().strftime("%Y-%m-%d")
        file_dialog.set_initial_name(f"zashterminal-backup-{timestamp}.7z")
        file_dialog.save(self.get_active_window(), None, self._on_backup_file_selected)

    def _on_backup_file_selected(self, dialog, result):
        """Callback after user selects a location to save the backup."""
        try:
            gio_file = dialog.save_finish(result)
            if gio_file:
                self._prompt_for_backup_password(gio_file.get_path())
        except GLib.Error as e:
            if not e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                self._show_error_dialog(_("Backup Error"), e.message)

    def _prompt_for_backup_password(self, target_path: str):
        """Shows a dialog to get and confirm a password for the backup."""
        dialog = Adw.MessageDialog(
            transient_for=self.get_active_window(),
            heading=_("Set Backup Password"),
            body=_("Please enter a password to encrypt the backup file."),
            close_response="cancel",
        )
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        pass_entry = Gtk.PasswordEntry(
            placeholder_text=_("Password"), show_peek_icon=True
        )
        confirm_entry = Gtk.PasswordEntry(
            placeholder_text=_("Confirm Password"), show_peek_icon=True
        )
        content.append(pass_entry)
        content.append(confirm_entry)
        dialog.set_extra_child(content)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("backup", _("Create Backup"))
        dialog.set_default_response("backup")
        dialog.set_response_appearance("backup", Adw.ResponseAppearance.SUGGESTED)

        def on_response(d, response_id):
            if response_id == "backup":
                pwd1 = pass_entry.get_text()
                pwd2 = confirm_entry.get_text()
                if not pwd1:
                    self._show_error_dialog(
                        _("Password Error"), _("Password cannot be empty."), parent=d
                    )
                    return
                if pwd1 != pwd2:
                    self._show_error_dialog(
                        _("Password Error"), _("Passwords do not match."), parent=d
                    )
                    return

                d.close()
                self._execute_backup(target_path, pwd1)
            else:
                d.close()

        dialog.connect("response", on_response)
        dialog.present()

    def _execute_backup(self, target_path: str, password: str):
        """Executes the backup process in a separate thread."""
        active_window = self.get_active_window()
        if not active_window:
            return

        toast = Adw.Toast(title=_("Creating backup..."), timeout=0)
        active_window.toast_overlay.add_toast(toast)

        def backup_thread():
            try:
                source_files = [
                    Path(SESSIONS_FILE),
                    Path(SETTINGS_FILE),
                ]
                layouts_dir = Path(LAYOUT_DIR)
                self.backup_manager.create_encrypted_backup(
                    target_path,
                    password,
                    active_window.session_store,
                    source_files,
                    layouts_dir,
                )
                GLib.idle_add(
                    self._show_info_dialog,
                    _("Backup Complete"),
                    _("Backup saved successfully to:\n{}").format(target_path),
                )
            except Exception as e:
                self.logger.error(f"Manual backup failed: {e}")
                GLib.idle_add(
                    self._show_error_dialog,
                    _("Backup Failed"),
                    _("Could not create backup: {}").format(e),
                )
            finally:
                GLib.idle_add(toast.dismiss)

        threading.Thread(target=backup_thread, daemon=True).start()

    def _on_restore_backup_action(self, _action, _param) -> None:
        """Handles the restore backup flow."""
        dialog = Adw.MessageDialog(
            transient_for=self.get_active_window(),
            heading=_("Restore from Backup?"),
            body=_(
                "Restoring from a backup will overwrite all your current sessions, settings, and layouts. This action cannot be undone.\n\n<b>The application will need to be restarted after restoring.</b>"
            ),
            body_use_markup=True,
            close_response="cancel",
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("restore", _("Choose File and Restore"))
        dialog.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_restore_confirmation)
        dialog.present()

    def _on_restore_confirmation(self, dialog, response_id):
        dialog.close()
        if response_id == "restore":
            file_dialog = Gtk.FileDialog(title=_("Select Backup File"), modal=True)
            file_filter = Gtk.FileFilter()
            file_filter.add_pattern("*.7z")
            file_filter.set_name(_("Backup Files"))
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(file_filter)
            file_dialog.set_filters(filters)
            file_dialog.open(
                self.get_active_window(), None, self._on_restore_file_selected
            )

    def _on_restore_file_selected(self, dialog, result):
        """Callback after user selects a backup file to restore."""
        try:
            gio_file = dialog.open_finish(result)
            if gio_file:
                self._prompt_for_restore_password(gio_file.get_path())
        except GLib.Error as e:
            if not e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                self._show_error_dialog(_("Restore Error"), e.message)

    def _prompt_for_restore_password(self, source_path: str):
        """Shows a dialog to get the password for the backup file."""
        dialog = Adw.MessageDialog(
            transient_for=self.get_active_window(),
            heading=_("Enter Backup Password"),
            body=_("Please enter the password for the selected backup file."),
            close_response="cancel",
        )
        pass_entry = Gtk.PasswordEntry(
            placeholder_text=_("Password"), show_peek_icon=True
        )
        dialog.set_extra_child(pass_entry)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("restore", _("Restore"))
        dialog.set_default_response("restore")
        dialog.set_response_appearance("restore", Adw.ResponseAppearance.SUGGESTED)

        def on_response(d, response_id):
            if response_id == "restore":
                password = pass_entry.get_text()
                if password:
                    self._execute_restore(source_path, password)
            d.close()

        dialog.connect("response", on_response)
        dialog.present()

    def _execute_restore(self, source_path: str, password: str):
        """Executes the restore process in a separate thread."""
        active_window = self.get_active_window()
        toast = Adw.Toast(title=_("Restoring from backup..."), timeout=0)
        active_window.toast_overlay.add_toast(toast)

        def restore_thread():
            try:
                self.backup_manager.restore_from_encrypted_backup(
                    source_path, password, self.platform_info.config_dir
                )
                GLib.idle_add(self._show_restore_success_dialog)
            except Exception as e:
                self.logger.error(f"Restore failed: {e}")
                GLib.idle_add(
                    self._show_error_dialog,
                    _("Restore Failed"),
                    _("Could not restore from backup: {}").format(e),
                )
            finally:
                GLib.idle_add(toast.dismiss)

        threading.Thread(target=restore_thread, daemon=True).start()

    def _show_restore_success_dialog(self):
        dialog = Adw.MessageDialog(
            transient_for=self.get_active_window(),
            heading=_("Restore Complete"),
            body=_(
                "Data has been restored successfully. Please restart Zashterminal for the changes to take effect."
            ),
            close_response="ok",
        )
        dialog.add_response("ok", _("OK"))
        dialog.present()
        return False

    def _has_active_ssh_sessions(self) -> bool:
        """Check if there are active SSH sessions across all windows."""
        try:
            for window in self.get_windows():
                if (
                    hasattr(window, "get_terminal_manager")
                    and (tm := window.get_terminal_manager())
                    and hasattr(tm, "has_active_ssh_sessions")
                ):
                    if tm.has_active_ssh_sessions():
                        return True
            return False
        except Exception as e:
            self.logger.error(f"Failed to check SSH sessions: {e}")
            return False

    def _show_ssh_close_confirmation(self) -> None:
        """Show confirmation dialog for active SSH sessions."""
        try:
            active_window = self.get_active_window()
            if not active_window:
                self.quit()
                return
            dialog = Adw.MessageDialog(
                transient_for=active_window,
                title=_("Close Application"),
                body=_(
                    "There are active SSH connections. Closing will disconnect all sessions.\n\nAre you sure you want to close the application?"
                ),
            )
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("close", _("Close All"))
            dialog.set_response_appearance("close", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_default_response("cancel")

            def on_response(dlg, response_id):
                try:
                    if response_id == "close":
                        self.logger.info("User confirmed quit with active SSH sessions")
                        self.quit()
                    dlg.close()
                except Exception as e:
                    self.logger.error(f"SSH close confirmation response failed: {e}")
                    dlg.close()

            dialog.connect("response", on_response)
            dialog.present()
        except Exception as e:
            self.logger.error(f"SSH close confirmation dialog failed: {e}")
            self.quit()

    def _on_shutdown(self, app) -> None:
        """Handle application shutdown."""
        self.logger.info("Application shutdown initiated")
        # Lazy import - only needed at shutdown
        from .terminal.spawner import cleanup_spawner
        from .core.tasks import AsyncTaskManager

        cleanup_spawner()

        # Shutdown global task manager to terminate all background threads
        try:
            AsyncTaskManager.get().shutdown(wait=False)
        except Exception as e:
            self.logger.error(f"Error shutting down AsyncTaskManager: {e}")

        self._shutdown_gracefully()

    def _shutdown_gracefully(self) -> None:
        """Perform a graceful shutdown."""
        if self._shutting_down:
            return
        self._shutting_down = True
        self.logger.info("Performing graceful shutdown")
        try:
            if self._main_window:
                self._main_window.destroy()
                self._main_window = None
            if self.settings_manager:
                self.settings_manager.save_settings()
            log_app_shutdown()
            self.logger.info("Graceful shutdown completed")
        except Exception as e:
            self.logger.error(f"Error during graceful shutdown: {e}")

    def _cleanup_on_exit(self) -> None:
        """Cleanup function called on exit."""
        if not self._shutting_down:
            self.logger.info("Emergency cleanup on exit")
            self._shutdown_gracefully()

    def _show_startup_error(self, error_message: str) -> None:
        """Show startup error dialog."""
        try:
            dialog = Adw.MessageDialog(
                transient_for=self.get_active_window(),
                heading=_("Startup Error"),
                body=_("Application failed to start: {}").format(error_message),
            )
            dialog.add_response("ok", "OK")
            dialog.present()
        except Exception:
            print(f"STARTUP ERROR: {error_message}")

    def _show_error_dialog(self, title: str, message: str, parent=None) -> None:
        """Show error dialog to user."""
        try:
            if parent is None:
                parent = self.get_active_window()
            dialog = Adw.MessageDialog(transient_for=parent, title=title, body=message)
            dialog.add_response("ok", "OK")
            dialog.present()
        except Exception as e:
            self.logger.error(f"Failed to show error dialog: {e}")

    def _show_info_dialog(self, title: str, message: str) -> None:
        """Show info dialog to user."""
        try:
            parent = self.get_active_window()
            dialog = Adw.MessageDialog(transient_for=parent, title=title, body=message)
            dialog.add_response("ok", "OK")
            dialog.present()
        except Exception as e:
            self.logger.error(f"Failed to show info dialog: {e}")

    def get_settings_manager(self) -> Optional[SettingsManager]:
        return self.settings_manager

    def do_window_added(self, window) -> None:
        """Handle window being added to application."""
        Adw.Application.do_window_added(self, window)
        if hasattr(window, "is_main_window") and window.is_main_window:
            self._main_window = window

    def do_window_removed(self, window) -> None:
        """Handle window being removed from application."""
        Adw.Application.do_window_removed(self, window)
        if window == self._main_window:
            self._main_window = None

    def create_new_window(self, **kwargs) -> "ZashTerminalWindow":
        """Create a new main window, passing through any initial arguments."""
        try:
            from .window import ZashTerminalWindow

            init_args = {
                "initial_working_directory": kwargs.get("initial_working_directory"),
                "initial_execute_command": kwargs.get("initial_execute_command"),
                "close_after_execute": kwargs.get("close_after_execute", False),
                "initial_ssh_target": kwargs.get("initial_ssh_target"),
                "_is_for_detached_tab": kwargs.get("_is_for_detached_tab", False),
                "_triggered_by_command_line": kwargs.get(
                    "_triggered_by_command_line", False
                ),
                "detached_terminals_data": kwargs.get("detached_terminals_data"),
                "detached_file_manager": kwargs.get("detached_file_manager"),
                "defer_ui": kwargs.get("defer_ui", False),
            }
            window = ZashTerminalWindow(
                application=self, settings_manager=self.settings_manager, **init_args
            )
            self.add_window(window)
            self.logger.info(f"New window created with args: {init_args}")
            return window
        except Exception as e:
            self.logger.error(f"Failed to create new window: {e}")
            raise
