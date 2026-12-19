# Elsa Foundation with Core and Scheduling

Build the Backend and its matching Studio from one Rivetline recipe. The Backend uses the published minimal Elsa Foundation Host at `4.0.0-preview.3397`. Studio uses the published Studio Foundation host at `4.0.0-preview.861`. Both image indexes are pinned by digest and come from Elsa source revision `964c4c4e15a36ffce7c1f2c72e51cd0f6f906ed6`. [Foundation image verification](https://github.com/elsa-workflows/elsa-foundation/actions/runs/50003900634/job/154139949653)

| Target | Context | Baked package inventory | Output |
| --- | --- | --- | --- |
| `backend` | `backend/` | 157 archives for Core and Scheduling, with SQLite and the local identity provider. | `backend.oci.tar` |
| `studio` | `studio/` | Two archives for Workflows and the JavaScript editor. | `studio.oci.tar` |

The Backend includes the two behaviors in the existing Keelchart Scheduling capability. Recurring starts enable the standalone scheduling features and set `PreparedStandaloneStarts` on the kernel host. The Timer activity enables `KernelActivitiesScheduling` and supplies `Elsa.Activities.Scheduling.dll`. The Studio target retains the Core shell and its two packages.

## Replay the example

From the repository root, use the .NET SDK in `global.json`, Python 3 and Docker Buildx. Run these commands on a development machine. The image build reads staged package archives and runs without network access inside its Dockerfile instructions. Staging and base-image pulls need network access.

```bash
example=examples/foundation-core-scheduling
tool_config=$(mktemp)
cat > "$tool_config" <<'XML'
<configuration>
  <packageSources>
    <clear />
    <add key="rivetline" value="https://f.feedz.io/valence-works/rivetline/nuget/index.json" />
  </packageSources>
</configuration>
XML
dotnet tool restore --configfile "$tool_config"
unlink "$tool_config"

python3 "$example/prepare.py"
output=$(mktemp -d)
dotnet tool run rivetline -- build \
  --recipe "$example/distribution.recipe.json" \
  --lock "$example/distribution.lock.json" \
  --locked --output "$output"
ls "$output"
```

[The recipe](distribution.recipe.json) declares both targets. Each has its own digest-pinned base, context, archive directory and Nuplane package inventory. Context and archive paths are relative to the recipe. During the build, each Dockerfile resolves `rivetline-base` and `rivetline-packages` to its own target's inputs. The build returns both archives and one `build-receipt.json`. The [distribution lock](distribution.lock.json) records both targets' base index digests, context hashes, package versions and SHA-512 hashes. The receipt adds each platform's actual base manifest digest and the resulting OCI and archive digests. Both archives belong to the same successful distribution.

Use [distribution.multi-platform.recipe.json](distribution.multi-platform.recipe.json) with [distribution.multi-platform.lock.json](distribution.multi-platform.lock.json) and a fresh output directory to build both Linux architectures in one call. The four targets are `backend-amd64`, `backend-arm64`, `studio-amd64` and `studio-arm64`. A registry publish step can group the two Backend manifests into one Backend OCI index and the two Studio manifests into one Studio OCI index. Keep the two logical images under separate repository names and deploy by digest.

Both recipes passed local locked replay with .NET SDK `10.0.404` and BuildKit `v0.35.1`. On ARM64 the Backend started offline, completed a JavaScript workflow, delivered a standalone recurring start and completed both an immediate Timer test and two authored Timer executions. Studio served HTTP 200 and its runtime asset with the two intended modules. AMD64 validation covered OCI export and verification.

The **Build Foundation Core + Scheduling** GitHub Actions job builds all four targets from the checked-in lock and uploads the receipt and lock. Run the same build locally with `bash ci/build.sh foundation-core-scheduling /path/to/empty-output`.

## Package and capability provenance

The Backend inventory is the Core subset of the matching Elsa profile's published NuGet closure plus `Elsa.Activities.Scheduling` at `4.0.33-preview`. Studio pins two packages from the corresponding Studio release. NuGet restore resolved 220 packages for the Backend verification graph, including host and dependency packages, and two for Studio. The example selects the 157 Backend and two Studio archives needed by its baked inventories. The example pins the patched NuGet.org `System.Security.Cryptography.Pkcs` and `System.Security.Cryptography.Xml` packages at `10.0.16`. Both verification restores passed with warnings treated as errors, and the selected archive bytes matched the inventory hashes. [Matching Foundation build](https://github.com/elsa-workflows/elsa-foundation/actions/runs/50003900634) · [Matching Studio build](https://github.com/elsa-workflows/elsa-foundation/actions/runs/50009240279)

`prepare.py` downloads the exact archives from Elsa 4 Preview on Feedz and NuGet.org in the selected inventory. It verifies SHA-512 and extracts the CLR activity assemblies from those same archives by entry and SHA-256. Rivetline independently verifies the staged archive identity and hashes when replaying the lock.

## Studio and Keelchart

Rivetline Studio can register the published Foundation Backend and Studio as a reviewed pair. Select Scheduling, save the choices as a reusable preset, review the targets, then approve one ARM64 build. Scheduling adds the reviewed package and activity assembly to the Backend. Studio keeps its own package inventory.

Follow [Register and build a Foundation pair](https://github.com/valence-works/rivetline/blob/codex/paired-presets-git/docs/studio.md#build-the-published-elsa-foundation-hosts-together) to stage this example for Studio. The CI bundle includes both contexts, the baked packages, and one distribution lock. Registry access supplies the pinned base images during replay.
