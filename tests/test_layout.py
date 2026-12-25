"""Check path resolution for source, packaged and standalone runs."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib

from src import extract_rbc_activity as app
from src import launcher


class ProjectLayoutTests(unittest.TestCase):
    def test_source_uses_project_root(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(app.project_paths(), (root, root / "config" / "config.ini"))
        example = app.load_config(root / "config" / "config.example.ini")
        self.assertFalse(example["accounts"])
        self.assertNotIn("paths", example)

    def test_executable_uses_project_settings_or_adjacent_config(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dist = root / "dist"
            dist.mkdir()
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(dist / "rbc_parser")),
            ):
                self.assertEqual(app.project_paths(), (root, root / "config" / "config.ini"))
                (dist / "config.ini").touch()
                self.assertEqual(app.project_paths(), (dist, dist / "config.ini"))

    def test_write_creates_selected_destination_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "custom" / "report.csv"
            app.write_csv(path, ["Status"], [{"Status": "OK"}])
            self.assertEqual(path.read_text(), "Status\nOK\n")

    def test_installed_launcher_matches_window_and_keeps_an_icon_outside_the_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            binary = home / 'Home Finance $100% "local"' / "rbc_parser"
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(binary)):
                path = launcher.install_launcher(home)
                self.assertEqual(path, launcher.install_launcher(home))
            entry = GLib.KeyFile()
            entry.load_from_file(str(path), GLib.KeyFileFlags.NONE)
            self.assertEqual(entry.get_string("Desktop Entry", "StartupWMClass"), launcher.WINDOW_CLASS)
            name = entry.get_string("Desktop Entry", "Icon")
            self.assertEqual(path.stem, name)
            icon = home / "icons" / "hicolor" / "scalable" / "apps" / f"{name}.svg"
            self.assertEqual(icon.read_bytes(), launcher.ICON.read_bytes())
            command = entry.get_string("Desktop Entry", "Exec").replace("%%", "%")
            self.assertEqual(GLib.shell_parse_argv(command)[1], [str(binary)])
