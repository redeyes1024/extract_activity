"""Check path resolution for source, packaged and standalone runs."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import extract_rbc_activity as app


class ProjectLayoutTests(unittest.TestCase):
    def test_source_uses_project_root(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(app.project_paths(), (root, root / "config" / "config.ini"))
        example = app.load_config(root / "config" / "config.example.ini")
        self.assertFalse(example["accounts"])
        self.assertEqual(root / example["paths"]["input_dir"], root / "statements")
        self.assertEqual(
            root / example["paths"]["output_csv"],
            root / "results" / "rbc_activity_extract.csv",
        )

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

    def test_write_creates_missing_results_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "results" / "report.csv"
            app.write_csv(path, ["Status"], [{"Status": "OK"}])
            self.assertEqual(path.read_text(), "Status\nOK\n")
