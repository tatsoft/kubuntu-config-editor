# Kubuntu Config Editor

First working version of a PySide6 desktop app for Kubuntu 24.04/26.04.

## Features
- Scan user config paths and common system config paths
- Optional system scan presets for `/etc`, `/usr/share`, and `/var/lib`
- Parse INI/KDE-style files with sections and key/value pairs
- Detect commented-out keys like `#Key=value` and show them as disabled
- Enable disabled keys by unchecking the disabled state and setting a new value
- Show files, groups, keys, values, type, and heuristic descriptions
- Edit values in GUI
- Save with `.bak` backup
- Append JSON-lines audit log for every changed value
- Use a root helper command with `pkexec` when saving protected files

## Target
- Kubuntu 24.04
- Kubuntu 26.04
- Python 3.11+
- PySide6
- `pkexec` available for privileged save operations

## Quick start
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m src.main
```

## Notes
- This version focuses on INI/KConfig-like files.
- Descriptions are heuristic unless app-specific metadata is added later.
- The app writes backups next to the edited file as `filename.timestamp.bak`.
- Audit logs are stored in `~/.local/state/kubuntu-config-editor/changes.jsonl`.
- Protected files are not opened as a full root GUI. Only the save helper is elevated through `pkexec`.
