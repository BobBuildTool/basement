#!/usr/bin/env python3
"""Verify the fixture exports and audit-only failure cases."""

import argparse
from copy import deepcopy
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile


TOOL = Path(__file__).resolve().parents[1] / "tool" / "bob-sbom"


def export(audit, directory, format_name, error=None, *, include_host_tools=False):
    output = directory / (format_name + ".json")
    result = subprocess.run(
        [str(TOOL), "export", *(["--include-host-tools"] if include_host_tools else []),
         "--format", format_name, "--output", str(output), str(audit)],
        capture_output=True, text=True,
    )
    if error is not None:
        assert result.returncode and error in result.stderr, result.stderr
        return None
    result.check_returncode()
    return json.loads(output.read_text())


def validate(document, schema_path):
    from jsonschema import Draft7Validator
    from referencing import Registry, Resource

    registry = Registry()
    for name in ("spdx", "jsf-0.82"):
        path = schema_path.with_name(name + ".schema.json")
        if path.exists():
            resource = Resource.from_contents(json.loads(path.read_text()))
            registry = registry.with_resources(
                (f"{scheme}://cyclonedx.org/schema/{path.name}", resource)
                for scheme in ("http", "https")
            )
    Draft7Validator(json.loads(schema_path.read_text()), registry=registry).validate(document)


def check_graph(spdx, cdx):
    busybox_url = "https://busybox.net/downloads/busybox-1.37.0.tar.bz2"
    packages = spdx["packages"]
    busybox = next(p for p in packages if p["name"] == "busybox")
    assert busybox["downloadLocation"] == busybox_url
    names = {package["SPDXID"]: package["name"] for package in packages}
    links = {
        (names.get(link["spdxElementId"]), link["relationshipType"], names[link["relatedSpdxElement"]])
        for link in spdx["relationships"]
    }
    glibc_cpe = "cpe:2.3:a:gnu:glibc:2.41:*:*:*:*:*:*:*"
    runtime_package = next(p for p in packages if p["name"] == "libc-runtime")
    assert runtime_package["externalRefs"][0]["referenceLocator"] == glibc_cpe
    assert set(names.values()) == {
        "firmware", "rootfs", "kernel", "busybox", "libstdc++", "libc",
        "cross-toolchain", "gcc", "image-builder", "host-python", "libc-runtime", "example-app", "example-app2", "example-notices", "libexample-tgt",
    }
    assert len(packages) == len(set(names.values()))
    assert {
        ("firmware", "CONTAINS", "rootfs"),
        ("firmware", "CONTAINS", "kernel"),
        ("rootfs", "CONTAINS", "busybox"),
        ("rootfs", "CONTAINS", "libc"),
        ("rootfs", "CONTAINS", "libstdc++"),
        ("rootfs", "CONTAINS", "example-app"),
        ("rootfs", "CONTAINS", "example-app2"),
        ("rootfs", "CONTAINS", "example-notices"),
        ("rootfs", "CONTAINS", "libexample-tgt"),
        ("example-app", "DEPENDS_ON", "libexample-tgt"),
        ("example-app2", "DEPENDS_ON", "libexample-tgt"),
        ("cross-toolchain", "BUILD_TOOL_OF", "libstdc++"),
        ("cross-toolchain", "BUILD_TOOL_OF", "kernel"),
        ("image-builder", "BUILD_TOOL_OF", "rootfs"),
        ("host-python", "BUILD_TOOL_OF", "firmware"),
        ("host-python", "BUILD_TOOL_OF", "cross-toolchain"),
        ("cross-toolchain", "GENERATED_FROM", "libc"),
        ("libstdc++", "GENERATED_FROM", "gcc"),
        ("libc-runtime", "GENERATED_FROM", "libc"),
        ("libc-runtime", "GENERATED_FROM", "gcc"),
    } <= links
    assert all("versionInfo" not in p for p in packages if p["name"] == "rootfs")
    assert any(p["name"] == "libstdc++" and p["versionInfo"] == "14.3.0" for p in packages)
    firmware = cdx["metadata"]["component"]
    assert firmware["name"] == "firmware"
    components = cdx["components"]
    assert len(components) == len({p["bom-ref"] for p in components})
    assert firmware["bom-ref"] not in {p["bom-ref"] for p in components}
    rootfs = next(p for p in components if p["name"] == "rootfs")
    assert {"name": "bob:contained-by", "value": firmware["bom-ref"]} in rootfs["properties"]
    rootfs_members = [
        p for p in components
        if {"name": "bob:contained-by", "value": rootfs["bom-ref"]} in p.get("properties", [])
    ]
    assert "version" not in rootfs
    busybox = next(p for p in rootfs_members if p["name"] == "busybox")
    assert {"type": "distribution", "url": busybox_url} in busybox["externalReferences"]
    source = Path(__file__).parent / "recipes/example-notices"
    license_text = (source / "COPYING").read_text()
    copyright_text = (source / "AUTHORS").read_text()
    package = next(p for p in packages if p["name"] == "example-notices")
    license_id = package["licenseDeclared"]
    assert license_id.startswith("LicenseRef-example-")
    assert package["copyrightText"] == copyright_text
    assert {"licenseId": license_id, "extractedText": license_text} in spdx["hasExtractedLicensingInfos"]
    component = next(p for p in rootfs_members if p["name"] == "example-notices")
    assert component["copyright"] == copyright_text
    assert component["licenses"][0]["expression"] == license_id
    assert {"name": f"bob:license-text:{license_id}", "value": license_text} in component["properties"]
    installed = {p["name"]: p["bom-ref"] for p in rootfs_members}
    assert installed.keys() == {"busybox", "libc", "libstdc++", "libc-runtime", "example-app", "example-app2", "example-notices", "libexample-tgt"}
    assert len(rootfs_members) == len(installed)
    dependencies = {item["ref"]: item["dependsOn"] for item in cdx["dependencies"]}
    kernel = next(p for p in components if p["name"] == "kernel")
    assert set(dependencies[firmware["bom-ref"]]) == {kernel["bom-ref"], rootfs["bom-ref"]}
    assert set(dependencies[rootfs["bom-ref"]]) == set(installed.values())
    for app in ("example-app", "example-app2"):
        assert installed["libexample-tgt"] in dependencies[installed[app]]
    library = next(p for p in rootfs_members if p["name"] == "libstdc++")
    tools = {p["name"]: p for p in cdx["formulation"][0]["components"]}
    runtime = next(p for p in rootfs_members if p["name"] == "libc-runtime")
    assert runtime["cpe"] == glibc_cpe
    assert library["cpe"] == tools["gcc"]["cpe"]
    assert {
        item["value"] for item in runtime["properties"] if item["name"] == "bob:payload-producer"
    } == {installed["libc"], tools["gcc"]["bom-ref"]}
    assert {"cross-toolchain", "gcc", "image-builder", "host-python"} == tools.keys()
    assert {p["name"]: p["value"] for p in library["properties"]} == {
        "bob:contained-by": rootfs["bom-ref"],
        "bob:payload-supplier": tools["cross-toolchain"]["bom-ref"],
        "bob:payload-producer": tools["gcc"]["bom-ref"],
    }


def check_tr(audit, directory, validation_data):
    ordinary = export(audit, directory, "spdx")
    metadata = Path(__file__).with_name("meta-data.json")

    def run(format_name, *flags, succeeds=True):
        output = directory / "profile.json"
        if output.exists():
            output.unlink()
        result = subprocess.run(
            [str(TOOL), "export", "--format", format_name, "--output", str(output),
             *map(str, flags), str(audit)], capture_output=True, text=True)
        assert (result.returncode == 0) == succeeds, result.stderr
        assert output.exists() == succeeds
        if succeeds and "--validate" in flags:
            assert "JSON schema..." in result.stderr
            assert ("SHACL constraints..." in result.stderr) == (format_name == "spdx-3.0.1")
            assert ("BSI TR-03183-2 file properties..." in result.stderr) == (
                format_name == "cyclonedx" and "--tr-03183-2" in flags)
            assert result.stderr.endswith(f"Validation passed. Wrote {output}\n")
        else:
            assert "Validation passed" not in result.stderr
        return json.loads(output.read_text()) if succeeds else result.stderr

    validation = ["--validate", "--validation-data", validation_data] if validation_data else []
    config = Path(__file__).with_name("warnings.json")
    strict = ["--tr-03183-2", "--strict", "--metadata", metadata]
    flags = [*strict, "--warning-config", config, *validation]
    warning = "rootfs: missing distributionLicense"
    assert warning in run("cyclonedx", *strict, succeeds=False)
    partial = directory / "partial.json"
    entries = json.loads(config.read_text())
    entries.remove(warning)
    partial.write_text(json.dumps(entries))
    errors = run("cyclonedx", *strict, "--warning-config", partial, succeeds=False)
    assert "ACCEPTED: rootfs: missing creator" in errors
    assert warning in errors and "ACCEPTED: " + warning not in errors
    partial.write_text('{"accept": "*"}')
    assert "JSON array" in run("cyclonedx", *strict, "--warning-config", partial, succeeds=False)
    assert "requires" in run("spdx", "--tr-03183-2", succeeds=False)
    assert "missing creator" in run("cyclonedx", "--tr-03183-2", "--strict", succeeds=False)
    unannotated = run("cyclonedx", "--tr-03183-2")
    assert unannotated["compositions"] == [
        dict(aggregate="unknown", dependencies=sorted(d["ref"] for d in unannotated["dependencies"]))
    ]
    assert run("spdx", *validation)["spdxVersion"] == "SPDX-2.3"
    assert run("spdx-3.0.1", *validation)["@graph"]
    assert run("cyclonedx", *validation)["specVersion"] == "1.6"
    cdx = run("cyclonedx", *flags)
    refs = {edge["ref"] for edge in cdx["dependencies"]}
    assert cdx["compositions"] == [dict(aggregate="unknown", dependencies=sorted(refs))]
    complete = run("cyclonedx", "--tr-03183-2", "--metadata", metadata, "--completeness", "complete")
    assert complete["compositions"] == [dict(aggregate="complete", dependencies=sorted(refs))]
    overrides = json.loads(metadata.read_text())
    overrides["completeness"] = "complete"
    overrides["components"].setdefault("example-app", {}).update(
        completeness="incomplete", distributionLicense="MIT OR BSD-2-Clause")
    custom = directory / "overrides.json"
    custom.write_text(json.dumps(overrides))
    mixed = run("cyclonedx", "--tr-03183-2", "--metadata", custom)
    app_refs = sorted(p["bom-ref"] for p in mixed["components"] if p["name"] == "example-app")
    assert mixed["compositions"] == [
        dict(aggregate="complete", dependencies=sorted(refs - set(app_refs))),
        dict(aggregate="incomplete", dependencies=app_refs),
    ]
    for item in mixed["components"]:
        if item["name"] == "example-app":
            assert item["licenses"][0]["expression"] == "MIT OR BSD-2-Clause"
    spdx = run("spdx-3.0.1", *flags)
    for document, value in ((spdx, "noAssertion"),
                            (run("spdx-3.0.1", "--tr-03183-2", "--completeness", "complete"),
                             "complete")):
        assert {r["completeness"] for r in document["@graph"]
                if r.get("relationshipType") in ("contains", "dependsOn")} == {value}
    busybox_url = next(p["downloadLocation"] for p in ordinary["packages"] if p["name"] == "busybox")
    busybox = next(p for p in cdx["components"] if p["name"] == "busybox" and p["type"] != "file")
    assert busybox["manufacturer"]["url"] == [busybox_url]
    assert busybox["licenses"] == [{"expression": "GPL-2.0-only", "acknowledgement": "concluded"}]
    package = next(p for p in spdx["@graph"]
                   if p.get("name") == "busybox" and p["type"] == "software_Package")
    creator = next(p for p in spdx["@graph"] if p.get("spdxId") == package["originatedBy"][0])
    assert creator["externalIdentifier"][0]["identifier"] == busybox_url
    concluded = next(r["to"][0] for r in spdx["@graph"] if r.get("from") == package["spdxId"]
                     and r["relationshipType"] == "hasConcludedLicense")
    assert next(p["simplelicensing_licenseExpression"] for p in spdx["@graph"]
                if p.get("spdxId") == concluded) == "GPL-2.0-only"
    cdx_files = {p["name"]: p["hashes"][0]["content"] for p in cdx["components"]
                 if p["type"] == "file"}
    spdx_files = {p["name"]: p["verifiedUsing"][0]["hashValue"] for p in spdx["@graph"]
                  if p["type"] == "software_File"}
    assert cdx_files == spdx_files
    cdx_refs = {p["name"]: p["bom-ref"] for p in cdx["components"] if p["type"] == "file"}
    spdx_refs = {p["name"]: p["spdxId"].rsplit("/", 1)[-1] for p in spdx["@graph"]
                 if p["type"] == "software_File"}
    assert cdx_refs == spdx_refs == {name: "file-" + digest for name, digest in cdx_files.items()}
    package_refs = {item["bom-ref"] for item in [cdx["metadata"]["component"], *cdx["components"]]
                    if item["type"] != "file"}
    assert package_refs == {item["spdxId"].rsplit("/", 1)[-1] for item in spdx["@graph"]
                            if item["type"] == "software_Package"}
    assert all(ref.startswith(("pkg-", "external-")) for ref in package_refs)
    assert {item["SPDXID"] for item in ordinary["packages"]} == {
        "SPDXRef-" + ref for ref in package_refs if ref.startswith("pkg-")
    }
    ids = {item["spdxId"] for item in spdx["@graph"] if "spdxId" in item}
    for item in spdx["@graph"]:
        if "from" in item:
            assert item["from"] in ids and set(item["to"]) <= ids
    overrides["components"].setdefault("kernel", {})["externalDependencies"] = ["provided-lib"]
    custom.write_text(json.dumps(overrides))
    external_flags = ["--tr-03183-2", "--metadata", custom, "--strict", "--warning-config", config]
    with_external = run("cyclonedx", *external_flags)
    external = next(p for p in with_external["components"] if p["name"] == "provided-lib")
    kernel = next(p for p in cdx["components"] if p["name"] == "kernel")
    assert any(edge["ref"] == kernel["bom-ref"] and external["bom-ref"] in edge["dependsOn"]
               for edge in with_external["dependencies"])
    external_spdx = run("spdx-3.0.1", *external_flags)
    assert any(p.get("software_packageUrl") == "pkg:generic/provided-lib@2" for p in external_spdx["@graph"])
    assert cdx_files["example-app"] == hashlib.sha512(
        b"#!/bin/sh\necho example-app\n# installed configuration\n").hexdigest()
    assert cdx_files["renamed-app"] == hashlib.sha512(
        b"#!/bin/sh\necho example-app2\n").hexdigest()
    assert cdx_files["generated"] == hashlib.sha512(
        b"#!/bin/sh\necho generated\n").hexdigest()
    assert {"rootfs.tar", "bzImage", "libstdc++.so.6"} <= cdx_files.keys()
    assert "sh" not in cdx_files
    archive = next(p for p in cdx["components"] if p["name"] == "rootfs.tar")
    renamed = next(p for p in cdx["components"] if p["name"] == "renamed-app")
    assert any(edge["ref"] == archive["bom-ref"] and renamed["bom-ref"] in edge["dependsOn"]
               for edge in cdx["dependencies"])


def check_errors(audit, directory):
    with gzip.open(audit, "rt", encoding="utf-8") as stream:
        original = json.load(stream)

    cases = (
        ("PKG_VERSION", "busybox: missing required PKG_VERSION"),
        ("PKG_LICENSE", "busybox: missing required PKG_LICENSE"),
        ("inventory", "unsupported or malformed inventory"),
        ("artifact", "invalid dependency position"),
    )
    for change, message in cases:
        document = deepcopy(original)
        if change in ("inventory", "artifact"):
            record = next(r for r in document["references"]
                          if r["meta"]["recipe"] == "firmware" and r["meta"]["step"] == "build")
            if change == "inventory":
                record["files"]["SBOM_INVENTORY"] = "{}"
            else:
                inventory = json.loads(record["files"]["SBOM_INVENTORY"])
                inventory["contains"].append(999)
                record["files"]["SBOM_INVENTORY"] = json.dumps(inventory)
        else:
            record = next(r for r in document["references"]
                          if r["meta"]["recipe"] == "busybox" and r["meta"]["step"] == "dist")
            del record["metaEnv"][change]
        modified = directory / "modified.audit.json.gz"
        with gzip.open(modified, "wt", encoding="utf-8") as stream:
            json.dump(document, stream)
        export(modified, directory, "spdx", message)

    result = subprocess.run(
        [str(TOOL), "collect", "--component", "rootfs", "--output", str(directory / "missing")],
        capture_output=True, text=True,
    )
    assert result.returncode and "rootfs: expected one matching dependency workspace" in result.stderr

    for arguments, message in (
        (["--component", str(audit)] * 2,
         "duplicate component workspace"),
        (["--component", str(audit),
          "--payload-source", "runtime", str(audit),
          "--payload-source", "runtime", str(audit)],
         "runtime: payload name provided more than once"),
    ):
        result = subprocess.run(
            [str(TOOL), "collect", *arguments, "--output", str(directory / "duplicate"), "--", str(audit)],
            capture_output=True, text=True,
        )
        assert result.returncode and message in result.stderr, result.stderr

    document = deepcopy(original)
    record = next(r for r in document["references"]
                  if r["meta"]["recipe"] == "libstdc++" and r["meta"]["step"] == "build")
    inventory = json.loads(record["files"]["SBOM_INVENTORY"])
    inventory["runtime"]["payloads"] = ["example-payload"]
    record["files"]["SBOM_INVENTORY"] = json.dumps(inventory)
    with gzip.open(modified, "wt", encoding="utf-8") as stream:
        json.dump(document, stream)
    export(modified, directory, "spdx", "unresolved example-payload producer")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("--spdx-schema", type=Path)
    parser.add_argument("--cyclonedx-schema", type=Path)
    parser.add_argument("--validation-data", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        audit = directory / "firmware.audit.json.gz"
        audit.write_bytes(args.audit.read_bytes())
        for include in (False, True):
            spdx = export(audit, directory, "spdx", include_host_tools=include)
            cdx = export(audit, directory, "cyclonedx", include_host_tools=include)
            if include:
                check_graph(spdx, cdx)
            else:
                assert "formulation" not in cdx
                shipped = {p["name"] for p in cdx["components"]} | {"firmware"}
                assert shipped == {p["name"] for p in spdx["packages"]}
                assert shipped.isdisjoint({"gcc", "host-python", "image-builder", "cross-toolchain"})
                ids = {p["SPDXID"] for p in spdx["packages"]}
                for link in spdx["relationships"]:
                    assert link["relationshipType"] != "BUILD_TOOL_OF"
                    assert link["spdxElementId"] in ids | {"SPDXRef-DOCUMENT"}
                    assert link["relatedSpdxElement"] in ids
                runtime = next(p for p in cdx["components"] if p["name"] == "libstdc++")
                assert runtime["version"] == "14.3.0"
                assert ":gnu:gcc:" in runtime["cpe"]
                assert all(prop["name"] == "bob:contained-by" for prop in runtime["properties"])
            for document, schema in ((spdx, args.spdx_schema), (cdx, args.cyclonedx_schema)):
                if schema:
                    validate(document, schema)
        check_errors(audit, directory)
        check_tr(audit, directory, args.validation_data)
    print("Fixture graph and negative cases verified")


if __name__ == "__main__":
    main()
