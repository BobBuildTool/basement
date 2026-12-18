"""Unit tests for the standalone exporter using synthetic audit records."""

from argparse import Namespace
from contextlib import redirect_stderr
import gzip
import hashlib
from io import StringIO
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


SBOM = runpy.run_path(str(Path(__file__).with_name("bob-sbom")))


class AuditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "audit.gz"

    def read_audit(self, inventory):
        root = {
            "artifact-id": "root",
            "meta": {"step": "dist", "recipe": "firmware", "package": "firmware"},
            "dependencies": {"args": ["build", "child"], "tools": {"compiler": "host"}},
        }
        references = [
            {"artifact-id": "build", "meta": {"step": "build"},
             "files": {"SBOM_INVENTORY": json.dumps(inventory)},
             "dependencies": {"args": ["child"]}},
            {"artifact-id": "child", "meta": {"step": "dist", "recipe": "app", "package": "app"}},
            {"artifact-id": "host", "meta": {"step": "dist", "recipe": "cc", "package": "cc"}},
        ]
        with gzip.open(self.path, "wt", encoding="utf-8") as stream:
            json.dump({"artifact": root, "references": references}, stream)
        return SBOM["Audit"](self.path)

    def test_inventory_version_and_dependency_positions(self):
        inventory = SBOM["inventory"]()
        self.assertEqual(inventory["version"], 1)
        inventory.update(contains=[0], deployables=[{"owner": 0}, {"owner": None}])
        resolved = self.read_audit(inventory).inventory("root", required=True)
        self.assertEqual(resolved["contains"], ["child"])
        self.assertEqual(resolved["deployables"], [{"owner": "child"}, {"owner": None}])

    def test_rejects_bad_inventory_version_or_position(self):
        for inventory, message in (
            ({"version": 2}, "unsupported or malformed inventory"),
            ({"version": 1, "contains": [1]}, "invalid dependency position"),
        ):
            with self.subTest(inventory=inventory):
                with self.assertRaisesRegex(ValueError, message):
                    self.read_audit(inventory).inventory("root", required=True)

    def test_graph_distinguishes_shipped_packages_from_tools(self):
        audit = self.read_audit({"version": 1, "contains": [0]})
        graph = SBOM["Graph"](audit, include_host_tools=True)
        self.assertEqual(graph.shipped, {"root", "child"})
        self.assertEqual(graph.edges["tools"], {("root", "host")})
        document = SBOM["cyclonedx"](graph)
        self.assertEqual([item["bom-ref"] for item in document["components"]], ["pkg-child"])
        tools = document["formulation"][0]["components"]
        self.assertEqual([item["bom-ref"] for item in tools], ["pkg-host"])


class DeployableFileTest(unittest.TestCase):
    def test_staged_bytes_and_explicit_owner(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staged = root / "stage"
            staged.mkdir()
            path = staged / "renamed"
            payload = b"#!/bin/sh\necho staged\n"
            path.write_bytes(payload)
            (staged / "alias").symlink_to(path.name)
            args = Namespace(staging_root=staged, deployable=[("input", path)], output_file=[])
            [entry] = SBOM["collect_files"](args, {"input": 2})
            self.assertEqual(entry["path"], "renamed")
            self.assertEqual(entry["owner"], 2)
            self.assertEqual(entry["sha512"], hashlib.sha512(payload).hexdigest())
            self.assertTrue(entry["executable"])
            self.assertFalse(entry["archive"])


class TRProfileTests(unittest.TestCase):
    def test_duplicate_file_refs_and_completeness(self):
        digest = hashlib.sha512(b"identical payload").hexdigest()
        entry = dict(owner=None, sha512=digest, executable=True, archive=False)
        graph = Namespace(
            shipped={"root"},
            audit=Namespace(records={"root": {"meta": {"package": "firmware"}}}),
            metadata=lambda artifact: ("firmware", None, {"PKG_VERSION": "1"}, "MIT", None, None),
            checkout_website=lambda artifact: "https://example.org",
            deployables={"root": [dict(entry, path="a"), dict(entry, path="b")]},
            components={"root": ("firmware",)},
            reference=lambda key: "pkg-" + key,
            warnings=set(),
        )
        profile = SBOM["TRProfile"](graph, Namespace(metadata=None, completeness="complete"))
        first = "file-" + digest
        self.assertEqual(set(profile.files), {first, first + "-2"})
        self.assertEqual(profile.components["root"]["distributionLicense"], "MIT")
        self.assertEqual(profile.components["root"]["creator"], {"url": "https://example.org"})
        self.assertEqual(profile.completeness[first], "complete")
        self.assertEqual(profile.completeness[first + "-2"], "complete")


class WarningTests(unittest.TestCase):
    def test_strict_accepts_only_exact_messages(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "warnings.json"
            config.write_text('["rootfs: missing version"]', encoding="utf-8")
            args = Namespace(warning_config=config, strict=True)
            messages = StringIO()
            accepted = {"rootfs: missing version"}
            with redirect_stderr(messages):
                SBOM["report_warnings"](accepted, args)
                with self.assertRaisesRegex(ValueError, "kernel: missing version"):
                    SBOM["report_warnings"](accepted | {"kernel: missing version"}, args)
            self.assertEqual(
            messages.getvalue().splitlines(), ["ACCEPTED: rootfs: missing version"] * 2,
        )


class DownloadTests(unittest.TestCase):
    def test_failed_download_preserves_existing_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            schema = destination / "spdx23.json"
            schema.write_text("existing", encoding="utf-8")

            def download(url, path):
                path.write_text("downloaded", encoding="utf-8")
                if path.name == "spdx3.json":
                    raise OSError("download failed")

            download_files = SBOM["download_spdx_validation"]
            with patch.dict(download_files.__globals__, urlretrieve=download):
                with redirect_stderr(StringIO()), self.assertRaisesRegex(OSError, "download failed"):
                    download_files(destination)
            self.assertEqual(list(destination.iterdir()), [schema])
            self.assertEqual(schema.read_text(encoding="utf-8"), "existing")


if __name__ == "__main__":
    unittest.main()
