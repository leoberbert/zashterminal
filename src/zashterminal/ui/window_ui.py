# zashterminal/ui/window_ui.py

import os
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import gi

gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk, Pango

from ..data.command_manager_models import (
    get_command_button_manager,
)
from ..utils.icons import icon_button, icon_image
from ..utils.logger import get_logger
from ..utils.tooltip_helper import init_tooltip_helper
from ..utils.translation_utils import _

# Lazy import for menus - only loaded when main menu is first shown
# from .menus import MainApplicationMenu

if TYPE_CHECKING:
    from ..window import ZashTerminalWindow

# Path to CSS styles directory
_STYLES_DIR = Path(__file__).parent.parent / "data" / "styles"


class WindowUIBuilder:
    """
    Builds and assembles the GTK/Adw widgets for the main application window.

    This class is responsible for the construction of the UI, separating the
    'what' (the widgets) from the 'how' (the event logic in ZashTerminalWindow).
    """

    def __init__(self, window: "ZashTerminalWindow"):
        self.window = window
        self.logger = get_logger("zashterminal.ui.builder")
        self.settings_manager = window.settings_manager
        self.tab_manager = window.tab_manager
        self.session_tree = window.session_tree

        # Get the application for shortcut lookups
        app = window.get_application()

        # Initialize tooltip helper for custom tooltips (global singleton)
        self.tooltip_helper = init_tooltip_helper(self.settings_manager, app)

        # WM settings for dynamic button layout (may not exist on all DEs like KDE)
        self.wm_settings = None
        self._wm_button_layout = ":"  # Default: colon only = no buttons
        self._kde_borderless_maximized = False  # KDE-specific setting
        self._is_kde = os.environ.get("XDG_CURRENT_DESKTOP", "").upper() in ("KDE", "PLASMA")

        # Try to read GNOME WM settings (works on GNOME and some GTK-based DEs)
        try:
            self.wm_settings = Gio.Settings.new("org.gnome.desktop.wm.preferences")
            self._wm_button_layout = self.wm_settings.get_string("button-layout")
            self.wm_settings.connect(
                "changed::button-layout", self._on_button_layout_changed
            )
        except Exception:
            # Schema not available (e.g., on KDE without GNOME settings)
            self.logger.debug(
                "org.gnome.desktop.wm.preferences not available, "
                "using default button behavior"
            )

        # On KDE, check kwinrc for BorderlessMaximizedWindows setting
        if self._is_kde:
            self._kde_borderless_maximized = self._check_kde_borderless_maximized()
            self.logger.debug(
                f"KDE detected, BorderlessMaximizedWindows={self._kde_borderless_maximized}"
            )

        # Track headerbar buttons visibility state
        self._headerbar_buttons_hidden = False

        # Connect to window maximized state changes
        self.window.connect("notify::maximized", self._on_maximized_changed)

        # --- Widgets to be created and exposed ---
        self.header_bar = None
        self.split_view = None
        self.flap = None
        self.sidebar_box = None
        self.sidebar_frame = None  # Rounded card around the side panel
        self.sidebar_popover = None
        self.pin_sidebar_button = None
        self.sidebar_content_stack = None
        self.inline_context_menu_box = None
        self.toggle_sidebar_button = None
        self.file_manager_button = None
        self.command_manager_button = None
        self.cleanup_button = None
        self.scrolled_tab_bar = None
        self.single_tab_title_widget = None
        self.title_stack = None
        self.toast_overlay = None
        self.search_bar = None
        self.search_button = None
        self.broadcast_bar = None
        self.broadcast_button = None
        self.broadcast_entry = None
        self.broadcast_scope_combo = None
        self.terminal_search_entry = None  # Renamed for clarity
        self.sidebar_search_entry = None  # Renamed for clarity
        self.search_prev_button = None
        self.search_next_button = None
        self.case_sensitive_switch = None
        self.regex_switch = None
        self.search_all_tabs_switch = None
        self.search_occurrence_label = None
        self.add_session_button = None
        self.add_folder_button = None
        self.edit_button = None
        self.save_layout_button = None
        self.remove_button = None
        self.menu_button = None
        self.new_tab_button = None
        self.ai_assistant_button = None
        self.ai_chat_panel = None
        self.ai_paned = None
        self.command_toolbar = None  # Toolbar for pinned commands

    def build_ui(self):
        """Constructs the entire UI and sets it on the parent window."""
        self._setup_styles()
        main_box = self._setup_main_structure()
        self.window.set_content(main_box)
        self.logger.info("Main window UI constructed successfully.")

    def _setup_styles(self) -> None:
        """Applies application-wide CSS for various custom widgets."""
        # Load main window styles
        provider = Gtk.CssProvider()
        css_file = _STYLES_DIR / "window.css"

        if css_file.exists():
            provider.load_from_path(str(css_file))
            self.logger.debug(f"Loaded CSS styles from {css_file}")
        else:
            self.logger.warning(f"CSS file not found: {css_file}")

        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        # Load shared component styles (color indicators, code containers, etc.)
        components_provider = Gtk.CssProvider()
        components_css = _STYLES_DIR / "components.css"

        if components_css.exists():
            components_provider.load_from_path(str(components_css))
            self.logger.debug(f"Loaded component CSS from {components_css}")

        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            components_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        # Load dialog styles (command manager, command guide, etc.)
        dialogs_provider = Gtk.CssProvider()
        dialogs_css = _STYLES_DIR / "dialogs.css"

        if dialogs_css.exists():
            dialogs_provider.load_from_path(str(dialogs_css))
            self.logger.debug(f"Loaded dialog CSS from {dialogs_css}")

        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            dialogs_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        # Redesign: activity rail, session cards, tab strip, banner, status bar
        redesign_css = _STYLES_DIR / "redesign.css"
        if redesign_css.exists():
            redesign_provider = Gtk.CssProvider()
            redesign_provider.load_from_path(str(redesign_css))
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(),
                redesign_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

        # Shared visual identity, after the per-area stylesheets so it wins ties
        aurora_css = _STYLES_DIR / "aurora.css"
        if aurora_css.exists():
            aurora_provider = Gtk.CssProvider()
            aurora_provider.load_from_path(str(aurora_css))
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(),
                aurora_provider,
                # Above the generated theme CSS (USER priority), which would
                # otherwise repaint headings and menu labels.
                Gtk.STYLE_PROVIDER_PRIORITY_USER + 10,
            )

        # Separate provider for window borders (conditional on maximized state)
        self.border_provider = Gtk.CssProvider()
        self._update_border_css()
        # MODIFIED: Apply provider directly to the window, not globally
        self.window.get_style_context().add_provider(
            self.border_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _setup_main_structure(self) -> Gtk.Box:
        """Sets up the main window structure (header, search bar, flap, content)."""
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.header_bar = self._create_header_bar()
        main_box.append(self.header_bar)

        # Create the SearchBar
        self.search_bar = Gtk.SearchBar()
        search_box = Gtk.Box(spacing=6)
        self.terminal_search_entry = Gtk.SearchEntry(hexpand=True)
        self.search_bar.connect_entry(self.terminal_search_entry)
        self.search_prev_button = icon_button("go-up-symbolic")
        self.search_next_button = icon_button("go-down-symbolic")
        self.tooltip_helper.add_tooltip(self.search_prev_button, _("Previous match"))
        self.tooltip_helper.add_tooltip(self.search_next_button, _("Next match"))

        # Create the BroadcastBar
        self.broadcast_bar = Gtk.SearchBar()
        self.broadcast_bar.add_css_class("broadcast-bar")
        broadcast_box = Gtk.Box(spacing=6)
        self.broadcast_scope_combo = Gtk.DropDown.new_from_strings(
            [
                _("This pane"),
                _("Group"),
                _("All panes"),
                _("Select…"),
            ]
        )
        self.broadcast_scope_combo.set_tooltip_text(
            _(
                "This pane: only the focused terminal. "
                "Group: all panes whose session Broadcast Group matches the focused one "
                "(set it in Edit Session). "
                "All panes: every open terminal (asks to confirm). "
                "Select…: choose manually."
            )
        )
        broadcast_box.append(self.broadcast_scope_combo)
        self.broadcast_entry = Gtk.Entry(
            hexpand=True,
            placeholder_text=_("Type your command here and press ENTER..."),
        )
        self.broadcast_entry.add_css_class("broadcast-entry")
        self.broadcast_entry.set_icon_from_icon_name(Gtk.EntryIconPosition.PRIMARY, "utilities-terminal-symbolic")
        broadcast_box.append(self.broadcast_entry)
        # Live summary of who will receive the command (scope-dependent)
        self.broadcast_targets_label = Gtk.Label(
            css_classes=["dim-label"],
            ellipsize=Pango.EllipsizeMode.END,
            max_width_chars=40,
        )
        broadcast_box.append(self.broadcast_targets_label)
        self.broadcast_bar.set_child(broadcast_box)
        main_box.append(self.broadcast_bar)

        # Search occurrence counter
        self.search_occurrence_label = Gtk.Label()
        self.search_occurrence_label.add_css_class("dim-label")
        self.tooltip_helper.add_tooltip(
            self.search_occurrence_label, _("Current occurrence")
        )

        # Case sensitive switch
        self.case_sensitive_switch = Gtk.Switch()
        self.tooltip_helper.add_tooltip(
            self.case_sensitive_switch, _("Case sensitive search")
        )
        case_sensitive_box = Gtk.Box(spacing=6)
        case_sensitive_label = Gtk.Label(label=_("Case sensitive"))
        case_sensitive_box.append(case_sensitive_label)
        case_sensitive_box.append(self.case_sensitive_switch)

        # Regex switch
        self.regex_switch = Gtk.Switch()
        self.tooltip_helper.add_tooltip(self.regex_switch, _("Use regular expressions"))
        regex_box = Gtk.Box(spacing=6)
        regex_label = Gtk.Label(label=_("Regex"))
        regex_box.append(regex_label)
        regex_box.append(self.regex_switch)

        # All tabs switch — search across every open terminal pane
        self.search_all_tabs_switch = Gtk.Switch()
        self.tooltip_helper.add_tooltip(
            self.search_all_tabs_switch,
            _("Search in all tabs and panes; Next/Previous jumps between them"),
        )
        all_tabs_box = Gtk.Box(spacing=6)
        all_tabs_label = Gtk.Label(label=_("All tabs"))
        all_tabs_box.append(all_tabs_label)
        all_tabs_box.append(self.search_all_tabs_switch)

        search_box.append(self.terminal_search_entry)
        search_box.append(self.search_occurrence_label)
        search_box.append(case_sensitive_box)
        search_box.append(regex_box)
        search_box.append(all_tabs_box)
        search_box.append(self.search_prev_button)
        search_box.append(self.search_next_button)
        self.search_bar.set_child(search_box)
        main_box.append(self.search_bar)

        # Create the command toolbar for pinned commands
        self.command_toolbar = self._create_command_toolbar()
        main_box.append(self.command_toolbar)

        # Sessions panel: docked when pinned, overlay when the pin is released.
        self.split_view = Adw.OverlaySplitView()
        self.split_view.set_sidebar_position(Gtk.PackType.START)
        self.split_view.set_sidebar_width_unit(Adw.LengthUnit.PX)
        self.split_view.set_min_sidebar_width(260)
        self.split_view.set_max_sidebar_width(340)
        self.split_view.set_enable_show_gesture(False)
        self.split_view.set_enable_hide_gesture(False)
        self.split_view.set_vexpand(True)
        self.split_view.add_css_class("zash-split")
        self.sidebar_box = self._create_sidebar()
        # Sessions/History/Monitor panel as a rounded card, docked (pinned)
        # or floating over the terminal (unpinned); see redesign.css
        self.sidebar_frame = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, css_classes=["sidebar-frame"]
        )
        self.sidebar_frame.set_overflow(Gtk.Overflow.HIDDEN)
        self.sidebar_box.set_vexpand(True)
        self.sidebar_frame.append(self.sidebar_box)
        self.split_view.set_sidebar(self.sidebar_frame)
        # The split view's own pane around the card changes classes across
        # libadwaita versions (.sidebar-pane / .background / .overlay-pane),
        # so tag it with a stable one for redesign.css and ThemeEngine
        self.sidebar_frame.get_parent().add_css_class("zash-side-pane")
        # Track pin state here, where the split view is built, so the card
        # styling never depends on another component having run
        self.split_view.connect("notify::collapsed", self._on_split_collapsed_changed)
        self._on_split_collapsed_changed()
        self.split_view.set_content(self._create_content_area())

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, vexpand=True)
        body.append(self._create_activity_rail())
        self.split_view.set_hexpand(True)
        body.append(self.split_view)
        main_box.append(body)
        return main_box

    def _create_header_bar(self) -> Adw.HeaderBar:
        """Create the header bar with controls."""
        header_bar = Adw.HeaderBar(css_classes=["main-header-bar"])

        # Assign to window early so menus can access it
        self.window.header_bar = header_bar

        # Create buttons (tooltips are added via tooltip_helper below)
        # One header toggle hides and restores the activity rail
        self.rail_toggle_button = Gtk.ToggleButton()
        self.rail_toggle_button.set_child(icon_image("sidebar-rail-symbolic"))
        self.rail_toggle_button.set_focus_on_click(False)
        self.rail_toggle_button.connect(
            "toggled", lambda b: self._set_rail_visible(b.get_active())
        )
        header_bar.pack_start(self.rail_toggle_button)

        self.toggle_sidebar_button = Gtk.ToggleButton()
        self.toggle_sidebar_button.set_child(icon_image("computer-symbolic"))
        self.toggle_sidebar_button.add_css_class("sidebar-toggle-button")

        self.file_manager_button = Gtk.ToggleButton()
        self.file_manager_button.set_child(icon_image("folder-open-symbolic"))

        # Command Manager button
        self.command_manager_button = Gtk.Button()
        self.command_manager_button.set_child(icon_image("utilities-terminal-symbolic"))
        self.command_manager_button.set_action_name("win.show-command-manager")

        # Add the new search button
        self.search_button = Gtk.ToggleButton()
        self.search_button.set_child(icon_image("edit-find-symbolic"))

        # Broadcast: type once, send to the chosen panes (also reachable from
        # the Command Manager and Ctrl+Shift+B).
        self.broadcast_button = Gtk.ToggleButton()
        self.broadcast_button.set_child(
            icon_image("broadcast-symbolic", use_bundled=True)
        )

        self.ai_assistant_button = Gtk.Button()
        self.ai_assistant_button.set_child(
            icon_image("avatar-default-symbolic", use_bundled=False)
        )  # System icon
        self.ai_assistant_button.add_css_class("flat")
        self.ai_assistant_button.connect(
            "clicked", lambda _btn: self.window._on_ai_assistant_requested()
        )
        # Set initial visibility based on settings
        ai_enabled = self.settings_manager.get("ai_assistant_enabled", False)
        self.ai_assistant_button.set_visible(ai_enabled)

        self.cleanup_button = Gtk.MenuButton(visible=False)
        self.cleanup_button.set_child(icon_image("user-trash-symbolic"))
        self.cleanup_button.add_css_class("destructive-action")
        self.cleanup_button.add_css_class("flat")
        self.cleanup_popover = Gtk.Popover()
        self.cleanup_popover.add_css_class("zashterminal-popover")
        self.cleanup_button.set_popover(self.cleanup_popover)

        # Hide tooltip when cleanup popover is shown
        self.cleanup_popover.connect("show", lambda p: self.tooltip_helper.hide())

        self.menu_button = Gtk.MenuButton()
        self.menu_button.set_child(icon_image("open-menu-symbolic"))
        self.menu_button.add_css_class("flat")
        # Lazy initialization: popover is created on first activation
        self._main_menu_popover = None
        self._setup_lazy_menu_popover()

        self.new_tab_button = icon_button("tab-new-symbolic")
        self.new_tab_button.connect("clicked", self.window._on_new_tab_clicked)
        self.new_tab_button.add_css_class("flat")
        self.new_tab_button.add_css_class("zash-new-tab")

        # Add custom tooltips to header bar buttons (with dynamic shortcuts where applicable)
        self.tooltip_helper.add_tooltip_with_shortcut(
            self.toggle_sidebar_button, _("Sessions Panel"), "toggle-sidebar"
        )
        self.tooltip_helper.add_tooltip_with_shortcut(
            self.file_manager_button, _("File Manager"), "toggle-file-manager"
        )
        self.tooltip_helper.add_tooltip_with_shortcut(
            self.command_manager_button, _("Command Manager"), "show-command-manager"
        )
        self.tooltip_helper.add_tooltip_with_shortcut(
            self.search_button, _("Search in Terminal"), "toggle-search"
        )
        self.tooltip_helper.add_tooltip_with_shortcut(
            self.broadcast_button, _("Broadcast Command"), "toggle-broadcast"
        )
        self.tooltip_helper.add_tooltip_with_shortcut(
            self.ai_assistant_button, _("Ask AI Assistant"), "ai-assistant"
        )
        self.tooltip_helper.add_tooltip(
            self.cleanup_button, _("Manage Temporary Files")
        )
        self.tooltip_helper.add_tooltip(self.menu_button, _("Main Menu"))
        self.tooltip_helper.add_tooltip_with_shortcut(
            self.new_tab_button, _("New Tab"), "new-local-tab"
        )

        self._pack_header_buttons(
            header_bar, self._window_controls_on_left(self.wm_settings)
        )

        self.scrolled_tab_bar = Gtk.ScrolledWindow(
            name="scrolled_tab_bar",
            propagate_natural_height=True,
            hexpand=True,
        )
        self.scrolled_tab_bar.add_css_class("scrolled-tab-bar")
        self.scrolled_tab_bar.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        # "+" sits right after the last tab and scrolls with them
        tab_row = Gtk.Box(spacing=4, halign=Gtk.Align.START)
        tab_row.append(self.tab_manager.get_tab_bar())
        tab_row.append(self.new_tab_button)
        self.scrolled_tab_bar.set_child(tab_row)

        scroll_controller = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.BOTH_AXES
        )
        scroll_controller.connect("scroll", self.window._on_tab_bar_scroll)
        self.scrolled_tab_bar.add_controller(scroll_controller)

        # The tab strip lives below the header bar (see _create_content_area);
        # the header shows the application title in both stack pages.
        subtitle = _("Terminal • SSH • SFTP • Linux")
        self.single_tab_title_widget = Adw.WindowTitle(
            title=_("Terminal Zash"), subtitle=subtitle
        )
        tabs_title_widget = Adw.WindowTitle(title=_("Terminal Zash"), subtitle=subtitle)

        self.title_stack = Gtk.Stack()
        self.title_stack.add_named(tabs_title_widget, "tabs-view")
        self.title_stack.add_named(self.single_tab_title_widget, "title-view")
        header_bar.set_title_widget(self.title_stack)

        return header_bar

    def _on_button_layout_changed(self, settings, key):
        """Handle dynamic changes to window button layout."""
        # Update cached button layout
        self._wm_button_layout = settings.get_string("button-layout")

        if self.header_bar is None:
            return

        # Remove all buttons from header_bar
        for btn in self._header_tool_buttons() + self._header_end_buttons():
            if btn.get_parent() is not None:
                btn.get_parent().remove(btn)
            btn.remove_css_class("flipped-icon")

        self._pack_header_buttons(self.header_bar, self._window_controls_on_left(settings))

    @staticmethod
    def _window_controls_on_left(settings) -> bool:
        button_layout = settings.get_string("button-layout")
        if ":" not in button_layout:
            return False
        left_part = button_layout.split(":")[0]
        return any(btn in left_part for btn in ("close", "minimize", "maximize"))

    def _header_tool_buttons(self) -> list:
        """Tool buttons, packed away from the window controls (in this order).

        Sessions, file manager, command manager and AI live on the activity
        rail; their header buttons stay alive (they own the state and the
        shortcuts) but are not packed into the header.
        """
        return [
            self.broadcast_button,
            self.search_button,
            self.cleanup_button,
        ]


    def _header_end_buttons(self) -> list:
        """Buttons packed next to the window controls."""
        return [self.menu_button]

    def _pack_header_buttons(self, header_bar, controls_on_left: bool) -> None:
        """Pack header buttons; mirror sides when window controls are on the left."""
        tools, ends = self._header_tool_buttons(), self._header_end_buttons()
        if controls_on_left:
            for btn in tools + ends:
                btn.add_css_class("flipped-icon")
            for btn in tools:
                header_bar.pack_end(btn)
            for btn in ends:
                header_bar.pack_start(btn)
        else:
            for btn in tools:
                header_bar.pack_start(btn)
            for btn in ends:
                header_bar.pack_end(btn)

    def _create_command_toolbar(self) -> Gtk.WindowHandle:
        """Create the toolbar for pinned command buttons.

        The toolbar is wrapped in a Gtk.WindowHandle to allow dragging
        the window by clicking and dragging on the toolbar area.
        """
        toolbar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=4,
            css_classes=["command-toolbar"],
        )
        # No margins - toolbar should extend edge to edge like headerbar

        # Wrap toolbar in WindowHandle to enable window dragging
        window_handle = Gtk.WindowHandle()
        window_handle.set_child(toolbar)

        # Store reference to the inner toolbar for population
        self._toolbar_inner = toolbar

        # Populate with pinned commands
        self._populate_command_toolbar(toolbar)

        return window_handle

    def _populate_command_toolbar(self, toolbar: Gtk.Box):
        """Populate the command toolbar with pinned commands."""
        # Clear existing children
        while child := toolbar.get_first_child():
            toolbar.remove(child)

        # Get pinned commands from manager
        command_manager = get_command_button_manager()
        pinned_commands = command_manager.get_pinned_commands()

        # Hide toolbar if no pinned commands
        if not pinned_commands:
            toolbar.set_visible(False)
            return

        toolbar.set_visible(True)

        for cmd in pinned_commands:
            btn = self._create_toolbar_command_button(cmd)
            toolbar.append(btn)

    def _create_toolbar_command_button(self, command) -> Gtk.Button:
        """Create a button for the command toolbar."""
        btn = Gtk.Button(css_classes=["flat", "toolbar-command-button"])

        content_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        # Get toolbar-specific display mode (stored in prefs), defaults to icon_and_text
        command_manager = get_command_button_manager()
        toolbar_mode = command_manager.get_command_pref(
            command.id, "toolbar_display_mode", "icon_and_text"
        )

        # Show icon based on toolbar display mode
        if toolbar_mode in ("icon_only", "icon_and_text"):
            icon = Gtk.Image.new_from_icon_name(command.icon_name)
            icon.set_icon_size(Gtk.IconSize.NORMAL)
            content_box.append(icon)

        # Show label based on toolbar display mode
        if toolbar_mode in ("text_only", "icon_and_text"):
            label = Gtk.Label(label=command.name)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(15)
            content_box.append(label)

        btn.set_child(content_box)

        # Add tooltip with command description
        self.tooltip_helper.add_tooltip(btn, command.description)

        # Store command reference
        btn._command = command

        # Click handler
        btn.connect("clicked", self._on_toolbar_command_clicked)

        # Right-click to show options
        gesture = Gtk.GestureClick.new()
        gesture.set_button(3)  # Right click
        gesture.connect("pressed", self._on_toolbar_command_right_click, command)
        btn.add_controller(gesture)

        return btn

    def _on_toolbar_command_clicked(self, button):
        """Handle toolbar command button click."""
        command = button._command
        # Delegate to window for command execution
        if hasattr(self.window, "execute_toolbar_command"):
            self.window.execute_toolbar_command(command)

    def _on_toolbar_command_right_click(self, gesture, n_press, x, y, command):
        """Handle right-click on toolbar command to show options."""

        # Create menu with display mode options
        menu = Gio.Menu()

        # Display mode submenu
        display_section = Gio.Menu()
        display_section.append(_("Icon Only"), "toolbar.display_icon")
        display_section.append(_("Text Only"), "toolbar.display_text")
        display_section.append(_("Icon and Text"), "toolbar.display_both")
        menu.append_section(_("Display"), display_section)

        # Unpin option
        menu.append(_("Unpin from Toolbar"), "toolbar.unpin")

        popover = Gtk.PopoverMenu.new_from_model(menu)
        popover.add_css_class("zashterminal-popover")
        popover.set_parent(gesture.get_widget())

        # Create action group
        action_group = Gio.SimpleActionGroup()

        # Display mode actions
        icon_action = Gio.SimpleAction.new("display_icon", None)
        icon_action.connect(
            "activate", lambda *_: self._set_toolbar_display_mode(command, "icon_only")
        )
        action_group.add_action(icon_action)

        text_action = Gio.SimpleAction.new("display_text", None)
        text_action.connect(
            "activate", lambda *_: self._set_toolbar_display_mode(command, "text_only")
        )
        action_group.add_action(text_action)

        both_action = Gio.SimpleAction.new("display_both", None)
        both_action.connect(
            "activate",
            lambda *_: self._set_toolbar_display_mode(command, "icon_and_text"),
        )
        action_group.add_action(both_action)

        # Unpin action
        unpin_action = Gio.SimpleAction.new("unpin", None)
        unpin_action.connect(
            "activate", lambda *_: self._unpin_toolbar_command(command)
        )
        action_group.add_action(unpin_action)

        popover.insert_action_group("toolbar", action_group)
        popover.popup()

    def _set_toolbar_display_mode(self, command, mode: str):
        """Set the display mode for a pinned toolbar button."""
        command_manager = get_command_button_manager()
        command_manager.set_command_pref(command.id, "toolbar_display_mode", mode)
        self._populate_command_toolbar(self._toolbar_inner)

    def _unpin_toolbar_command(self, command):
        """Unpin a command from the toolbar."""
        command_manager = get_command_button_manager()
        command_manager.unpin_command(command.id)
        self._populate_command_toolbar(self._toolbar_inner)

    def _create_activity_rail(self) -> Gtk.Widget:
        """Left rail: sessions, files, snippets, history, monitor and AI."""
        from .widgets.activity_rail import ActivityRail, ActivityRailRevealer

        self._rail_syncing = False
        rail = ActivityRail()
        self.activity_rail = rail
        # Rounded floating card; the revealer fades/slides it on hide
        self.activity_rail_revealer = ActivityRailRevealer(rail)


        rail.add_item(
            "sessions",
            "network-server-symbolic",
            _("Sessions"),
            _("Sessions Panel"),
            lambda active: self._on_rail_page_toggled("sessions", active),
            shortcut_action="toggle-sidebar",
        )
        rail.add_item(
            "sftp",
            "folder-symbolic",
            _("Files"),
            _("File Manager"),
            lambda active: self.file_manager_button.set_active(active),
            shortcut_action="toggle-file-manager",
        )
        rail.add_item(
            "snippets",
            "utilities-terminal-symbolic",
            _("Commands"),
            _("Command Manager"),
            lambda active: active and self.window.activate_action(
                "win.show-command-manager", None
            ),
            momentary=True,
            shortcut_action="show-command-manager",
            use_bundled=True,
        )
        rail.add_item(
            "history",
            "view-history-symbolic",
            _("History"),
            _("Connection History"),
            lambda active: self._on_rail_page_toggled("history", active),
        )
        rail.add_item(
            "monitor",
            "utilities-system-monitor-symbolic",
            _("Monitor"),
            _("Server Monitor"),
            lambda active: self._on_rail_page_toggled("monitor", active),
            use_bundled=False,
        )
        rail.add_spacer()
        rail.add_item(
            "ai",
            "ai-assistant-symbolic",
            _("AI"),
            _("Ask AI Assistant"),
            lambda active: self._on_rail_ai_toggled(active),
            use_bundled=True,
            shortcut_action="ai-assistant",
        )
        rail.set_item_visible(
            "ai", bool(self.settings_manager.get("ai_assistant_enabled", False))
        )

        self.split_view.connect("notify::show-sidebar", lambda *_a: self._sync_rail())
        self.sidebar_pages.connect(
            "notify::visible-child-name", lambda *_a: self._sync_rail()
        )
        self.file_manager_button.connect("toggled", lambda *_a: self._sync_rail())
        self._sync_rail()

        self._set_rail_visible(
            bool(self.settings_manager.get("activity_rail_visible", True)),
            save=False,
        )
        return self.activity_rail_revealer

    def _on_split_collapsed_changed(self, *_args) -> None:
        """Mark the side panel card as floating while it overlays the terminal.

        Docked (pinned), the pane around the card is painted like the terminal
        (ThemeEngine); floating (unpinned), it stays clear so the terminal
        shows around the card, which gets a stronger shadow (redesign.css).
        """
        if self.split_view.get_collapsed():
            self.split_view.add_css_class("zash-sidebar-floating")
            self.sidebar_frame.add_css_class("floating")
        else:
            self.split_view.remove_css_class("zash-sidebar-floating")
            self.sidebar_frame.remove_css_class("floating")

    def _set_rail_visible(self, visible: bool, save: bool = True) -> None:
        self.activity_rail_revealer.set_rail_visible(visible)
        # Cards that rely on the rail's margin for their left gap get their
        # own when the rail is hidden (redesign.css)
        if visible:
            self.split_view.remove_css_class("rail-hidden")
        else:
            self.split_view.add_css_class("rail-hidden")
        self.rail_toggle_button.set_active(visible)
        self.tooltip_helper.add_tooltip_with_shortcut(
            self.rail_toggle_button,
            _("Hide Side Bar") if visible else _("Show Side Bar"),
            "toggle-rail",
        )
        if save:
            self.settings_manager.set("activity_rail_visible", visible)

    def _on_rail_page_toggled(self, page: str, active: bool) -> None:
        if self._rail_syncing:
            return
        if active:
            self.sidebar_pages.set_visible_child_name(page)
            self.split_view.set_show_sidebar(True)
        elif self.sidebar_pages.get_visible_child_name() == page:
            self.split_view.set_show_sidebar(False)
        self._sync_rail()

    def _on_rail_ai_toggled(self, active: bool) -> None:
        if self._rail_syncing:
            return
        if active != self._ai_panel_visible:
            self.window._on_ai_assistant_requested()
        self._sync_rail()

    def _sync_rail(self) -> None:
        """Mirror panel state (sidebar page, file manager, AI) onto the rail."""
        rail = getattr(self, "activity_rail", None)
        if rail is None:
            return
        self._rail_syncing = True
        try:
            shown = self.split_view.get_show_sidebar()
            page = self.sidebar_pages.get_visible_child_name()
            for key in ("sessions", "history", "monitor"):
                rail.set_active(key, shown and page == key)
            rail.set_active("sftp", self.file_manager_button.get_active())
            rail.set_active("ai", self._ai_panel_visible)
        finally:
            self._rail_syncing = False
        controller = getattr(self.window, "status_controller", None)
        if controller is not None:
            controller.set_monitor_active(
                self.split_view.get_show_sidebar()
                and self.sidebar_pages.get_visible_child_name() == "monitor"
            )

    def _create_sidebar(self) -> Gtk.Widget:
        """Create the sidebar with session tree using a simple Box layout."""
        # Main container for sidebar
        sidebar_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, css_classes=["sidebar-container"]
        )

        # Create a main stack to switch between normal view and context menu
        self.sidebar_main_stack = Gtk.Stack()
        self.sidebar_main_stack.set_transition_type(
            Gtk.StackTransitionType.SLIDE_LEFT_RIGHT
        )
        self.sidebar_main_stack.set_transition_duration(150)
        self.sidebar_main_stack.set_vexpand(True)

        # Normal view: toolbar + session list + search
        normal_view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Toolbar with action buttons at the top
        toolbar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=2,
            margin_top=6,
            margin_bottom=6,
            margin_start=6,
            margin_end=6,
            css_classes=["sidebar-toolbar"],
        )

        self.add_session_button = icon_button("list-add-symbolic")
        self.tooltip_helper.add_tooltip(self.add_session_button, _("Add Session"))
        toolbar.append(self.add_session_button)

        self.add_folder_button = icon_button("folder-new-symbolic")
        self.tooltip_helper.add_tooltip(self.add_folder_button, _("Add Folder"))
        toolbar.append(self.add_folder_button)

        self.edit_button = icon_button("document-edit-symbolic")
        self.tooltip_helper.add_tooltip(self.edit_button, _("Edit Selected"))
        toolbar.append(self.edit_button)

        self.save_layout_button = icon_button("document-save-symbolic")
        self.tooltip_helper.add_tooltip(
            self.save_layout_button, _("Save Current Layout")
        )
        toolbar.append(self.save_layout_button)

        self.remove_button = icon_button("user-trash-symbolic")
        self.tooltip_helper.add_tooltip(self.remove_button, _("Remove Selected"))
        self.remove_button.add_css_class("destructive")
        toolbar.append(self.remove_button)

        toolbar.append(Gtk.Box(hexpand=True))
        self.pin_sidebar_button = Gtk.ToggleButton()
        self.pin_sidebar_button.set_child(icon_image("pin-symbolic"))
        self.pin_sidebar_button.add_css_class("sidebar-pin-button")
        self.tooltip_helper.add_tooltip(
            self.pin_sidebar_button, _("Pin the sessions panel")
        )
        toolbar.append(self.pin_sidebar_button)

        normal_view.append(toolbar)

        # Search sits above the list so filtering is the first thing reached.
        search_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, css_classes=["sidebar-search"]
        )
        self.sidebar_search_entry = Gtk.SearchEntry(
            placeholder_text=_("Search sessions...")
        )
        self.sidebar_search_entry.set_margin_start(6)
        self.sidebar_search_entry.set_margin_end(6)
        search_container.append(self.sidebar_search_entry)
        normal_view.append(search_container)

        # Session tree in scrolled window (main content)
        scrolled_window = Gtk.ScrolledWindow(vexpand=True)
        scrolled_window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled_window.set_child(self.session_tree.get_widget())
        scrolled_window.add_css_class("sidebar-session-tree")

        self.sidebar_list_stack = Gtk.Stack(vexpand=True)
        self.sidebar_list_stack.add_named(scrolled_window, "tree")
        self.sidebar_list_stack.add_named(self._create_sidebar_empty_state(), "empty")
        self.sidebar_list_stack.add_named(
            Adw.StatusPage(
                icon_name="edit-find-symbolic",
                title=_("No Matching Sessions"),
                css_classes=["compact"],
            ),
            "no-results",
        )
        normal_view.append(self.sidebar_list_stack)
        self.session_tree.filter_model.connect(
            "items-changed", lambda *_args: self.update_sidebar_placeholder()
        )
        self.sidebar_search_entry.connect(
            "search-changed", lambda *_args: self.update_sidebar_placeholder()
        )
        self.update_sidebar_placeholder()

        self.sidebar_main_stack.add_named(normal_view, "normal")

        # Context menu view: placeholder box that will be populated dynamically
        self.inline_context_menu_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=0, vexpand=True
        )
        self.inline_context_menu_box.add_css_class("inline-context-menu")
        self.sidebar_main_stack.add_named(self.inline_context_menu_box, "context-menu")

        self.sidebar_pages = Gtk.Stack(vexpand=True)
        self.sidebar_pages.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.sidebar_pages.add_named(self.sidebar_main_stack, "sessions")
        self._create_extra_sidebar_pages()
        sidebar_box.append(self.sidebar_pages)

        # Store reference to the stack for switching (keeping old name for compatibility)
        self.sidebar_content_stack = self.sidebar_main_stack

        return sidebar_box

    def _create_sidebar_empty_state(self) -> Gtk.Widget:
        """First-run guidance shown while there are no sessions, folders or layouts."""
        actions = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.CENTER
        )
        add_button = Gtk.Button(
            label=_("Add Session"),
            action_name="win.add-session-root",
            css_classes=["suggested-action", "pill"],
        )
        actions.append(add_button)

        imports = Gio.Menu()
        imports.append("SecureCRT…", "win.import-securecrt-sessions")
        imports.append("PuTTY…", "win.import-putty-sessions")
        imports.append("Multi PuTTY…", "win.import-multiputty-sessions")
        imports.append("mRemoteNG…", "win.import-mremoteng-sessions")
        import_button = Gtk.MenuButton(
            label=_("Import Sessions"), menu_model=imports, css_classes=["pill"]
        )
        actions.append(import_button)

        return Adw.StatusPage(
            icon_name="network-server-symbolic",
            title=_("No Saved Sessions"),
            description=_(
                "Save SSH hosts, keys and jump hosts to connect with one click."
            ),
            child=actions,
            css_classes=["compact"],
        )

    def update_sidebar_placeholder(self) -> None:
        """Show the list, the first-run guidance, or the no-results message."""
        if self.session_tree.filter_model.get_n_items() > 0:
            page = "tree"
        elif self.sidebar_search_entry.get_text().strip():
            page = "no-results"
        else:
            page = "empty"
        self.sidebar_list_stack.set_visible_child_name(page)

    def _create_extra_sidebar_pages(self) -> None:
        """History and monitor pages that share the sessions panel's column."""
        from .widgets.history_panel import HistoryPanel
        from .widgets.monitor_panel import MonitorPanel

        self.history_panel = HistoryPanel(self.window.connection_history)
        self.history_panel.connect(
            "session-activated", self.window._on_history_session_activated
        )
        self.monitor_panel = MonitorPanel()
        self.sidebar_pages.add_named(self.history_panel, "history")
        self.sidebar_pages.add_named(self.monitor_panel, "monitor")
        self.sidebar_pages.connect(
            "notify::visible-child-name",
            lambda *_a: self.history_panel.refresh()
            if self.sidebar_pages.get_visible_child_name() == "history"
            else None,
        )

    def _create_content_area(self) -> Gtk.Widget:
        """Create the main content area: tab strip, banner, terminals, status bar."""
        from .widgets.status_bar import StatusBar

        view_stack = self.tab_manager.get_view_stack()
        view_stack.add_css_class("terminal-tab-view")

        self.toast_overlay = Adw.ToastOverlay(child=view_stack)
        self.toast_overlay.set_vexpand(True)

        # Use Paned for AI panel resize capability
        self.ai_paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        self.ai_paned.set_start_child(self.toast_overlay)
        self.ai_paned.set_resize_start_child(True)
        self.ai_paned.set_shrink_start_child(False)

        # AI panel will be added dynamically when needed
        self.ai_paned.set_end_child(None)
        self.ai_paned.set_resize_end_child(True)
        self.ai_paned.set_shrink_end_child(False)
        self.ai_paned.set_vexpand(True)

        # Panel will be created on first use
        self.ai_chat_panel = None
        self._ai_panel_visible = False

        tab_strip = Gtk.Box(spacing=4, css_classes=["zash-tabstrip"])
        tab_strip.append(self.scrolled_tab_bar)

        self.status_bar = StatusBar()
        self.status_bar.on_metrics_activated = lambda: self._on_rail_page_toggled(
            "monitor", True
        )
        self.status_bar.set_visible(
            bool(self.settings_manager.get("status_bar_visible", True))
        )

        # Painted like the terminal (ThemeEngine) so the floating status card's
        # margins blend into the terminal surface; it collapses to nothing
        # when the status bar is hidden.
        status_column = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            css_classes=["zash-statusbar-column"],
        )
        status_column.append(self.status_bar)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(tab_strip)
        content.append(self.ai_paned)
        content.append(status_column)
        return content

    def _setup_lazy_menu_popover(self) -> None:
        """Set up lazy loading for the main menu popover using a lightweight placeholder."""
        # Create an empty placeholder popover
        placeholder = Gtk.Popover()
        placeholder.connect("show", self._on_menu_popover_show)
        self.menu_button.set_popover(placeholder)

    def _on_menu_popover_show(self, popover: Gtk.Popover) -> None:
        """Replace placeholder popover with real menu on first show."""
        if self._main_menu_popover is not None:
            return  # Already initialized

        from .menus import MainApplicationMenu

        real_popover = MainApplicationMenu.create_main_popover(self.window)
        real_popover.connect("show", self._on_main_menu_popover_show)
        self._main_menu_popover = real_popover
        self.menu_button.set_popover(real_popover)

        # Show the real popover now
        real_popover.popup()

    def _ensure_main_menu_popover(self, button: Gtk.MenuButton) -> None:
        """Lazily create and attach the main menu popover on first click."""
        if self._main_menu_popover is None:
            from .menus import MainApplicationMenu

            popover = MainApplicationMenu.create_main_popover(self.window)
            popover.connect("show", self._on_main_menu_popover_show)
            self._main_menu_popover = popover
            self.menu_button.set_popover(popover)
        # Popover will be shown automatically by MenuButton

    def _on_main_menu_popover_show(self, popover: Gtk.Popover) -> None:
        self.tooltip_helper.hide()
        from .menus import MainApplicationMenu

        MainApplicationMenu.update_tftp_server_label(self.window, popover)

    def update_tftp_server_menu_state(self) -> None:
        if self._main_menu_popover is None:
            return

        from .menus import MainApplicationMenu

        MainApplicationMenu.update_tftp_server_label(
            self.window, self._main_menu_popover
        )

    def _create_ai_chat_panel(self) -> None:
        """Create the AI chat panel widget (lazy initialization)."""
        if self.ai_chat_panel is not None:
            return

        from .widgets.ai_chat_panel import AIChatPanel

        self.ai_chat_panel = AIChatPanel(
            self.window.ai_assistant,
            self.tooltip_helper,
            self.settings_manager,
        )
        self.ai_chat_panel.connect("close-requested", self._on_ai_panel_close)
        self.ai_chat_panel.connect("execute-command", self._on_ai_execute_command)
        self.ai_chat_panel.connect("run-command", self._on_ai_run_command)

    def _on_ai_panel_close(self, _panel) -> None:
        """Handle AI panel close request."""
        self.hide_ai_panel()

    def _on_ai_execute_command(self, _panel, command: str) -> None:
        """Handle command execution request from AI panel - insert into terminal."""
        # Get current terminal and insert command (without newline - user must press Enter)
        terminal = self.tab_manager.get_selected_terminal()
        if terminal:
            # Feed the command to the terminal without executing (no newline)
            terminal.feed_child(command.encode("utf-8"))

    def _on_ai_run_command(self, _panel, command: str) -> None:
        """Handle run command request from AI panel - insert and execute in terminal."""
        # Get current terminal, insert command and send Ctrl+J (newline) to execute
        terminal = self.tab_manager.get_selected_terminal()
        if terminal:
            # Feed the command followed by newline (Ctrl+J = 0x0a = \n)
            terminal.feed_child(command.encode("utf-8"))
            terminal.feed_child(b"\n")  # Ctrl+J or Enter to execute

    def show_ai_panel(self, initial_text: Optional[str] = None) -> None:
        """Show the AI chat panel."""
        # Lazy create the panel
        self._create_ai_chat_panel()

        if initial_text:
            self.ai_chat_panel.set_initial_text(initial_text)

        if not self._ai_panel_visible:
            # Add AI panel directly to paned
            self.ai_chat_panel.set_vexpand(True)
            self.ai_chat_panel.set_size_request(-1, 200)  # Minimum height
            self.ai_paned.set_end_child(self.ai_chat_panel)

            # Set position for AI panel (saved height from settings)
            window_height = self.window.get_height()
            saved_height = self.settings_manager.get("ai_panel_height", 350)
            min_height = 200
            saved_height = max(min_height, saved_height)
            target_pos = window_height - saved_height
            self.ai_paned.set_position(target_pos)

            self._ai_panel_visible = True
            self._sync_rail()

    def hide_ai_panel(self) -> None:
        """Hide the AI chat panel."""
        if self._ai_panel_visible and self.ai_chat_panel:
            # Save current height to settings
            window_height = self.window.get_height()
            ai_height = window_height - self.ai_paned.get_position()
            min_height = 200
            ai_height = max(min_height, ai_height)
            self.settings_manager.set(
                "ai_panel_height", ai_height, save_immediately=True
            )

            # Remove panel
            self.ai_paned.set_end_child(None)
            self._ai_panel_visible = False
        self._sync_rail()

    def toggle_ai_panel(self) -> None:
        """Toggle the AI chat panel visibility."""
        if self._ai_panel_visible:
            self.hide_ai_panel()
        else:
            self.show_ai_panel()

    def is_ai_panel_visible(self) -> bool:
        """Check if the AI panel is currently visible."""
        return self._ai_panel_visible

    def update_ai_button_visibility(self) -> None:
        """Update AI button visibility based on settings."""
        enabled = self.settings_manager.get("ai_assistant_enabled", False)
        if self.ai_assistant_button:
            self.ai_assistant_button.set_visible(enabled)
        if getattr(self, "activity_rail", None) is not None:
            self.activity_rail.set_item_visible("ai", bool(enabled))

    def _update_border_css(self):
        """Update the window border CSS based on maximized state."""
        if self.window.is_maximized():
            css = ""
        else:
            css = """
            window {
                border-top: 1px solid rgba(90, 90, 90, 0.5);
                border-left: 1px solid rgba(60, 60, 60, 0.5);
                border-right: 1px solid rgba(60, 60, 60, 0.5);
                border-bottom: 1px solid rgba(60, 60, 60, 0.5);
            }
            """
        self.border_provider.load_from_data(css.encode("utf-8"))

    def _check_kde_borderless_maximized(self) -> bool:
        """Check KDE's kwinrc for BorderlessMaximizedWindows setting.

        Returns:
            True if KDE is configured to remove borders from maximized windows.
        """
        try:
            # KDE stores window manager settings in ~/.config/kwinrc
            kwinrc_path = Path.home() / ".config" / "kwinrc"
            if not kwinrc_path.exists():
                return False

            content = kwinrc_path.read_text()
            # Look for the [Windows] section and BorderlessMaximizedWindows setting
            in_windows_section = False
            for line in content.splitlines():
                line = line.strip()
                if line.startswith("["):
                    in_windows_section = line.lower() == "[windows]"
                elif in_windows_section and line.lower().startswith(
                    "borderlessmaximizedwindows"
                ):
                    # Parse the value (format: BorderlessMaximizedWindows=true)
                    if "=" in line:
                        value = line.split("=", 1)[1].strip().lower()
                        return value in ("true", "1", "yes")
            return False
        except Exception as e:
            self.logger.debug(f"Could not read KDE kwinrc: {e}")
            return False

    def _should_hide_headerbar_buttons(self) -> bool:
        """Determine if headerbar buttons should be hidden when maximized.

        This supports desktop environments like KDE Plasma with
        "Active Window Control" or "Borderless Maximized Windows"
        where window control buttons are shown in the panel instead.

        Returns:
            True if headerbar buttons should be hidden, False otherwise.
        """
        setting = self.settings_manager.get(
            "hide_headerbar_buttons_when_maximized", "auto"
        )

        if setting == "never":
            return False
        elif setting == "always":
            return True
        else:  # "auto" - detect from environment
            # On KDE, check if BorderlessMaximizedWindows is enabled
            if self._is_kde and self._kde_borderless_maximized:
                return True

            # On GNOME and other DEs, check if button-layout is empty
            # Format: "buttons-on-left:buttons-on-right"
            # Examples:
            #   "close,minimize,maximize:" - buttons on left
            #   ":close,minimize,maximize" - buttons on right
            #   ":" or "" - no buttons (DE manages them externally)
            layout = self._wm_button_layout.strip()
            if not layout or layout == ":":
                return True
            # Check if both sides are empty
            parts = layout.split(":")
            left_buttons = parts[0].strip() if len(parts) > 0 else ""
            right_buttons = parts[1].strip() if len(parts) > 1 else ""
            # If no actual button names on either side, hide them
            return not (left_buttons or right_buttons)

    def _update_headerbar_buttons_visibility(self):
        """Update headerbar title buttons visibility based on maximized state."""
        if self.header_bar is None:
            return

        is_maximized = self.window.is_maximized()
        should_hide = is_maximized and self._should_hide_headerbar_buttons()

        # Only update if state changed to avoid unnecessary redraws
        if should_hide != self._headerbar_buttons_hidden:
            self._headerbar_buttons_hidden = should_hide
            # Use Adw.HeaderBar methods to show/hide window control buttons
            self.header_bar.set_show_start_title_buttons(not should_hide)
            self.header_bar.set_show_end_title_buttons(not should_hide)

            if should_hide:
                self.logger.debug(
                    "Hiding headerbar title buttons (maximized with external controls)"
                )
            else:
                self.logger.debug("Showing headerbar title buttons")

    def _on_maximized_changed(self, window, param):
        """Handle window maximized state changes."""
        self._update_border_css()
        self._update_headerbar_buttons_visibility()
