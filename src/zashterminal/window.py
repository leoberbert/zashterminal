# zashterminal/window.py

import re
import weakref
from typing import Dict, List, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Vte", "3.91")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango, Vte

from .sessions.models import LayoutItem, SessionFolder, SessionItem
from .sessions.operations import SessionOperations
# Lazy import: from .sessions.storage import load_folders_to_store, load_sessions_and_folders, load_sessions_to_store
from .sessions.tree import SessionTreeView
from .settings.manager import SettingsManager
from .state.window_state import WindowStateManager
from .filemanager.tftp_server import (
    TftpBindError,
    TftpFileError,
    TftpNetworkError,
    TftpServer,
)
from .terminal.ai_assistant import TerminalAiAssistant
from .terminal.manager import TerminalManager
from .terminal.tabs import TabManager
from .data.connection_history import ConnectionHistory
from .ui.status_controller import StatusController
from .ui.actions import WindowActions
from .ui.sidebar_manager import SidebarManager
from .utils.syntax_utils import get_bash_pango_markup
from .ui.window_ui import WindowUIBuilder
from .ui.window_search_broadcast import WindowSearchBroadcastMixin
from .utils.exceptions import UIError
from .utils.icons import icon_image
from .utils.logger import get_logger
from .utils.security import validate_session_data
from .utils.translation_utils import _


class ZashTerminalWindow(WindowSearchBroadcastMixin, Adw.ApplicationWindow):
    """
    Main application window. Acts as the central orchestrator for all major
    components (managers), handling high-level
    user interactions and window lifecycle events.
    """

    def __init__(self, application, settings_manager: SettingsManager, **kwargs):
        super().__init__(application=application)
        self.logger = get_logger("zashterminal.window")
        self.logger.info("Initializing main window")

        # Component Initialization
        self.settings_manager = settings_manager
        # Strength is per window. Persisted strength is the default for new
        # windows, not a live broadcast to every terminal in the application.
        self.background_blur_strength = settings_manager.get("background_blur_strength", 5)
        self.is_main_window = True
        self._cleanup_performed = False
        self._force_closing = False
        self.layouts: List[LayoutItem] = []
        self.active_temp_files = weakref.WeakKeyDictionary()
        self.command_manager_dialog = None  # For Command Manager dialog
        self.tftp_server = None

        # Search state tracking
        self.current_search_terminal = None
        self.search_current_occurrence = 0
        self.search_active = False
        self._global_search_terminals = []
        self._global_search_index = 0

        # Initial state from command line or other windows
        self.initial_working_directory = kwargs.get("initial_working_directory")
        self.initial_execute_command = kwargs.get("initial_execute_command")
        self.close_after_execute = kwargs.get("close_after_execute", False)
        self.initial_ssh_target = kwargs.get("initial_ssh_target")
        self._is_for_detached_tab = kwargs.get("_is_for_detached_tab", False)
        self.detached_terminals_data = kwargs.get("detached_terminals_data")
        self.detached_file_manager = kwargs.get("detached_file_manager")

        # Window setup
        self._setup_initial_window_size()
        self.set_title(_("Terminal Zash"))
        self.set_icon_name(None)

        # Start-up: with ``defer_ui`` the window is presented at once with a
        # blank terminal-coloured surface and the interface is built right after
        # (see _complete_init), so the first pixels do not wait for the whole UI.
        self._ui_ready = False
        self._init_cancelled = False
        self._ready_callbacks: List = []
        if kwargs.get("defer_ui") and not self._is_for_detached_tab:
            self._show_boot_surface()
            self.connect("destroy", self._cancel_init)
            self._complete_init_after_first_paint()
        else:
            self._complete_init()

    def _show_boot_surface(self) -> None:
        from .ui.boot_surface import make_boot_surface

        try:
            self.set_content(
                make_boot_surface(
                    self.settings_manager.get_color_scheme_data(),
                    self.settings_manager.get("transparency", 0),
                )
            )
        except Exception as e:  # cosmetic only: the real UI replaces it
            self.logger.debug(f"Boot surface unavailable: {e}")

    # Longest wait for the first frame before building the interface anyway.
    FIRST_PAINT_TIMEOUT_MS = 600

    def _complete_init_after_first_paint(self) -> None:
        """Build the interface once the boot surface has been painted.

        Building right away would hold the main loop and delay that first frame
        reaching the compositor; the timeout covers a window that never paints
        (e.g. a hidden one).
        """
        state = {"done": False, "clock": None, "handler": None}

        def go(*_args) -> bool:
            if state["done"]:
                return GLib.SOURCE_REMOVE
            state["done"] = True
            if state["clock"] is not None and state["handler"] is not None:
                state["clock"].disconnect(state["handler"])
            GLib.idle_add(self._complete_init)
            return GLib.SOURCE_REMOVE

        def on_map(*_args) -> None:
            clock = self.get_frame_clock()
            if clock is not None and state["handler"] is None:
                state["clock"] = clock
                state["handler"] = clock.connect("after-paint", go)

        self.connect("map", on_map)
        GLib.timeout_add(self.FIRST_PAINT_TIMEOUT_MS, go)

    def _cancel_init(self, *_args) -> None:
        """The window went away before its interface was built."""
        self._init_cancelled = True

    def when_ready(self, callback) -> None:
        """Run ``callback`` once the interface exists (now, if it already does)."""
        if self._ui_ready:
            callback()
        else:
            self._ready_callbacks.append(callback)

    def _complete_init(self) -> bool:
        """Build the managers and the interface (the rest of window start-up)."""
        if self._init_cancelled:
            return GLib.SOURCE_REMOVE
        # Component Initialization
        self._create_managers_and_ui()
        self._connect_component_signals()
        # MODIFIED: Data loading is now asynchronous to speed up startup.
        # self._load_initial_data()
        self._setup_window_events()
        self._catch_up_on_window_state()

        # Re-register terminals and reconnect signals for a detached tab
        if self._is_for_detached_tab and self.detached_terminals_data:
            self.logger.info(
                f"Re-registering and reconnecting signals for {len(self.detached_terminals_data)} terminals."
            )
            for term_data in self.detached_terminals_data:
                terminal_widget = term_data["widget"]
                terminal_id = term_data["id"]
                terminal_info = term_data["info"]

                # Step 1: Re-register the terminal in the new window's registry
                self.terminal_manager.registry.reregister_terminal(
                    terminal=terminal_widget,
                    terminal_id=terminal_id,
                    terminal_info=terminal_info,
                )

                # Step 2: Reconnect process signals to the new window's manager
                self.terminal_manager._setup_terminal_events(
                    terminal=terminal_widget,
                    identifier=terminal_info.get("identifier"),
                    terminal_id=terminal_id,
                )

                # Step 3: Reconnect UI control signals for split panes
                pane = terminal_widget.get_parent().get_parent()
                if isinstance(pane, Adw.ToolbarView) and hasattr(pane, "close_button"):
                    old_close_button = pane.close_button
                    old_move_button = pane.move_button
                    button_container = old_close_button.get_parent()

                    if button_container:
                        # Create new buttons connected to the NEW tab manager
                        new_close_button = Gtk.Button(
                            tooltip_text=_("Close Pane"),
                        )
                        new_close_button.set_child(
                            icon_image("window-close-symbolic", size=16)
                        )
                        new_close_button.add_css_class("flat")
                        new_close_button.set_size_request(26, 26)
                        new_close_button.connect(
                            "clicked",
                            lambda _, term=terminal_widget: self.tab_manager.close_pane(
                                term
                            ),
                        )

                        new_move_button = Gtk.Button(
                            tooltip_text=_("Move to New Tab"),
                        )
                        new_move_button.set_child(
                            icon_image("go-next-symbolic", size=14)
                        )
                        new_move_button.add_css_class("flat")
                        new_move_button.set_size_request(26, 26)
                        new_move_button.connect(
                            "clicked",
                            lambda _,
                            term=terminal_widget: self.tab_manager._on_move_to_tab_callback(
                                term
                            ),
                        )

                        # Replace old buttons with new ones
                        button_container.remove(old_move_button)
                        button_container.remove(old_close_button)
                        button_container.append(new_move_button)
                        button_container.append(new_close_button)

                        # Update references on the pane itself
                        pane.move_button = new_move_button
                        pane.close_button = new_close_button

                        self.logger.info(
                            f"Reconnected UI controls for terminal {terminal_id}"
                        )

        # NOTE: Initial tab creation is deferred to _on_window_mapped()
        # This prevents the duplicate prompt issue caused by resize SIGWINCH
        # when the terminal is created before the window has its final dimensions.

        # Deferred initialization for visual settings and data loading
        def _deferred_init():
            if not self._is_for_detached_tab:
                self._load_initial_data()
            self._apply_initial_visual_settings()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(_deferred_init)

        self._ui_ready = True
        # Queued launches run after the initial tab (also scheduled on idle).
        GLib.idle_add(self._run_ready_callbacks)

        self.logger.info("Main window initialization completed")
        return GLib.SOURCE_REMOVE

    def _run_ready_callbacks(self) -> bool:
        callbacks, self._ready_callbacks = self._ready_callbacks, []
        for callback in callbacks:
            try:
                callback()
            except Exception as e:
                self.logger.error(f"Deferred window action failed: {e}")
        return GLib.SOURCE_REMOVE

    def _catch_up_on_window_state(self) -> None:
        """Replay the realize/map handlers when the window was shown before they
        were connected (start-up with a deferred interface)."""
        if self._is_for_detached_tab:
            return
        if self.get_realized():
            self.apply_background_blur()
            self._claim_niri_server_decorations()
        if self.get_mapped():
            self._on_window_mapped(self)

    # NEW: Method to apply all visual settings on window creation.
    def _apply_initial_visual_settings(self) -> None:
        """Applies all visual settings upon window creation."""
        self.logger.info("Applying initial visual settings to new window.")
        # Apply theme first, as it might affect colors used by other settings.
        if self.settings_manager.get("gtk_theme") == "terminal":
            self.settings_manager.apply_gtk_terminal_theme(self)
        else:
            # Ensure headerbar transparency is correct for non-terminal themes.
            self.settings_manager.apply_headerbar_transparency(self.header_bar)

        # Apply settings to all terminals, which handles terminal transparency.
        self.terminal_manager.apply_settings_to_all_terminals()
        self.apply_background_blur()

        # Update tooltip colors based on current theme
        self._update_tooltip_colors()

    def background_blur_supported(self) -> bool:
        """Probe the actual display protocol, not the desktop environment name."""
        if getattr(self, "_backdrop_blur", None) is None:
            from .utils.backdrop_blur import BackdropBlur

            self._backdrop_blur = BackdropBlur(self.get_display(), self.logger)
        return self._backdrop_blur.supported

    def background_blur_strength_supported(self) -> bool:
        self.background_blur_supported()
        return self._backdrop_blur.independent_strength

    def apply_background_blur(self, *_args) -> None:
        """Attach live compositor blur to this surface; GTK stays fully visible."""
        surface = self.get_surface()
        if surface is not None:
            self.background_blur_supported()
            self._backdrop_blur.apply(
                surface,
                self.settings_manager.get("background_blur", False),
                self.background_blur_strength,
            )

    def _release_background_blur(self, *_args) -> None:
        controller = getattr(self, "_backdrop_blur", None)
        if controller is not None:
            controller.close()
            self._backdrop_blur = None

    def _claim_niri_server_decorations(self, *_args) -> None:
        """Stop niri from filling translucent backgrounds with its focus ring."""
        from .utils.niri_decoration import NiriServerDecoration

        surface = self.get_surface()
        if surface is None:
            return
        if getattr(self, "_niri_decoration", None) is None:
            self._niri_decoration = NiriServerDecoration.for_display(self.get_display(), self.logger)
        if self._niri_decoration is not None:
            self._niri_decoration.apply(surface)

    def _release_niri_server_decorations(self, *_args) -> None:
        decoration = getattr(self, "_niri_decoration", None)
        if decoration is not None:
            decoration.close()
            self._niri_decoration = None

    def _create_managers_and_ui(self) -> None:
        """
        Centralize Component Creation and UI Building.
        This method acts as the "assembly line" for the application's main
        components, creating and wiring them together.
        """
        self.logger.info("Creating and wiring core components")
        # Data Stores
        self.session_store = Gio.ListStore.new(SessionItem)
        self.folder_store = Gio.ListStore.new(SessionFolder)

        # Business Logic Layer
        self.session_operations = SessionOperations(
            self.session_store, self.folder_store, self.settings_manager
        )

        # UI/View-Model Layer
        self.terminal_manager = TerminalManager(self, self.settings_manager)
        self.tftp_server = TftpServer(
            on_running_changed=self._on_tftp_server_running_changed,
            on_error=self._on_tftp_server_error,
        )
        # Start terminal pre-creation in background for faster first tab
        if not self._is_for_detached_tab:
            self.terminal_manager.prepare_initial_terminal()
        self.ai_assistant = TerminalAiAssistant(
            self, self.settings_manager, self.terminal_manager
        )
        self.session_tree = SessionTreeView(
            self,
            self.session_store,
            self.folder_store,
            self.settings_manager,
            self.session_operations,
        )
        self.tab_manager = TabManager(
            self.terminal_manager,
            on_quit_callback=self._on_quit_application_requested,
            on_detach_tab_callback=self._on_detach_tab_requested,
            scrolled_tab_bar=None,  # Will be set by UI builder
            on_tab_count_changed=self._update_tab_layout,
        )
        self.terminal_manager.set_tab_manager(self.tab_manager)

        # UI Builder
        self.connection_history = ConnectionHistory()
        self.tab_manager.on_session_opened = self._on_session_opened
        self.ui_builder = WindowUIBuilder(self)
        self.ui_builder.build_ui()
        self._assign_ui_components()

        # State and Action Handlers
        self.state_manager = WindowStateManager(self)
        self.action_handler = WindowActions(self)
        self.sidebar_manager = SidebarManager(self, self.ui_builder)
        self.status_controller = StatusController(
            self,
            self.ui_builder.status_bar,
            self.ui_builder.monitor_panel,
        )
        self.ui_builder._sync_rail()

    def _assign_ui_components(self):
        """Assigns widgets created by the UI builder to the window instance."""
        self.header_bar = self.ui_builder.header_bar
        self.split_view = self.ui_builder.split_view
        self.flap = None
        self.sidebar_box = self.ui_builder.sidebar_box
        self.sidebar_popover = None
        self.toggle_sidebar_button = self.ui_builder.toggle_sidebar_button
        self.file_manager_button = self.ui_builder.file_manager_button
        self.cleanup_button = self.ui_builder.cleanup_button
        self.cleanup_popover = self.ui_builder.cleanup_popover
        self.scrolled_tab_bar = self.ui_builder.scrolled_tab_bar
        self.single_tab_title_widget = self.ui_builder.single_tab_title_widget
        self.title_stack = self.ui_builder.title_stack
        self.toast_overlay = self.ui_builder.toast_overlay
        self.search_bar = self.ui_builder.search_bar
        self.search_button = self.ui_builder.search_button
        self.broadcast_bar = self.ui_builder.broadcast_bar
        self.broadcast_button = self.ui_builder.broadcast_button
        self.broadcast_entry = self.ui_builder.broadcast_entry
        self.broadcast_scope_combo = self.ui_builder.broadcast_scope_combo
        self.broadcast_targets_label = self.ui_builder.broadcast_targets_label
        self._broadcast_remember_choice = False
        self._broadcast_last_selection: List[str] = []
        # Assign the correctly named widgets
        self.terminal_search_entry = self.ui_builder.terminal_search_entry
        self.search_entry = self.ui_builder.sidebar_search_entry
        self.search_prev_button = self.ui_builder.search_prev_button
        self.search_next_button = self.ui_builder.search_next_button
        self.search_occurrence_label = self.ui_builder.search_occurrence_label
        self.case_sensitive_switch = self.ui_builder.case_sensitive_switch
        self.regex_switch = self.ui_builder.regex_switch
        self.search_all_tabs_switch = self.ui_builder.search_all_tabs_switch
        self.command_toolbar = self.ui_builder.command_toolbar
        self.tab_manager.scrolled_tab_bar = self.scrolled_tab_bar

        # NOTE: Headerbar and theme styling is now handled in _apply_initial_visual_settings
        # to avoid redundant CSS applications during initialization

    def _connect_component_signals(self) -> None:
        """
        Connects signals and callbacks between the window and its managers.
        """
        self._setup_actions()
        self._setup_keyboard_shortcuts()
        self._setup_search()
        self._setup_broadcast()

        self.session_tree.on_session_activated = self._on_session_activated
        self.session_tree.on_layout_activated = self.state_manager.restore_saved_layout
        self.session_tree.on_folder_expansion_changed = (
            self.sidebar_manager.update_sidebar_sizes
        )
        self.terminal_manager.on_terminal_focus_changed = (
            self._on_terminal_focus_changed
        )
        self.terminal_manager.set_terminal_exit_handler(self._on_terminal_exit)
        self.terminal_manager.set_ssh_file_drop_callback(self._on_ssh_file_dropped)
        self.tab_manager.get_view_stack().connect(
            "notify::visible-child", self._on_tab_changed
        )
        self.settings_manager.add_change_listener(self._on_setting_changed)
        self.file_manager_button.connect("toggled", self._on_toggle_file_manager)

    def _setup_actions(self) -> None:
        """Set up window-level actions by delegating to the action handler."""
        try:
            self.action_handler.setup_actions()
        except Exception as e:
            self.logger.error(f"Failed to setup actions: {e}")
            raise UIError("window", f"action setup failed: {e}")

    def _setup_keyboard_shortcuts(self) -> None:
        """Sets up window-level keyboard shortcuts for tab navigation."""
        controller = Gtk.EventControllerKey.new()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(controller)

    def _setup_window_events(self) -> None:
        """Set up window-level event handlers."""
        self.connect("close-request", self._on_window_close_request)
        self.connect("realize", self.apply_background_blur)
        self.connect("unrealize", self._release_background_blur)
        self.connect("realize", self._claim_niri_server_decorations)
        self.connect("unrealize", self._release_niri_server_decorations)
        # Connect window state change signals
        self.connect("notify::default-width", self._on_window_size_changed)
        self.connect("notify::default-height", self._on_window_size_changed)
        self.connect("notify::maximized", self._on_window_maximized_changed)

        # Defer terminal creation until window is mapped (has final dimensions)
        # This prevents the duplicate prompt issue caused by resize SIGWINCH
        if not self._is_for_detached_tab:
            self._initial_tab_created = False
            self.connect("map", self._on_window_mapped)

    def _setup_initial_window_size(self) -> None:
        """Set up initial window size and state from settings."""
        if self.settings_manager.get("remember_window_state", True):
            width = self.settings_manager.get("window_width", 1200)
            height = self.settings_manager.get("window_height", 700)
            maximized = self.settings_manager.get("window_maximized", False)

            self.set_default_size(width, height)

            if maximized:
                # Delay maximization to ensure window is realized
                GLib.idle_add(self.maximize)
        else:
            self.set_default_size(1200, 700)

    def _on_window_size_changed(self, window, _param_spec) -> None:
        """Handle window size changes to save to settings."""
        if not self.settings_manager.get("remember_window_state", True):
            return

        if not self.is_maximized():
            # Only save size when not maximized
            width = self.get_width()
            height = self.get_height()

            if width > 0 and height > 0:
                self.settings_manager.set("window_width", width)
                self.settings_manager.set("window_height", height)

    def _on_window_maximized_changed(self, window, _param_spec) -> None:
        """Handle window maximized state changes to save to settings."""
        if not self.settings_manager.get("remember_window_state", True):
            return

        maximized = self.is_maximized()
        self.settings_manager.set("window_maximized", maximized)

    def _on_window_mapped(self, window) -> None:
        """
        Handle window map signal - create initial tab after window has final dimensions.

        This is crucial to prevent the duplicate prompt issue: when the terminal
        is spawned before the window is mapped, the shell receives a SIGWINCH
        (window change) signal during resize which causes it to redraw the prompt.

        By waiting until the window is mapped, we ensure:
        1. The window has its final dimensions
        2. The terminal PTY is created with the correct size
        3. No resize SIGWINCH is sent to the shell during initialization
        """
        if self._initial_tab_created:
            return

        self._initial_tab_created = True
        self.logger.debug("Window mapped - creating initial tab with final dimensions")

        # Small delay to ensure window size is fully settled
        # This is especially important when the window is maximized
        def create_tab_deferred():
            self._create_initial_tab_safe()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(create_tab_deferred)

    def _load_initial_data_and_tab(self) -> None:
        """
        Loads initial data and then creates the initial tab.
        Called from deferred initialization to allow the UI to show up immediately.
        """
        # Create the tab first (faster perceived startup)
        self._create_initial_tab_safe()
        # Then load session data (can happen while user sees the terminal)
        self._load_initial_data()

    def _load_initial_data(self) -> None:
        """Load initial sessions, folders, and layouts data."""
        try:
            # Lazy import - these are only needed during data loading
            from .sessions.storage import (
                load_folders_to_store,
                load_sessions_and_folders,
                load_sessions_to_store,
            )

            self.state_manager.load_layouts()
            sessions_data, folders_data = load_sessions_and_folders()
            load_sessions_to_store(self.session_store, sessions_data)
            load_folders_to_store(self.folder_store, folders_data)
            self.refresh_tree()

            import_result = self.session_operations.import_sessions_from_ssh_config()
            if import_result.success:
                self.logger.info(import_result.message)
                self.refresh_tree()
            elif import_result.message:
                self.logger.debug(
                    f"SSH config import skipped: {import_result.message}"
                )

            self.logger.info(
                f"Loaded {self.session_store.get_n_items()} sessions, "
                f"{self.folder_store.get_n_items()} folders, "
                f"and {len(self.layouts)} layouts"
            )
        except Exception as e:
            self.logger.error(f"Failed to load initial data: {e}")
            self._show_error_dialog(
                _("Data Loading Error"),
                _(
                    "Failed to load saved sessions and folders. Starting with empty configuration."
                ),
            )

    # --- Event Handlers & Callbacks ---

    def _on_key_pressed(self, _controller, keyval, _keycode, state):
        """Handles key press events for tab navigation and search."""
        # Handle Escape key to cancel tab move mode
        if keyval == Gdk.KEY_Escape:
            if self.tab_manager.cancel_tab_move_if_active():
                return Gdk.EVENT_STOP

        # Check for Ctrl+Shift+F for search - use uppercase F key
        if (
            state & Gdk.ModifierType.CONTROL_MASK
            and state & Gdk.ModifierType.SHIFT_MASK
            and (keyval == Gdk.KEY_f or keyval == Gdk.KEY_F)
        ):
            # Toggle search bar
            current_mode = self.search_bar.get_search_mode()
            self.search_bar.set_search_mode(not current_mode)
            if (
                not current_mode
            ):  # If we're showing the search bar, focus the search entry
                self.terminal_search_entry.grab_focus()
            return True  # Use True instead of Gdk.EVENT_STOP for better compatibility

        # Convert the key press event into a GTK accelerator string.
        accel_string = Gtk.accelerator_name(
            keyval, state & Gtk.accelerator_get_default_mod_mask()
        )

        # Get the currently configured shortcuts from the settings manager.
        next_tab_shortcut = self.settings_manager.get_shortcut("next-tab")
        prev_tab_shortcut = self.settings_manager.get_shortcut("previous-tab")
        split_h_shortcut = self.settings_manager.get_shortcut("split-horizontal")
        split_v_shortcut = self.settings_manager.get_shortcut("split-vertical")
        focus_pane_up_shortcut = self.settings_manager.get_shortcut("focus-pane-up")
        focus_pane_down_shortcut = self.settings_manager.get_shortcut(
            "focus-pane-down"
        )
        focus_pane_left_shortcut = self.settings_manager.get_shortcut(
            "focus-pane-left"
        )
        focus_pane_right_shortcut = self.settings_manager.get_shortcut(
            "focus-pane-right"
        )
        ai_shortcut = self.settings_manager.get_shortcut("ai-assistant")

        # Check if the pressed key combination matches one of our dynamic shortcuts.
        if accel_string and accel_string == next_tab_shortcut:
            self.tab_manager.select_next_tab()
            return Gdk.EVENT_STOP  # Stop the event from reaching the terminal.
        if accel_string and accel_string == prev_tab_shortcut:
            self.tab_manager.select_previous_tab()
            return Gdk.EVENT_STOP  # Stop the event from reaching the terminal.

        if accel_string and accel_string == split_h_shortcut:
            if terminal := self.tab_manager.get_selected_terminal():
                self.tab_manager.split_horizontal(terminal)
            return Gdk.EVENT_STOP
        if accel_string and accel_string == split_v_shortcut:
            if terminal := self.tab_manager.get_selected_terminal():
                self.tab_manager.split_vertical(terminal)
            return Gdk.EVENT_STOP
        if accel_string and accel_string == focus_pane_up_shortcut:
            self.tab_manager.navigate_pane("up")
            return Gdk.EVENT_STOP
        if accel_string and accel_string == focus_pane_down_shortcut:
            self.tab_manager.navigate_pane("down")
            return Gdk.EVENT_STOP
        if accel_string and accel_string == focus_pane_left_shortcut:
            self.tab_manager.navigate_pane("left")
            return Gdk.EVENT_STOP
        if accel_string and accel_string == focus_pane_right_shortcut:
            self.tab_manager.navigate_pane("right")
            return Gdk.EVENT_STOP
        if accel_string and accel_string == ai_shortcut:
            self._on_ai_assistant_requested()
            return Gdk.EVENT_STOP

        # Keep the existing Alt+Number logic for quick tab switching.
        if state & Gdk.ModifierType.ALT_MASK:
            key_to_index = {
                Gdk.KEY_1: 0,
                Gdk.KEY_2: 1,
                Gdk.KEY_3: 2,
                Gdk.KEY_4: 3,
                Gdk.KEY_5: 4,
                Gdk.KEY_6: 5,
                Gdk.KEY_7: 6,
                Gdk.KEY_8: 7,
                Gdk.KEY_9: 8,
                Gdk.KEY_0: 9,
            }
            if keyval in key_to_index:
                index = key_to_index[keyval]
                if index < self.tab_manager.get_tab_count():
                    self.tab_manager.set_active_tab(self.tab_manager.tabs[index])
                return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def _on_ai_assistant_requested(self, *_args) -> None:
        if not getattr(self, "ai_assistant", None):
            return

        if not self.settings_manager.get("ai_assistant_enabled", False):
            self.toast_overlay.add_toast(
                Adw.Toast(
                    title=_(
                        "Enable the AI assistant in Preferences > Terminal > AI Assistant."
                    )
                )
            )
            return

        missing = self.ai_assistant.missing_configuration()
        if missing:
            labels = {
                "provider": _("Provider"),
                "model": _("Model"),
                "api_key": _("API key"),
                "base_url": _("Base URL"),
            }
            readable = ", ".join(labels.get(item, item) for item in missing)
            self.toast_overlay.add_toast(
                Adw.Toast(
                    title=_("Configure {items} in AI Assistant settings.").format(
                        items=readable
                    )
                )
            )
            return

        # Toggle AI overlay panel instead of showing dialog
        self.ui_builder.toggle_ai_panel()

    def show_ai_response_dialog(
        self,
        terminal: Vte.Terminal,
        reply: str,
        commands: List[Dict[str, str]],
        _code_snippets: List[Dict[str, str]],
    ) -> None:
        reply_lines = reply.splitlines() or [reply]
        max_line_length = max(len(line) for line in reply_lines)
        total_lines = len(reply_lines)
        for item in commands:
            if isinstance(item, dict):
                command_text = (item.get("command") or "").strip()
                description_text = (item.get("description") or "").strip()
                max_line_length = max(
                    max_line_length, len(command_text), len(description_text)
                )
            elif isinstance(item, str):
                max_line_length = max(max_line_length, len(item))
        approx_width = max(780, min(1200, max_line_length * 7 + 320))
        base_height = 500
        if total_lines < 10:
            base_height = 460
        height = min(820, max(420, base_height))

        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("AI Assistant"),
            body=_("Here is what I found."),
            close_response="close",
        )
        dialog.set_default_size(int(approx_width), int(height))
        dialog.add_response("close", _("Close"))
        dialog.set_default_response("close")

        content_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=12,
            margin_bottom=12,
            margin_start=12,
            margin_end=12,
        )

        def add_info_block(title: str, margin_top: int = 0) -> Gtk.Box:
            frame = Gtk.Frame()
            frame.add_css_class("card")
            frame.set_hexpand(True)
            if margin_top:
                frame.set_margin_top(margin_top)
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            inner.set_margin_top(12)
            inner.set_margin_bottom(12)
            inner.set_margin_start(16)
            inner.set_margin_end(16)
            heading = Gtk.Label(label=title, halign=Gtk.Align.START)
            heading.add_css_class("heading")
            inner.append(heading)
            frame.set_child(inner)
            content_box.append(frame)
            return inner

        reply_box = add_info_block(_("Response"))
        reply_view = Gtk.TextView(
            editable=False,
            cursor_visible=False,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            hexpand=True,
            vexpand=True,
        )
        reply_view.add_css_class("monospace")
        reply_buffer = reply_view.get_buffer()
        reply_buffer.set_text(reply.strip())

        reply_scrolled = Gtk.ScrolledWindow(
            vexpand=True,
            hexpand=True,
        )
        reply_scrolled.set_min_content_height(max(140, min(300, len(reply_lines) * 20)))
        reply_scrolled.set_child(reply_view)
        reply_box.append(reply_scrolled)

        if commands:
            commands_box = add_info_block(_("Suggested Commands"), margin_top=6)
            for command_info in commands:
                command_text = ""
                description = ""
                if isinstance(command_info, dict):
                    command_text = command_info.get("command", "")
                    description = command_info.get("description", "")
                elif isinstance(command_info, str):
                    command_text = command_info

                command_text = command_text.strip()
                description = description.strip() if isinstance(description, str) else ""

                if not command_text:
                    continue

                row = Gtk.Box(
                    orientation=Gtk.Orientation.HORIZONTAL,
                    spacing=6,
                    hexpand=True,
                )
                info_box = Gtk.Box(
                    orientation=Gtk.Orientation.VERTICAL,
                    spacing=2,
                    hexpand=True,
                )

                # Apply syntax highlighting to command
                highlighted_cmd = get_bash_pango_markup(command_text)
                command_label = Gtk.Label(
                    label=f"<tt>{highlighted_cmd}</tt>",
                    use_markup=True,
                    halign=Gtk.Align.START,
                    hexpand=True,
                    wrap=True,
                    wrap_mode=Pango.WrapMode.WORD_CHAR,
                )
                info_box.append(command_label)

                if description:
                    desc_label = Gtk.Label(
                        label=description,
                        halign=Gtk.Align.START,
                        hexpand=True,
                        wrap=True,
                        wrap_mode=Pango.WrapMode.WORD_CHAR,
                    )
                    desc_label.add_css_class("dim-label")
                    info_box.append(desc_label)

                row.append(info_box)

                run_button = Gtk.Button(label=_("Run"))
                run_button.connect(
                    "clicked",
                    self._on_ai_command_clicked,
                    dialog,
                    terminal,
                    command_text,
                )
                row.append(run_button)

                commands_box.append(row)

        dialog.set_extra_child(content_box)

        def on_dialog_response(dlg, _response_id):
            dlg.destroy()

        dialog.connect("response", on_dialog_response)
        dialog.present()

    def _on_ai_command_clicked(
        self,
        _button: Gtk.Button,
        dialog: Adw.MessageDialog,
        terminal: Vte.Terminal,
        command: str,
    ) -> None:
        if self._execute_ai_command(terminal, command):
            dialog.destroy()

    def _execute_ai_command(self, terminal: Vte.Terminal, command: str) -> bool:
        command = (command or "").strip()
        if not command:
            self.toast_overlay.add_toast(
                Adw.Toast(title=_("Command is empty, nothing to run."))
            )
            return False
        try:
            terminal.feed_child(f"{command}\n".encode("utf-8"))
            self.toast_overlay.add_toast(
                Adw.Toast(title=_("Command sent to the terminal."))
            )
            return True
        except Exception as exc:
            self.logger.error("Failed to execute AI command '%s': %s", command, exc)
            self.toast_overlay.add_toast(
                Adw.Toast(title=_("Failed to execute the command."))
            )
            return False

    def _on_setting_changed(self, key: str, old_value, new_value):
        """Handle changes from the settings manager."""
        if key == "wallpaper_theme":
            theme = self.settings_manager.get("gtk_theme")
            style = Adw.StyleManager.get_default()
            scheme = self.settings_manager.get_color_scheme_data()
            if theme == "terminal":
                from .utils.wallpaper import luminance

                style.set_color_scheme(Adw.ColorScheme.FORCE_DARK if luminance(scheme["background"]) < 0.3 else Adw.ColorScheme.FORCE_LIGHT)
                self.settings_manager.apply_gtk_terminal_theme(self)
            else:
                style.set_color_scheme({"dark": Adw.ColorScheme.FORCE_DARK, "light": Adw.ColorScheme.FORCE_LIGHT}.get(theme, Adw.ColorScheme.DEFAULT))
                self.settings_manager.remove_gtk_terminal_theme(self)
            for terminal_id in self.terminal_manager.registry.get_all_terminal_ids():
                terminal = self.terminal_manager.registry.get_terminal(terminal_id)
                if terminal:
                    self.settings_manager.apply_terminal_colors(terminal)
            self._update_tooltip_colors()
            self._update_file_manager_transparency()
            from .terminal.highlighter import get_shell_input_highlighter

            get_shell_input_highlighter().refresh_settings()
            return

        if getattr(self, "ai_assistant", None):
            self.ai_assistant.handle_setting_changed(key, old_value, new_value)

        if key == "ai_assistant_enabled":
            # Update AI button visibility immediately
            self.ui_builder.update_ai_button_visibility()
            # Hide AI panel if disabled
            if not new_value and self.ui_builder.is_ai_panel_visible():
                self.ui_builder.hide_ai_panel()

        if key == "status_bar_visible" and getattr(self, "status_controller", None):
            self.status_controller.set_status_bar_visible(bool(new_value))

        if key == "transcript_logging_enabled":
            stopped = self.terminal_manager.apply_transcript_preference_change(
                bool(new_value)
            )
            if new_value:
                self.toast_overlay.add_toast(
                    Adw.Toast(
                        title=_(
                            "Session transcripts enabled. Reopen terminals "
                            "(or open a new tab) to start recording."
                        )
                    )
                )
            elif stopped:
                self.toast_overlay.add_toast(
                    Adw.Toast(
                        title=_(
                            "Stopped transcript recording on {count} open terminal(s)."
                        ).format(count=stopped)
                    )
                )
            else:
                self.toast_overlay.add_toast(
                    Adw.Toast(title=_("Session transcripts disabled."))
                )
            return

        if key in {"transcript_directory", "transcript_strip_ansi"}:
            self.toast_overlay.add_toast(
                Adw.Toast(
                    title=_(
                        "Transcript setting saved. Reopen terminals for it to take effect."
                    )
                )
            )
            return

        if key == "gtk_theme":
            # A wallpaper snapshot can temporarily override the manual choice.
            new_value = self.settings_manager.get("gtk_theme")
            # MODIFIED: This is the correct place to handle theme changes for the window.
            style_manager = Adw.StyleManager.get_default()
            if new_value == "light":
                style_manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            elif new_value in ["dark", "terminal"]:
                style_manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            else:  # "default"
                style_manager.set_color_scheme(Adw.ColorScheme.DEFAULT)

            if new_value == "terminal":
                self.settings_manager.apply_gtk_terminal_theme(self)
            else:
                self.settings_manager.remove_gtk_terminal_theme(self)

            # Always re-apply headerbar transparency as the base theme might have changed
            self.settings_manager.apply_headerbar_transparency(self.header_bar)

            # Update tooltip colors after GTK theme is fully applied
            # Use idle_add to ensure theme change has propagated
            GLib.idle_add(self._update_tooltip_colors)

        elif key == "auto_hide_sidebar":
            self.sidebar_manager.handle_auto_hide_change(new_value)
        elif key == "tab_alignment":
            self.tab_manager._update_tab_alignment()
        elif key == "background_blur":
            self.apply_background_blur()
        elif key in [
            "font",
            "color_scheme",
            "transparency",
            "headerbar_transparency",
            "line_spacing",
            "bold_is_bright",
            "cursor_shape",
            "cursor_blink",
            "text_blink_mode",
            "bidi_enabled",
            "sixel_enabled",
            "accessibility_enabled",
            "backspace_binding",
            "delete_binding",
            "cjk_ambiguous_width",
        ]:
            self.terminal_manager.apply_settings_to_all_terminals()
            if (
                key == "color_scheme"
                and self.settings_manager.get("gtk_theme") == "terminal"
            ):
                self.settings_manager.apply_gtk_terminal_theme(self)
                # Update tooltip colors when color scheme changes with terminal theme
                GLib.idle_add(self._update_tooltip_colors)
            if key in ["transparency", "headerbar_transparency"]:
                self._update_file_manager_transparency()
            if key == "font":
                self._refresh_status_bar()

        # Update headerbar buttons visibility when this setting changes
        if key == "hide_headerbar_buttons_when_maximized":
            self.ui_builder._update_headerbar_buttons_visibility()

    def _update_tooltip_colors(self):
        """Update tooltip colors based on current theme settings."""
        from .utils.tooltip_helper import get_tooltip_helper

        tooltip_helper = get_tooltip_helper()
        tooltip_helper.update_colors(use_terminal_theme=True)

    def _on_color_scheme_changed(self, dialog, idx):
        """Handle color scheme changes from the dialog."""
        self.terminal_manager.apply_settings_to_all_terminals()
        if self.settings_manager.get("gtk_theme") == "terminal":
            self.settings_manager.apply_gtk_terminal_theme(self)

        # Refresh shell input highlighter to use new color scheme palette
        try:
            from .terminal.highlighter import get_shell_input_highlighter

            highlighter = get_shell_input_highlighter()
            highlighter.refresh_settings()
        except Exception as e:
            self.logger.warning(f"Failed to refresh shell input highlighter: {e}")

    def _on_session_activated(self, session: SessionItem) -> None:
        is_valid, errors = validate_session_data(session.to_dict())
        if not is_valid:
            self._show_error_dialog(
                _("Session Validation Error"),
                _("Session validation failed:\n{errors}").format(
                    errors="\n".join(errors)
                ),
            )
            return
        if session.is_ssh() and self._should_check_host_key(session):
            self._check_host_key_then(session, lambda: self._open_session(session))
            return
        self._open_session(session)

    def _open_session(self, session: SessionItem) -> None:
        if session.is_device():
            problem = self._device_session_problem(session)
            if problem:
                self._show_error_dialog(_("Cannot Open Session"), problem)
                return
        if session.is_local() or session.is_device():
            terminal = self.tab_manager.create_local_tab(session=session)
        else:
            terminal = self.tab_manager.create_ssh_tab(session)
        if terminal is not None:
            self._focus_terminal_later(terminal)

    def _device_session_problem(self, session: SessionItem) -> Optional[str]:
        """User-facing reason a telnet/raw/serial session cannot start, if any."""
        import os

        from .terminal.device_command import DeviceCommandError, build_device_argv

        try:
            build_device_argv(session)
        except DeviceCommandError as exc:
            return str(exc)
        if session.session_type == "serial":
            device = session.serial_device
            if not os.path.exists(device):
                return _("Serial device {device} was not found.").format(device=device)
            if not os.access(device, os.R_OK | os.W_OK):
                return _(
                    "No permission to use {device}. Add your user to the group that owns it (usually 'dialout' or 'uucp') and log in again."
                ).format(device=device)
        return None

    def _should_check_host_key(self, session: SessionItem) -> bool:
        return bool(
            self.settings_manager.get("confirm_new_host_keys", True)
            and session.host
            and not session.proxy_jump
        )

    def _check_host_key_then(self, session: SessionItem, proceed) -> None:
        """Ask before trusting an unknown SSH host key, then call ``proceed``.

        Checking or scanning failures never block the connection: ssh itself
        keeps handling the host key as before.
        """
        import threading

        from .utils.host_key import is_host_known, scan_host_keys

        host, port = session.host, session.port

        def worker() -> None:
            keys = []
            if not is_host_known(host, port):
                GLib.idle_add(
                    self.toast_overlay.add_toast,
                    Adw.Toast(title=_("Checking host key…")),
                )
                keys = scan_host_keys(host, port)
            GLib.idle_add(self._on_host_key_checked, session, keys, proceed)

        threading.Thread(target=worker, daemon=True).start()

    def _on_host_key_checked(self, session: SessionItem, keys, proceed) -> bool:
        if not keys:
            proceed()
            return GLib.SOURCE_REMOVE
        from .utils.host_key import trust_host_keys

        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Unknown Host Key"),
            body=_(
                "The authenticity of host '{host}' can't be established.\n\nCompare these fingerprints with the ones given by the server administrator. Only continue if you trust this host."
            ).format(host=session.host),
            close_response="cancel",
        )
        label = Gtk.Label(
            label="\n".join(f"{k.key_type}\n{k.fingerprint}" for k in keys),
            xalign=0,
            selectable=True,
            wrap=True,
        )
        label.add_css_class("monospace")
        dialog.set_extra_child(label)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("accept", _("Accept & Save"))
        dialog.set_default_response("cancel")
        dialog.set_response_appearance("accept", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_dlg, response_id: str) -> None:
            if response_id != "accept":
                return
            try:
                trust_host_keys(keys)
            except OSError as exc:
                self._show_error_dialog(
                    _("Host Key Error"),
                    _("Could not save the host key: {error}").format(error=exc),
                )
                return
            proceed()

        dialog.connect("response", on_response)
        dialog.present()
        return GLib.SOURCE_REMOVE

    def _focus_terminal_later(self, terminal) -> None:
        """Give the new terminal the keyboard focus once the sidebar (which
        still holds it after the click/Enter) and any panel auto-hide settle."""

        def focus() -> bool:
            if terminal.get_realized() and terminal.get_mapped():
                terminal.grab_focus()
            return GLib.SOURCE_REMOVE

        for delay_ms in (50, 250):
            GLib.timeout_add(delay_ms, focus)

    def _on_terminal_focus_changed(self, terminal, _from_sidebar: bool) -> None:
        self.action_handler.refresh_stop_script_action(terminal)
        page = self.tab_manager.get_page_for_terminal(terminal)
        if not page or not hasattr(page, "content_paned"):
            return

        if page.content_paned.get_end_child():
            fm = self.tab_manager.file_managers.get(page)
            if fm:
                fm.rebind_terminal(terminal)

        # Hide search if focus changes to a different terminal
        self._hide_search_if_terminal_changed()

        # Trigger a title update to reflect the newly focused pane
        self.terminal_manager._update_title(terminal)
        if getattr(self, "status_controller", None) is not None:
            self.status_controller.refresh()

    def _on_session_opened(self, session: SessionItem, kind: str) -> None:
        """Record a connection in the history panel."""
        try:
            self.connection_history.record(session.name, session.host or "", kind)
        except Exception as exc:
            self.logger.debug(f"Could not record connection history: {exc}")

    def _on_history_session_activated(self, _panel, session_name: str) -> None:
        """Re-open a session picked from the history panel."""
        session = next(
            (item for item in self.session_store if item.name == session_name), None
        )
        if session is None:
            self.toast_overlay.add_toast(
                Adw.Toast(title=_("This session no longer exists."))
            )
            return
        self._on_session_activated(session)

    def _on_tab_changed(self, view_stack, _param):
        """Handle tab changes."""
        if not self.tab_manager.active_tab:
            return

        # Hide search when switching tabs
        self._hide_search_if_terminal_changed()

        self._sync_toggle_button_state()
        self._refresh_status_bar()
        self._update_tab_layout()
        # the focused terminal is updated after the page switch: look again then
        GLib.idle_add(
            lambda: self.action_handler.refresh_stop_script_action() or GLib.SOURCE_REMOVE
        )

    def _on_toggle_file_manager(self, button: Gtk.ToggleButton):
        """Toggle file manager for the current tab."""
        self.tab_manager.toggle_file_manager_for_active_tab(button.get_active())

    def _on_temp_files_changed(self, file_manager, count, page):
        """Handle signal from a FileManager about its temp file count."""
        if count > 0:
            self.active_temp_files[file_manager] = count
        elif file_manager in self.active_temp_files:
            del self.active_temp_files[file_manager]

        self._update_cleanup_button_visibility()
        self._populate_cleanup_popover()

    def _on_detach_tab_requested(self, page_to_detach: Adw.ViewStackPage):
        """Orchestrates detaching a tab into a new window."""
        if self.tab_manager.get_tab_count() <= 1:
            self.toast_overlay.add_toast(
                Adw.Toast(title=_("Cannot detach the last tab."))
            )
            return

        tab_widget = next(
            (
                tab
                for tab in self.tab_manager.tabs
                if self.tab_manager.pages.get(tab) == page_to_detach
            ),
            None,
        )
        if not tab_widget:
            return

        fm_to_detach = self.tab_manager.file_managers.pop(page_to_detach, None)

        # Collect and deregister all terminals from the tab
        terminals_to_move = []
        terminals_in_page = self.tab_manager.get_all_terminals_in_page(page_to_detach)
        for terminal in terminals_in_page:
            terminal_id = getattr(terminal, "terminal_id", None)
            if terminal_id:
                terminal_info = (
                    self.terminal_manager.registry.deregister_terminal_for_move(
                        terminal_id
                    )
                )
                if terminal_info:
                    terminals_to_move.append({
                        "id": terminal_id,
                        "info": terminal_info,
                        "widget": terminal,
                    })

        content = page_to_detach.get_child()
        title = tab_widget._base_title
        session = getattr(tab_widget, "session_item", None)
        session_type = session.session_type if session else "local"

        self.tab_manager.view_stack.remove(content)
        self.tab_manager.tab_bar_box.remove(tab_widget)
        self.tab_manager.tabs.remove(tab_widget)
        del self.tab_manager.pages[tab_widget]

        if self.tab_manager.active_tab == tab_widget and self.tab_manager.tabs:
            self.tab_manager.set_active_tab(self.tab_manager.tabs[-1])
        elif not self.tab_manager.tabs:
            self.tab_manager.active_tab = None
            if self.get_application():
                self.close()

        app = self.get_application()
        new_window = app.create_new_window(
            _is_for_detached_tab=True,
            detached_terminals_data=terminals_to_move,
            detached_file_manager=fm_to_detach,
        )
        new_window.tab_manager.re_attach_detached_page(
            content, title, session_type, fm_to_detach
        )

        new_window._update_tab_layout()
        new_window.present()

    # --- Search Handlers ---

    def _create_initial_tab_safe(self) -> bool:
        """Safely create initial tab, trying to restore session first."""
        try:
            if not self.state_manager.restore_session_state():
                if self.tab_manager.get_tab_count() == 0:
                    if self.initial_ssh_target:
                        self.create_ssh_tab(self.initial_ssh_target)
                    else:
                        self.tab_manager.create_initial_tab_if_empty(
                            working_directory=self.initial_working_directory,
                            execute_command=self.initial_execute_command,
                            close_after_execute=self.close_after_execute,
                        )
        except Exception as e:
            self.logger.error(f"Failed to create initial tab: {e}")
            self._show_error_dialog(
                _("Initialization Error"),
                _("Failed to initialize terminal: {error}").format(error=str(e)),
            )
        return False

    def _on_window_close_request(self, window) -> bool:
        self.logger.info("Window close request received")
        if self._force_closing:
            return Gdk.EVENT_PROPAGATE

        if len(self.get_application().get_windows()) == 1:
            policy = self.settings_manager.get("session_restore_policy", "never")
            if policy == "ask":
                self._show_save_session_dialog()
                return Gdk.EVENT_STOP
            elif policy == "always":
                self.state_manager.save_session_state()
            else:
                self.state_manager.clear_session_state()

        return self._continue_close_process()

    def _show_save_session_dialog(self):
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Save Current Session?"),
            body=_(
                "Do you want to restore these tabs the next time you open Terminal Zash?"
            ),
            close_response="cancel",
        )
        dialog.add_response("dont-save", _("Don't Save"))
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("save", _("Save and Close"))
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")

        dialog.connect("response", self._on_save_session_dialog_response)
        dialog.present()

    def _on_save_session_dialog_response(self, dialog, response_id):
        dialog.close()
        if response_id == "save":
            self.state_manager.save_session_state()
            self._continue_close_process(force_close=True)
        elif response_id == "dont-save":
            self.state_manager.clear_session_state()
            self._continue_close_process(force_close=True)

    def _continue_close_process(self, force_close=False) -> bool:
        if self.terminal_manager.has_active_ssh_sessions():
            self._show_window_ssh_close_confirmation()
            return Gdk.EVENT_STOP

        self._perform_cleanup()
        if force_close:
            self._force_closing = True
            self.close()
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def _show_window_ssh_close_confirmation(self) -> None:
        dialog = Adw.MessageDialog(
            transient_for=self,
            title=_("Close Window"),
            body=_(
                "This window has active SSH connections. Closing will disconnect them. Are you sure?"
            ),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("close", _("Close Window"))
        dialog.set_response_appearance("close", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")

        def on_response(dlg, response_id):
            if response_id == "close":
                self._force_closing = True
                self._perform_cleanup()
                self.close()
            dlg.close()

        dialog.connect("response", on_response)
        dialog.present()

    def _perform_cleanup(self) -> None:
        if self._cleanup_performed:
            return
        self._cleanup_performed = True
        if not self._ui_ready:  # closed before the interface was built
            self._init_cancelled = True
            return
        self.logger.info("Performing window cleanup")
        self.terminal_manager.cleanup_all_terminals()
        if getattr(self, "status_controller", None) is not None:
            self.status_controller.shutdown()

        if self.settings_manager.get("clear_remote_edit_files_on_exit", False):
            self.logger.info("Clearing all temporary remote edit files on exit.")
            for fm in self.tab_manager.file_managers.values():
                fm.cleanup_all_temp_files()

        for fm in self.tab_manager.file_managers.values():
            fm.shutdown(None)

        if self.tftp_server:
            self.tftp_server.stop()

        # Clean up CSS providers to prevent memory leaks
        self.settings_manager.cleanup_css_providers(self)

    def _on_tftp_server_running_changed(self, running: bool) -> None:
        def notify():
            title = _("TFTP server started.") if running else _("TFTP server stopped.")
            if hasattr(self, "ui_builder") and self.ui_builder:
                self.ui_builder.update_tftp_server_menu_state()
            if hasattr(self, "toast_overlay") and self.toast_overlay:
                self.toast_overlay.add_toast(Adw.Toast(title=title))
            return GLib.SOURCE_REMOVE

        GLib.idle_add(notify)

    def _on_tftp_server_error(self, error: Exception) -> None:
        GLib.idle_add(self._show_tftp_error, error)

    def _show_tftp_error(self, error: Exception) -> bool:
        if isinstance(error, TftpBindError):
            message = _("TFTP server bind error!")
        elif isinstance(error, TftpFileError):
            message = _("TFTP server file error!")
        elif isinstance(error, TftpNetworkError):
            message = _("TFTP server network error!")
        else:
            message = _("TFTP server error!")

        dialog = Adw.MessageDialog(
            transient_for=self,
            title=_("Warning"),
            body=message,
        )
        dialog.add_response("ok", _("OK"))
        dialog.present()
        return GLib.SOURCE_REMOVE

    def destroy(self) -> None:
        self._perform_cleanup()
        super().destroy()

    # --- Public API & Helpers ---

    def create_local_tab(
        self,
        working_directory: Optional[str] = None,
        execute_command: Optional[str] = None,
        close_after_execute: bool = False,
    ):
        """Public method to create a local tab."""
        return self.tab_manager.create_local_tab(
            working_directory=working_directory,
            execute_command=execute_command,
            close_after_execute=close_after_execute,
        )

    def create_ssh_tab(self, ssh_target: str):
        """Public method to parse an SSH target string and create a tab."""
        try:
            # Robust parsing for [user@]host[:port][/path]
            remote_path = None
            if "/" in ssh_target:
                connection_part, remote_path_part = ssh_target.split("/", 1)
                remote_path = "/" + remote_path_part
            else:
                connection_part = ssh_target

            user_host_port = connection_part
            if "@" in connection_part:
                user, user_host_port = connection_part.split("@", 1)
            else:
                user = ""

            if ":" in user_host_port:
                host, port_str = user_host_port.rsplit(":", 1)
                port = int(port_str)
            else:
                host = user_host_port
                port = 22

            session_name = f"{user}@{host}" if user else host

            session = SessionItem(
                name=session_name, session_type="ssh", user=user, host=host, port=port
            )
            initial_command = f"cd '{remote_path}'" if remote_path else None
            return self.tab_manager.create_ssh_tab(
                session, initial_command=initial_command
            )
        except Exception as e:
            self.logger.error(f"Failed to parse SSH target '{ssh_target}': {e}")
            self._show_error_dialog(
                _("Invalid SSH Target"),
                _("Could not parse the provided SSH connection string."),
            )

    def create_execute_tab(
        self, command: str, working_directory: Optional[str], close_after: bool
    ):
        """Public method to create a tab that executes a command."""
        return self.tab_manager.create_local_tab(
            working_directory=working_directory,
            execute_command=command,
            close_after_execute=close_after,
        )

    def refresh_tree(self) -> None:
        self.session_tree.refresh_tree()
        self.sidebar_manager.update_sidebar_sizes()

    def _update_tab_layout(self):
        """Show the tab bar whenever a tab exists so the header never re-flows.

        The plain title is only shown while the window has no tabs.
        """
        tab_count = self.tab_manager.get_tab_count()
        self.set_title(_("Terminal Zash"))
        if getattr(self, "session_tree", None) is not None:
            GLib.idle_add(self.session_tree.refresh_if_connections_changed)

        if tab_count >= 1:
            self.title_stack.set_visible_child_name("tabs-view")
        else:
            self.title_stack.set_visible_child_name("title-view")
            self.single_tab_title_widget.set_title(_("Terminal Zash"))

    def _refresh_status_bar(self):
        if getattr(self, "status_controller", None) is not None:
            self.status_controller.refresh()

    def _sync_toggle_button_state(self):
        """Synchronize toggle button state with file manager visibility."""
        if not self.tab_manager.active_tab:
            self.file_manager_button.set_active(False)
            return

        page = self.tab_manager.pages.get(self.tab_manager.active_tab)
        if page and hasattr(page, "content_paned"):
            is_visible = page.content_paned.get_end_child() is not None
            if self.file_manager_button.get_active() != is_visible:
                self.file_manager_button.set_active(is_visible)
        else:
            self.file_manager_button.set_active(False)

    def _show_error_dialog(self, title: str, message: str) -> None:
        dialog = Adw.MessageDialog(transient_for=self, title=title, body=message)
        dialog.add_response("ok", _("OK"))
        dialog.present()

    def _on_terminal_exit(self, terminal, child_status, identifier):
        if getattr(self, "ai_assistant", None):
            self.ai_assistant.clear_conversation_for_terminal(terminal)

    def _on_ssh_file_dropped(self, terminal_id, local_paths, session, ssh_target):
        """Handle files dropped on SSH terminal - open file manager and let it handle upload."""
        from pathlib import Path
        from urllib.parse import unquote, urlparse

        self.logger.info(
            f"SSH file drop: {len(local_paths)} files for terminal {terminal_id}"
        )

        # Get the terminal and its page
        terminal = self.terminal_manager.registry.get_terminal(terminal_id)
        if not terminal:
            self.logger.warning(f"Terminal {terminal_id} not found for file drop")
            return

        # Get the page for this specific terminal
        page = self.tab_manager.get_page_for_terminal(terminal)
        if not page:
            self.logger.warning(f"Page not found for terminal {terminal_id}")
            return

        # Get file manager for this specific page
        fm = self.tab_manager.file_managers.get(page)

        # Try to get the current remote directory from the terminal
        remote_dir = None
        try:
            uri = terminal.get_current_directory_uri()
            if uri:
                parsed_uri = urlparse(uri)
                if parsed_uri.scheme == "file":
                    remote_dir = unquote(parsed_uri.path)
                    self.logger.info(f"Got remote directory from OSC7: {remote_dir}")
        except Exception as e:
            self.logger.debug(f"Could not get terminal directory URI: {e}")

        # Debug logging
        self.logger.debug(
            f"File drop check: fm={fm is not None}, "
            f"is_remote={fm._is_remote_session() if fm else 'N/A'}, "
            f"session_item={fm.session_item if fm else 'N/A'}"
        )

        if fm and fm._is_remote_session() and not getattr(fm, "_is_rebinding", False):
            # File manager is available and connected to remote session
            if remote_dir:
                fm.current_path = remote_dir
            paths = [Path(p) for p in local_paths]
            fm._show_upload_confirmation_dialog(paths)
            self.logger.info(
                f"Upload initiated for {len(paths)} files via file manager"
            )
        else:
            # File manager not ready - store pending drop info first
            self._pending_drop_files = local_paths
            self._pending_drop_remote_dir = remote_dir
            self._pending_drop_session = session
            self._pending_drop_ssh_target = ssh_target
            self._pending_drop_terminal_id = terminal_id
            self._pending_drop_page = page
            self._pending_drop_attempts = 0
            self._pending_drop_terminal = terminal  # Store terminal reference

            # Ensure file manager panel is visible
            if not self.file_manager_button.get_active():
                self.file_manager_button.set_active(True)

            # After activation, force rebind to the correct terminal
            # The FM might have been bound to a different terminal by toggle
            fm = self.tab_manager.file_managers.get(page)
            if fm:
                self.logger.info(
                    f"Force rebinding FM to drop target terminal {terminal_id}"
                )
                fm.rebind_terminal(terminal)

            # Schedule upload check after file manager is ready
            GLib.timeout_add(300, self._check_pending_drop_upload)

    def _check_pending_drop_upload(self):
        """Check if file manager is ready and process pending drop upload."""
        from pathlib import Path

        if not hasattr(self, "_pending_drop_files") or not self._pending_drop_files:
            return False  # Stop timeout

        # Limit retries to prevent infinite loops
        self._pending_drop_attempts = getattr(self, "_pending_drop_attempts", 0) + 1
        if self._pending_drop_attempts > 30:  # 9 seconds max wait
            self.logger.warning(
                "Timed out waiting for file manager to be ready for upload"
            )
            self._clear_pending_drop()
            return False

        # Get file manager for the specific page where drop occurred
        page = getattr(self, "_pending_drop_page", None)
        if not page:
            self.logger.warning("No page stored for pending drop")
            self._clear_pending_drop()
            return False

        fm = self.tab_manager.file_managers.get(page)

        # Check if file manager exists
        if not fm:
            self.logger.debug(
                f"Attempt {self._pending_drop_attempts}: File manager not yet created"
            )
            return True  # Continue waiting

        # Check if rebinding is still in progress
        if getattr(fm, "_is_rebinding", False):
            self.logger.debug(
                f"Attempt {self._pending_drop_attempts}: File manager still rebinding"
            )
            return True  # Continue waiting

        # Check if session is properly set
        if not fm.session_item:
            self.logger.debug(
                f"Attempt {self._pending_drop_attempts}: Session item not set"
            )
            return True  # Continue waiting

        # Check if it's a remote session
        if not fm._is_remote_session():
            session_type = fm.session_item.session_type if fm.session_item else "None"
            self.logger.debug(
                f"Attempt {self._pending_drop_attempts}: Not remote session, "
                f"session_type={session_type}"
            )
            # Only attempt rebind once every 5 attempts to allow previous rebind to complete
            if self._pending_drop_attempts % 5 == 1:
                terminal = getattr(self, "_pending_drop_terminal", None)
                if not terminal:
                    terminal = self.terminal_manager.registry.get_terminal(
                        getattr(self, "_pending_drop_terminal_id", None)
                    )
                if terminal:
                    self.logger.info(
                        f"Rebinding FM to terminal (attempt {self._pending_drop_attempts})"
                    )
                    fm.rebind_terminal(terminal)
            return True  # Continue waiting

        # File manager is ready - proceed with upload
        self.logger.info(
            f"File manager ready after {self._pending_drop_attempts} attempts"
        )

        if self._pending_drop_remote_dir:
            fm.current_path = self._pending_drop_remote_dir

        paths = [Path(p) for p in self._pending_drop_files]
        fm._show_upload_confirmation_dialog(paths)
        self.logger.info(
            f"Pending upload initiated for {len(paths)} files via file manager"
        )

        self._clear_pending_drop()
        return False  # Stop timeout

    def _clear_pending_drop(self):
        """Clear all pending drop state."""
        self._pending_drop_files = None
        self._pending_drop_remote_dir = None
        self._pending_drop_session = None
        self._pending_drop_ssh_target = None
        self._pending_drop_terminal_id = None
        self._pending_drop_page = None
        self._pending_drop_terminal = None
        self._pending_drop_attempts = 0

    def _on_quit_application_requested(self) -> None:
        """Close this window after its last shell exited.

        Only this window goes away; GTK ends the application when the final
        window closes, so other windows keep running.
        """
        self.destroy()

    def _update_file_manager_transparency(self):
        """Update transparency for all file managers and AI panel when settings change."""
        # Apply headerbar transparency to main window
        if hasattr(self, "header_bar"):
            self.settings_manager.apply_headerbar_transparency(self.header_bar)

        for file_manager in self.tab_manager.file_managers.values():
            try:
                file_manager._apply_background_transparency()
                # Also update headerbar transparency for any open dialogs
                if (
                    hasattr(file_manager, "transfer_history_window")
                    and file_manager.transfer_history_window
                ):
                    self.settings_manager.apply_headerbar_transparency(
                        file_manager.transfer_history_window.header_bar
                    )
            except Exception as e:
                self.logger.warning(f"Failed to update file manager transparency: {e}")

        # Update AI chat panel transparency
        if hasattr(self, "ui_builder") and self.ui_builder.ai_chat_panel:
            try:
                self.ui_builder.ai_chat_panel.update_transparency()
            except Exception as e:
                self.logger.warning(f"Failed to update AI chat panel transparency: {e}")

    def _on_new_tab_clicked(self, _button) -> None:
        self.action_handler.new_local_tab(None, None)

    def _update_cleanup_button_visibility(self):
        """Show or hide the cleanup button based on the total count of temp files."""
        total_count = sum(self.active_temp_files.values())
        self.cleanup_button.set_visible(total_count > 0)

    def _populate_cleanup_popover(self):
        """Dynamically build the list of temporary files for the popover."""
        if self.cleanup_popover.get_child():
            self.cleanup_popover.set_child(None)

        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            margin_top=10,
            margin_bottom=10,
            margin_start=10,
            margin_end=10,
        )
        scrolled = Gtk.ScrolledWindow(
            propagate_natural_height=True, propagate_natural_width=True
        )
        content_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scrolled.set_child(content_container)

        has_files = False
        all_files = []
        for fm in self.tab_manager.file_managers.values():
            all_files.extend(fm.get_temp_files_info())

        if all_files:
            has_files = True
            group = Adw.PreferencesGroup()
            content_container.append(group)
            for info in all_files:
                row = Adw.ActionRow(
                    title=info["remote_path"], subtitle=info["session_name"]
                )
                row.set_title_selectable(True)
                remove_button = Gtk.Button(
                    css_classes=["flat", "circular"],
                    tooltip_text=_("Remove this temporary file"),
                )
                remove_button.set_child(icon_image("edit-delete-symbolic"))

                # Find the correct file manager instance to call cleanup on
                fm_to_call = next(
                    (
                        fm
                        for fm in self.tab_manager.file_managers.values()
                        if fm.session_item.name == info["session_name"]
                    ),
                    None,
                )

                if fm_to_call:
                    edit_key = (info["session_name"], info["remote_path"])
                    remove_button.connect(
                        "clicked",
                        lambda _,
                        fm_instance=fm_to_call,
                        key=edit_key: self._on_clear_single_temp_file_clicked(
                            fm_instance, key
                        ),
                    )
                row.add_suffix(remove_button)
                group.add(row)

        if not has_files:
            content_container.append(Gtk.Label(label=_("No temporary files found.")))

        clear_button = Gtk.Button(
            label=_("Clear All Temporary Files"),
            css_classes=["destructive-action", "pill"],
            halign=Gtk.Align.CENTER,
            margin_top=10,
        )
        clear_button.connect("clicked", self._on_clear_all_temp_files_clicked)
        clear_button.set_sensitive(has_files)

        box.append(scrolled)
        box.append(clear_button)
        self.cleanup_popover.set_child(box)

    def _on_clear_single_temp_file_clicked(self, file_manager, edit_key):
        """Callback to clear a single temporary file and its directory."""
        file_manager.cleanup_all_temp_files(edit_key)
        self._populate_cleanup_popover()

    def _on_clear_all_temp_files_clicked(self, button):
        """Show confirmation and then clear all temp files."""
        self.cleanup_popover.popdown()
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Clear All Temporary Files?"),
            body=_(
                "This will remove all locally downloaded files for remote editing. "
                "Any unsaved changes in your editor will be lost. This action cannot be undone."
            ),
            close_response="cancel",
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("clear", _("Clear All"))
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_clear_all_confirm)
        dialog.present()

    def _on_clear_all_confirm(self, dialog, response_id):
        dialog.close()
        if response_id == "clear":
            self.logger.info("User confirmed clearing all temporary files.")
            for fm in self.tab_manager.file_managers.values():
                fm.cleanup_all_temp_files()

    def _on_tab_bar_scroll(self, controller, dx, dy):
        """Handles scroll events on the tab bar to move it horizontally."""
        adjustment = self.scrolled_tab_bar.get_hadjustment()
        if not adjustment:
            return Gdk.EVENT_PROPAGATE
        delta = dy + dx

        scroll_amount = delta * 30

        current_value = adjustment.get_value()
        new_value = current_value + scroll_amount

        lower = adjustment.get_lower()
        upper = adjustment.get_upper() - adjustment.get_page_size()
        new_value = max(lower, min(new_value, upper))

        adjustment.set_value(new_value)

        return Gdk.EVENT_STOP

    def _show_command_manager_dialog(self):
        """Creates and shows the Command Manager dialog, or closes it if already visible."""
        if self.command_manager_dialog is None:
            # Lazy import - only load when the dialog is first opened
            from .ui.dialogs.command_manager_dialog import CommandManagerDialog

            self.command_manager_dialog = CommandManagerDialog(
                self, self.settings_manager
            )
            self.command_manager_dialog.connect(
                "command-selected", self._on_command_selected_from_manager
            )
        if self.command_manager_dialog.get_mapped():
            self.command_manager_dialog.close()
        else:
            self.command_manager_dialog.present()

    def send_string_to_terminal(self, terminal, text: str, execute: bool) -> None:
        """Send ``text`` with escape sequences and ``\\p`` pauses interpreted."""
        from .terminal.send_string import parse_send_string

        steps = parse_send_string(text)
        if execute:
            steps.append(b"\n")

        def run(index: int) -> None:
            while index < len(steps):
                step = steps[index]
                index += 1
                if isinstance(step, float):
                    GLib.timeout_add(int(step * 1000), lambda i=index: run(i) or False)
                    return
                terminal.feed_child(step)

        run(0)
        terminal.grab_focus()

    def _on_command_selected_from_manager(
        self, dialog, command_text: str, execute: bool
    ):
        """Callback for when a command is selected from the Command Manager."""
        terminal = self.tab_manager.get_selected_terminal()
        if terminal:
            if execute:
                # Execute the command (add newline)
                command_bytes = command_text.encode("utf-8") + b"\n"
                terminal.feed_child(command_bytes)
            else:
                # Use bracketed paste to insert command without auto-executing
                paste_data = b"\x1b[200~" + command_text.encode("utf-8") + b"\x1b[201~"
                terminal.feed_child(paste_data)
            terminal.grab_focus()
        else:
            self.toast_overlay.add_toast(
                Adw.Toast(title=_("No active terminal to send command to."))
            )

    def move_layout(self, layout_name: str, old_folder: str, new_folder: str) -> None:
        """Delegate layout move operation to state manager.

        Args:
            layout_name: Name of the layout to move.
            old_folder: Current folder path of the layout.
            new_folder: Target folder path for the layout.
        """
        self.state_manager.move_layout(layout_name, old_folder, new_folder)

    # ─── Command Toolbar Methods ────────────────────────────────────────────

    def refresh_command_toolbar(self) -> None:
        """Refresh the command toolbar with current pinned commands."""
        if hasattr(self.ui_builder, "_populate_command_toolbar"):
            self.ui_builder._populate_command_toolbar(self.ui_builder._toolbar_inner)

    def execute_toolbar_command(self, command) -> None:
        """Execute a command from the toolbar.

        Args:
            command: CommandButton object to execute.
        """
        from .data.command_manager_models import ExecutionMode
        from .ui.dialogs.command_manager_dialog import CommandFormDialog

        terminal = self.tab_manager.get_selected_terminal()

        if command.execution_mode == ExecutionMode.SHOW_DIALOG:
            # Show form dialog first
            dialog = CommandFormDialog(
                self, command, send_to_all=False, settings_manager=self.settings_manager
            )
            dialog.connect("command-ready", self._on_toolbar_form_command_ready)
            dialog.present()
        else:
            # Build command directly
            cmd_text = command.command_template
            execute = command.execution_mode == ExecutionMode.INSERT_AND_EXECUTE

            if terminal and command.send_string_escapes:
                self.send_string_to_terminal(terminal, cmd_text, execute)
            elif terminal:
                if execute:
                    command_bytes = cmd_text.encode("utf-8") + b"\n"
                    terminal.feed_child(command_bytes)
                else:
                    paste_data = b"\x1b[200~" + cmd_text.encode("utf-8") + b"\x1b[201~"
                    terminal.feed_child(paste_data)
                terminal.grab_focus()
            else:
                self.toast_overlay.add_toast(
                    Adw.Toast(title=_("No active terminal to send command to."))
                )

    def _on_toolbar_form_command_ready(
        self, dialog, command: str, execute: bool, send_to_all: bool
    ):
        """Handle command ready from toolbar form dialog."""
        if send_to_all:
            all_terminals = self.tab_manager.get_all_terminals_across_tabs()
            for terminal in all_terminals:
                if execute:
                    terminal.feed_child(command.encode("utf-8") + b"\n")
                else:
                    paste_data = b"\x1b[200~" + command.encode("utf-8") + b"\x1b[201~"
                    terminal.feed_child(paste_data)
            if all_terminals:
                all_terminals[-1].grab_focus()
        else:
            terminal = self.tab_manager.get_selected_terminal()
            if terminal:
                if execute:
                    terminal.feed_child(command.encode("utf-8") + b"\n")
                else:
                    paste_data = b"\x1b[200~" + command.encode("utf-8") + b"\x1b[201~"
                    terminal.feed_child(paste_data)
                terminal.grab_focus()
            else:
                self.toast_overlay.add_toast(
                    Adw.Toast(title=_("No active terminal to send command to."))
                )
