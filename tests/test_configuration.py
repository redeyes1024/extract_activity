"""Settings tests never write to the real account configuration."""

import tempfile
import unittest
from configparser import Error as ConfigError
from pathlib import Path
from unittest.mock import Mock, patch

from src import extract_rbc_activity as app
from src.configuration import GRANTS, InvalidSetting, Settings, load_config
from tests.test_extract_rbc_activity import BUY, mutual, parse, savings


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config" / "config.ini"
        self.applied = Mock()
        self.draft = Settings(self.path, self.applied)
        self.draft.accounts = [("012345678", "Assets:Family:TFSA")]

    def test_save_new_config_and_round_trip_all_fields(self):
        draft = self.draft
        draft.cash_suffix = "Pending"
        draft.reinvest = "Income:Fund distributions"
        draft.interest = "Income:Interest"
        draft.grant_account = "Income:Education 20%"
        draft.fund_grants = False
        draft.actions.append(("Employee transfer", "Buy"))
        draft.save()
        self.applied.assert_called_once()
        saved = Settings(self.path, self.applied)
        for field in ("accounts", "actions", "cash_suffix", "reinvest", "grant_account",
                      "grant_accounts", "fund_grants", "interest"):
            self.assertEqual(getattr(saved, field), getattr(draft, field))
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_existing_grants_default_on_and_aliases_update_together(self):
        self.path.parent.mkdir()
        self.path.write_text(
            "[accounts]\n# primary account\n123456789 = Assets:TFSA\n"
            "[actions]\nIncomeReinvested = Reinvest\nIncome Reinvested = Reinvest\n"
            "[governement_grants]\nRESP = Income:Grant\n"
            "[custom]\nSetting = Preserve me\n"
        )
        draft = Settings(self.path, self.applied)
        self.assertTrue(draft.fund_grants)
        self.assertEqual(draft.actions, [("Income Reinvested", "Reinvest")])
        draft.actions = [("Income Reinvested", "Buy")]
        draft.save()
        config = load_config(self.path)
        self.assertEqual(dict(config["actions"]), {"IncomeReinvested": "Buy", "Income Reinvested": "Buy"})
        self.assertEqual(config["custom"]["Setting"], "Preserve me")
        self.assertEqual(config[GRANTS]["RESP"], "Income:Grant")
        self.assertIn("# primary account", self.path.read_text())

    def test_grant_overrides_can_be_added_to_old_config_backed_up_and_cleared(self):
        self.path.parent.mkdir()
        self.path.write_text(
            "[accounts]\n123456789 = Assets:RESP\n[actions]\nGrant = Buy\nPGQC = Buy\n"
            "[transfer_accounts]\ncash_suffix = Cash\nreinvest = Income:Dividends\n"
            "[governement_grants]\nRESP = Income:Grant\n# other settings\nCustom = retained\n"
        )
        draft = Settings(self.path, self.applied)
        self.assertFalse(any(draft.grant_accounts.values()))
        draft.grant_accounts["Grant - 01"] = "Income:Federal:A"
        draft.grant_accounts["PGQC - 02"] = " Income:Quebec:B "
        draft.save()
        backup = self.path.with_name("backup.ini")
        draft.backup(backup)
        restored = Settings(self.path, self.applied).restore(backup)
        self.assertEqual(restored.grant_accounts["PGQC - 02"], "Income:Quebec:B")
        restored.grant_accounts["Grant - 01"] = ""
        restored.save()
        cfg = load_config(self.path)
        self.assertEqual(cfg[GRANTS]["Grant - 01"], "")
        self.assertEqual(cfg[GRANTS]["Custom"], "retained")
        self.assertIn("# other settings", self.path.read_text())
        self.assertEqual(load_config(backup)[GRANTS]["Grant - 01"], "Income:Federal:A")

    def test_renaming_and_removing_mappings_survives_reopen(self):
        self.draft.save()
        draft = Settings(self.path, self.applied)
        draft.accounts = [("111111111", "Assets:RESP"), ("222222222", "Assets:TFSA")]
        draft.actions = [("New contribution", "Buy")]
        draft.save()
        saved = Settings(self.path, self.applied)
        self.assertEqual(saved.accounts, draft.accounts)
        self.assertEqual(saved.actions, draft.actions)

    def test_invalid_edits_do_not_replace_file_or_active_config(self):
        self.draft.save()
        original = self.path.read_bytes()
        self.applied.reset_mock()
        for field, value, error in (
            ("accounts", [], "number"),
            ("accounts", [("abc", "Assets:TFSA")], "number"),
            ("accounts", [("123456", "A"), ("123456", "B")], "number"),
            ("accounts", [("123456", "Assets::TFSA")], "account"),
            ("actions", [("IncomeReinvested", "Buy"), ("income - reinvested", "Reinvest")], "label"),
            ("actions", [("Grant", "Withdraw")], "action"),
            ("actions", [("Bonus", "")], "action"),
            ("actions", [("Bonus=Other", "Buy")], "label"),
            ("cash_suffix", ":Cash", "cash_suffix"),
            ("reinvest", "Income:", "reinvest"),
            ("interest", "Assets:Family:TFSA:SavingsDeposit", "interest"),
            ("grant_account", "Assets:Family:TFSA:Cash", "grant_account"),
        ):
            with self.subTest(field=field, value=value):
                draft = Settings(self.path, self.applied)
                setattr(draft, field, value)
                with self.assertRaises(InvalidSetting) as raised:
                    draft.save()
                self.assertEqual(raised.exception.field, error)
                self.assertEqual(self.path.read_bytes(), original)
                self.applied.assert_not_called()

    def test_external_edit_is_not_overwritten(self):
        self.draft.save()
        draft = Settings(self.path, self.applied)
        external = self.path.read_bytes() + b"\n# external edit\n"
        self.path.write_bytes(external)
        with self.assertRaisesRegex(ValueError, "changed outside"):
            draft.save()
        self.assertEqual(self.path.read_bytes(), external)
        self.assertEqual(self.applied.call_count, 1)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_backup_is_private_verbatim_and_protects_existing_files(self):
        dest = self.path.parent / "backup.ini"
        with self.assertRaisesRegex(ValueError, "Save a valid"):
            self.draft.backup(dest)
        self.draft.save()
        original = b"# Saved comment\r\n" + self.path.read_bytes() + b"\n[extra]\nname = keep\n"
        self.path.write_bytes(original)
        draft = Settings(self.path, self.applied)
        draft.cash_suffix = "Unsaved"
        draft.backup(dest)
        self.assertEqual(dest.read_bytes(), original)
        self.assertEqual(dest.stat().st_mode & 0o077, 0)
        dest.write_text("other file")
        with self.assertRaises(FileExistsError):
            draft.backup(dest)
        self.assertEqual(dest.read_text(), "other file")
        draft.backup(dest, overwrite=True)
        self.assertEqual(dest.read_bytes(), original)
        for target in (self.path, self.path.with_name("config.example.ini")):
            with self.assertRaisesRegex(ValueError, "different file"):
                draft.backup(target, overwrite=True)
        self.assertEqual(self.path.read_bytes(), original)
        self.applied.assert_called_once()

    def test_restore_only_applies_on_save_and_keeps_backup_metadata(self):
        self.draft.save()
        original = self.path.read_bytes()
        backup = self.path.with_name("saved.ini")
        contents = original.replace(b"= Cash", b"= Pending").replace(b"= yes", b"= no")
        contents = b"# saved comment\n" + contents + b"\n[extra]\nname = keep\n"
        backup.write_bytes(contents)
        self.applied.reset_mock()
        restored = self.draft.restore(backup)
        self.assertEqual(restored.cash_suffix, "Pending")
        self.assertFalse(restored.fund_grants)
        self.assertEqual(self.draft.cash_suffix, "Cash")
        self.assertEqual(self.path.read_bytes(), original)
        self.applied.assert_not_called()
        restored.save()
        self.applied.assert_called_once()
        self.assertEqual(self.path.read_bytes(), contents)
        restored = Settings(self.path, self.applied).restore(backup)
        restored.cash_suffix = "Updated"
        restored.save()
        self.assertEqual(self.path.read_bytes(), contents.replace(b"= Pending", b"= Updated"))
        self.assertEqual(backup.read_bytes(), contents)

    def test_corrupt_or_incomplete_backup_never_replaces_settings(self):
        self.draft.save()
        original = self.path.read_bytes()
        backup = self.path.with_name("saved.ini")
        for data in (b"not an ini", b"\xff", b"[unrelated]\n", b"\x00", b"",
                     original.replace(b"= Cash", b"= Bad:Name"),
                     original.replace(b"012345678", b"invalid"),
                     original.replace(b"fund_grants = yes", b"fund_grants = maybe")):
            with self.subTest(data=data):
                backup.write_bytes(data)
                with self.assertRaises((ValueError, ConfigError)):
                    self.draft.restore(backup)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertEqual(self.draft.accounts, [("012345678", "Assets:Family:TFSA")])
        self.applied.assert_called_once()

    def test_legacy_backup_restores_exactly_unless_edited(self):
        self.draft.save()
        backup = self.path.with_name("old.ini")
        legacy = self.path.read_bytes().replace(b"fund_grants = yes\n", b"").replace(b"\n", b"\r\n")
        backup.write_bytes(legacy)
        restored = self.draft.restore(backup)
        self.assertTrue(restored.fund_grants)
        restored.save()
        self.assertEqual(self.path.read_bytes(), legacy)
        edited = restored.restore(backup)
        edited.fund_grants = False
        edited.save()
        self.assertFalse(load_config(self.path).getboolean(GRANTS, "fund_grants"))
        self.assertEqual(backup.read_bytes(), legacy)

    def test_restore_recovers_missing_or_damaged_config_and_detects_external_changes(self):
        backup = self.path.parent.parent / "saved.ini"
        self.draft.save()
        self.draft.backup(backup)
        self.path.unlink()
        Settings(self.path, self.applied).restore(backup).save()
        self.assertEqual(self.path.read_bytes(), backup.read_bytes())
        self.path.write_text("broken ini")
        damaged = Settings(self.path, self.applied)
        self.assertTrue(damaged.load_failed)
        with self.assertRaises(ValueError):
            damaged.save()
        restored = damaged.restore(backup)
        self.path.write_text("edited externally")
        with self.assertRaisesRegex(ValueError, "changed outside"):
            restored.save()
        self.assertEqual(self.path.read_text(), "edited externally")
        Settings(self.path, self.applied).restore(backup).save()
        self.assertEqual(self.path.read_bytes(), backup.read_bytes())

    def test_new_settings_apply_to_next_batch_without_restart(self):
        keys = ("ACCOUNT_MAP", "ACTION_MAP", "CASH_SUFFIX", "REINVEST_TRANSFER_ACCOUNT",
                "RESP_GRANT", "GRANT_ACCOUNTS", "FUND_GRANTS", "CONFIG_ERROR", "INTEREST_TRANSFER_ACCOUNT")
        with patch.multiple(app, **{name: getattr(app, name) for name in keys}), \
             patch.object(app, "CONFIG_PATH", self.path):
            draft = app.edit_settings()
            draft.accounts = [("123456789", "Assets:New")]
            draft.cash_suffix = "Pending"
            draft.reinvest = "Income:Distribution"
            draft.interest = "Income:Bank interest"
            draft.grant_account = "Income:New grant"
            draft.actions.append(("New reinvestment", "Reinvest"))
            draft.save()
            reinvest = mutual(BUY.replace("Contribution", "New reinvestment"))
            trade = parse(reinvest)[0].records[0]
            self.assertEqual(trade["Account"], "Assets:New:RBF1234")
            self.assertEqual(trade["Trancfer Account"], "Income:Distribution")
            interest = parse(savings().replace("Contribution", "Interest Reinvested"))[0].records[0]
            self.assertEqual(interest["Trancfer Account"], "Income:Bank interest")
            grant = mutual(BUY.replace("Contribution", "Grant - 01"))
            rows, _ = app.reconcile(parse(grant)[0], {})
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1]["Account"], "Assets:New:Pending")
            self.assertEqual(rows[1]["Trancfer Account"], "Income:New grant")
            draft.grant_accounts["Grant - 01"] = "Income:Grant:A"
            draft.save()
            rows, _ = app.reconcile(parse(grant)[0], {})
            self.assertEqual(rows[1]["Trancfer Account"], "Income:Grant:A")
            draft.fund_grants = False
            draft.save()
            rows, _ = app.reconcile(parse(grant)[0], {})
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["Trancfer Account"], "Assets:New:Pending")
