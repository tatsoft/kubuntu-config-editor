"""
UI components for Kubuntu Config Editor.
Provides custom widgets like FileButtonPanel for grouped file display.
"""

from pathlib import Path
from typing import Callable, Dict, List

from PySide6.QtCore import Qt, pyqtSignal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class FileButtonGroup(QWidget):
    """A collapsible group of file buttons organized by directory."""

    file_clicked = pyqtSignal(str)  # Emits file path when button clicked

    def __init__(self, group_name: str, files: List[str], requires_root_checker: Callable[[str], bool]):
        super().__init__()
        self.group_name = group_name
        self.files = files
        self.requires_root_checker = requires_root_checker
        self.is_expanded = True
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        # Header with collapse/expand toggle
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(5, 5, 5, 5)
        self.toggle_btn = QPushButton("▼")
        self.toggle_btn.setMaximumWidth(30)
        self.toggle_btn.clicked.connect(self._toggle_expand)
        header_label = QLabel(f"📁 {self.group_name}")
        header_label.setStyleSheet("font-weight: bold; font-size: 11pt;")
        header_layout.addWidget(self.toggle_btn)
        header_layout.addWidget(header_label)
        header_layout.addStretch()
        layout.addLayout(header_layout)

        # Files container
        self.files_container = QWidget()
        self.files_layout = QVBoxLayout(self.files_container)
        self.files_layout.setContentsMargins(15, 2, 5, 2)
        self.files_layout.setSpacing(2)

        # Create buttons for each file
        for file_path in self.files:
            btn = self._create_file_button(file_path)
            self.files_layout.addWidget(btn)

        self.files_layout.addStretch()
        layout.addWidget(self.files_container)

    def _create_file_button(self, file_path: str) -> QPushButton:
        """Create a button for a single config file."""
        btn = QPushButton(Path(file_path).name)
        btn.setToolTip(file_path)
        btn.setStyleSheet(
            """
            QPushButton {
                text-align: left;
                padding: 6px 8px;
                border: 1px solid #ccc;
                border-radius: 3px;
                background-color: #f5f5f5;
            }
            QPushButton:hover {
                background-color: #e0e0e0;
            }
            QPushButton:pressed {
                background-color: #d0f0ff;
            }
            """
        )
        
        # Color-code protected files
        if self.requires_root_checker(file_path):
            btn.setStyleSheet(
                """
                QPushButton {
                    text-align: left;
                    padding: 6px 8px;
                    border: 1px solid #d9534f;
                    border-radius: 3px;
                    background-color: #fff3cd;
                    color: #8b5600;
                }
                QPushButton:hover {
                    background-color: #ffe5cc;
                }
                """
            )
            btn.setText(f"🔒 {Path(file_path).name}")
        
        btn.clicked.connect(lambda: self.file_clicked.emit(file_path))
        return btn

    def _toggle_expand(self) -> None:
        """Toggle expansion of the group."""
        self.is_expanded = not self.is_expanded
        self.files_container.setVisible(self.is_expanded)
        self.toggle_btn.setText("▼" if self.is_expanded else "▶")


class FileButtonPanel(QWidget):
    """
    Panel that displays config files as grouped buttons.
    Files are organized by directory with collapsible groups.
    """

    file_selected = pyqtSignal(str)  # Emits file path when button clicked

    def __init__(self, requires_root_checker: Callable[[str], bool]):
        super().__init__()
        self.requires_root_checker = requires_root_checker
        self.groups: Dict[str, FileButtonGroup] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Search/filter bar
        search_layout = QHBoxLayout()
        search_label = QLabel("Filter:")
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter files...")
        self.search_edit.textChanged.connect(self._apply_search_filter)
        search_layout.addWidget(search_label)
        search_layout.addWidget(self.search_edit)
        layout.addLayout(search_layout)

        # Scrollable area for groups
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.groups_container = QWidget()
        self.groups_layout = QVBoxLayout(self.groups_container)
        self.groups_layout.setContentsMargins(0, 0, 0, 0)
        self.groups_layout.setSpacing(5)
        scroll.setWidget(self.groups_container)
        layout.addWidget(scroll)

    def populate_files(self, files: List[str], root_dir: str) -> None:
        """
        Populate buttons from a list of files, grouped by directory.
        
        Args:
            files: List of file paths
            root_dir: Root directory path (for relative grouping)
        """
        # Clear existing groups
        for group in self.groups.values():
            group.deleteLater()
        self.groups.clear()

        # Group files by directory
        file_groups: Dict[str, List[str]] = {}
        root_path = Path(root_dir)

        for file_path in sorted(files):
            try:
                rel_path = Path(file_path).relative_to(root_path)
                # Group by parent directory
                group_name = rel_path.parent.as_posix() if rel_path.parent != Path(".") else "Root"
            except ValueError:
                # File outside root, use its directory name
                group_name = Path(file_path).parent.name or Path(file_path).parent.as_posix()

            if group_name not in file_groups:
                file_groups[group_name] = []
            file_groups[group_name].append(file_path)

        # Create button groups
        for group_name in sorted(file_groups.keys()):
            group = FileButtonGroup(
                group_name,
                file_groups[group_name],
                self.requires_root_checker,
            )
            group.file_clicked.connect(self.file_selected.emit)
            self.groups[group_name] = group
            self.groups_layout.addWidget(group)

        self.groups_layout.addStretch()

    def _apply_search_filter(self) -> None:
        """Filter groups and buttons based on search text."""
        search_text = self.search_edit.text().strip().lower()
        
        for group_name, group in self.groups.items():
            # Show group if name matches
            group_matches = search_text in group_name.lower()
            
            # Show/hide file buttons based on search
            visible_count = 0
            for i in range(group.files_layout.count() - 1):  # -1 to skip stretch
                widget = group.files_layout.itemAt(i).widget()
                if widget and isinstance(widget, QPushButton):
                    matches = search_text in widget.text().lower() or search_text in widget.toolTip().lower()
                    widget.setVisible(matches)
                    if matches:
                        visible_count += 1
            
            # Hide group if no files match
            group.setVisible(group_matches or visible_count > 0)


def demo() -> None:
    """Demonstrate the FileButtonPanel component."""
    import sys
    
    app = QApplication(sys.argv)
    
    window = QWidget()
    window.setWindowTitle("File Button Panel Demo")
    window.resize(400, 600)
    
    layout = QVBoxLayout(window)
    
    # Create panel
    panel = FileButtonPanel(requires_root_checker=lambda p: "/etc" in p or "/var" in p)
    
    # Demo files
    demo_files = [
        "/home/user/.config/kde/kdeglobals",
        "/home/user/.config/kde/kwinrc",
        "/home/user/.config/kde/plasmarc",
        "/home/user/.config/kde/konsolerc",
        "/etc/kde/kdeglobals",
        "/etc/kde/system.conf",
        "/var/lib/kde/state.conf",
        "/home/user/.config/other/app.conf",
    ]
    
    panel.populate_files(demo_files, "/home/user/.config")
    panel.file_selected.connect(lambda path: print(f"Selected: {path}"))
    
    layout.addWidget(panel)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    demo()
