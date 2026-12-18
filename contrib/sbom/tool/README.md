# bob-sbom command reference

`bob-sbom` generates a software bill of materials (SBOM) from a Bob package
audit. Bob records package metadata and dependency relationships. A recipe
can add an inventory to its audit to identify which dependency results it
ships or where files copied from a tool came from.

## Workflow

1. Use `collect` in a build or package script to record which dependency
   results contribute to the current package.
2. If a recipe copies specific files from a tool, use `runtime` to record
   the tool that supplied them and the package that originally built them.
3. After the build, use `export` with the package audit to generate SPDX
   or CycloneDX.

Recipes use the basement `devel::bob-sbom` tool. Attach each JSON file
created by `collect` or `runtime` to the producing step with
`buildAuditFiles` or `packageAuditFiles`. Use the audit key
`SBOM_INVENTORY` and set its value to the filename passed to `--output`.

Run `bob-sbom COMMAND --help` for option syntax. `-h` and `--help` print
usage and exit without writing an output file.

## `collect`

Run `collect` in the build or package step that combines dependency
results. Pass the complete ordered list of dependency workspaces after
`--` using `"${@:2}"` in Bash. This skips the previous step's workspace.
The collector saves positions in that list, and export resolves them
against the audited package results.

- `--component PATH` selects a dependency workspace from `BOB_DEP_PATHS`.
  Repeat for each selected dependency. Each path must occur exactly once
  in the ordered list and may be selected only once.
  The collector embeds any packaged reference text in `.bob/licenses/`
  and `.bob/copyright/` for later export.
- `--require-inventory PATH` requires the selected dependency to have an
  embedded inventory. Repeat for multiple dependencies. Export verifies
  that the required inventories are present.

- `--assembly` records the listed packages as inputs used to produce the
  current package. With the default behavior, `collect` records them as
  packages shipped inside the current package. Use `--assembly` when a
  recipe combines dependency results into a tool. SPDX represents these
  inputs with `GENERATED_FROM`. CycloneDX links them with
  `bob:assembly-input-of` and lists non-shipped packages in `formulation`.
- `--payload-source PAYLOAD PATH` names a set of files and identifies
  the dependency that built them. Use the same workspace path passed to
  `--component`. Repeat for distinct payloads. Pair this option with
  `--assembly` to publish payload origins for `runtime`.
- `--output FILE` is required. Writes the format-neutral inventory JSON. Use
  the same path in the recipe's audit-file declaration.

## `runtime`

Run `runtime` in the build or package step that copies files from a tool.
The tool's package audit must identify which dependency built the files
under a name declared with `--payload-source`. `runtime` records the tool
as the supplier and the dependency that built the files as the producer.

- `--provider TOOL` is required. Pass the tool name used in `buildTools`
  or `packageTools`. Export resolves it through the audited tool
  dependencies and reads the provider's payload mapping.
- `--payload NAME` is required and repeatable. Each value matches a
  `PAYLOAD` declared with `collect --payload-source`. Every mapped producer
  must be listed as an input in the supplier's `collect --assembly`
  inventory. The first payload's producer supplies the version and CPE.
  Set `PKG_CPE` on the extraction recipe to override that CPE.
  Additional payloads contribute distinct producer relationships.
- `--component-type {library,application,data}` sets the extracted
  component's CycloneDX type. The default is `library`. Use `application`
  for executables and `data` for payloads such as locale data. This option
  has no effect on SPDX.
- `--output FILE` is required. Writes the format-neutral provenance JSON
  to attach to the build or package audit under `SBOM_INVENTORY`.

With `--include-host-tools`, SPDX emits `GENERATED_FROM` for each producer
and names the supplier in the relationship comment. CycloneDX uses `bob:payload-supplier` and
`bob:payload-producer` properties referencing component BOM IDs.

## `export`

`bob-sbom export [--include-host-tools] --format FORMAT --output FILE AUDIT`

- `AUDIT` is the final **package** audit. The exporter follows
  its embedded records to recover inventories, components, and metadata.
  A copied audit works without the original dependency workspaces.
- `--include-host-tools` adds build tools and their inputs to the SPDX
  package list or the CycloneDX `formulation` section. By default only
  the firmware and its shipped contents appear. Extracted libraries
  retain their version and CPE in both modes. Producer and supplier
  links only appear when the referenced component is included.
- `--format` is required. Use `spdx` for SPDX 2.3 JSON, `spdx-3.0.1`
  for SPDX 3.0.1 JSON-LD, or `cyclonedx` for CycloneDX 1.6 JSON. SPDX uses `CONTAINS` for shipped contents,
  `DEPENDS_ON` for runtime dependencies, and `BUILD_TOOL_OF` for build
  tools. CycloneDX lists shipped packages in top-level `components`,
  identifies containment with `bob:contained-by`, and includes direct
  contents and runtime dependencies in `dependsOn`. It links build tools
  to consumers with `bob:build-tool-of`.
- `--output FILE` is required. Writes the selected SBOM as JSON.

Run the command twice with different formats and output paths to produce
both documents from the same audit. See the [firmware fixture](../test-recipes/)
for a complete build and export example.

Package references use `pkg-<Bob artifact ID>`. In TR mode, file
references use `file-<SHA-512>` and external components use
`external-<SHA-256 of metadata key>`. Identical files receive suffixes
such as `-2` and `-3` after the first occurrence. SPDX 2.3 prepends
`SPDXRef-` to package references. SPDX 3.0.1 uses the document namespace
as the URI prefix.

## BSI TR-03183-2 v2.1.0

Run `collect` after assembling the delivered files. Pass the final tree
with `--staging-root PATH`. Dependency workspaces identify the owner by
matching relative paths. For renamed files or ownership collisions, pass
`--deployable COMPONENT FILE` with the dependency workspace and the final
file path. Use `--output-file FILE` to explicitly assign a file to the
collecting package. All explicit file paths must be inside the staging
tree when one is supplied. Explicit mappings also include files whose
format the collector cannot identify automatically.

The collector hashes regular files with SHA-512. It excludes symlinks,
`.bob` and `.debug`. Files without an owner in the dependency inputs
belong to the collecting package. The version 1 inventory stores the
relative paths and hashes in the audit. Rebuild recipes that used the
previous experimental inventory format.

Use `--format spdx-3.0.1` for SPDX JSON-LD or `--format cyclonedx` for
CycloneDX 1.6. Add `--tr-03183-2` to include deployable executables and
archives and apply the BSI mappings. The switch is incompatible with
`--format spdx`, which produces SPDX 2.3.

In TR mode, `--metadata FILE` supplies additional information as JSON.
The top-level `creator` represents the SBOM creator. `components` maps
fully qualified Bob package names to supplemental metadata. If a
component lacks a creator email or website, the exporter uses the first
HTTP(S) checkout URL or Git origin in its audit. For extracted runtimes
it looks up the primary producer. Set an explicit creator when the
checkout points to a mirror. Audit
versions take precedence. An optional `versions` object can override
supplemental fields for specific audited versions.

```json
{
  "creator": {"name": "Example", "email": "sbom@example.org"},
  "components": {
    "example-app": {
      "creator": {"url": "https://example.org"},
      "distributionLicense": "MIT",
      "completeness": "complete"
    }
  }
}
```

Use `logical: true` for components without a corresponding deployable
file. Identify the first runtime dependencies outside the delivery by
listing their keys in `externalDependencies` on the consuming component.
The top-level `externalComponents` object maps those keys to their
`name`, `version`, `creator` and `purl` or `cpe`.

Dependency completeness defaults to `unknown` (SPDX `noAssertion`),
including in strict mode. After checking the dependency graph, pass
`--completeness complete` or set the top-level JSON field
`"completeness": "complete"`. Both accept `unknown`, `incomplete` and
`complete`. The command line overrides the top-level setting. Individual
component settings take precedence over both. Files inherit the setting
of their owning package.

The distribution licence defaults to the recipe's `PKG_LICENSE`.
Set `distributionLicense` on a component to supply or override it.
Use `effectiveLicense` where applicable. When original and distribution
licence expressions coexist, CycloneDX 1.6 uses the standard licence
slot for the concluded expression and retains the original expression
as a Bob property.

### Accepting known warnings

Run the export once without `--strict` to review warnings. Copy each
accepted message, including the component name and excluding the
`WARNING: ` prefix, into a JSON array in `warnings.json`.

```json
[
  "rootfs: missing distributionLicense"
]
```

Pass `--warning-config warnings.json --strict` to allow exactly those
messages. The exporter prints each match with an `ACCEPTED:` prefix.
A missing licence on another package or a missing creator on the
rootfs still fails strict export. Matching uses the full message and
applies across builds and package versions.

Accepted warnings leave the corresponding information absent from
the SBOM. Review the list when preparing a release. Invalid audits,
malformed configuration and validation errors always fail export.

### Validation

Install the optional dependencies with
`python -m pip install -r requirements-validation.txt` from this
directory. Use `--validate` to check the output before writing it.
The exporter reports each check on stderr and prints the output path
after validation and writing succeed.
CycloneDX uses the validator's bundled 1.6 schema. Download the SPDX
2.3 and 3.0.1 validation files with the following command.

```bash
bob-sbom download-spdx-validation --validation-data ./validation
```

Use the same `--validation-data` directory when exporting with
`--validate`. Both commands default to the `validation` directory
next to the tool. A successful download replaces the four files
listed below.

| Local filename | Published file |
|---|---|
| `spdx23.json` | [SPDX 2.3 schema][spdx23-schema] |
| `spdx3.json` | [SPDX 3.0.1 schema][spdx3-schema] |
| `spdx-context.jsonld` | [SPDX 3.0.1 context][spdx3-context] |
| `spdx-model.ttl` | [SPDX 3.0.1 ontology and SHACL shapes][spdx3-model] |

[spdx23-schema]: https://raw.githubusercontent.com/spdx/spdx-spec/v2.3/schemas/spdx-schema.json
[spdx3-schema]: https://spdx.org/schema/3.0.1/spdx-json-schema.json
[spdx3-context]: https://spdx.org/rdf/3.0.1/spdx-context.jsonld
[spdx3-model]: https://spdx.org/rdf/3.0.1/spdx-model.ttl

## Unit tests

Run `python3 -B -m unittest discover -v` from this directory. The tests
use synthetic audits and need only the Python standard library. The
[firmware fixture](../test-recipes/) exercises full exports and validation.
