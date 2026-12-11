# zashterminal/sessions/operations.py

import os
import threading
from functools import partial
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple, Union

from gi.repository import Gio

from ..core.signals import AppSignals
from ..helpers import generate_unique_name
from ..utils.logger import get_logger
from ..utils.putty_import import (
    import_multiputty_sessions_from_file,
    import_putty_sessions_from_file,
)
from ..utils.ssh_config_parser import SSHConfigParser
from ..utils.translation_utils import _
from .models import SessionFolder, SessionItem
from .results import OperationResult
from .storage import get_storage_manager
from .validation import validate_folder_for_add, validate_session_for_add


class SessionOperations:
    """Handles CRUD and organizational operations for sessions and folders."""

    def __init__(
        self,
        session_store: Gio.ListStore,
        folder_store: Gio.ListStore,
        settings_manager,
    ):
        self.logger = get_logger("zashterminal.sessions.operations")
        self.session_store = session_store
        self.folder_store = folder_store
        self.settings_manager = settings_manager
        self._operation_lock = threading.RLock()
        self.storage_manager = get_storage_manager()
        ignored_list = self.settings_manager.get("ignored_ssh_config_hosts", []) or []
        self._ignored_ssh_config_hosts = set(ignored_list)

    def _add_item(
        self,
        item: Union[SessionItem, SessionFolder],
        store: Gio.ListStore,
        validator: Callable[[Union[SessionItem, SessionFolder]], OperationResult],
        item_type_name: str,
    ) -> OperationResult:
        """Generic method to add an item to a store with validation and rollback."""
        validation_result = validator(item)
        if not validation_result.success:
            return validation_result

        store.append(item)
        if not self._save_changes():
            self._remove_item_from_store(item)  # Rollback
            return OperationResult(
                False,
                _("Failed to save {item_type} data.").format(item_type=item_type_name),
            )

        self.logger.info(
            f"{item_type_name.capitalize()} added successfully: '{item.name}'"
        )
        return OperationResult(
            True,
            _("{item_type} '{name}' added successfully.").format(
                item_type=item_type_name.capitalize(), name=item.name
            ),
            item,
        )

    def add_session(self, session: SessionItem) -> OperationResult:
        """Adds a new session to the store with validation."""
        with self._operation_lock:
            validator = partial(
                validate_session_for_add,
                session_store=self.session_store,
                folder_store=self.folder_store,
            )
            result = self._add_item(session, self.session_store, validator, "session")
            if result.success:
                AppSignals.get().emit("session-created", session)
            return result

    def update_session(
        self, position: int, updated_session: SessionItem
    ) -> OperationResult:
        """Updates an existing session in the store."""
        with self._operation_lock:
            original_session = self.session_store.get_item(position)
            if not isinstance(original_session, SessionItem):
                return OperationResult(False, _("Item at position is not a session."))

            # Store original data for rollback
            original_data = original_session.to_dict()

            # Apply updates
            original_session.name = updated_session.name
            original_session.session_type = updated_session.session_type
            original_session.host = updated_session.host
            original_session.user = updated_session.user
            original_session.port = updated_session.port
            original_session.auth_type = updated_session.auth_type
            # The auth_value setter handles the keyring
            original_session.auth_value = updated_session.auth_value
            original_session.folder_path = updated_session.folder_path
            original_session.tab_color = updated_session.tab_color
            original_session.post_login_command_enabled = (
                updated_session.post_login_command_enabled
            )
            original_session.post_login_command = (
                updated_session.post_login_command
            )
            original_session.sftp_session_enabled = (
                updated_session.sftp_session_enabled
            )
            original_session.sftp_local_directory = (
                updated_session.sftp_local_directory
            )
            original_session.sftp_remote_directory = (
                updated_session.sftp_remote_directory
            )
            original_session.port_forwardings = updated_session.port_forwardings
            original_session.x11_forwarding = updated_session.x11_forwarding
            original_session.ssh_connection_mode = updated_session.ssh_connection_mode
            original_session.proxy_jump = updated_session.proxy_jump
            original_session.broadcast_group = updated_session.broadcast_group
            original_session.transcript_logging = updated_session.transcript_logging
            # Local terminal options
            original_session.local_working_directory = (
                updated_session.local_working_directory
            )
            original_session.local_startup_command = (
                updated_session.local_startup_command
            )
            for attr in (
                "serial_device", "serial_baud", "serial_data_bits",
                "serial_parity", "serial_stop_bits", "serial_flow",
            ):
                setattr(original_session, attr, getattr(updated_session, attr))

            # Per-session highlighting overrides (tri-state)
            original_session.output_highlighting = updated_session.output_highlighting
            original_session.command_specific_highlighting = (
                updated_session.command_specific_highlighting
            )
            original_session.cat_colorization = updated_session.cat_colorization
            original_session.shell_input_highlighting = (
                updated_session.shell_input_highlighting
            )

            if not self._save_changes():
                # Rollback changes on failure by recreating the item from original data
                rolled_back_session = SessionItem.from_dict(original_data)
                self.session_store.remove(position)
                self.session_store.insert(position, rolled_back_session)
                return OperationResult(False, _("Failed to save updated session data."))

            self.logger.info(f"Session updated successfully: '{original_session.name}'")
            result = OperationResult(
                True,
                _("Session '{name}' updated successfully.").format(
                    name=original_session.name
                ),
                original_session,
            )
            AppSignals.get().emit("session-updated", original_session.name)
            return result

    def remove_session(self, session: SessionItem) -> OperationResult:
        """Removes a session from the store."""
        with self._operation_lock:
            session_name = session.name  # Capture name before removal
            position = self._find_item_position(session)
            if position == -1:
                return OperationResult(False, _("Session not found."))

            self.session_store.remove(position)
            if not self._save_changes():
                self.session_store.insert(position, session)  # Rollback
                return OperationResult(
                    False, _("Failed to save after session removal.")
                )

            if getattr(session, "source", "user") == "ssh_config":
                key = self._make_ssh_config_key(session.user, session.host, session.port)
                if key not in self._ignored_ssh_config_hosts:
                    self._ignored_ssh_config_hosts.add(key)
                    self._persist_ignored_hosts()

            self.logger.info(f"Session removed successfully: '{session_name}'")
            result = OperationResult(
                True,
                _("Session '{name}' removed successfully.").format(name=session_name),
            )
            AppSignals.get().emit("session-deleted", session_name)
            return result

    def add_folder(self, folder: SessionFolder) -> OperationResult:
        """Adds a new folder to the store."""
        with self._operation_lock:
            validator = partial(validate_folder_for_add, folder_store=self.folder_store)
            result = self._add_item(folder, self.folder_store, validator, "folder")
            if result.success:
                AppSignals.get().emit("folder-created", folder)
            return result

    def update_folder(
        self, position: int, updated_folder: SessionFolder
    ) -> OperationResult:
        """Updates an existing folder and handles path changes for children."""
        with self._operation_lock:
            original_folder = self.folder_store.get_item(position)
            if not isinstance(original_folder, SessionFolder):
                return OperationResult(False, _("Item at position is not a folder."))

            old_path = original_folder.path
            new_path = updated_folder.path

            original_folder.name = updated_folder.name
            original_folder.parent_path = updated_folder.parent_path
            original_folder.path = new_path

            if old_path != new_path:
                self._update_child_paths(old_path, new_path)

            if not self._save_changes():
                return OperationResult(False, _("Failed to save updated folder data."))

            self.logger.info(f"Folder updated successfully: '{original_folder.name}'")
            result = OperationResult(
                True,
                _("Folder '{name}' updated successfully.").format(
                    name=original_folder.name
                ),
                original_folder,
            )
            AppSignals.get().emit("folder-updated", original_folder.name)
            return result

    def remove_folder(
        self, folder: SessionFolder, force: bool = False
    ) -> OperationResult:
        """Removes a folder, and optionally its contents."""
        with self._operation_lock:
            folder_name = folder.name  # Capture name before removal
            if not force and self._folder_has_children(folder.path):
                return OperationResult(False, _("Cannot remove a non-empty folder."))

            if force:
                self._remove_folder_children(folder.path)

            position = self._find_item_position(folder)
            if position == -1:
                return OperationResult(False, _("Folder not found."))

            self.folder_store.remove(position)
            if not self._save_changes():
                return OperationResult(False, _("Failed to save after folder removal."))

            self.logger.info(f"Folder removed successfully: '{folder_name}'")
            result = OperationResult(
                True,
                _("Folder '{name}' removed successfully.").format(name=folder_name),
            )
            AppSignals.get().emit("folder-deleted", folder_name)
            return result

    def move_session_to_folder(
        self, session: SessionItem, target_folder_path: str
    ) -> OperationResult:
        """Moves a session to a different folder."""
        with self._operation_lock:
            if session.folder_path == target_folder_path:
                return OperationResult(True, "Session already in target folder.")

            original_folder = session.folder_path
            session.folder_path = target_folder_path

            if not self._save_changes():
                session.folder_path = original_folder  # Rollback
                return OperationResult(False, _("Failed to save after moving session."))

            self.logger.info(
                f"Session '{session.name}' moved to '{target_folder_path or 'root'}'"
            )
            result = OperationResult(True, _("Session moved successfully."), session)
            AppSignals.get().emit("session-updated", session.name)
            return result

    def move_folder(
        self, folder: SessionFolder, target_parent_path: str
    ) -> OperationResult:
        """Moves a folder to a new parent folder."""
        with self._operation_lock:
            if folder.parent_path == target_parent_path:
                return OperationResult(True, "Folder already in target parent.")
            if target_parent_path.startswith(folder.path + "/"):
                return OperationResult(False, _("Cannot move a folder into itself."))

            _found, position = self.find_folder_by_path(folder.path)
            if position == -1:
                return OperationResult(False, _("Folder not found."))

            updated_folder = SessionFolder.from_dict(folder.to_dict())
            updated_folder.parent_path = target_parent_path
            updated_folder.path = (
                f"{target_parent_path}/{updated_folder.name}"
                if target_parent_path
                else f"/{updated_folder.name}"
            )
            return self.update_folder(position, updated_folder)

    def duplicate_session(self, session: SessionItem) -> OperationResult:
        """Duplicates a session, giving it a unique name."""
        with self._operation_lock:
            new_item = SessionItem.from_dict(session.to_dict())
            existing_names = self._get_session_names_in_folder(session.folder_path)
            new_item.name = generate_unique_name(new_item.name, existing_names)
            return self.add_session(new_item)

    def import_sessions_from_ssh_config(
        self, config_path: Optional[Union[str, Path]] = None
    ) -> OperationResult:
        """Imports SSH sessions from an OpenSSH-style config file."""
        with self._operation_lock:
            default_path = Path.home() / ".ssh" / "config"
            target_path = Path(config_path).expanduser() if config_path else default_path

            if not target_path.exists():
                message = _("SSH config file not found at {path}").format(
                    path=str(target_path)
                )
                self.logger.warning(message)
                return OperationResult(False, message)

            parser = SSHConfigParser()
            try:
                entries = parser.parse(target_path)
            except Exception as exc:  # pragma: no cover - defensive
                error_msg = _("Failed to parse SSH config: {error}").format(error=exc)
                self.logger.error(error_msg)
                return OperationResult(False, error_msg)

            if not entries:
                message = _("No host entries found in SSH config.")
                self.logger.info(message)
                return OperationResult(False, message)

            imported_count = 0
            warnings: List[str] = []
            existing_names = self._get_session_names_in_folder("")

            for entry in entries:
                hostname = entry.hostname or entry.alias
                if not hostname:
                    warnings.append(
                        _("Skipped host '{alias}': missing hostname.").format(
                            alias=entry.alias
                        )
                    )
                    continue

                user = entry.user or ""
                port = entry.port or 22
                entry_key = self._make_ssh_config_key(user, hostname, port)

                if entry_key in self._ignored_ssh_config_hosts:
                    self.logger.debug(
                        f"Skipping ignored SSH config host: {entry_key}"
                    )
                    continue

                existing_session = self._find_existing_ssh_session(hostname, user, port)
                if existing_session:
                    continue

                session_name = generate_unique_name(entry.alias, existing_names)
                candidate_identity = (
                    os.path.expanduser(entry.identity_file)
                    if entry.identity_file
                    else ""
                )

                session = SessionItem(
                    name=session_name,
                    session_type="ssh",
                    host=hostname,
                    user=user,
                    port=port,
                    auth_type="key",
                    auth_value=candidate_identity,
                    x11_forwarding=bool(entry.forward_x11),
                    proxy_jump=entry.proxy_jump or "",
                    source="ssh_config",
                )

                result = self.add_session(session)
                if result.success:
                    if entry_key in self._ignored_ssh_config_hosts:
                        self._ignored_ssh_config_hosts.remove(entry_key)
                        self._persist_ignored_hosts()
                    imported_count += 1
                    existing_names.add(session_name)
                else:
                    warning_text = result.message or _(
                        "Failed to import host '{alias}'."
                    ).format(alias=entry.alias)
                    warnings.append(warning_text)

            if imported_count == 0:
                message = _("No sessions were imported from {path}.").format(
                    path=str(target_path)
                )
                self.logger.info(message)
                return OperationResult(False, message, warnings=warnings)

            success_message = _("Imported {count} session(s) from {path}.").format(
                count=imported_count, path=str(target_path)
            )
            self.logger.info(success_message)
            return OperationResult(True, success_message, warnings=warnings)

    def import_sessions_from_securecrt_directory(
        self, root_path: Union[str, Path]
    ) -> OperationResult:
        """Imports folders/sessions from a SecureCRT Sessions directory tree."""
        with self._operation_lock:
            target_root = Path(root_path).expanduser()
            if not target_root.exists() or not target_root.is_dir():
                message = _("SecureCRT sessions folder not found at {path}").format(
                    path=str(target_root)
                )
                self.logger.warning(message)
                return OperationResult(False, message)

            warnings: List[str] = []
            imported_count = 0
            created_folder_count = 0

            existing_folder_paths: Set[str] = {
                folder.path
                for folder in self.folder_store
                if isinstance(folder, SessionFolder)
            }
            session_names_by_folder: Dict[str, Set[str]] = {}
            visited_dirs: Set[str] = set()

            def get_folder_session_names(folder_path: str) -> Set[str]:
                names = session_names_by_folder.get(folder_path)
                if names is None:
                    names = set(self._get_session_names_in_folder(folder_path))
                    session_names_by_folder[folder_path] = names
                return names

            def import_directory(dir_path: Path, folder_path: str) -> bool:
                nonlocal imported_count, created_folder_count

                try:
                    dir_key = str(dir_path.resolve())
                except Exception:
                    dir_key = str(dir_path)
                if dir_key in visited_dirs:
                    return False
                visited_dirs.add(dir_key)

                folder_data = self._parse_securecrt_ini_file(
                    dir_path / "__FolderData__.ini"
                )
                listed_folders = self._split_securecrt_list(
                    folder_data.get("Folder List", "")
                )
                listed_sessions = self._split_securecrt_list(
                    folder_data.get("Session List", "")
                )

                child_dirs: Dict[str, Path] = {}
                ini_files: Dict[str, Path] = {}
                try:
                    for item in dir_path.iterdir():
                        if item.is_dir():
                            child_dirs[item.name] = item
                        elif (
                            item.is_file()
                            and item.suffix.lower() == ".ini"
                            and item.name != "__FolderData__.ini"
                        ):
                            ini_files[item.stem] = item
                except OSError as exc:
                    warnings.append(
                        _("Could not read directory {path}: {error}").format(
                            path=str(dir_path), error=exc
                        )
                    )
                    return False

                ordered_session_files: List[Path] = []
                if listed_sessions:
                    for session_stem in listed_sessions:
                        ini_file = ini_files.pop(session_stem, None)
                        if ini_file is None:
                            ini_file = self._find_case_insensitive_ini_file(
                                dir_path, session_stem
                            )
                            if ini_file:
                                ini_files.pop(ini_file.stem, None)
                        if ini_file is None:
                            warnings.append(
                                _(
                                    "Listed SecureCRT session '{name}' was not found under {path}."
                                ).format(name=session_stem, path=str(dir_path))
                            )
                            continue
                        ordered_session_files.append(ini_file)

                ordered_session_files.extend(
                    sorted(ini_files.values(), key=lambda p: p.name.lower())
                )

                valid_session_files: List[Path] = []
                for ini_file in ordered_session_files:
                    session_data = self._parse_securecrt_ini_file(ini_file)
                    hostname = session_data.get("Hostname", "").strip()
                    if not hostname:
                        warnings.append(
                            _("Skipped '{name}': missing Hostname field.").format(
                                name=ini_file.name
                            )
                        )
                        continue
                    valid_session_files.append(ini_file)

                has_sessions_in_subtree = False

                if valid_session_files:
                    if folder_path:
                        created_folder_count += self._ensure_folder_hierarchy_exists(
                            folder_path, existing_folder_paths
                        )

                    for ini_file in valid_session_files:
                        session_data = self._parse_securecrt_ini_file(ini_file)
                        username = session_data.get("Username", "").strip()
                        password_v2 = session_data.get("Password V2", "").strip()
                        auth_type = "password" if password_v2 else ""

                        existing_names = get_folder_session_names(folder_path)
                        session_name = generate_unique_name(ini_file.stem, existing_names)

                        session = SessionItem(
                            name=session_name,
                            session_type="ssh",
                            host=session_data.get("Hostname", "").strip(),
                            user=username,
                            auth_type=auth_type,
                            auth_value=password_v2 if password_v2 else "",
                            folder_path=folder_path,
                            source="securecrt",
                        )

                        if not session.validate():
                            warnings.append(
                                _("Skipped '{name}': invalid session data.").format(
                                    name=ini_file.name
                                )
                            )
                            continue

                        self.session_store.append(session)
                        existing_names.add(session_name)
                        imported_count += 1
                        has_sessions_in_subtree = True

                ordered_child_dirs: List[Path] = []
                processed_child_names: Set[str] = set()

                for folder_name in listed_folders:
                    child_dir = child_dirs.get(folder_name)
                    if child_dir is None:
                        warnings.append(
                            _(
                                "Listed SecureCRT folder '{name}' was not found under {path}."
                            ).format(name=folder_name, path=str(dir_path))
                        )
                        continue
                    ordered_child_dirs.append(child_dir)
                    processed_child_names.add(folder_name)

                for child_name in sorted(child_dirs.keys(), key=str.lower):
                    if child_name not in processed_child_names:
                        ordered_child_dirs.append(child_dirs[child_name])

                for child_dir in ordered_child_dirs:
                    child_folder_path = (
                        f"{folder_path}/{child_dir.name}" if folder_path else f"/{child_dir.name}"
                    )
                    child_has_sessions = import_directory(child_dir, child_folder_path)
                    if child_has_sessions:
                        has_sessions_in_subtree = True

                return has_sessions_in_subtree

            import_directory(target_root, "")

            if imported_count == 0:
                message = _("No SecureCRT sessions were imported from {path}.").format(
                    path=str(target_root)
                )
                self.logger.info(message)
                return OperationResult(False, message, warnings=warnings)

            if not self._save_changes():
                message = _("Failed to save imported SecureCRT sessions.")
                self.logger.error(message)
                return OperationResult(False, message, warnings=warnings)

            AppSignals.get().emit("request-tree-refresh")
            message = _(
                "Imported {sessions} SecureCRT session(s) and {folders} folder(s) from {path}."
            ).format(
                sessions=imported_count,
                folders=created_folder_count,
                path=str(target_root),
            )
            self.logger.info(message)
            return OperationResult(True, message, warnings=warnings)

    def import_sessions_from_putty_file(
        self, file_path: Union[str, Path], *, split_folders: bool = True
    ) -> OperationResult:
        """Import SSH sessions from a PuTTY .reg or portable .ini export."""
        with self._operation_lock:
            target = Path(file_path).expanduser()
            if not target.exists() or not target.is_file():
                message = _("PuTTY sessions file not found at {path}").format(
                    path=str(target)
                )
                return OperationResult(False, message)

            try:
                entries, parse_warnings = import_putty_sessions_from_file(
                    target, split_folders=split_folders
                )
            except Exception as exc:
                message = _("Failed to parse PuTTY file: {error}").format(error=exc)
                self.logger.error(message)
                return OperationResult(False, message)

            warnings: List[str] = list(parse_warnings)
            if not entries:
                message = _("No PuTTY SSH sessions were imported from {path}.").format(
                    path=str(target)
                )
                return OperationResult(False, message, warnings=warnings)

            return self._commit_imported_ssh_entries(
                entries=[
                    {
                        "name": entry.name,
                        "folder_path": entry.folder_path,
                        "host": entry.host,
                        "user": entry.user,
                        "port": entry.port,
                        "auth_type": entry.auth_type,
                        "auth_value": entry.auth_value,
                        "post_login_command": entry.post_login_command,
                        "port_forwardings": entry.port_forwardings,
                        "source": "putty",
                    }
                    for entry in entries
                ],
                warnings=warnings,
                success_template=_(
                    "Imported {count} PuTTY session(s) from {path}."
                ),
                path=str(target),
            )

    def import_sessions_from_multiputty_file(
        self, file_path: Union[str, Path]
    ) -> OperationResult:
        """Import SSH sessions from a Multi PuTTY .xml / mputty.dat export."""
        with self._operation_lock:
            target = Path(file_path).expanduser()
            if not target.exists() or not target.is_file():
                message = _("Multi PuTTY sessions file not found at {path}").format(
                    path=str(target)
                )
                return OperationResult(False, message)

            try:
                entries, parse_warnings = import_multiputty_sessions_from_file(target)
            except Exception as exc:
                message = _("Failed to parse Multi PuTTY file: {error}").format(
                    error=exc
                )
                self.logger.error(message)
                return OperationResult(False, message)

            warnings: List[str] = list(parse_warnings)
            if not entries:
                message = _(
                    "No Multi PuTTY SSH sessions were imported from {path}."
                ).format(path=str(target))
                return OperationResult(False, message, warnings=warnings)

            return self._commit_imported_ssh_entries(
                entries=[
                    {
                        "name": entry.name,
                        "folder_path": entry.folder_path,
                        "host": entry.host,
                        "user": entry.user,
                        "port": entry.port,
                        "auth_type": entry.auth_type,
                        "auth_value": entry.auth_value,
                        "post_login_command": entry.post_login_command,
                        "port_forwardings": entry.port_forwardings,
                        "source": "multiputty",
                    }
                    for entry in entries
                ],
                warnings=warnings,
                success_template=_(
                    "Imported {count} Multi PuTTY session(s) from {path}."
                ),
                path=str(target),
            )

    def import_sessions_from_mremoteng_file(
        self,
        file_path: Union[str, Path],
        *,
        master_password: Optional[str] = None,
    ) -> OperationResult:
        """Import SSH sessions from an mRemoteNG confCons.xml file."""
        with self._operation_lock:
            target = Path(file_path).expanduser()
            if not target.exists() or not target.is_file():
                message = _("mRemoteNG file not found at {path}").format(
                    path=str(target)
                )
                return OperationResult(False, message)

            try:
                # Imported here: pycryptodome costs ~80 ms and only mRemoteNG
                # imports need it.
                from ..utils.mremoteng_import import (
                    import_mremoteng_sessions_from_file,
                )

                entries, parse_warnings, needs_password = (
                    import_mremoteng_sessions_from_file(
                        target, master_password=master_password
                    )
                )
            except Exception as exc:
                message = _("Failed to parse mRemoteNG file: {error}").format(
                    error=exc
                )
                self.logger.error(message)
                return OperationResult(False, message)

            if needs_password:
                return OperationResult(
                    False,
                    _("master-password-required"),
                    warnings=parse_warnings,
                )

            warnings: List[str] = list(parse_warnings)
            if not entries:
                message = _(
                    "No mRemoteNG SSH sessions were imported from {path}."
                ).format(path=str(target))
                return OperationResult(False, message, warnings=warnings)

            return self._commit_imported_ssh_entries(
                entries=[
                    {
                        "name": entry.name,
                        "folder_path": entry.folder_path,
                        "host": entry.host,
                        "user": entry.user,
                        "port": entry.port,
                        "auth_type": "password" if entry.password else "",
                        "auth_value": entry.password,
                        "post_login_command": "",
                        "port_forwardings": [],
                        "source": "mremoteng",
                    }
                    for entry in entries
                ],
                warnings=warnings,
                success_template=_(
                    "Imported {count} mRemoteNG session(s) from {path}."
                ),
                path=str(target),
            )

    def _commit_imported_ssh_entries(
        self,
        *,
        entries: List[dict],
        warnings: List[str],
        success_template: str,
        path: str,
    ) -> OperationResult:
        """Shared batch save path for PuTTY / mRemoteNG style imports."""
        existing_folder_paths: Set[str] = {
            folder.path
            for folder in self.folder_store
            if isinstance(folder, SessionFolder)
        }
        session_names_by_folder: Dict[str, Set[str]] = {}
        imported_count = 0
        created_folder_count = 0

        def folder_names(folder_path: str) -> Set[str]:
            names = session_names_by_folder.get(folder_path)
            if names is None:
                names = set(self._get_session_names_in_folder(folder_path))
                session_names_by_folder[folder_path] = names
            return names

        for entry in entries:
            folder_path = entry.get("folder_path") or ""
            if folder_path in {"/", "."}:
                folder_path = ""
            if folder_path and not folder_path.startswith("/"):
                folder_path = f"/{folder_path}"

            if folder_path:
                created_folder_count += self._ensure_folder_hierarchy_exists(
                    folder_path, existing_folder_paths
                )

            existing_names = folder_names(folder_path)
            session_name = generate_unique_name(
                entry.get("name") or "Imported Session", existing_names
            )
            auth_type = entry.get("auth_type") or ""
            auth_value = entry.get("auth_value") or ""
            post_login = (entry.get("post_login_command") or "").strip()

            session = SessionItem(
                name=session_name,
                session_type="ssh",
                host=entry.get("host") or "",
                user=entry.get("user") or "",
                port=int(entry.get("port") or 22),
                auth_type=auth_type if auth_type in {"password", "key"} else "",
                auth_value="",
                folder_path=folder_path,
                port_forwardings=entry.get("port_forwardings") or [],
                post_login_command_enabled=bool(post_login),
                post_login_command=post_login,
                source=entry.get("source") or "user",
            )
            if auth_type == "key" and auth_value:
                session.auth_value = auth_value
            elif auth_type == "password" and auth_value:
                try:
                    session.auth_value = auth_value
                except Exception as exc:
                    warnings.append(
                        _("Could not store password for '{name}': {error}").format(
                            name=session_name, error=exc
                        )
                    )
                    session.auth_type = ""
                    session._auth_value = ""

            if not session.validate():
                warnings.append(
                    _("Skipped '{name}': invalid session data.").format(
                        name=session_name
                    )
                )
                continue

            self.session_store.append(session)
            existing_names.add(session_name)
            imported_count += 1

        if imported_count == 0:
            message = _("No sessions were imported from {path}.").format(path=path)
            return OperationResult(False, message, warnings=warnings)

        if not self._save_changes():
            message = _("Failed to save imported sessions.")
            return OperationResult(False, message, warnings=warnings)

        AppSignals.get().emit("request-tree-refresh")
        message = success_template.format(count=imported_count, path=path)
        if created_folder_count:
            message = _("{message} ({folders} folder(s) created).").format(
                message=message, folders=created_folder_count
            )
        self.logger.info(message)
        return OperationResult(True, message, warnings=warnings)

    def paste_item(
        self,
        item_to_paste: Union[SessionItem, SessionFolder],
        target_folder_path: str,
        is_cut: bool,
    ) -> OperationResult:
        """Pastes an item from clipboard logic (cut/copy)."""
        with self._operation_lock:
            if is_cut:
                if isinstance(item_to_paste, SessionItem):
                    return self.move_session_to_folder(
                        item_to_paste, target_folder_path
                    )
                elif isinstance(item_to_paste, SessionFolder):
                    return self.move_folder(item_to_paste, target_folder_path)
            else:  # Is copy
                if isinstance(item_to_paste, SessionItem):
                    new_item = SessionItem.from_dict(item_to_paste.to_dict())
                    new_item.folder_path = target_folder_path
                    return self.duplicate_session(new_item)

            return OperationResult(
                False, _("Unsupported item type for paste operation.")
            )

    def find_session_by_name_and_path(
        self, name: str, path: str
    ) -> Optional[Tuple[SessionItem, int]]:
        """Finds a session by its name and folder path."""
        for i in range(self.session_store.get_n_items()):
            session = self.session_store.get_item(i)
            if session.name == name and session.folder_path == path:
                return session, i
        return None, -1

    def find_folder_by_path(self, path: str) -> Optional[Tuple[SessionFolder, int]]:
        """Finds a folder by its full path."""
        for i in range(self.folder_store.get_n_items()):
            folder = self.folder_store.get_item(i)
            if folder.path == path:
                return folder, i
        return None, -1

    def change_config_passphrase(self, old: str, new: str) -> Tuple[int, int]:
        """Re-encrypt every saved session password from ``old`` to ``new``.

        Returns ``(re-encrypted, could_not_decrypt)``. Passwords that cannot be
        decrypted are left untouched. Nothing changes if saving fails.
        """
        from ..utils import crypto

        changes = []
        failed = 0
        for session in self.session_store:
            if not isinstance(session, SessionItem):
                continue
            blob = session.encrypted_password
            if not blob:
                continue
            try:
                try:
                    plain = crypto.decrypt_session_password(blob, old)
                except Exception:
                    plain = crypto.decrypt_session_password(blob, "")
                changes.append((session, blob, crypto.encrypt_session_password(plain, new)))
            except Exception as e:
                self.logger.warning(f"Cannot re-encrypt password of '{session.name}': {e}")
                failed += 1
        for session, _old_blob, new_blob in changes:
            session.encrypted_password = new_blob
        if changes and not self._save_changes():
            for session, old_blob, _new_blob in changes:
                session.encrypted_password = old_blob
            raise RuntimeError(_("Failed to save updated session data."))
        return len(changes), failed

    def _save_changes(self) -> bool:
        """Saves all session and folder data."""
        return self.storage_manager.save_sessions_and_folders_safe(
            self.session_store, self.folder_store
        )

    def _update_child_paths(self, old_path: str, new_path: str):
        """Updates the paths of all children when a folder is moved or renamed."""
        for i in range(self.session_store.get_n_items()):
            session = self.session_store.get_item(i)
            if session.folder_path == old_path:
                session.folder_path = new_path

        for i in range(self.folder_store.get_n_items()):
            folder = self.folder_store.get_item(i)
            if folder.parent_path == old_path:
                folder.parent_path = new_path
                # Recursively update paths of sub-folders
                old_sub_path = folder.path
                new_sub_path = f"{new_path}/{folder.name}"
                folder.path = new_sub_path
                self._update_child_paths(old_sub_path, new_sub_path)

    def _folder_has_children(self, folder_path: str) -> bool:
        """Checks if a folder contains any sessions or subfolders."""
        for i in range(self.session_store.get_n_items()):
            if self.session_store.get_item(i).folder_path == folder_path:
                return True
        for i in range(self.folder_store.get_n_items()):
            if self.folder_store.get_item(i).parent_path == folder_path:
                return True
        return False

    def _remove_folder_children(self, folder_path: str):
        """Recursively removes all sessions and subfolders within a given path."""
        for i in range(self.session_store.get_n_items() - 1, -1, -1):
            if self.session_store.get_item(i).folder_path == folder_path:
                self.session_store.remove(i)

        for i in range(self.folder_store.get_n_items() - 1, -1, -1):
            folder = self.folder_store.get_item(i)
            if folder.parent_path == folder_path:
                self._remove_folder_children(folder.path)
                self.folder_store.remove(i)

    def _find_item_position(
        self, item_to_find: Union[SessionItem, SessionFolder]
    ) -> int:
        """Finds the position of a session or folder in its respective store."""
        store = (
            self.session_store
            if isinstance(item_to_find, SessionItem)
            else self.folder_store
        )
        for i in range(store.get_n_items()):
            if store.get_item(i) == item_to_find:
                return i
        return -1

    def _remove_item_from_store(
        self, item_to_remove: Union[SessionItem, SessionFolder]
    ):
        """Removes an item from its store, used for rolling back failed saves."""
        position = self._find_item_position(item_to_remove)
        if position != -1:
            store = (
                self.session_store
                if isinstance(item_to_remove, SessionItem)
                else self.folder_store
            )
            store.remove(position)

    def _get_session_names_in_folder(self, folder_path: str) -> set:
        """Gets a set of session names within a specific folder."""
        return {s.name for s in self.session_store if s.folder_path == folder_path}

    def _find_existing_ssh_session(
        self, hostname: str, user: str, port: int
    ) -> Optional[SessionItem]:
        for session in self.session_store:
            if not isinstance(session, SessionItem):
                continue
            if not session.is_ssh():
                continue
            if (
                session.host == hostname
                and session.user == user
                and session.port == port
            ):
                return session
        return None

    def _make_ssh_config_key(self, user: str, host: str, port: int) -> str:
        user_part = user or ""
        return f"{user_part}@{host}:{port}"

    def _persist_ignored_hosts(self) -> None:
        try:
            self.settings_manager.set(
                "ignored_ssh_config_hosts", sorted(self._ignored_ssh_config_hosts)
            )
        except Exception as exc:  # pragma: no cover - defensive
            self.logger.warning(f"Failed to persist ignored SSH config hosts: {exc}")

    def _parse_securecrt_ini_file(self, ini_path: Path) -> Dict[str, str]:
        """Parses `S:\"Key\"=Value` pairs from a SecureCRT .ini file."""
        if not ini_path.exists() or not ini_path.is_file():
            return {}

        try:
            content = ini_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            content = ini_path.read_text(encoding="latin-1", errors="ignore")
        except OSError:
            return {}

        result: Dict[str, str] = {}
        for raw_line in content.splitlines():
            line = raw_line.strip().lstrip("\ufeff")
            if not line.startswith('S:"'):
                continue
            marker_index = line.find('"=')
            if marker_index <= 3:
                continue
            key = line[3:marker_index]
            value = line[marker_index + 2 :].strip()
            if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
                value = value[1:-1]
            result[key] = value
        return result

    def _split_securecrt_list(self, value: str) -> List[str]:
        """Splits SecureCRT colon-delimited list strings."""
        if not value:
            return []
        return [item for item in value.split(":") if item]

    def _find_case_insensitive_ini_file(
        self, directory: Path, session_stem: str
    ) -> Optional[Path]:
        """Finds `<session_stem>.ini` in a case-insensitive way."""
        target_name = f"{session_stem}.ini".lower()
        try:
            for item in directory.iterdir():
                if item.is_file() and item.name.lower() == target_name:
                    return item
        except OSError:
            return None
        return None

    def _ensure_folder_hierarchy_exists(
        self, folder_path: str, existing_folder_paths: Set[str]
    ) -> int:
        """Creates missing folder hierarchy in memory. Returns number of folders created."""
        if not folder_path:
            return 0

        created = 0
        segments = [segment for segment in folder_path.strip("/").split("/") if segment]
        parent_path = ""
        for segment in segments:
            current_path = f"{parent_path}/{segment}" if parent_path else f"/{segment}"
            if current_path in existing_folder_paths:
                parent_path = current_path
                continue

            folder = SessionFolder(
                name=segment,
                path=current_path,
                parent_path=parent_path,
            )
            if not folder.validate():
                parent_path = current_path
                continue

            self.folder_store.append(folder)
            existing_folder_paths.add(current_path)
            created += 1
            parent_path = current_path
        return created
