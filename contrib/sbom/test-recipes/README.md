# Firmware SBOM fixture

The fixture models an amd64 firmware image with a kernel, a rootfs, and target
runtimes. Both example applications build against `libexample-dev` and
provide `libexample-tgt` to the rootfs as a shared runtime dependency. The
BusyBox recipe downloads a checksum-pinned release archive to test download
locations. The other source-backed recipes use
local markers. The fixture performs no compilation.

The fixture includes [Bob recipes](recipes/), [local source markers](source/),
and a [verification script](verify.py). The standalone exporter and collector
are described in the [command reference](../tool/README.md).

The [example-notices recipe](recipes/example-notices.yaml) maps
`PKG_LICENSE_PATH` to `COPYING` and `PKG_COPYRIGHT_PATH` to `AUTHORS`.
The basement `licenses` class stages both files under `.bob/licenses/` and
`.bob/copyright/`. The rootfs collector embeds both texts in its inventory
so they survive export from a copied firmware audit.

## Build and export

Run the commands below from this directory. They activate the local Python
environment and select the Bob development checkout. The fixture and
production provenance hooks require Bob 1.3 or later and enabled
audits. The fixture uses the production `devel::bob-sbom` recipe through the
[local basement layer](layers/basement).

```bash
source ~/bob_venv/bin/activate
export PATH="$HOME/projects/bob2:$PATH"
bob_log=$(mktemp)
bob dev firmware >"$bob_log" 2>&1 || {
    bob_status=$?
    tail -n 80 "$bob_log"
    exit "$bob_status"
}

workspace=$(bob query-path --fail -f '{dist}' firmware)
output=$(mktemp -d)
cp "$(dirname "$workspace")/audit.json.gz" "$output/firmware.audit.json.gz"
../tool/bob-sbom export --format spdx \
  --output "$output/firmware.spdx.json" "$output/firmware.audit.json.gz"
../tool/bob-sbom export --format cyclonedx \
  --output "$output/firmware.cdx.json" "$output/firmware.audit.json.gz"
```

The two export commands use the same copied firmware audit. SPDX uses
standard relationships. CycloneDX lists shipped
packages in the top-level `components` array. It uses `bob:contained-by`
to identify each parent. Add `--include-host-tools` to either export
command to include build tools and their inputs. CycloneDX then includes
`bob:build-tool-of`, `bob:assembly-input-of`, `bob:payload-supplier`, and
`bob:payload-producer` properties whose values are component BOM references. The
CycloneDX dependency graph includes each assembly’s direct contents alongside
ordinary runtime dependencies.

## BSI TR-03183-2 export

[meta-data.json](meta-data.json) supplies the firmware creator, version
and licence, and the licence for the extracted C runtime. BusyBox gets
its creator and licence from the audit.

[warnings.json](warnings.json) accepts known gaps in this fixture,
including missing creators for local test sources and the rootfs
archive's missing distribution licence. Both commands print the
accepted warnings and fail on any new warning.

```bash
../tool/bob-sbom export --format cyclonedx --tr-03183-2 --strict \
  --metadata meta-data.json --warning-config warnings.json \
  --output "$output/firmware.tr.cdx.json" \
  "$output/firmware.audit.json.gz"
../tool/bob-sbom export --format spdx-3.0.1 --tr-03183-2 --strict \
  --metadata meta-data.json --warning-config warnings.json \
  --output "$output/firmware.tr.spdx.json" \
  "$output/firmware.audit.json.gz"
```

## Verification

Run `python3 verify.py "$output/firmware.audit.json.gz"` to check the component
graph and representative failures. The optional schema arguments accept local
copies of the [SPDX 2.3 schema][spdx] and the [CycloneDX 1.6 schema][cyclonedx].
Schema validation uses Python's `jsonschema` package. Place CycloneDX's
referenced `spdx.schema.json` and `jsf-0.82.schema.json` alongside its main
schema.

[spdx]:
  https://raw.githubusercontent.com/spdx/spdx-spec/v2.3/schemas/spdx-schema.json
[cyclonedx]: https://cyclonedx.org/schema/bom-1.6.schema.json

The fixture also stages scripts, runtime-library stand-ins and a rootfs
tar archive. It renames one application and modifies another after
copying them into the staging tree. `verify.py` exports both TR formats
from the copied audit and checks the SHA-512 digests of the final files.
Pass `--validation-data PATH` to exercise the optional exporter
validators using the files described in the command reference.
