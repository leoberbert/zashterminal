# zashterminal/ui/dialogs/ssh_key_tools_dialog.py

import os
import shlex
import stat
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from ...utils import ssh_keys
from ...utils.ssh_keys import KeyToolError
from ...utils.translation_utils import _
from .base_dialog import close_on_escape
from . import sizes


def _plain(text: str) -> str:
    return GLib.markup_escape_text(text or "")


class SshKeyToolsDialog(Adw.Window):
    """Inspect, create, convert and load SSH keys; extract a key from a certificate."""

    def __init__(self, window):
        super().__init__(
            transient_for=window,
            modal=False,
            default_width=sizes.fit(window)[0],
            default_height=sizes.fit(window)[1],
            title=_("SSH Key Tools"),
        )
        close_on_escape(self)
        self._window = window
        self._info: Optional[ssh_keys.KeyInfo] = None
        self._cert_line = ""

        view = Adw.ToolbarView()
        self.set_content(view)
        self.stack = Adw.ViewStack()
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.ViewSwitcher(policy=Adw.ViewSwitcherPolicy.WIDE, stack=self.stack)
        )
        view.add_top_bar(header)
        view.set_content(self.stack)
        for page, name, title, icon in (
            (self._build_inspect_page(), "inspect", _("Inspect"), "view-visible-symbolic"),
            (self._build_create_page(), "create", _("Create"), "list-add-symbolic"),
            (self._build_agent_page(), "agent", _("Agent"), "utilities-terminal-symbolic"),
            (self._build_certificate_page(), "certificate", _("Certificate"), "text-x-generic-symbolic"),
        ):
            self.stack.add_titled_with_icon(page, name, title, icon)
        self.stack.connect("notify::visible-child-name", self._on_page_changed)

    # ------------------------------------------------------------ helpers
    def _toast(self, message: str) -> None:
        self._window.toast_overlay.add_toast(Adw.Toast(title=message))

    def _copy(self, text: str, what: str) -> None:
        self.get_clipboard().set(text)
        self._toast(_("{what} copied.").format(what=what))

    def _choose_file(
        self,
        title: str,
        callback: Callable[[str], None],
        filters: Optional[Gio.ListStore] = None,
    ) -> None:
        dialog = Gtk.FileDialog(title=title, modal=True)
        ssh_dir = Path.home() / ".ssh"
        if ssh_dir.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(ssh_dir)))
        if filters is not None:
            dialog.set_filters(filters)

        def done(dlg, result):
            try:
                path = dlg.open_finish(result).get_path()
            except GLib.Error:
                return  # cancelled
            if path:
                callback(path)

        dialog.open(self, None, done)

    def _file_row(self, title: str, callback) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, subtitle=_("No file selected"))
        button = Gtk.Button(label=_("Choose…"), valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda _b: self._choose_file(title, callback))
        row.add_suffix(button)
        row.set_activatable_widget(button)
        return row

    @staticmethod
    def _value_row(title: str) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, subtitle_selectable=True)
        row.set_subtitle("")
        return row

    def _run_in_terminal(self, argv, title: str) -> None:
        """Open a local tab that runs ``argv`` so the user can type passphrases."""
        self._window.tab_manager.create_local_tab(
            execute_command=shlex.join(argv), working_directory=str(Path.home())
        )
        self.close()

    # ------------------------------------------------------------ Inspect
    def _build_inspect_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title=_("Key Assistant"),
            description=_(
                "Pick a private or public key to see its fingerprint and public key. The passphrase is never asked."
            ),
        )
        page.add(group)
        self.inspect_file_row = self._file_row(_("Key file"), self._inspect)
        group.add(self.inspect_file_row)

        self.info_group = Adw.PreferencesGroup(title=_("Details"))
        self.info_group.set_visible(False)
        page.add(self.info_group)
        self.row_type = self._value_row(_("Type"))
        self.row_fp = self._value_row(_("Fingerprint (SHA256)"))
        self.row_comment = self._value_row(_("Comment"))
        self.row_status = self._value_row(_("Status"))
        for row in (self.row_type, self.row_fp, self.row_comment, self.row_status):
            self.info_group.add(row)
        self.row_perm = Adw.ActionRow(
            title=_("Permissions are too open"),
            subtitle=_("ssh refuses private keys readable by other users."),
        )
        fix = Gtk.Button(label=_("Fix (chmod 600)"), valign=Gtk.Align.CENTER)
        fix.connect("clicked", self._on_fix_permissions)
        self.row_perm.add_suffix(fix)
        self.info_group.add(self.row_perm)

        self.pub_group = Adw.PreferencesGroup(title=_("Public key"))
        self.pub_group.set_visible(False)
        page.add(self.pub_group)
        self.pub_label = Gtk.Label(
            xalign=0, wrap=True, selectable=True, css_classes=["monospace", "caption"]
        )
        self.pub_label.set_margin_top(6)
        self.pub_label.set_margin_bottom(6)
        self.pub_label.set_margin_start(12)
        self.pub_label.set_margin_end(12)
        pub_row = Adw.PreferencesRow()
        pub_row.set_child(self.pub_label)
        self.pub_group.add(pub_row)
        copy_pub = Gtk.Button(label=_("Copy Public Key"), halign=Gtk.Align.START)
        copy_pub.connect("clicked", lambda _b: self._info and self._info.public_line and self._copy(self._info.public_line, _("Public key")))
        copy_fp = Gtk.Button(label=_("Copy Fingerprint"), halign=Gtk.Align.START)
        copy_fp.connect("clicked", lambda _b: self._info and self._copy(self._info.fingerprint, _("Fingerprint")))
        box = Gtk.Box(spacing=8, margin_top=8)
        box.append(copy_pub)
        box.append(copy_fp)
        self.pub_group.add(box)

        self.server_group = Adw.PreferencesGroup(
            title=_("Authorize on a server"),
            description=_("Copies an ssh-copy-id command; run it in any terminal."),
        )
        self.server_group.set_visible(False)
        page.add(self.server_group)
        self.target_row = Adw.EntryRow(title=_("user@host"))
        self.server_group.add(self.target_row)
        copy_cmd = Gtk.Button(label=_("Copy ssh-copy-id Command"), halign=Gtk.Align.START, margin_top=8)
        copy_cmd.connect("clicked", self._on_copy_copy_id)
        self.server_group.add(copy_cmd)
        return page

    def _inspect(self, path: str) -> None:
        self.inspect_file_row.set_subtitle(_plain(path))
        try:
            info = ssh_keys.inspect_key(path)
        except KeyToolError as exc:
            self._info = None
            for group in (self.info_group, self.pub_group, self.server_group):
                group.set_visible(False)
            self._toast(str(exc))
            return
        self._info = info
        self.info_group.set_visible(True)
        self.row_type.set_subtitle(f"{info.key_type} ({info.bits} bits)")
        self.row_fp.set_subtitle(_plain(info.fingerprint))
        self.row_comment.set_subtitle(_plain(info.comment) or _("(none)"))
        if not info.is_private:
            status = _("Public key")
        elif info.encrypted:
            status = _("Private key, protected by a passphrase")
        else:
            status = _("Private key, no passphrase")
        self.row_status.set_subtitle(status)
        self.row_perm.set_visible("permissions" in info.warnings)
        self.pub_group.set_visible(True)
        if info.public_line:
            self.pub_label.set_label(info.public_line)
        else:
            self.pub_label.set_label(
                _("The public key is hidden by the passphrase. Use the matching .pub file.")
            )
        pub_file = path if not info.is_private else path + ".pub"
        self.server_group.set_visible(os.path.isfile(pub_file))

    def _on_fix_permissions(self, _button) -> None:
        if self._info:
            os.chmod(self._info.path, stat.S_IRUSR | stat.S_IWUSR)
            self._inspect(self._info.path)
            self._toast(_("Permissions set to 600."))

    def _on_copy_copy_id(self, _button) -> None:
        if not self._info:
            return
        target = self.target_row.get_text().strip()
        if not target or target.startswith("-") or any(c.isspace() for c in target):
            self._toast(_("Enter the server as user@host."))
            return
        pub = self._info.path if not self._info.is_private else self._info.path + ".pub"
        self._copy(shlex.join(["ssh-copy-id", "-i", pub, target]), _("Command"))

    # ------------------------------------------------------------ Create
    def _build_create_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage()
        new_group = Adw.PreferencesGroup(
            title=_("New key pair"),
            description=_("Runs ssh-keygen in a terminal tab, where you type the passphrase (leave it empty for none)."),
        )
        page.add(new_group)
        self.type_row = Adw.ComboRow(title=_("Type"), subtitle=_("Ed25519 is the recommended choice"))
        self._type_keys = list(ssh_keys.KEY_TYPES)
        self.type_row.set_model(
            Gtk.StringList.new(["Ed25519", "RSA 4096", "ECDSA 384"])
        )
        self.type_row.connect("notify::selected", self._on_type_changed)
        new_group.add(self.type_row)
        self.path_row = Adw.EntryRow(title=_("File"))
        self.path_row.set_text(ssh_keys.suggest_key_path("ed25519"))
        new_group.add(self.path_row)
        user = GLib.get_user_name()
        self.comment_row = Adw.EntryRow(title=_("Comment"))
        self.comment_row.set_text(f"{user}@{GLib.get_host_name()}")
        new_group.add(self.comment_row)
        generate = Gtk.Button(
            label=_("Generate in Terminal"), css_classes=["suggested-action"],
            halign=Gtk.Align.START, margin_top=8,
        )
        generate.connect("clicked", self._on_generate)
        new_group.add(generate)

        convert_group = Adw.PreferencesGroup(
            title=_("Convert private key"),
            description=_(
                "Re-saves an old PEM key in the OpenSSH format. A backup copy is made first."
            ),
        )
        page.add(convert_group)
        self._convert_path = ""
        self.convert_row = self._file_row(_("Private key"), self._on_convert_chosen)
        convert_group.add(self.convert_row)
        self.convert_button = Gtk.Button(
            label=_("Convert in Terminal"), halign=Gtk.Align.START, margin_top=8, sensitive=False
        )
        self.convert_button.connect("clicked", self._on_convert)
        convert_group.add(self.convert_button)
        return page

    def _on_type_changed(self, *_args) -> None:
        current = self.path_row.get_text().strip()
        kind = self._type_keys[self.type_row.get_selected()]
        defaults = {Path(ssh_keys.suggest_key_path(k)).name for k in self._type_keys}
        if not current or Path(current).name.rsplit("_", 1)[0] in {f"id_{k}" for k in self._type_keys} or Path(current).name in defaults:
            self.path_row.set_text(ssh_keys.suggest_key_path(kind))

    def _on_generate(self, _button) -> None:
        kind = self._type_keys[self.type_row.get_selected()]
        try:
            argv = ssh_keys.generate_command(
                kind, self.path_row.get_text().strip(), self.comment_row.get_text()
            )
        except KeyToolError as exc:
            self._toast(str(exc))
            return
        self._run_in_terminal(argv, _("Generate key"))

    def _on_convert_chosen(self, path: str) -> None:
        self._convert_path = path
        self.convert_row.set_subtitle(_plain(path))
        self.convert_button.set_sensitive(True)

    def _on_convert(self, _button) -> None:
        try:
            argv = ssh_keys.convert_command(self._convert_path)
            backup = ssh_keys.backup_key(self._convert_path)
        except KeyToolError as exc:
            self._toast(str(exc))
            return
        self._toast(_("Backup saved as {path}").format(path=backup))
        self._run_in_terminal(argv, _("Convert key"))

    # ------------------------------------------------------------ Agent
    def _build_agent_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage()
        self.agent_group = Adw.PreferencesGroup(
            title=_("Keys loaded in the SSH agent"),
            description=_("Keys the agent offers to servers without asking again."),
        )
        page.add(self.agent_group)
        self._agent_rows = []
        self.agent_status = Adw.ActionRow(title="")
        self.agent_group.add(self.agent_status)
        actions = Adw.PreferencesGroup()
        page.add(actions)
        box = Gtk.Box(spacing=8)
        refresh = Gtk.Button(label=_("Refresh"))
        refresh.connect("clicked", lambda _b: self._refresh_agent())
        add = Gtk.Button(label=_("Add Key…"))
        add.connect("clicked", lambda _b: self._choose_file(_("Add Key"), self._on_agent_add))
        self.remove_all_button = Gtk.Button(label=_("Remove All"), css_classes=["destructive-action"])
        self.remove_all_button.connect("clicked", self._on_remove_all)
        for b in (refresh, add, self.remove_all_button):
            box.append(b)
        actions.add(box)
        return page

    def _refresh_agent(self) -> None:
        for row in self._agent_rows:
            self.agent_group.remove(row)
        self._agent_rows = []
        try:
            keys = ssh_keys.list_agent_keys()
        except KeyToolError as exc:
            self.agent_status.set_title(_plain(str(exc)))
            self.agent_status.set_visible(True)
            self.remove_all_button.set_sensitive(False)
            return
        self.remove_all_button.set_sensitive(bool(keys))
        files = ssh_keys.fingerprint_map() if keys else {}
        self.agent_status.set_title(_("The agent has no keys.") if not keys else "")
        self.agent_status.set_visible(not keys)
        for key in keys:
            row = Adw.ActionRow(
                title=_plain(key.comment) or _("(no comment)"),
                subtitle=_plain(f"{key.key_type} ({key.bits}) • {key.fingerprint}"),
                subtitle_selectable=True,
            )
            key_file = key.file_path or files.get(key.fingerprint)
            if key_file:
                button = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"], tooltip_text=_("Remove from agent"))
                button.connect("clicked", self._on_remove_one, key_file)
                row.add_suffix(button)
            self.agent_group.add(row)
            self._agent_rows.append(row)

    def _on_remove_one(self, _button, path: str) -> None:
        try:
            ssh_keys.remove_agent_key(path)
        except KeyToolError as exc:
            self._toast(str(exc))
        self._refresh_agent()

    def _on_agent_add(self, path: str) -> None:
        self._run_in_terminal(["ssh-add", path], _("Add key"))

    def _on_remove_all(self, _button) -> None:
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Remove All Keys?"),
            body=_("Every key will be unloaded from the SSH agent. The key files are not deleted."),
            close_response="cancel",
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("remove", _("Remove All"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "remove":
                try:
                    ssh_keys.remove_all_agent_keys()
                except KeyToolError as exc:
                    self._toast(str(exc))
                self._refresh_agent()

        dialog.connect("response", on_response)
        dialog.present()

    def _on_page_changed(self, *_args) -> None:
        if self.stack.get_visible_child_name() == "agent":
            self._refresh_agent()

    # ------------------------------------------------------------ Certificate
    def _build_certificate_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title=_("Public key from a certificate"),
            description=_(
                "Extracts the OpenSSH public key from a PEM or DER certificate, or a PKCS#12 file without a password."
            ),
        )
        page.add(group)
        self.cert_row = self._file_row(_("Certificate"), self._on_certificate)
        group.add(self.cert_row)
        self.cert_result = Adw.PreferencesGroup(title=_("Result"))
        self.cert_result.set_visible(False)
        page.add(self.cert_result)
        self.cert_fp_row = self._value_row(_("Fingerprint (SHA256)"))
        self.cert_result.add(self.cert_fp_row)
        self.cert_label = Gtk.Label(xalign=0, wrap=True, selectable=True, css_classes=["monospace", "caption"])
        for side in ("top", "bottom", "start", "end"):
            getattr(self.cert_label, f"set_margin_{side}")(6 if side in ("top", "bottom") else 12)
        label_row = Adw.PreferencesRow()
        label_row.set_child(self.cert_label)
        self.cert_result.add(label_row)
        box = Gtk.Box(spacing=8, margin_top=8)
        copy = Gtk.Button(label=_("Copy"))
        copy.connect("clicked", lambda _b: self._cert_line and self._copy(self._cert_line, _("Public key")))
        save = Gtk.Button(label=_("Save as .pub…"))
        save.connect("clicked", self._on_save_certificate_key)
        box.append(copy)
        box.append(save)
        self.cert_result.add(box)
        return page

    def _on_certificate(self, path: str) -> None:
        self.cert_row.set_subtitle(_plain(path))
        try:
            line, fingerprint = ssh_keys.certificate_public_key(path)
        except KeyToolError as exc:
            self._cert_line = ""
            self.cert_result.set_visible(False)
            self._toast(str(exc))
            return
        self._cert_line = line
        self.cert_label.set_label(line)
        self.cert_fp_row.set_subtitle(_plain(fingerprint))
        self.cert_result.set_visible(True)

    def _on_save_certificate_key(self, _button) -> None:
        dialog = Gtk.FileDialog(title=_("Save Public Key"), modal=True)
        dialog.set_initial_name("certificate.pub")

        def done(dlg, result):
            try:
                path = dlg.save_finish(result).get_path()
            except GLib.Error:
                return
            try:
                Path(path).write_text(self._cert_line + "\n", encoding="utf-8")
            except OSError as exc:
                self._toast(str(exc))
                return
            self._toast(_("Saved {path}").format(path=path))

        dialog.save(self, None, done)
