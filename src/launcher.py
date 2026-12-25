"""Linux desktop identity and per-user application menu installation."""

import sys
from pathlib import Path


APP_ID = "statement-extractor"
APP_NAME = "Statement Extractor"
WINDOW_CLASS = "StatementExtractor"
ICON = Path(__file__).with_name("assets") / f"{APP_ID}.svg"


def desktop_arg(path):
    """Quote an Exec argument before GLib escapes the desktop file itself."""
    text = str(path).replace("%", "%%")
    for special in ('\\', '"', '`', '$'):
        text = text.replace(special, '\\' + special)
    return f'"{text}"'


def install_launcher(data_home=None):
    from gi.repository import GLib

    home = Path(data_home or GLib.get_user_data_dir())
    desktop = home / "applications" / f"{APP_ID}.desktop"
    icon = home / "icons" / "hicolor" / "scalable" / "apps" / ICON.name
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.append(Path(__file__).resolve().with_name("extract_rbc_activity.py"))

    entry = GLib.KeyFile()
    for key, value in {
        "Type": "Application",
        "Name": APP_NAME,
        "Comment": "Convert RBC and Sun Life activity to GnuCash CSV",
        "Exec": " ".join(map(desktop_arg, command)),
        "Icon": APP_ID,
        "StartupWMClass": WINDOW_CLASS,
        "Terminal": "false",
        "Categories": "Office;Finance;",
        "Keywords": "RBC;Sun Life;RRSP;GnuCash;PDF;CSV;",
    }.items():
        entry.set_string("Desktop Entry", key, value)

    # PyInstaller extracts the bundled artwork into a temporary directory.
    # Keep a persistent copy for the menu even while the app isn't running.
    icon.parent.mkdir(parents=True, exist_ok=True)
    desktop.parent.mkdir(parents=True, exist_ok=True)
    GLib.file_set_contents(str(icon), ICON.read_bytes())
    entry.save_to_file(str(desktop))
    return desktop
