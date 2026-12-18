import json
import tempfile
import unittest
from pathlib import Path

from build_protected import digest, publish, transformations

COUNTS = """✓ Shuffled 250 block(s) across 42 function(s)
Blinded 20 constant operand(s)
✓ Renamed 0 function(s), 0 global(s), 0 alias(es), 0 block(s)
"""
LINK = """replace 'app.o' -> 'db_migration_desktop.obf.o' (crate=db_migration_desktop)
summary: replaced 1 object(s), dropped 0 extra CGU(s)
"""


class ProtectedBuild(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        obf = self.work / ".lyra-123-0/obf"
        obf.mkdir(parents=True)
        self.log = obf / "db_migration_desktop.link-codegen.stdout"
        self.linker = obf / "lyra_linker.log"

    def test_zero_renames_are_reported(self):
        self.log.write_text(COUNTS, encoding="utf-8")
        self.linker.write_text(LINK, encoding="utf-8")
        self.assertEqual(
            transformations(self.work),
            {"blocks": 250, "constants": 20, "renamed_functions": 0},
        )

    def test_rejects_missing_app_callback(self):
        self.linker.write_text(LINK, encoding="utf-8")
        self.log.with_name("other.link-codegen.stdout").write_text(
            COUNTS, encoding="utf-8"
        )
        with self.assertRaises(RuntimeError):
            transformations(self.work)

    def test_rejects_unlinked_or_unrelated_object(self):
        self.log.write_text(COUNTS, encoding="utf-8")
        for link in (
            LINK.replace("replaced 1", "replaced 0"),
            LINK.replace("db_migration_desktop", "other"),
        ):
            with self.subTest(link=link), self.assertRaises(RuntimeError):
                self.linker.write_text(link, encoding="utf-8")
                transformations(self.work)

    def test_rejects_missing_duplicate_and_zero_counts(self):
        self.linker.write_text(LINK, encoding="utf-8")
        for log in (
            "",
            COUNTS * 2,
            COUNTS.replace("250", "0"),
            COUNTS.replace("20", "0"),
        ):
            with self.subTest(log=log), self.assertRaises(RuntimeError):
                self.log.write_text(log, encoding="utf-8")
                transformations(self.work)

    def test_publish_is_repeatable_and_detects_tampering(self):
        package = self.work / "test.zip"
        package.write_bytes(b"package")
        report = {"version": "1", "host": "test", "package_sha256": digest(package)}
        destination = self.work / "out"
        artifact = publish(package, report, destination)
        self.assertEqual(artifact.read_bytes(), package.read_bytes())
        self.assertEqual(json.loads(artifact.with_suffix(".json").read_bytes()), report)
        self.assertEqual(artifact, publish(package, report, destination))
        artifact.write_bytes(b"changed")
        with self.assertRaises(RuntimeError):
            publish(package, report, destination)

    def test_failed_copy_publishes_nothing(self):
        package = self.work / "test.exe"
        package.write_bytes(b"partial")
        report = {"version": "1", "host": "test", "package_sha256": "0" * 64}
        destination = self.work / "out"
        with self.assertRaises(RuntimeError):
            publish(package, report, destination)
        self.assertEqual(list(destination.iterdir()), [])
