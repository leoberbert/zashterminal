# zashterminal/ui/dialogs/shortcuts_dialog.py

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk

from ...helpers import accelerator_to_label, normalize_accelerator
from ...utils.tooltip_helper import get_tooltip_helper
from ...utils.translation_utils import _
from . import sizes

# Centralized data structure for shortcuts.
# This makes adding, removing, or reorganizing shortcuts much easier.
SHORTCUT_DATA = [
    {
        "group_title": _("Tab &amp; Pane Management"),
        "shortcuts": [
            ("new-local-tab", _("New Tab")),
            ("close-tab", _("Close Tab")),
            ("next-tab", _("Next Tab")),
            ("previous-tab", _("Previous Tab")),
        ],
    },
    {
        "group_title": _("Splitting"),
        "shortcuts": [
            ("split-horizontal", _("Split Horizontally")),
            ("split-vertical", _("Split Vertically")),
            ("close-pane", _("Close Active Pane")),
            ("focus-pane-up", _("Focus Pane Up")),
            ("focus-pane-down", _("Focus Pane Down")),
            ("focus-pane-left", _("Focus Pane Left")),
            ("focus-pane-right", _("Focus Pane Right")),
        ],
    },
    {
        "group_title": _("Terminal Interaction"),
        "shortcuts": [
            ("copy", _("Copy")),
            ("paste", _("Paste")),
            ("select-all", _("Select All")),
            ("clear-session", _("Clear Session")),
            ("toggle-search", _("Search in Terminal")),
            ("toggle-broadcast", _("Send Command to All Tabs")),
            ("reconnect-all", _("Reconnect All Sessions")),
            ("ai-assistant", _("Ask AI Assistant")),
        ],
    },
    {
        "group_title": _("Zoom"),
        "shortcuts": [
            ("zoom-in", _("Zoom In")),
            ("zoom-out", _("Zoom Out")),
            ("zoom-reset", _("Reset Zoom")),
        ],
    },
    {
        "group_title": _("Application &amp; Window"),
        "shortcuts": [
            ("toggle-sidebar", _("Sessions Panel")),
            ("toggle-file-manager", _("File Manager")),
            ("show-command-manager", _("Command Manager")),
            ("command-palette", _("Command Palette")),
            ("new-window", _("New Window")),
            ("preferences", _("Preferences")),
            ("quit", _("Quit Application")),
        ],
    },
]


class ShortcutsDialog(Adw.PreferencesWindow):
    """
    A dialog for viewing and editing keyboard shortcuts.
    Uses native PreferencesWindow scrolling for a clean UI.
    """

    def __init__(self, parent_window):
        super().__init__(
            transient_for=parent_window,
            title=_("Keyboard Shortcuts"),
            search_enabled=True,
            default_width=sizes.fit(parent_window)[0],
            default_height=sizes.fit(parent_window)[1],
        )
        self.add_css_class("zashterminal-dialog")
        self.app = parent_window.get_application()
        self.settings_manager = parent_window.settings_manager
        self.shortcut_groups = []
        self.shortcut_rows = {}  # Store row references by action_name

        # Add reset button to header bar
        reset_button = Gtk.Button(label=_("Reset All"))
        reset_button.set_valign(Gtk.Align.CENTER)
        get_tooltip_helper().add_tooltip(
            reset_button, _("Reset all shortcuts to default values")
        )
        reset_button.connect("clicked", self._on_reset_all_clicked)

        # Try to add button to existing header bar
        header_bar = self.get_titlebar()
        if header_bar:
            # Try different methods to add the button
            if hasattr(header_bar, 'pack_end'):
                header_bar.pack_end(reset_button)
            elif hasattr(header_bar, 'add'):
                header_bar.add(reset_button)
            else:
                # If we can't modify the header bar, add button as a group
                self._add_reset_button_as_group(reset_button)
        else:
            # No header bar available, add as group
            self._add_reset_button_as_group(reset_button)

        self._build_ui()

    def _add_reset_button_as_group(self, reset_button):
        """Add reset button as a preferences group when header bar modification fails."""
        self.reset_button = reset_button  # Store for later use in _build_ui

    def _build_ui(self):
        """Builds the UI by creating groups and setting up the responsive grid."""
        page = Adw.PreferencesPage()
        self.add(page)

        # Add reset button as a group if it wasn't added to header bar
        if hasattr(self, 'reset_button'):
            reset_group = Adw.PreferencesGroup()
            reset_row = Adw.ActionRow(title=_("Reset all shortcuts to defaults"), activatable=False)
            reset_row.add_suffix(self.reset_button)
            reset_group.add(reset_row)
            page.add(reset_group)

        # Create all shortcut groups directly on the preferences page
        # The PreferencesWindow handles scrolling natively
        for group_data in SHORTCUT_DATA:
            group = Adw.PreferencesGroup(title=group_data["group_title"])
            for action_name, title in group_data["shortcuts"]:
                row = self._create_shortcut_row(action_name, title)
                group.add(row)
                # Store row reference for direct access during reset
                self.shortcut_rows[action_name] = row
            self.shortcut_groups.append(group)
            page.add(group)

    def _create_shortcut_row(self, action_name: str, title: str) -> Adw.ActionRow:
        """Creates a single row for a shortcut with an edit button."""
        row = Adw.ActionRow(
            title=title,
            subtitle=self._accels_label(action_name),
            activatable=False,
        )
        row.set_title_selectable(False)
        get_tooltip_helper().add_tooltip(row, _("Shortcut for: ") + title)

        button = Gtk.Button(label=_("Edit"))
        button.set_valign(Gtk.Align.CENTER)
        get_tooltip_helper().add_tooltip(
            button, _("Click to change the keyboard shortcut for this action")
        )
        button.connect("clicked", self._on_edit_clicked, action_name, row)
        row.add_suffix(button)

        return row

    def _on_edit_clicked(self, button, shortcut_key, row_to_update):
        """Handles the click on the 'Edit' button for a shortcut."""
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Set New Shortcut"),
            body=_("Press the new key combination for '{}', or Esc to cancel.").format(
                row_to_update.get_title()
            ),
            close_response="cancel",
        )

        current_shortcut = self.settings_manager.get_shortcut(shortcut_key)
        current_label = accelerator_to_label(current_shortcut) or _("Not set")
        feedback_label = Gtk.Label(
            label=_("Current: {}\nNew: (press keys)").format(current_label)
        )
        dialog.set_extra_child(feedback_label)

        key_controller = Gtk.EventControllerKey.new()
        new_shortcut_ref = [None]

        def on_key_pressed(_controller, keyval, _keycode, state):
            # Ignore modifier-only key presses
            if keyval in (
                Gdk.KEY_Control_L,
                Gdk.KEY_Control_R,
                Gdk.KEY_Shift_L,
                Gdk.KEY_Shift_R,
                Gdk.KEY_Alt_L,
                Gdk.KEY_Alt_R,
                Gdk.KEY_Super_L,
                Gdk.KEY_Super_R,
            ):
                return Gdk.EVENT_PROPAGATE

            if keyval == Gdk.KEY_Escape:
                new_shortcut_ref[0] = "cancel"
                dialog.response("cancel")
                return Gdk.EVENT_STOP

            shortcut_string = Gtk.accelerator_name(
                keyval, state & Gtk.accelerator_get_default_mod_mask()
            )
            new_shortcut_ref[0] = shortcut_string
            label_text = accelerator_to_label(shortcut_string)

            conflict_action = self._find_conflicting_action(
                shortcut_string, own_action=shortcut_key
            )
            if conflict_action:
                feedback_label.set_label(
                    _("Current: {}\nNew: {} (Conflicts with {})").format(
                        current_label,
                        label_text,
                        self._action_title(conflict_action),
                    )
                )
            else:
                feedback_label.set_label(
                    _("Current: {}\nNew: {}").format(current_label, label_text)
                )
            # A shortcut already used by another action would silently steal
            # or lose that action; require choosing a free combination.
            dialog.set_response_enabled("save", conflict_action is None)
            return Gdk.EVENT_STOP

        key_controller.connect("key-pressed", on_key_pressed)
        dialog.add_controller(key_controller)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("clear", _("Clear"))
        dialog.add_response("save", _("Set Shortcut"))
        dialog.set_default_response("save")
        dialog.set_response_enabled("save", False)
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(dlg, response_id):
            action_prefix = "app" if shortcut_key in ["quit"] else "win"
            full_action_name = f"{action_prefix}.{shortcut_key}"
            new_shortcut = ""

            if (
                response_id == "save"
                and new_shortcut_ref[0]
                and new_shortcut_ref[0] != "cancel"
            ):
                new_shortcut = new_shortcut_ref[0]

            if response_id in ["save", "clear"]:
                self.settings_manager.set_shortcut(shortcut_key, new_shortcut)
                self.app.set_accels_for_action(
                    full_action_name, [new_shortcut] if new_shortcut else []
                )
                self._reapply_window_shortcuts()
                row_to_update.set_subtitle(self._accels_label(shortcut_key))

            dlg.close()

        dialog.connect("response", on_response)
        dialog.present()

    def _on_reset_all_clicked(self, button):
        """Handles the click on the 'Reset All' button."""
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Reset All Shortcuts"),
            body=_("This will reset all keyboard shortcuts to their default values. Continue?"),
            close_response="cancel",
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("reset", _("Reset"))
        dialog.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")

        def on_reset_response(dlg, response_id):
            if response_id == "reset":
                # Reset all shortcuts to defaults
                self.settings_manager.reset_to_defaults(["shortcuts"])

                # Update all rows and accelerators immediately using stored references
                for action_name in self.shortcut_rows:
                    # Get the reset shortcut from settings
                    current_shortcut = self.settings_manager.get_shortcut(action_name)

                    # Update the app accelerators
                    action_prefix = "app" if action_name in ["quit"] else "win"
                    full_action_name = f"{action_prefix}.{action_name}"
                    self.app.set_accels_for_action(
                        full_action_name, [current_shortcut] if current_shortcut else []
                    )

                self._reapply_window_shortcuts()
                for action_name, row in self.shortcut_rows.items():
                    row.set_subtitle(self._accels_label(action_name))
            dlg.close()

        dialog.connect("response", on_reset_response)
        dialog.present()

    def _accels_label(self, action_name: str) -> str:
        """All accelerators of an action, e.g. "Alt+Page Down · Ctrl+Page Down"."""
        action_prefix = "app" if action_name in ["quit"] else "win"
        accels = self.app.get_accels_for_action(f"{action_prefix}.{action_name}")
        labels = [accelerator_to_label(a) for a in accels if a]
        return " · ".join(labels) or _("Not set")

    def _reapply_window_shortcuts(self) -> None:
        """Restore conventional aliases (e.g. Ctrl+Shift+C) around the edited set."""
        if hasattr(self.app, "apply_window_shortcuts"):
            self.app.apply_window_shortcuts()

    def _find_conflicting_action(self, shortcut: str, own_action: str):
        """Return the detailed name of another action already bound to `shortcut`."""
        wanted = normalize_accelerator(shortcut)
        for action in self.app.list_action_descriptions():
            if action.split(".", 1)[-1] == own_action:
                continue
            accels = self.app.get_accels_for_action(action)
            if wanted in {normalize_accelerator(a) for a in accels}:
                return action
        return None

    @staticmethod
    def _action_title(full_action_name: str) -> str:
        action = full_action_name.split(".", 1)[-1]
        for group in SHORTCUT_DATA:
            for name, title in group["shortcuts"]:
                if name == action:
                    return title
        return action.replace("-", " ").title()
