import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QAbstractTableModel, QSettings, QSortFilterProxyModel, Qt, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QStatusBar,
    QTableView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

CONFIG_EXTENSIONS = {".conf", ".cfg", ".ini", ".rc", ".desktop", ".list"}
CONFIG_NAME_PATTERNS = (
    re.compile(r".*rc$", re.IGNORECASE),
    re.compile(r".*\.conf$", re.IGNORECASE),
    re.compile(r".*\.cfg$", re.IGNORECASE),
    re.compile(r".*\.ini$", re.IGNORECASE),
    re.compile(r".*\.list$", re.IGNORECASE),
)
HEADERS = ["File", "Group", "Key", "Current", "Staged", "Type", "State", "Description"]
COMMENTED_KEY_RE = re.compile(r"^\s*[#;]\s*([A-Za-z0-9_.-]+)\s*=\s*(.*?)\s*$")
NORMAL_KEY_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*=\s*(.*?)\s*$")
SECTION_RE = re.compile(r"^\s*\[(.+?)\]\s*$")
SYSTEM_SCAN_PRESETS = {
    "User (~/.config)": str(Path.home() / ".config"),
    "System (/etc)": "/etc",
    "Shared (/usr/share)": "/usr/share",
    "State (/var/lib)": "/var/lib",
}


@dataclass
class SettingEntry:
    file_path: str
    group: str
    key: str
    value: str
    description: str
    value_type: str
    enabled: bool = True
    line_no: int = -1


class ConfigRepository:
    def __init__(self) -> None:
        self._cache: Dict[str, configparser.ConfigParser] = {}
        self._raw_lines: Dict[str, List[str]] = {}
        self._line_map: Dict[str, Dict[Tuple[str, str], int]] = {}
        self._disabled_map: Dict[str, Dict[Tuple[str, str], bool]] = {}

    def is_config_candidate(self, path: Path) -> bool:
        if not path.is_file():
            return False
        if path.suffix.lower() in CONFIG_EXTENSIONS:
            return True
        return any(p.match(path.name) for p in CONFIG_NAME_PATTERNS)

    def scan(self, root_dir: str) -> List[str]:
        root = Path(root_dir).expanduser()
        if not root.exists():
            return []
        results = []
        for path in root.rglob("*"):
            if any(part in {".cache", ".git", "node_modules", "__pycache__"} for part in path.parts):
                continue
            if self.is_config_candidate(path):
                results.append(str(path))
        return sorted(set(results))

    def parse_file(self, file_path: str) -> List[SettingEntry]:
        entries: List[SettingEntry] = []
        section = ""
        line_map: Dict[Tuple[str, str], int] = {}
        disabled_map: Dict[Tuple[str, str], bool] = {}
        with open(file_path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
        self._raw_lines[file_path] = lines[:]
        for idx, line in enumerate(lines):
            sec_match = SECTION_RE.match(line)
            if sec_match:
                section = sec_match.group(1).strip()
                continue
            disabled_match = COMMENTED_KEY_RE.match(line)
            if disabled_match:
                key = disabled_match.group(1).strip()
                value = disabled_match.group(2).strip()
                line_map[(section, key)] = idx
                disabled_map[(section, key)] = True
                entries.append(
                    SettingEntry(
                        file_path=file_path,
                        group=section,
                        key=key,
                        value=value,
                        description=self.describe_key(section, key),
                        value_type=self.infer_type(value),
                        enabled=False,
                        line_no=idx,
                    )
                )
                continue
            normal_match = NORMAL_KEY_RE.match(line)
            if normal_match:
                key = normal_match.group(1).strip()
                value = normal_match.group(2).strip()
                line_map[(section, key)] = idx
                disabled_map[(section, key)] = False
                entries.append(
                    SettingEntry(
                        file_path=file_path,
                        group=section,
                        key=key,
                        value=value,
                        description=self.describe_key(section, key),
                        value_type=self.infer_type(value),
                        enabled=True,
                        line_no=idx,
                    )
                )
        self._line_map[file_path] = line_map
        self._disabled_map[file_path] = disabled_map
        self._cache[file_path] = self._build_parser_from_entries(entries)
        return entries

    def _build_parser_from_entries(self, entries: List[SettingEntry]) -> configparser.ConfigParser:
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        seen_sections = set()
        for entry in entries:
            sec = entry.group or "__ROOT__"
            if sec != "__ROOT__" and sec not in seen_sections:
                parser.add_section(sec)
                seen_sections.add(sec)
            target_sec = sec
            if target_sec == "__ROOT__":
                if not parser.has_section(target_sec):
                    parser.add_section(target_sec)
            parser.set(target_sec, entry.key, entry.value)
        return parser

    def load_entries(self, file_path: str) -> List[SettingEntry]:
        return self.parse_file(file_path)

    def infer_type(self, value: str) -> str:
        low = value.strip().lower()
        if low in {"true", "false", "yes", "no", "on", "off", "0", "1"}:
            return "bool"
        if re.fullmatch(r"-?\d+", value.strip()):
            return "int"
        if re.fullmatch(r"-?\d+\.\d+", value.strip()):
            return "float"
        if "/" in value or value.startswith("~"):
            return "path"
        return "string"

    def describe_key(self, section: str, key: str) -> str:
        raw = f"{section}.{key}" if section else key
        text = raw.replace("_", " ")
        text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
        text = text.replace(".", " / ")
        return f"Detected setting for {text.strip()}. Description is heuristic in this version."

    def file_requires_root(self, file_path: str) -> bool:
        return not os.access(file_path, os.W_OK)

    def save_changes(self, file_path: str, changes: List[Dict[str, str]], use_root: bool = False) -> str:
        lines = self._raw_lines.get(file_path)
        if lines is None:
            self.parse_file(file_path)
            lines = self._raw_lines[file_path]
        line_map = self._line_map.get(file_path, {})
        backup_path = self.create_backup(file_path, use_root=use_root)
        for change in changes:
            section = change["group"]
            key = change["key"]
            new_value = change["new_value"]
            enabled = change["enabled"]
            idx = line_map.get((section, key), -1)
            new_line = f"{key}={new_value}\n" if enabled else f"#{key}={new_value}\n"
            if idx >= 0:
                lines[idx] = new_line
            else:
                insert_at = self._find_section_insert_index(lines, section)
                lines.insert(insert_at, new_line)
                self._reindex_lines(file_path, lines)
                line_map = self._line_map.get(file_path, {})
        self._write_file(file_path, "".join(lines), use_root=use_root)
        self.append_log(file_path, backup_path, changes, use_root)
        self.parse_file(file_path)
        return backup_path

    def _find_section_insert_index(self, lines: List[str], section: str) -> int:
        if not section:
            return len(lines)
        found_section = False
        for idx, line in enumerate(lines):
            sec_match = SECTION_RE.match(line)
            if sec_match:
                current = sec_match.group(1).strip()
                if found_section:
                    return idx
                if current == section:
                    found_section = True
        if found_section:
            return len(lines)
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.extend([f"\n[{section}]\n"])
        return len(lines)

    def _reindex_lines(self, file_path: str, lines: List[str]) -> None:
        tmp = tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8")
        try:
            tmp.writelines(lines)
            tmp.close()
            self.parse_file(tmp.name)
            self._line_map[file_path] = self._line_map.pop(tmp.name, {})
            self._disabled_map[file_path] = self._disabled_map.pop(tmp.name, {})
        finally:
            os.unlink(tmp.name)
        self._raw_lines[file_path] = lines

    def create_backup(self, file_path: str, use_root: bool = False) -> str:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = f"{file_path}.{ts}.bak"
        if use_root:
            self._run_privileged_python(
                "import shutil,sys; shutil.copy2(sys.argv[1], sys.argv[2])",
                [file_path, backup_path],
            )
        else:
            shutil.copy2(file_path, backup_path)
        return backup_path

    def _write_file(self, file_path: str, content: str, use_root: bool = False) -> None:
        if use_root:
            tmp = tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8")
            try:
                tmp.write(content)
                tmp.close()
                self._run_privileged_python(
                    "import shutil,sys; shutil.copy2(sys.argv[1], sys.argv[2])",
                    [tmp.name, file_path],
                )
            finally:
                os.unlink(tmp.name)
        else:
            with open(file_path, "w", encoding="utf-8") as fh:
                fh.write(content)

    def _run_privileged_python(self, code: str, args: List[str]) -> None:
        cmd = [
            "pkexec",
            sys.executable,
            "-c",
            code,
            *args,
        ]
        env = os.environ.copy()
        subprocess.run(cmd, check=True, env=env)

    def append_log(self, file_path: str, backup_path: str, changes: List[Dict[str, str]], used_root: bool) -> None:
        state_dir = Path.home() / ".local" / "state" / "kubuntu-config-editor"
        state_dir.mkdir(parents=True, exist_ok=True)
        log_file = state_dir / "changes.jsonl"
        with open(log_file, "a", encoding="utf-8") as fh:
            for change in changes:
                record = {
                    "timestamp": datetime.now().isoformat(timespec="seconds"),
                    "file_path": file_path,
                    "backup_path": backup_path,
                    "group": change["group"],
                    "key": change["key"],
                    "old_value": change["old_value"],
                    "new_value": change["new_value"],
                    "enabled_before": change.get("enabled_before", True),
                    "enabled_after": change.get("enabled", True),
                    "used_root": used_root,
                }
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def log_path(self) -> str:
        return str(Path.home() / ".local" / "state" / "kubuntu-config-editor" / "changes.jsonl")


class SettingsTableModel(QAbstractTableModel):
    def __init__(self) -> None:
        super().__init__()
        self.entries: List[SettingEntry] = []
        self.pending_changes: Dict[tuple, Dict[str, str]] = {}

    def set_entries(self, entries: List[SettingEntry], pending_changes: Dict[tuple, Dict[str, str]]) -> None:
        self.beginResetModel()
        self.entries = list(entries)
        self.pending_changes = dict(pending_changes)
        self.endResetModel()

    def rowCount(self, parent=None) -> int:
        return 0 if parent and parent.isValid() else len(self.entries)

    def columnCount(self, parent=None) -> int:
        return 0 if parent and parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return HEADERS[section]
        return section + 1

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        entry = self.entries[index.row()]
        staged_obj = self.pending_changes.get((entry.file_path, entry.group, entry.key), {})
        staged = staged_obj.get("new_value", "")
        state = "Enabled" if staged_obj.get("enabled", entry.enabled) else "Disabled"
        values = [
            os.path.basename(entry.file_path),
            entry.group,
            entry.key,
            entry.value,
            staged,
            entry.value_type,
            state,
            entry.description,
        ]
        if role == Qt.DisplayRole:
            return values[index.column()]
        if role == Qt.ToolTipRole:
            return f"{entry.file_path}\n{entry.group or '<root>'}/{entry.key}"
        if role == Qt.BackgroundRole and (staged or staged_obj.get("enabled", entry.enabled) != entry.enabled):
            return QColor("#d9f2e6")
        if role == Qt.UserRole:
            return entry
        if role == Qt.UserRole + 1:
            hay = " ".join([
                os.path.basename(entry.file_path),
                entry.file_path,
                entry.group,
                entry.key,
                entry.description,
                entry.value,
                staged,
                entry.value_type,
                state,
            ]).lower()
            return hay
        return None

    def entry_at(self, row: int) -> Optional[SettingEntry]:
        if 0 <= row < len(self.entries):
            return self.entries[row]
        return None


class MultiFieldProxyModel(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.search_text = ""

    def set_search_text(self, text: str) -> None:
        self.search_text = text.strip().lower()
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent) -> bool:
        if not self.search_text:
            return True
        index = self.sourceModel().index(source_row, 0, source_parent)
        hay = self.sourceModel().data(index, Qt.UserRole + 1) or ""
        return all(token in hay for token in self.search_text.split())


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.repo = ConfigRepository()
        self.current_file: Optional[str] = None
        self.entries: List[SettingEntry] = []
        self.all_files: List[str] = []
        self.pending_changes: Dict[tuple, Dict[str, str]] = {}
        self.qt_settings = QSettings("AliTools", "KubuntuConfigEditor")
        self.table_model = SettingsTableModel()
        self.proxy_model = MultiFieldProxyModel()
        self.proxy_model.setSourceModel(self.table_model)
        self.proxy_model.setDynamicSortFilter(True)
        self.proxy_model.setSortCaseSensitivity(Qt.CaseInsensitive)
        self.setWindowTitle("Kubuntu Config Editor")
        self.resize(1580, 920)
        self._build_ui()
        self._restore_ui_state()
        if not self.path_edit.text().strip():
            self.path_edit.setText(str(Path.home() / ".config"))
        self.scan_directory()
        self.load_log_preview()

    def _build_ui(self) -> None:
        toolbar = self.addToolBar("Main")
        act_open = QAction("Open Folder", self)
        act_open.triggered.connect(self.choose_directory)
        act_scan = QAction("Scan", self)
        act_scan.triggered.connect(self.scan_directory)
        act_reload = QAction("Reload File", self)
        act_reload.triggered.connect(self.reload_current_file)
        act_save = QAction("Save", self)
        act_save.triggered.connect(self.save_changes)
        act_search_file = QAction("Web search file", self)
        act_search_file.triggered.connect(self.search_current_file_online)
        act_search_key = QAction("Web search key", self)
        act_search_key.triggered.connect(self.search_selected_key_online)
        toolbar.addAction(act_open)
        toolbar.addAction(act_scan)
        toolbar.addAction(act_reload)
        toolbar.addAction(act_save)
        toolbar.addSeparator()
        toolbar.addAction(act_search_file)
        toolbar.addAction(act_search_key)

        central = QWidget()
        outer = QVBoxLayout(central)

        top_bar = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Directory to scan, for example ~/.config or /etc")
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(SYSTEM_SCAN_PRESETS.keys()))
        self.preset_combo.currentTextChanged.connect(self.apply_scan_preset)
        browse_btn = QPushButton("Browse")
        browse_btn.clicked.connect(self.choose_directory)
        scan_btn = QPushButton("Scan")
        scan_btn.clicked.connect(self.scan_directory)
        top_bar.addWidget(QLabel("Root"))
        top_bar.addWidget(self.path_edit, 1)
        top_bar.addWidget(QLabel("Preset"))
        top_bar.addWidget(self.preset_combo)
        top_bar.addWidget(browse_btn)
        top_bar.addWidget(scan_btn)
        outer.addLayout(top_bar)

        search_bar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Smart search: file name, group, key, description, value, or state")
        self.search_edit.textChanged.connect(self.apply_filters)
        self.scope_combo = QComboBox()
        self.scope_combo.addItems(["Current file", "All scanned files"])
        self.scope_combo.currentTextChanged.connect(self.apply_filters)
        self.file_filter_edit = QLineEdit()
        self.file_filter_edit.setPlaceholderText("Filter file tree by file name")
        self.file_filter_edit.textChanged.connect(self.apply_filters)
        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self.clear_search)
        search_bar.addWidget(QLabel("Search"))
        search_bar.addWidget(self.search_edit, 2)
        search_bar.addWidget(QLabel("Scope"))
        search_bar.addWidget(self.scope_combo)
        search_bar.addWidget(QLabel("File filter"))
        search_bar.addWidget(self.file_filter_edit, 1)
        search_bar.addWidget(clear_btn)
        outer.addLayout(search_bar)

        splitter = QSplitter()
        outer.addWidget(splitter, 1)

        self.file_tree = QTreeWidget()
        self.file_tree.setHeaderLabels(["Config files"])
        self.file_tree.itemSelectionChanged.connect(self.on_file_selected)
        self.file_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.file_tree.customContextMenuRequested.connect(self.show_file_context_menu)
        splitter.addWidget(self.file_tree)

        right = QWidget()
        right_layout = QVBoxLayout(right)

        form = QFormLayout()
        self.file_label = QLabel("-")
        self.group_label = QLabel("-")
        self.key_label = QLabel("-")
        self.type_label = QLabel("-")
        self.protected_label = QLabel("-")
        self.desc_edit = QPlainTextEdit()
        self.desc_edit.setReadOnly(True)
        self.desc_edit.setFixedHeight(80)
        self.enabled_checkbox = QCheckBox("Enabled")
        self.value_stack = QWidget()
        self.value_layout = QHBoxLayout(self.value_stack)
        self.value_layout.setContentsMargins(0, 0, 0, 0)
        self.value_editor = QLineEdit()
        self.bool_editor = QComboBox()
        self.bool_editor.addItems(["true", "false"])
        self.value_layout.addWidget(self.value_editor)
        self.use_root_checkbox = QCheckBox("Use root privileges when required")
        self.use_root_checkbox.setChecked(True)
        form.addRow("File", self.file_label)
        form.addRow("Group", self.group_label)
        form.addRow("Key", self.key_label)
        form.addRow("Type", self.type_label)
        form.addRow("Protected", self.protected_label)
        form.addRow("Description", self.desc_edit)
        form.addRow("State", self.enabled_checkbox)
        form.addRow("New value", self.value_stack)
        form.addRow("Privileges", self.use_root_checkbox)
        right_layout.addLayout(form)

        info_row = QHBoxLayout()
        self.results_label = QLabel("0 results")
        web_file_btn = QPushButton("Search file online")
        web_file_btn.clicked.connect(self.search_current_file_online)
        web_key_btn = QPushButton("Search key online")
        web_key_btn.clicked.connect(self.search_selected_key_online)
        info_row.addWidget(self.results_label)
        info_row.addStretch(1)
        info_row.addWidget(web_file_btn)
        info_row.addWidget(web_key_btn)
        right_layout.addLayout(info_row)

        btn_row = QHBoxLayout()
        self.stage_btn = QPushButton("Stage change")
        self.stage_btn.clicked.connect(self.stage_change)
        self.save_btn = QPushButton("Save all")
        self.save_btn.clicked.connect(self.save_changes)
        self.reload_btn = QPushButton("Reload file")
        self.reload_btn.clicked.connect(self.reload_current_file)
        btn_row.addWidget(self.stage_btn)
        btn_row.addWidget(self.save_btn)
        btn_row.addWidget(self.reload_btn)
        btn_row.addStretch(1)
        right_layout.addLayout(btn_row)

        self.table = QTableView()
        self.table.setModel(self.proxy_model)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for col in range(7):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.selectionModel().selectionChanged.connect(self.on_setting_selected)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_table_context_menu)
        right_layout.addWidget(self.table, 3)

        self.log_preview = QPlainTextEdit()
        self.log_preview.setReadOnly(True)
        self.log_preview.setPlaceholderText("Change log preview")
        right_layout.addWidget(self.log_preview, 1)

        splitter.addWidget(right)
        splitter.setSizes([380, 1200])
        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())

    def apply_scan_preset(self) -> None:
        label = self.preset_combo.currentText()
        if label in SYSTEM_SCAN_PRESETS:
            self.path_edit.setText(SYSTEM_SCAN_PRESETS[label])

    def clear_search(self) -> None:
        self.search_edit.clear()
        self.file_filter_edit.clear()
        self.scope_combo.setCurrentIndex(0)
        self.apply_filters()

    def choose_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select config root", self.path_edit.text() or str(Path.home()))
        if path:
            self.path_edit.setText(path)
            self.scan_directory()

    def scan_directory(self) -> None:
        root = self.path_edit.text().strip() or str(Path.home() / ".config")
        self.all_files = self.repo.scan(root)
        self.populate_file_tree(self.all_files)
        self.statusBar().showMessage(f"Found {len(self.all_files)} config-like files in {root}")
        self.apply_filters()

    def populate_file_tree(self, files: List[str]) -> None:
        root = self.path_edit.text().strip() or str(Path.home() / ".config")
        self.file_tree.clear()
        root_item = QTreeWidgetItem([root])
        root_item.setData(0, Qt.UserRole, None)
        self.file_tree.addTopLevelItem(root_item)
        for file_path in files:
            try:
                label = os.path.relpath(file_path, root) if os.path.commonpath([root, file_path]) == root else file_path
            except ValueError:
                label = file_path
            child = QTreeWidgetItem([label])
            child.setData(0, Qt.UserRole, file_path)
            if self.repo.file_requires_root(file_path):
                child.setForeground(0, QColor("#b35c00"))
                child.setToolTip(0, "Protected file: save may require root privileges")
            root_item.addChild(child)
        root_item.setExpanded(True)

    def on_file_selected(self) -> None:
        items = self.file_tree.selectedItems()
        if not items:
            return
        file_path = items[0].data(0, Qt.UserRole)
        if not file_path:
            return
        self.load_file(file_path)

    def load_file(self, file_path: str) -> None:
        self.current_file = file_path
        self.entries = self.repo.load_entries(file_path)
        self.pending_changes = {k: v for k, v in self.pending_changes.items() if k[0] == file_path}
        self.file_label.setText(file_path)
        self.group_label.setText("-")
        self.key_label.setText("-")
        self.type_label.setText("-")
        self.protected_label.setText("Yes" if self.repo.file_requires_root(file_path) else "No")
        self.desc_edit.setPlainText("")
        self.value_editor.clear()
        self.enabled_checkbox.setChecked(True)
        self.apply_filters()
        self.statusBar().showMessage(f"Loaded {len(self.entries)} settings from {file_path}")

    def build_entries_for_scope(self) -> List[SettingEntry]:
        if self.scope_combo.currentText() == "Current file":
            return list(self.entries)
        combined: List[SettingEntry] = []
        for file_path in self.all_files:
            try:
                combined.extend(self.repo.load_entries(file_path))
            except Exception:
                continue
        return combined

    def apply_filters(self) -> None:
        self.apply_file_filter()
        entries = self.build_entries_for_scope()
        self.table_model.set_entries(entries, self.pending_changes)
        self.proxy_model.set_search_text(self.search_edit.text())
        self.results_label.setText(f"{self.proxy_model.rowCount()} results")
        self.table.sortByColumn(0, Qt.AscendingOrder)

    def apply_file_filter(self) -> None:
        needle = self.file_filter_edit.text().strip().lower()
        if not needle:
            self.populate_file_tree(self.all_files)
            return
        filtered = [p for p in self.all_files if needle in os.path.basename(p).lower() or needle in p.lower()]
        self.populate_file_tree(filtered)

    def get_selected_entry(self) -> Optional[SettingEntry]:
        index = self.table.currentIndex()
        if not index.isValid():
            return None
        source_index = self.proxy_model.mapToSource(index)
        return self.table_model.entry_at(source_index.row())

    def on_setting_selected(self, *args) -> None:
        entry = self.get_selected_entry()
        if not entry:
            return
        self.file_label.setText(entry.file_path)
        self.group_label.setText(entry.group or "<root>")
        self.key_label.setText(entry.key)
        self.type_label.setText(entry.value_type)
        self.protected_label.setText("Yes" if self.repo.file_requires_root(entry.file_path) else "No")
        self.desc_edit.setPlainText(entry.description)
        staged = self.pending_changes.get((entry.file_path, entry.group, entry.key), {})
        self.enabled_checkbox.setChecked(staged.get("enabled", entry.enabled))
        if entry.value_type == "bool":
            self._swap_value_widget(bool_mode=True)
            self.bool_editor.setCurrentText(self._normalize_bool(staged.get("new_value", entry.value)))
        else:
            self._swap_value_widget(bool_mode=False)
            self.value_editor.setText(staged.get("new_value", entry.value))

    def _swap_value_widget(self, bool_mode: bool) -> None:
        while self.value_layout.count():
            item = self.value_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
        if bool_mode:
            self.value_layout.addWidget(self.bool_editor)
        else:
            self.value_layout.addWidget(self.value_editor)

    def _normalize_bool(self, value: str) -> str:
        return "true" if value.strip().lower() in {"true", "yes", "on", "1"} else "false"

    def stage_change(self) -> None:
        entry = self.get_selected_entry()
        if not entry:
            QMessageBox.warning(self, "No setting selected", "Select a setting first.")
            return
        if entry.file_path != self.current_file:
            self.load_file(entry.file_path)
        new_value = self.bool_editor.currentText() if entry.value_type == "bool" else self.value_editor.text()
        new_enabled = self.enabled_checkbox.isChecked()
        key = (entry.file_path, entry.group, entry.key)
        same_value = new_value == entry.value
        same_state = new_enabled == entry.enabled
        if same_value and same_state:
            self.pending_changes.pop(key, None)
        else:
            self.pending_changes[key] = {
                "group": entry.group,
                "key": entry.key,
                "old_value": entry.value,
                "new_value": new_value,
                "enabled_before": entry.enabled,
                "enabled": new_enabled,
            }
        self.apply_filters()
        self.statusBar().showMessage(f"Staged changes: {len(self.pending_changes)}")

    def save_changes(self) -> None:
        if not self.current_file:
            QMessageBox.warning(self, "No file loaded", "Select a config file first.")
            return
        file_changes = [v for k, v in self.pending_changes.items() if k[0] == self.current_file]
        if not file_changes:
            QMessageBox.information(self, "Nothing to save", "No staged changes to save for the current file.")
            return
        needs_root = self.repo.file_requires_root(self.current_file)
        if needs_root and not self.use_root_checkbox.isChecked():
            QMessageBox.warning(self, "Root required", "This file is protected. Enable the root privileges option to save changes.")
            return
        try:
            backup_path = self.repo.save_changes(self.current_file, file_changes, use_root=needs_root and self.use_root_checkbox.isChecked())
        except subprocess.CalledProcessError as exc:
            QMessageBox.critical(self, "Privileged save failed", f"Root save failed or was canceled.\n\n{exc}")
            return
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", str(exc))
            return
        QMessageBox.information(self, "Saved", f"Saved changes. Backup created at:\n{backup_path}")
        for key in list(self.pending_changes.keys()):
            if key[0] == self.current_file:
                self.pending_changes.pop(key, None)
        self.entries = self.repo.load_entries(self.current_file)
        self.apply_filters()
        self.load_log_preview()
        self.statusBar().showMessage(f"Saved changes to {self.current_file}")

    def reload_current_file(self) -> None:
        if not self.current_file:
            return
        self.entries = self.repo.load_entries(self.current_file)
        for key in list(self.pending_changes.keys()):
            if key[0] == self.current_file:
                self.pending_changes.pop(key, None)
        self.apply_filters()
        self.load_log_preview()
        self.statusBar().showMessage(f"Reloaded {self.current_file}")

    def load_log_preview(self) -> None:
        log_path = self.repo.log_path()
        if not os.path.exists(log_path):
            self.log_preview.setPlainText("No change log yet.")
            return
        with open(log_path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()[-100:]
        self.log_preview.setPlainText("".join(lines))

    def build_search_url(self, text: str) -> str:
        return f"https://www.google.com/search?q={urllib.parse.quote_plus(text)}"

    def search_current_file_online(self) -> None:
        file_path = self.file_label.text().strip()
        if not file_path or file_path == "-":
            QMessageBox.information(self, "No file selected", "Select a config file first.")
            return
        query = f"Kubuntu KDE config file {os.path.basename(file_path)}"
        QDesktopServices.openUrl(QUrl(self.build_search_url(query)))

    def search_selected_key_online(self) -> None:
        entry = self.get_selected_entry()
        if not entry:
            QMessageBox.information(self, "No key selected", "Select a setting first.")
            return
        parts = ["Kubuntu KDE", os.path.basename(entry.file_path)]
        if entry.group:
            parts.append(entry.group)
        parts.append(entry.key)
        query = " config setting ".join([" ".join(parts[:2]), " ".join(parts[2:])]).strip()
        QDesktopServices.openUrl(QUrl(self.build_search_url(query)))

    def show_file_context_menu(self, pos) -> None:
        item = self.file_tree.itemAt(pos)
        if not item:
            return
        file_path = item.data(0, Qt.UserRole)
        if not file_path:
            return
        menu = QMenu(self)
        act_load = menu.addAction("Load file")
        act_search = menu.addAction("Search file online")
        chosen = menu.exec(self.file_tree.viewport().mapToGlobal(pos))
        if chosen == act_load:
            self.load_file(file_path)
        elif chosen == act_search:
            self.file_label.setText(file_path)
            self.search_current_file_online()

    def show_table_context_menu(self, pos) -> None:
        entry = self.get_selected_entry()
        if not entry:
            return
        menu = QMenu(self)
        act_search_key = menu.addAction("Search key online")
        act_search_file = menu.addAction("Search file online")
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen == act_search_key:
            self.search_selected_key_online()
        elif chosen == act_search_file:
            self.file_label.setText(entry.file_path)
            self.search_current_file_online()

    def closeEvent(self, event) -> None:
        self.qt_settings.setValue("geometry", self.saveGeometry())
        self.qt_settings.setValue("windowState", self.saveState())
        self.qt_settings.setValue("scanPath", self.path_edit.text())
        self.qt_settings.setValue("searchScope", self.scope_combo.currentIndex())
        self.qt_settings.setValue("scanPreset", self.preset_combo.currentIndex())
        self.qt_settings.setValue("useRoot", self.use_root_checkbox.isChecked())
        super().closeEvent(event)

    def _restore_ui_state(self) -> None:
        geometry = self.qt_settings.value("geometry")
        window_state = self.qt_settings.value("windowState")
        scan_path = self.qt_settings.value("scanPath", "")
        search_scope = int(self.qt_settings.value("searchScope", 0))
        scan_preset = int(self.qt_settings.value("scanPreset", 0))
        use_root = self.qt_settings.value("useRoot", True, type=bool)
        if geometry:
            self.restoreGeometry(geometry)
        if window_state:
            self.restoreState(window_state)
        if scan_path:
            self.path_edit.setText(scan_path)
        self.scope_combo.setCurrentIndex(search_scope)
        self.preset_combo.setCurrentIndex(scan_preset)
        self.use_root_checkbox.setChecked(use_root)


def main() -> int:
    app = QApplication(sys.argv)
    app.setOrganizationName("AliTools")
    app.setApplicationName("KubuntuConfigEditor")
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
