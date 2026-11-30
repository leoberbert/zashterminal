# zashterminal/ui/dialogs/passphrase_dialog.py

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from ...utils import crypto
from ...utils.translation_utils import _
from . import sizes
from .base_dialog import close_on_escape


class PassphraseDialog(Adw.Window):
    """Set, change or remove the passphrase protecting saved session passwords."""

    def __init__(self, window):
        super().__init__(
            transient_for=window,
            modal=True,
            default_width=sizes.fit(window)[0],
            title=_("Configuration Passphrase"),
        )
        close_on_escape(self)
        self._window = window
        self._settings = window.settings_manager
        self._check = self._settings.get("config_passphrase_check", "")

        view = Adw.ToolbarView()
        self.set_content(view)
        header = Adw.HeaderBar()
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel)
        self.save_button = Gtk.Button(label=_("Save"), css_classes=["suggested-action"])
        self.save_button.connect("clicked", self._on_save)
        header.pack_end(self.save_button)
        view.add_top_bar(header)

        page = Adw.PreferencesPage()
        view.set_content(page)
        group = Adw.PreferencesGroup(
            description=_(
                "The passphrase protects the passwords saved in your sessions. It is asked when the application starts and is never stored. If you forget it, the saved passwords are lost. Leave the new passphrase empty to remove it."
            )
        )
        page.add(group)
        self.current_row = Adw.PasswordEntryRow(title=_("Current passphrase"))
        self.current_row.set_visible(bool(self._check))
        self.new_row = Adw.PasswordEntryRow(title=_("New passphrase"))
        self.confirm_row = Adw.PasswordEntryRow(title=_("Confirm new passphrase"))
        for row in (self.current_row, self.new_row, self.confirm_row):
            group.add(row)
        self.error_label = Gtk.Label(xalign=0, wrap=True, css_classes=["error"])
        self.error_label.set_visible(False)
        group.add(self.error_label)

    def _fail(self, message: str) -> None:
        self.error_label.set_label(message)
        self.error_label.set_visible(True)

    def _on_save(self, _button) -> None:
        old = self.current_row.get_text() if self._check else ""
        new = self.new_row.get_text()
        if self._check and not crypto.verify_passphrase(self._check, old):
            return self._fail(_("The current passphrase is not correct."))
        if new != self.confirm_row.get_text():
            return self._fail(_("The new passphrases do not match."))
        if not self._check and not new:
            return self._fail(_("Enter a new passphrase."))
        try:
            changed, failed = self._window.session_operations.change_config_passphrase(old, new)
        except Exception as exc:
            return self._fail(str(exc))
        crypto.set_active_passphrase(new)
        self._settings.set("config_passphrase_check", crypto.make_passphrase_check(new) if new else "")
        self.close()
        message = (
            _("Passphrase updated ({count} password(s) re-encrypted).").format(count=changed)
            if new
            else _("Passphrase removed ({count} password(s) re-encrypted).").format(count=changed)
        )
        if failed:
            message += " " + _("{count} could not be decrypted.").format(count=failed)
        self._window.toast_overlay.add_toast(Adw.Toast(title=message))
