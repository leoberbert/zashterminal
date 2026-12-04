# zashterminal/ui/actions.py

import os
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional, Union
from urllib.parse import unquote, urlparse

import gi

gi.require_version("Vte", "3.91")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Vte

from ..sessions.models import LayoutItem, SessionFolder, SessionItem
from ..utils.logger import get_logger, log_session_event
from ..utils.translation_utils import _

if TYPE_CHECKING:
    from ..window import ZashTerminalWindow


class WindowActions:
    """
    Handles all Gio.SimpleAction activations for the main window.
    This class isolates the action logic from the window's UI construction,
    component management, and other responsibilities.
    """

    def __init__(self, window: "ZashTerminalWindow"):
        self.window = window
        self.logger = get_logger("zashterminal.ui.actions")

    def setup_actions(self):
        """Creates and registers all window-level actions."""
        actions_map = {
            "new-local-tab": self.new_local_tab,
            "close-tab": self.close_tab,
            "copy": self.copy,
            "paste": self.paste,
            "select-all": self.select_all,
            "clear-session": self.clear_session,
            "ai-assistant": self.ai_assistant,
            "configure-ai": self.configure_ai,
            "highlight-settings": self.highlight_settings,
            "ask-ai-selection": self.ask_ai_selection,
            "split-horizontal": self.split_horizontal,
            "split-vertical": self.split_vertical,
            "close-pane": self.close_pane,
            "focus-pane-up": self.focus_pane_up,
            "focus-pane-down": self.focus_pane_down,
            "focus-pane-left": self.focus_pane_left,
            "focus-pane-right": self.focus_pane_right,
            "open-url": self.open_url,
            "copy-url": self.copy_url,
            "zoom-in": self.zoom_in,
            "zoom-out": self.zoom_out,
            "zoom-reset": self.zoom_reset,
            "connect-sftp": self.connect_sftp,
            "edit-session": self.edit_session,
            "duplicate-session": self.duplicate_session,
            "rename-session": self.rename_session,
            "move-session-to-folder": self.move_session_to_folder,
            "delete-session": self.delete_selected_items,
            "edit-folder": self.edit_folder,
            "rename-folder": self.rename_folder,
            "add-session-to-folder": self.add_session_to_folder,
            "delete-folder": self.delete_selected_items,
            "cut-item": self.cut_item,
            "copy-item": self.copy_item,
            "paste-item": self.paste_item,
            "paste-item-root": self.paste_item_root,
            "add-session-root": self.add_session_root,
            "add-folder-root": self.add_folder_root,
            "toggle-sidebar": self.toggle_sidebar_action,
            "toggle-rail": self.toggle_rail_action,
            "toggle-file-manager": self.toggle_file_manager,
            "toggle-search": self.toggle_search,
            "toggle-broadcast": self.toggle_broadcast,
            "reconnect-all": self.reconnect_all,
            "change-passphrase": self.change_passphrase,
            "show-command-manager": self.show_command_manager,
            "run-script": self.run_script,
            "ssh-key-tools": self.ssh_key_tools,
            "stop-script": self.stop_script,
            "import-securecrt-sessions": self.import_securecrt_sessions,
            "import-putty-sessions": self.import_putty_sessions,
            "import-multiputty-sessions": self.import_multiputty_sessions,
            "import-mremoteng-sessions": self.import_mremoteng_sessions,
            "toggle-tftp-server": self.toggle_tftp_server,
            "preferences": self.preferences,
            "shortcuts": self.shortcuts,
            "new-window": self.new_window,
            "save-layout": self.save_layout,
            "command-palette": self.command_palette,
        }
        for name, callback in actions_map.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            if name == "stop-script":
                action.set_enabled(False)  # only while a script is running
            self.window.add_action(action)

        restore_action = Gio.SimpleAction.new(
            "restore_layout", GLib.VariantType.new("s")
        )
        restore_action.connect("activate", self.restore_layout)
        self.window.add_action(restore_action)

        delete_action = Gio.SimpleAction.new("delete_layout", GLib.VariantType.new("s"))
        delete_action.connect("activate", self.delete_layout)
        self.window.add_action(delete_action)

        move_layout_action = Gio.SimpleAction.new(
            "move-layout-to-folder", GLib.VariantType.new("s")
        )
        move_layout_action.connect("activate", self.move_layout_to_folder)
        self.window.add_action(move_layout_action)

    def _close_sidebar_popover_if_active(self):
        """Helper to close the sidebar popover if it's active."""
        if hasattr(self.window, "sidebar_manager"):
            self.window.sidebar_manager._close_popover_if_active()

    def _hide_tooltip(self):
        """Helper to hide any visible tooltip before showing a dialog."""
        if hasattr(self.window, "ui_builder") and hasattr(
            self.window.ui_builder, "tooltip_helper"
        ):
            self.window.ui_builder.tooltip_helper.hide()

    # --- Tab and Pane Actions ---

    def new_local_tab(self, *_args):
        # MODIFIED: Get current working directory from the active local terminal
        working_dir = None
        active_terminal = self.window.tab_manager.get_selected_terminal()
        if active_terminal:
            terminal_id = getattr(active_terminal, "terminal_id", None)
            if terminal_id:
                info = self.window.terminal_manager.registry.get_terminal_info(
                    terminal_id
                )
                # Only use the CWD if the active terminal is a local one
                if info and info.get("type") == "local":
                    uri = active_terminal.get_current_directory_uri()
                    if uri:
                        parsed_uri = urlparse(uri)
                        if parsed_uri.scheme == "file":
                            working_dir = unquote(parsed_uri.path)
                            self.logger.info(
                                f"New local tab will open in directory: {working_dir}"
                            )

        self.window.tab_manager.create_local_tab(working_directory=working_dir)

    def close_tab(self, *_args):
        if self.window.tab_manager.active_tab:
            self.window.tab_manager._on_tab_close_button_clicked(
                None, self.window.tab_manager.active_tab
            )

    def split_horizontal(self, *_args):
        if terminal := self.window.tab_manager.get_selected_terminal():
            self.window.tab_manager.split_horizontal(terminal)

    def split_vertical(self, *_args):
        if terminal := self.window.tab_manager.get_selected_terminal():
            self.window.tab_manager.split_vertical(terminal)

    def close_pane(self, *_args):
        if terminal := self.window.tab_manager.get_selected_terminal():
            self.window.tab_manager.close_pane(terminal)

    def focus_pane_up(self, *_args):
        self.window.tab_manager.navigate_pane("up")

    def focus_pane_down(self, *_args):
        self.window.tab_manager.navigate_pane("down")

    def focus_pane_left(self, *_args):
        self.window.tab_manager.navigate_pane("left")

    def focus_pane_right(self, *_args):
        self.window.tab_manager.navigate_pane("right")

    # --- Terminal Actions ---

    def copy(self, *_args):
        self.window.tab_manager.copy_from_current_terminal()

    def paste(self, *_args):
        self.window.tab_manager.paste_to_current_terminal()

    def select_all(self, *_args):
        self.window.tab_manager.select_all_in_current_terminal()

    def clear_session(self, *_args):
        if self.window.tab_manager.clear_current_terminal():
            self.window.toast_overlay.add_toast(
                Adw.Toast(title=_("Terminal session cleared."))
            )
        else:
            self.window.toast_overlay.add_toast(
                Adw.Toast(title=_("No active terminal to clear."))
            )

    def ai_assistant(self, *_args):
        self.window._on_ai_assistant_requested()

    def configure_ai(self, *_args):
        """Open the AI Assistant configuration dialog."""
        self._hide_tooltip()
        from .dialogs.ai_config_dialog import AIConfigDialog

        dialog = AIConfigDialog(self.window, self.window.settings_manager)
        dialog.connect("setting-changed", self._on_ai_setting_changed)
        dialog.present()

    def _on_ai_setting_changed(self, dialog, key, value):
        """Handle AI setting changes from the config dialog."""
        if key == "ai_assistant_enabled":
            # Update button visibility
            self.window.ui_builder.update_ai_button_visibility()

    def highlight_settings(self, *_args):
        """Open the Highlight Colors settings dialog."""
        self._hide_tooltip()
        from .dialogs.highlight_dialog import HighlightDialog

        dialog = HighlightDialog(self.window)
        dialog.present()

    def ask_ai_selection(self, *_args):
        """Ask AI about the selected text in the terminal."""
        terminal = self.window.tab_manager.get_selected_terminal()
        if not terminal:
            return

        selected_text = None

        # Null-safe: Check if selection exists first
        has_selection = (
            terminal.get_has_selection()
            if hasattr(terminal, "get_has_selection")
            else False
        )

        if has_selection:
            try:
                # Import Vte to access Format enum
                import gi

                gi.require_version("Vte", "3.91")
                from gi.repository import Vte

                # Use VTE4's get_text_selected with Format.TEXT parameter
                if hasattr(terminal, "get_text_selected"):
                    selected_text = terminal.get_text_selected(Vte.Format.TEXT)
            except Exception as e:
                self.logger.debug(f"Error getting selected text: {e}")

        # Open AI panel
        self.window.ui_builder.show_ai_panel()

        # If we have selected text, set it as initial text
        if (
            selected_text
            and selected_text.strip()
            and self.window.ui_builder.ai_chat_panel
        ):
            # Format the text with a helpful prompt prefix
            initial_text = _(
                "Explain this code or command:\n\n```\n{text}\n```"
            ).format(text=selected_text.strip())
            self.window.ui_builder.ai_chat_panel.set_initial_text(initial_text)

    def open_url(self, *_args):
        if terminal := self.window.tab_manager.get_selected_terminal():
            if hasattr(terminal, "_context_menu_url"):
                url = terminal._context_menu_url
                success = self.window.terminal_manager._open_hyperlink(url)
                if success:
                    self.logger.info(f"URL opened from context menu: {url}")
                delattr(terminal, "_context_menu_url")

    def copy_url(self, *_args):
        if terminal := self.window.tab_manager.get_selected_terminal():
            if hasattr(terminal, "_context_menu_url"):
                url = terminal._context_menu_url
                Gdk.Display.get_default().get_clipboard().set(url)
                delattr(terminal, "_context_menu_url")

    def zoom_in(self, *_args):
        if terminal := self.window.tab_manager.get_selected_terminal():
            terminal.set_font_scale(terminal.get_font_scale() * 1.1)
            self.window._refresh_status_bar()

    def zoom_out(self, *_args):
        if terminal := self.window.tab_manager.get_selected_terminal():
            terminal.set_font_scale(terminal.get_font_scale() / 1.1)
            self.window._refresh_status_bar()

    def zoom_reset(self, *_args):
        if terminal := self.window.tab_manager.get_selected_terminal():
            terminal.set_font_scale(1.0)
            self.window._refresh_status_bar()

    # --- Session Tree Actions ---

    def connect_sftp(self, *_args):
        self._close_sidebar_popover_if_active()
        selected_item = self.window.session_tree.get_selected_item()
        if isinstance(selected_item, SessionItem) and selected_item.is_ssh():
            self.window.tab_manager.create_sftp_tab(selected_item)
        else:
            self.window.toast_overlay.add_toast(
                Adw.Toast(title=_("Please select an SSH session to connect with SFTP."))
            )

    def edit_session(self, *_args):
        self._close_sidebar_popover_if_active()
        if isinstance(
            item := self.window.session_tree.get_selected_item(), SessionItem
        ):
            found, position = self.window.session_store.find(item)
            if found:
                self._show_session_edit_dialog(item, position)

    def duplicate_session(self, *_args):
        self._close_sidebar_popover_if_active()
        if isinstance(
            item := self.window.session_tree.get_selected_item(), SessionItem
        ):
            self.window.session_operations.duplicate_session(item)
            # Tree refresh is handled automatically via AppSignals

    def rename_session(self, *_args):
        self._close_sidebar_popover_if_active()
        if isinstance(
            item := self.window.session_tree.get_selected_item(), SessionItem
        ):
            self._show_rename_dialog(item, True)

    def move_session_to_folder(self, *_args):
        self._close_sidebar_popover_if_active()
        if isinstance(
            item := self.window.session_tree.get_selected_item(), SessionItem
        ):
            from .dialogs import MoveSessionDialog
            MoveSessionDialog(
                self.window,
                item,
                self.window.folder_store,
                self.window.session_operations,
            ).present()

    def delete_selected_items(self, *_args):
        self._close_sidebar_popover_if_active()
        if items := self.window.session_tree.get_selected_items():
            self._show_delete_confirmation(items)

    def edit_folder(self, *_args):
        self._close_sidebar_popover_if_active()
        if isinstance(
            item := self.window.session_tree.get_selected_item(), SessionFolder
        ):
            found, position = self.window.folder_store.find(item)
            if found:
                self._show_folder_edit_dialog(item, position)

    def rename_folder(self, *_args):
        self._close_sidebar_popover_if_active()
        if isinstance(
            item := self.window.session_tree.get_selected_item(), SessionFolder
        ):
            self._show_rename_dialog(item, False)

    def add_session_to_folder(self, *_args):
        self._close_sidebar_popover_if_active()
        if isinstance(
            item := self.window.session_tree.get_selected_item(), SessionFolder
        ):
            self._show_session_edit_dialog(
                SessionItem(name=_("New Session"), folder_path=item.path), -1
            )

    def cut_item(self, *_args):
        self.window.session_tree._cut_selected_item()

    def copy_item(self, *_args):
        self.window.session_tree._copy_selected_item()

    def paste_item(self, *_args):
        target_path = ""
        if item := self.window.session_tree.get_selected_item():
            target_path = (
                item.path if isinstance(item, SessionFolder) else item.folder_path
            )
        self.window.session_tree._paste_item(target_path)

    def paste_item_root(self, *_args):
        self.window.session_tree._paste_item("")

    def add_session_root(self, *_args):
        self._close_sidebar_popover_if_active()
        self._show_session_edit_dialog(SessionItem(name=_("New Session")), -1)

    def add_folder_root(self, *_args):
        self._close_sidebar_popover_if_active()
        self._show_folder_edit_dialog(SessionFolder(name=_("New Folder")), None)

    # --- Window and Application Actions ---

    def toggle_sidebar_action(self, *_args):
        self.window.toggle_sidebar_button.set_active(
            not self.window.toggle_sidebar_button.get_active()
        )

    def toggle_rail_action(self, *_args):
        """Show or hide the activity rail (the header "Side Bar" button)."""
        button = self.window.ui_builder.rail_toggle_button
        button.set_active(not button.get_active())

    def toggle_file_manager(self, *_args):
        self.window.file_manager_button.set_active(
            not self.window.file_manager_button.get_active()
        )

    def toggle_search(self, *_args):
        self.window.search_button.set_active(
            not self.window.search_button.get_active()
        )

    def reconnect_all(self, *_args):
        """Reconnect every SSH tab whose connection dropped or failed."""
        count = self.window.tab_manager.reconnect_all_disconnected()
        message = (
            _("Reconnecting {count} session(s)…").format(count=count)
            if count
            else _("No disconnected sessions to reconnect.")
        )
        self.window.toast_overlay.add_toast(Adw.Toast(title=message))

    def change_passphrase(self, *_args):
        """Set, change or remove the configuration passphrase."""
        from .dialogs.passphrase_dialog import PassphraseDialog

        PassphraseDialog(self.window).present()

    def toggle_broadcast(self, *_args):
        self.window.broadcast_button.set_active(
            not self.window.broadcast_button.get_active()
        )

    def command_palette(self, *_args):
        self._hide_tooltip()
        from .dialogs.command_palette_dialog import CommandPalette

        CommandPalette(self.window).present(self.window)

    def ssh_key_tools(self, *_args):
        """Open the SSH key tools (inspect, create, agent, certificate)."""
        self._hide_tooltip()
        from .dialogs.ssh_key_tools_dialog import SshKeyToolsDialog

        SshKeyToolsDialog(self.window).present()

    def run_script(self, *_args):
        """Pick a script file and run it in the current terminal."""
        self._hide_tooltip()
        terminal = self.window.tab_manager.get_selected_terminal()
        if terminal is None:
            self._toast(_("No active terminal to run a script in."))
            return
        if getattr(terminal, "_script_runner", None):
            self._toast(_("A script is already running in this terminal."))
            return
        dialog = Gtk.FileDialog(title=_("Run Script"), modal=True)
        dialog.set_filters(self._script_filters())
        dialog.open(self.window, None, self._on_script_chosen, terminal)

    @staticmethod
    def _script_filters() -> Gio.ListStore:
        """Only supported script types are offered (the first filter is the default)."""
        from ..terminal.script_files import INTERPRETERS, SUPPORTED_SUFFIXES, ZASH_SUFFIX

        def make(name: str, suffixes) -> Gtk.FileFilter:
            file_filter = Gtk.FileFilter(name=name)
            for suffix in suffixes:
                file_filter.add_suffix(suffix.lstrip("."))  # case-insensitive
            return file_filter

        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(make(_("Supported Scripts"), SUPPORTED_SUFFIXES))
        filters.append(make("Zash Script (*.zs)", [ZASH_SUFFIX]))
        labels = {".sh": "Shell Script (*.sh)", ".py": "Python Script (*.py)", ".pl": "Perl Script (*.pl)"}
        for suffix in INTERPRETERS:
            filters.append(make(labels[suffix], [suffix]))
        return filters

    def _on_script_chosen(self, dialog, result, terminal) -> None:
        try:
            path = dialog.open_finish(result).get_path()
        except GLib.Error:
            return  # cancelled
        from ..terminal.script_files import interpreter_for

        if interpreter_for(path):
            self._run_interpreted(terminal, path)
            return
        try:
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
        except (OSError, UnicodeDecodeError) as exc:
            self._toast(_("Cannot read script: {error}").format(error=exc))
            return
        self.start_script(terminal, source, os.path.basename(path))

    def _run_interpreted(self, terminal, path: str) -> None:
        """Run a .sh/.py/.pl file: locally in a local tab, on the server in an SSH tab."""
        import shutil

        from ..terminal.script_files import command_line_for, interpreter_for

        name = os.path.basename(path)
        program = interpreter_for(path)
        info = self.window.tab_manager.terminal_manager.registry.get_terminal_info(
            getattr(terminal, "terminal_id", None)
        )
        identifier = info.get("identifier") if info else None
        kind = info.get("type") if info else None
        is_device = isinstance(identifier, SessionItem) and identifier.is_device()
        if not os.path.isfile(path):
            self._toast(_("Cannot read script: {error}").format(error=path))
            return
        if kind == "ssh" and isinstance(identifier, SessionItem) and identifier.is_ssh():
            self._run_on_server(terminal, identifier, path, program)
            return
        if kind != "local" or is_device:
            self._toast(
                _(
                    "Shell, Python and Perl scripts run in local and SSH tabs, not in Telnet, serial or SFTP tabs."
                ),
                timeout=6,
            )
            return
        if not shutil.which(program):
            self._toast(_("{program} was not found.").format(program=program))
            return
        self._type_quietly(terminal, command_line_for(path))

    @staticmethod
    def _type_quietly(terminal, command: str) -> None:
        """Run ``command`` in the tab's shell; its echoed line erases itself."""
        from ..terminal.script_files import quiet_command

        col, _row = terminal.get_cursor_position()
        line = quiet_command(command, col, terminal.get_column_count())
        terminal.feed_child((line + "\r").encode("utf-8"))
        terminal.grab_focus()

    def _run_on_server(self, terminal, session, path: str, program: str) -> None:
        """scp the file to the server over the tab's connection, run it there, delete it."""
        import subprocess
        import threading
        import uuid

        from ..terminal.remote_script import (
            MAX_SCRIPT_BYTES,
            build_scp_command,
            build_which_command,
            remote_path_for,
            remote_run_line,
        )
        from ..terminal.spawner import get_spawner

        name = os.path.basename(path)
        if os.path.getsize(path) > MAX_SCRIPT_BYTES:
            self._toast(_("The script is too large (limit 1 MB)."))
            return
        control_path = get_spawner()._get_ssh_control_path(session)
        remote_path = remote_path_for(name, uuid.uuid4().hex[:8])
        try:
            which_cmd = build_which_command(session, control_path, program)
            scp_cmd = build_scp_command(session, control_path, path, remote_path)
        except ValueError as exc:
            self._toast(_("Could not send {name}: {error}").format(name=name, error=exc))
            return
        sending = Adw.Toast(
            title=_("Sending {name} to {host}…").format(name=name, host=session.host),
            timeout=0,
        )
        self.window.toast_overlay.add_toast(sending)

        def work() -> None:
            error = None
            try:
                found = subprocess.run(which_cmd, capture_output=True, text=True, timeout=20)
                if found.returncode == 1:
                    error = ("missing", "")
                elif found.returncode != 0:
                    error = ("fail", (found.stderr or "").strip())
                else:
                    sent = subprocess.run(scp_cmd, capture_output=True, text=True, timeout=60)
                    if sent.returncode != 0:
                        error = ("fail", (sent.stderr or "").strip())
            except (OSError, subprocess.SubprocessError) as exc:
                error = ("fail", str(exc))
            GLib.idle_add(finish, error)

        def finish(error) -> bool:
            sending.dismiss()
            if error and error[0] == "missing":
                self._toast(
                    _("{program} was not found on {host}.").format(program=program, host=session.host),
                    timeout=5,
                )
            elif error:
                detail = error[1].splitlines()[-1] if error[1] else _("no shared SSH connection")
                self._toast(
                    _("Could not send {name}: {error}").format(name=name, error=detail),
                    timeout=6,
                )
            else:
                self._type_quietly(terminal, remote_run_line(program, remote_path))
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    def start_script(self, terminal, source: str, name: str = "") -> None:
        import time

        from ..terminal.script_engine import ScriptRunner, parse_script

        commands, errors = parse_script(source)
        if errors:
            self._toast(_("Script error: {error}").format(error=errors[0]), timeout=6)
            return
        if not commands:
            self._toast(_("The script has no commands."))
            return

        def read_text() -> str:
            adjustment = terminal.get_vadjustment()
            first, last = int(adjustment.get_lower()), int(adjustment.get_upper()) - 1
            text = terminal.get_text_range_format(
                Vte.Format.TEXT, first, 0, last, terminal.get_column_count() - 1
            )
            return (text[0] if isinstance(text, tuple) else text) or ""

        def schedule(seconds, fn):
            return GLib.timeout_add(int(seconds * 1000), lambda: fn() or False)

        def done(error) -> None:
            terminal._script_runner = None
            self.refresh_stop_script_action()
            if error == "stopped":
                self._toast(_("Script stopped."))
            elif error:
                self._toast(_("Script failed: {error}").format(error=error), timeout=6)
            else:
                self._toast(_("Script finished."))

        runner = ScriptRunner(
            commands,
            send=terminal.feed_child,
            read_text=read_text,
            schedule=schedule,
            cancel=GLib.source_remove,
            on_done=done,
            clock=time.monotonic,
        )
        terminal._script_runner = runner
        self.refresh_stop_script_action()
        terminal.connect("destroy", lambda _t: runner.running and runner.stop())
        self._toast(_("Running script {name}…").format(name=name))
        runner.start()

    def _running_script_terminal(self):
        """Terminal of the visible tab that is running a script (focused one first)."""
        tab_manager = self.window.tab_manager
        content = tab_manager.view_stack.get_visible_child()
        visible = []
        if content is not None:
            tab_manager._find_terminals_recursive(content, visible)
        selected = tab_manager.get_selected_terminal()
        ordered = ([selected] if selected in visible else []) + visible
        return next((t for t in ordered if getattr(t, "_script_runner", None)), None)

    def refresh_stop_script_action(self, _terminal=None) -> None:
        """Enable Stop Script only while the visible tab is running a script."""
        action = self.window.lookup_action("stop-script")
        if action is not None:
            action.set_enabled(self._running_script_terminal() is not None)

    def stop_script(self, *_args):
        terminal = self._running_script_terminal()
        if terminal is not None:
            terminal._script_runner.stop()
        else:
            self._toast(_("No script is running in this terminal."))

    def _toast(self, message: str, timeout: int = 3) -> None:
        self.window.toast_overlay.add_toast(Adw.Toast(title=message, timeout=timeout))

    def show_command_manager(self, *_args):
        self._hide_tooltip()
        self.window._show_command_manager_dialog()

    def toggle_tftp_server(self, *_args):
        self._hide_tooltip()
        if self.window.tftp_server.is_running:
            self.window.tftp_server.stop()
            return

        from .dialogs import TftpServerDialog

        def start_server(port: int, upload_dir: str, download_dir: str):
            try:
                self.window.tftp_server.start(port, upload_dir, download_dir)
            except Exception as exc:
                self.logger.error(f"Failed to start TFTP server: {exc}")
                self.window._show_tftp_error(exc)

        dialog = TftpServerDialog(
            self.window,
            self.window.settings_manager,
            start_server,
        )
        dialog.present()

    def preferences(self, *_args, page: str = ""):
        self._hide_tooltip()
        from .dialogs import PreferencesDialog
        dialog = PreferencesDialog(self.window, self.window.settings_manager)
        dialog.connect(
            "transparency-changed",
            lambda d, v: self.window.terminal_manager.apply_settings_to_all_terminals(),
        )
        dialog.connect(
            "headerbar-transparency-changed",
            lambda d, v: self.window.terminal_manager.apply_settings_to_all_terminals(),
        )
        dialog.connect(
            "font-changed",
            lambda d, f: self.window.terminal_manager.apply_settings_to_all_terminals(),
        )
        if page:
            dialog.set_visible_page_name(page)
        dialog.present()

    def import_securecrt_sessions(self, *_args):
        self._hide_tooltip()
        chooser = Gtk.FileChooserDialog(
            title=_("Select SecureCRT Sessions Folder"),
            transient_for=self.window,
            modal=True,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        chooser.add_css_class("zashterminal-dialog")
        chooser.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        chooser.add_button(_("Select"), Gtk.ResponseType.ACCEPT)
        chooser.set_default_response(Gtk.ResponseType.ACCEPT)
        try:
            chooser.set_current_folder(Gio.File.new_for_path(str(Path.home())))
        except Exception:
            pass
        chooser.connect("response", self._on_securecrt_sessions_folder_selected)
        chooser.present()

    def _on_securecrt_sessions_folder_selected(self, dialog, response_id):
        try:
            if response_id != Gtk.ResponseType.ACCEPT:
                return

            folder = dialog.get_file()
            if not folder:
                return
            folder_path = folder.get_path()
            if not folder_path:
                return

            import_result = (
                self.window.session_operations.import_sessions_from_securecrt_directory(
                    folder_path
                )
            )
            self._show_import_result(import_result, source_label="SecureCRT")
        except Exception as exc:
            self.logger.error(f"SecureCRT folder selection failed: {exc}")
            self.window.toast_overlay.add_toast(
                Adw.Toast(
                    title=_("Failed to import SecureCRT sessions: {error}").format(
                        error=exc
                    )
                )
            )
        finally:
            try:
                dialog.destroy()
            except Exception:
                pass

    def import_putty_sessions(self, *_args):
        self._hide_tooltip()
        chooser = Gtk.FileChooserDialog(
            title=_("Select PuTTY Sessions File"),
            transient_for=self.window,
            modal=True,
            action=Gtk.FileChooserAction.OPEN,
        )
        chooser.add_css_class("zashterminal-dialog")
        chooser.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        chooser.add_button(_("Open"), Gtk.ResponseType.ACCEPT)
        chooser.set_default_response(Gtk.ResponseType.ACCEPT)
        filter_reg = Gtk.FileFilter()
        filter_reg.set_name(_("PuTTY registry / INI (*.reg, *.ini)"))
        filter_reg.add_pattern("*.reg")
        filter_reg.add_pattern("*.ini")
        chooser.add_filter(filter_reg)
        filter_all = Gtk.FileFilter()
        filter_all.set_name(_("All files"))
        filter_all.add_pattern("*")
        chooser.add_filter(filter_all)
        try:
            chooser.set_current_folder(Gio.File.new_for_path(str(Path.home())))
        except Exception:
            pass
        chooser.connect("response", self._on_putty_sessions_file_selected)
        chooser.present()

    def _on_putty_sessions_file_selected(self, dialog, response_id):
        try:
            if response_id != Gtk.ResponseType.ACCEPT:
                return
            chosen = dialog.get_file()
            if not chosen or not chosen.get_path():
                return
            file_path = chosen.get_path()

            ask = Adw.MessageDialog(
                transient_for=self.window,
                heading=_("Import PuTTY Sessions"),
                body=_(
                    "Treat '/' or '\\' in PuTTY session names as folders in the sidebar?"
                ),
                close_response="no",
            )
            ask.add_response("no", _("No"))
            ask.add_response("yes", _("Yes"))
            ask.set_default_response("yes")
            ask.set_response_appearance("yes", Adw.ResponseAppearance.SUGGESTED)

            def on_ask(dlg, response):
                try:
                    split_folders = response == "yes"
                    import_result = (
                        self.window.session_operations.import_sessions_from_putty_file(
                            file_path, split_folders=split_folders
                        )
                    )
                    self._show_import_result(import_result, source_label="PuTTY")
                finally:
                    dlg.close()

            ask.connect("response", on_ask)
            ask.present()
        except Exception as exc:
            self.logger.error(f"PuTTY import failed: {exc}")
            self.window.toast_overlay.add_toast(
                Adw.Toast(
                    title=_("Failed to import PuTTY sessions: {error}").format(
                        error=exc
                    )
                )
            )
        finally:
            try:
                dialog.destroy()
            except Exception:
                pass

    def import_multiputty_sessions(self, *_args):
        self._hide_tooltip()
        chooser = Gtk.FileChooserDialog(
            title=_("Select Multi PuTTY Sessions File"),
            transient_for=self.window,
            modal=True,
            action=Gtk.FileChooserAction.OPEN,
        )
        chooser.add_css_class("zashterminal-dialog")
        chooser.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        chooser.add_button(_("Open"), Gtk.ResponseType.ACCEPT)
        chooser.set_default_response(Gtk.ResponseType.ACCEPT)
        filter_mp = Gtk.FileFilter()
        filter_mp.set_name(_("Multi PuTTY (*.dat, *.xml)"))
        filter_mp.add_pattern("*.dat")
        filter_mp.add_pattern("*.xml")
        chooser.add_filter(filter_mp)
        filter_all = Gtk.FileFilter()
        filter_all.set_name(_("All files"))
        filter_all.add_pattern("*")
        chooser.add_filter(filter_all)
        try:
            chooser.set_current_folder(Gio.File.new_for_path(str(Path.home())))
        except Exception:
            pass
        chooser.connect("response", self._on_multiputty_sessions_file_selected)
        chooser.present()

    def _on_multiputty_sessions_file_selected(self, dialog, response_id):
        try:
            if response_id != Gtk.ResponseType.ACCEPT:
                return
            chosen = dialog.get_file()
            if not chosen or not chosen.get_path():
                return
            import_result = (
                self.window.session_operations.import_sessions_from_multiputty_file(
                    chosen.get_path()
                )
            )
            self._show_import_result(import_result, source_label="Multi PuTTY")
        except Exception as exc:
            self.logger.error(f"Multi PuTTY import failed: {exc}")
            self.window.toast_overlay.add_toast(
                Adw.Toast(
                    title=_("Failed to import Multi PuTTY sessions: {error}").format(
                        error=exc
                    )
                )
            )
        finally:
            try:
                dialog.destroy()
            except Exception:
                pass

    def import_mremoteng_sessions(self, *_args):
        self._hide_tooltip()
        chooser = Gtk.FileChooserDialog(
            title=_("Select mRemoteNG confCons.xml File"),
            transient_for=self.window,
            modal=True,
            action=Gtk.FileChooserAction.OPEN,
        )
        chooser.add_css_class("zashterminal-dialog")
        chooser.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        chooser.add_button(_("Open"), Gtk.ResponseType.ACCEPT)
        chooser.set_default_response(Gtk.ResponseType.ACCEPT)
        filter_xml = Gtk.FileFilter()
        filter_xml.set_name(_("mRemoteNG (confCons.xml, *.xml)"))
        filter_xml.add_pattern("confCons.xml")
        filter_xml.add_pattern("*.xml")
        chooser.add_filter(filter_xml)
        filter_all = Gtk.FileFilter()
        filter_all.set_name(_("All files"))
        filter_all.add_pattern("*")
        chooser.add_filter(filter_all)
        try:
            chooser.set_current_folder(Gio.File.new_for_path(str(Path.home())))
        except Exception:
            pass
        chooser.connect("response", self._on_mremoteng_file_selected)
        chooser.present()

    def _on_mremoteng_file_selected(self, dialog, response_id):
        try:
            if response_id != Gtk.ResponseType.ACCEPT:
                return
            chosen = dialog.get_file()
            if not chosen or not chosen.get_path():
                return
            file_path = chosen.get_path()
            self._run_mremoteng_import(file_path, master_password=None)
        except Exception as exc:
            self.logger.error(f"mRemoteNG import failed: {exc}")
            self.window.toast_overlay.add_toast(
                Adw.Toast(
                    title=_("Failed to import mRemoteNG sessions: {error}").format(
                        error=exc
                    )
                )
            )
        finally:
            try:
                dialog.destroy()
            except Exception:
                pass

    def _run_mremoteng_import(self, file_path: str, master_password=None):
        import_result = (
            self.window.session_operations.import_sessions_from_mremoteng_file(
                file_path, master_password=master_password
            )
        )
        if (
            not import_result.success
            and import_result.message == _("master-password-required")
        ):
            prompt = Adw.MessageDialog(
                transient_for=self.window,
                heading=_("mRemoteNG Master Password"),
                body=_(
                    "This file uses a master password. Enter it to import saved "
                    "passwords, or skip to import sessions without passwords."
                ),
                close_response="skip",
            )
            entry = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True)
            entry.set_margin_top(8)
            prompt.set_extra_child(entry)
            prompt.add_response("skip", _("Skip passwords"))
            prompt.add_response("ok", _("Import"))
            prompt.set_default_response("ok")
            prompt.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

            def on_password(dlg, response):
                try:
                    password = entry.get_text() if response == "ok" else ""
                    result = (
                        self.window.session_operations.import_sessions_from_mremoteng_file(
                            file_path, master_password=password
                        )
                    )
                    self._show_import_result(result, source_label="mRemoteNG")
                finally:
                    dlg.close()

            prompt.connect("response", on_password)
            prompt.present()
            return

        self._show_import_result(import_result, source_label="mRemoteNG")
    def _show_import_result(self, import_result, *, source_label: str) -> None:
        if import_result.success:
            self.window.refresh_tree()
            self.window.toast_overlay.add_toast(Adw.Toast(title=import_result.message))
            if import_result.warnings:
                self.logger.warning(
                    f"{source_label} import completed with "
                    f"{len(import_result.warnings)} warning(s)."
                )
                for warning in import_result.warnings:
                    self.logger.warning(warning)
                self.window.toast_overlay.add_toast(
                    Adw.Toast(
                        title=_(
                            "{source} import finished with {count} warning(s)."
                        ).format(
                            source=source_label, count=len(import_result.warnings)
                        )
                    )
                )
        else:
            self.window.toast_overlay.add_toast(Adw.Toast(title=import_result.message))
            if import_result.warnings:
                for warning in import_result.warnings:
                    self.logger.warning(warning)

    def shortcuts(self, *_args):
        self._hide_tooltip()
        from .dialogs import ShortcutsDialog
        dialog = ShortcutsDialog(self.window)
        dialog.present()

    def new_window(self, *_args):
        if app := self.window.get_application():
            if new_window := app.create_new_window():
                new_window.present()

    def save_layout(self, *_args):
        self._close_sidebar_popover_if_active()
        self.window.state_manager.save_current_layout()

    def restore_layout(self, action, param):
        self._close_sidebar_popover_if_active()
        layout_name = param.get_string()
        self.window.state_manager.restore_saved_layout(layout_name)

    def delete_layout(self, action, param):
        self._close_sidebar_popover_if_active()
        layout_name = param.get_string()
        self.window.state_manager.delete_saved_layout(layout_name)

    def move_layout_to_folder(self, action, param):
        self._close_sidebar_popover_if_active()
        layout_name = param.get_string()
        layout = next(
            (
                layout_item
                for layout_item in self.window.layouts
                if layout_item.name == layout_name
            ),
            None,
        )
        if layout:
            from .dialogs import MoveLayoutDialog
            MoveLayoutDialog(self.window, layout, self.window.folder_store).present()

    # --- Helper Methods for Dialogs (Moved from ZashTerminalWindow) ---

    def _show_session_edit_dialog(self, session: SessionItem, position: int) -> None:
        from .dialogs import SessionEditDialog
        SessionEditDialog(
            self.window,
            session,
            self.window.session_store,
            position,
            self.window.folder_store,
            settings_manager=self.window.settings_manager,
        ).present()

    def _show_folder_edit_dialog(
        self, folder: Optional[SessionFolder], position: Optional[int]
    ) -> None:
        from .dialogs import FolderEditDialog
        FolderEditDialog(
            self.window,
            self.window.folder_store,
            folder,
            position,
            is_new=position is None,
        ).present()

    def _show_rename_dialog(
        self, item: Union[SessionItem, SessionFolder], is_session: bool
    ) -> None:
        item_type = _("Session") if is_session else _("Folder")
        dialog = Adw.MessageDialog(
            transient_for=self.window,
            title=_("Rename {type}").format(type=item_type),
            body=_('Enter new name for "{name}":').format(name=item.name),
        )
        entry = Gtk.Entry(text=item.name)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("rename", _("Rename"))
        dialog.set_default_response("rename")

        def on_response(dlg, response_id):
            if response_id == "rename":
                new_name = entry.get_text().strip()
                if new_name and new_name != item.name:
                    old_name = item.name
                    item.name = new_name
                    if is_session:
                        self.window.session_operations._save_changes()
                        log_session_event("renamed", f"{old_name} -> {new_name}")
                        # Emit signal for tree refresh
                        from ..core.signals import AppSignals

                        AppSignals.get().emit("session-updated", item.name)
                    else:
                        if isinstance(item, SessionFolder):
                            old_path = item.path
                            item.path = os.path.normpath(
                                f"{item.parent_path}/{new_name}"
                                if item.parent_path
                                else f"/{new_name}"
                            )
                            self.window.session_operations._update_child_paths(
                                old_path, item.path
                            )
                        self.window.session_operations._save_changes()
                        # Emit signal for tree refresh
                        from ..core.signals import AppSignals

                        AppSignals.get().emit("folder-updated", item.name)
            dlg.close()

        dialog.connect("response", on_response)
        dialog.present()

    def _show_delete_confirmation(
        self, items: List[Union[SessionItem, SessionFolder, LayoutItem]]
    ) -> None:
        if not items:
            return
        count = len(items)
        title = _("Delete Item") if count == 1 else _("Delete Items")
        item = items[0]
        item_type = "Item"
        if isinstance(item, SessionItem):
            item_type = _("Session")
        elif isinstance(item, SessionFolder):
            item_type = _("Folder")
        elif isinstance(item, LayoutItem):
            item_type = _("Layout")

        if count == 1:
            title = _("Delete {type}").format(type=item_type)
            has_children = isinstance(
                item, SessionFolder
            ) and self.window.session_operations._folder_has_children(item.path)
            body_text = (
                _(
                    'The folder "{name}" is not empty. Are you sure you want to permanently delete it and all its contents?'
                ).format(name=item.name)
                if has_children
                else _('Are you sure you want to delete "{name}"?').format(
                    name=item.name
                )
            )
        else:
            body_text = _(
                "Are you sure you want to permanently delete these {count} items?"
            ).format(count=count)
            if any(
                isinstance(it, SessionFolder)
                and self.window.session_operations._folder_has_children(it.path)
                for it in items
            ):
                body_text += "\n\n" + _(
                    "This will also delete all contents of any selected folders."
                )

        dialog = Adw.MessageDialog(
            transient_for=self.window, title=title, body=body_text
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(dlg, response_id):
            if response_id == "delete":
                for item_to_delete in items:
                    if isinstance(item_to_delete, SessionFolder):
                        self.window.session_operations.remove_folder(
                            item_to_delete, force=True
                        )
                    elif isinstance(item_to_delete, SessionItem):
                        self.window.session_operations.remove_session(item_to_delete)
                    elif isinstance(item_to_delete, LayoutItem):
                        self.window.state_manager.delete_saved_layout(
                            item_to_delete.name, confirm=False
                        )
                        # Layouts need explicit tree refresh until they use signals
                        from ..core.signals import AppSignals

                        AppSignals.get().emit("request-tree-refresh")
            dlg.close()

        dialog.connect("response", on_response)
        dialog.present()
