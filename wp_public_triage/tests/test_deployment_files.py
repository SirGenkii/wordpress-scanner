"""Offline deployment safeguards: private coherent backups and narrow images."""
import hashlib
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from scripts.deployment_secrets import create_htpasswd, create_vault_key
from scripts.sqlite_snapshot import create_snapshot


class SQLiteSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "source.sqlite3"
        self.output = self.root / "snapshot.sqlite3"
        self.writer = sqlite3.connect(self.source)
        self.addCleanup(self.writer.close)
        self.writer.execute("PRAGMA journal_mode=WAL")
        self.writer.execute("CREATE TABLE evidence(id INTEGER PRIMARY KEY,value TEXT)")
        self.writer.execute("INSERT INTO evidence(value) VALUES ('committed in WAL')")
        self.writer.commit()

    def test_live_wal_commits_are_included_but_uncommitted_changes_are_not(self):
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        manifest = create_snapshot(self.source, self.output, pages=1)
        self.assertTrue(manifest["private_backup"])
        self.assertFalse(manifest["agent_export"])
        self.assertEqual(manifest["sha256"], hashlib.sha256(self.output.read_bytes()).hexdigest())
        self.assertEqual(manifest["quick_check"], "ok")
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), before)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        path = self.output.with_name(self.output.name + ".manifest.json")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(path.read_text()), manifest)
        with sqlite3.connect(self.output) as snapshot:
            self.assertEqual(snapshot.execute("SELECT value FROM evidence").fetchall(), [("committed in WAL",)])
        # A separate output receives no uncommitted source write.
        self.writer.execute("INSERT INTO evidence(value) VALUES ('uncommitted')")
        second = self.root / "second.sqlite3"
        create_snapshot(self.source, second)
        with sqlite3.connect(second) as snapshot:
            self.assertEqual(snapshot.execute("SELECT COUNT(*) FROM evidence").fetchone()[0], 1)
        self.writer.rollback()

    def test_existing_outputs_source_sidecars_and_aliases_are_never_overwritten(self):
        for target in (self.source, Path(str(self.source) + "-wal"), Path(str(self.source) + "-shm"),
                       Path(str(self.source) + ".lock")):
            with self.subTest(target=target), self.assertRaises(ValueError):
                create_snapshot(self.source, target)
        self.output.write_text("keep this file")
        with self.assertRaises(ValueError):
            create_snapshot(self.source, self.output)
        self.assertEqual(self.output.read_text(), "keep this file")
        hardlink = self.root / "hardlink.sqlite3"
        hardlink.hardlink_to(self.source)
        with self.assertRaises(ValueError):
            create_snapshot(self.source, hardlink)
        self.assertTrue(hardlink.exists())

    def test_symlink_source_destination_parent_and_manifest_are_refused(self):
        link = self.root / "link.sqlite3"
        link.symlink_to(self.source)
        with self.assertRaises(ValueError):
            create_snapshot(link, self.output)
        link.unlink()
        self.output.symlink_to(self.source)
        with self.assertRaises(ValueError):
            create_snapshot(self.source, self.output)
        self.output.unlink()
        parent = self.root / "linked-directory"
        parent.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            create_snapshot(self.source, parent / "snapshot.sqlite3")
        manifest = self.output.with_name(self.output.name + ".manifest.json")
        manifest.symlink_to(self.source)
        with self.assertRaises(ValueError):
            create_snapshot(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_interruption_or_deadline_removes_only_owned_partial_output(self):
        def interrupt(*_):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            create_snapshot(self.source, self.output, on_progress=interrupt)
        self.assertFalse(self.output.exists())
        self.assertTrue(self.source.exists())
        with self.assertRaises(TimeoutError):
            create_snapshot(self.source, self.output, timeout_seconds=0.00000001)
        self.assertFalse(self.output.exists())
        self.assertTrue(self.source.exists())

    def test_preexisting_destination_sidecar_and_linked_source_sidecar_are_preserved(self):
        sidecar = Path(str(self.output) + "-wal")
        sidecar.write_text("keep destination sidecar")
        with self.assertRaises(ValueError):
            create_snapshot(self.source, self.output)
        self.assertEqual(sidecar.read_text(), "keep destination sidecar")
        self.assertFalse(self.output.exists())
        sidecar.unlink()
        other = self.root / "other.sqlite3"
        with sqlite3.connect(other) as database:
            database.execute("CREATE TABLE fixture(value TEXT)")
        sensitive = self.root / "operator-private.txt"
        sensitive.write_text("never touched")
        Path(str(other) + "-wal").symlink_to(sensitive)
        with self.assertRaises(ValueError):
            create_snapshot(other, self.output)
        self.assertEqual(sensitive.read_text(), "never touched")
        self.assertFalse(self.output.exists())

    def test_invalid_data_is_not_published_as_a_successful_backup(self):
        invalid = self.root / "invalid.sqlite3"
        invalid.write_text("Not a SQLite database")
        with self.assertRaises(sqlite3.Error):
            create_snapshot(invalid, self.output)
        self.assertFalse(self.output.exists())


class DeploymentSecretTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_bcrypt_auth_and_fernet_key_are_new_private_files_without_plaintext(self):
        import bcrypt
        from cryptography.fernet import Fernet
        auth = self.root / "operator.htpasswd"
        values = iter(["Operator Password 123", "Operator Password 123"])
        create_htpasswd("operator", auth, password_prompt=lambda _: next(values))
        username, password_hash = auth.read_text().strip().split(":", 1)
        self.assertEqual(username, "operator")
        self.assertNotIn("Operator Password 123", auth.read_text())
        self.assertTrue(bcrypt.checkpw(b"Operator Password 123", password_hash.encode()))
        self.assertEqual(stat.S_IMODE(auth.stat().st_mode), 0o600)
        vault = self.root / "vault.key"
        create_vault_key(vault)
        cipher = Fernet(vault.read_bytes().strip())
        self.assertEqual(cipher.decrypt(cipher.encrypt(b"fixture")), b"fixture")
        self.assertEqual(stat.S_IMODE(vault.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            create_vault_key(vault)

    def test_different_passwords_invalid_names_and_symlink_targets_are_rejected(self):
        values = iter(["Operator Password 123", "Different Password 123"])
        output = self.root / "auth.htpasswd"
        with self.assertRaises(ValueError):
            create_htpasswd("operator", output, password_prompt=lambda _: next(values))
        self.assertFalse(output.exists())
        with self.assertRaises(ValueError):
            create_htpasswd("invalid:name", output)
        secret = self.root / "existing.key"
        secret.write_text("keep original")
        output.symlink_to(secret)
        with self.assertRaises(FileExistsError):
            create_vault_key(output)
        self.assertEqual(secret.read_text(), "keep original")


class ContainerSourceTests(unittest.TestCase):
    def test_container_contract_has_no_repository_or_data_copy_or_host_port(self):
        root = Path(__file__).resolve().parents[2]
        dockerfile = (root / "Dockerfile").read_text()
        compose = (root / "compose.coolify.yml").read_text()
        self.assertIn("USER 10001:10001", dockerfile)
        self.assertIn('"wp_public_triage.web_service", "--with-worker"', dockerfile)
        copies = [line for line in dockerfile.splitlines() if line.startswith("COPY ")]
        self.assertEqual(len(copies), 4)
        self.assertTrue(all("COPY . " not in line and " data/" not in line for line in copies))
        self.assertNotIn("    ports:", compose)
        self.assertIn("read_only: true", compose)
        self.assertIn("stop_grace_period: 30s", compose)
        self.assertIn("WP_VAULT_KEY: ${WP_VAULT_KEY:?", compose)
        self.assertIn("WP_BASIC_AUTH_USERS: ${WP_BASIC_AUTH_USERS:?", compose)


if __name__ == "__main__":
    unittest.main()
