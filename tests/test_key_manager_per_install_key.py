"""Per-install keyring entry for the at-rest DB key (Q25).

Every install of the same OS user used to share one ``Cognithor/db_key``
keyring entry. The entry is now suffixed with sha256(data dir)[:8] (the same
shape as the per-install bootstrap password file, d1526200), and the legacy
global entry is still read for installs that already have a database.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import secure_db_service.key_manager as km


class _TmpDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data_a = self._tmp / "install-a"
        self.data_b = self._tmp / "install-b"
        for d in (self.data_a, self.data_b):
            d.mkdir()

    def env(self, data_dir: Path):
        return mock.patch.dict(os.environ, {"COGNITHOR_DATA_DIR": str(data_dir)})


class InstallKeyNameTest(_TmpDirCase):
    def test_entry_is_global_name_plus_data_dir_suffix(self):
        with self.env(self.data_a):
            name = km.install_key_name()
        self.assertTrue(name.startswith("db_key."))
        suffix = name.split(".", 1)[1]
        self.assertEqual(len(suffix), 8)
        int(suffix, 16)  # hex

    def test_two_installs_get_different_entries_same_install_stable(self):
        with self.env(self.data_a):
            a1 = km.install_key_name()
            a2 = km.install_key_name()
        with self.env(self.data_b):
            b = km.install_key_name()
        self.assertEqual(a1, a2)
        self.assertNotEqual(a1, b)

    def test_explicit_key_name_is_not_suffixed(self):
        with self.env(self.data_a):
            self.assertEqual(km._write_name("other"), "other")
            self.assertEqual(km._read_names("other"), ["other"])


class KeyResolutionTest(_TmpDirCase):
    def _ring(self, stored: dict):
        """Patch the keyring backend with an in-memory dict."""
        fake = mock.Mock()
        fake.get_password = mock.Mock(side_effect=lambda service, name: stored.get(name))
        fake.set_password = mock.Mock(
            side_effect=lambda service, name, value: stored.__setitem__(name, value))
        fake.delete_password = mock.Mock(
            side_effect=lambda service, name: stored.pop(name, None))
        return mock.patch.dict("sys.modules", {"keyring": fake})

    def test_set_writes_the_per_install_entry_not_the_global_one(self):
        stored = {}
        with self.env(self.data_a), self._ring(stored), \
                mock.patch.object(km, "_keyring_available", return_value=True):
            self.assertTrue(km.set_key("KEY-A"))
            self.assertEqual(km.get_key(), "KEY-A")
        (name,) = stored
        self.assertTrue(name.startswith("db_key."))
        self.assertNotEqual(name, "db_key")

    def test_legacy_entry_is_read_when_the_install_has_a_database(self):
        (self.data_a / "cognithor.db").write_bytes(b"x")
        stored = {"db_key": "LEGACY-KEY"}
        with self.env(self.data_a), self._ring(stored), \
                mock.patch.object(km, "_keyring_available", return_value=True):
            self.assertEqual(km.get_key(), "LEGACY-KEY")

    def test_fresh_install_does_not_adopt_another_installs_legacy_key(self):
        stored = {"db_key": "OTHER-INSTALL-KEY"}
        with self.env(self.data_a), self._ring(stored), \
                mock.patch.object(km, "_keyring_available", return_value=True):
            self.assertIsNone(km.get_key())

    def test_install_entry_wins_over_legacy(self):
        (self.data_a / "cognithor.db").write_bytes(b"x")
        with self.env(self.data_a):
            own = km.install_key_name()
        stored = {own: "OWN-KEY", "db_key": "LEGACY-KEY"}
        with self.env(self.data_a), self._ring(stored), \
                mock.patch.object(km, "_keyring_available", return_value=True):
            self.assertEqual(km.get_key(), "OWN-KEY")

    def test_get_or_create_reuses_legacy_and_creates_per_install_otherwise(self):
        (self.data_a / "cognithor.db").write_bytes(b"x")
        stored = {"db_key": "LEGACY-KEY"}
        with self.env(self.data_a), self._ring(stored), \
                mock.patch.object(km, "_keyring_available", return_value=True):
            self.assertEqual(km.get_or_create_key(), "LEGACY-KEY")
        self.assertEqual(set(stored), {"db_key"})  # no duplicate written

        stored = {}
        with self.env(self.data_b), self._ring(stored), \
                mock.patch.object(km, "_keyring_available", return_value=True):
            key = km.get_or_create_key()
        (name,) = stored
        self.assertTrue(name.startswith("db_key."))
        self.assertEqual(stored[name], key)


if __name__ == "__main__":
    unittest.main()
