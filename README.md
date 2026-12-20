# Elsa recipes

Build versioned Elsa container images from recipes in Git using the Rivetline .NET tool. Each recipe pins its upstream image and checks in a lock for CI to replay. GitHub Actions saves the OCI archives and a build receipt, then publishes multi-platform images to Docker Hub from `main`.

| Recipe | Images | What it builds |
| --- | --- | --- |
| [Hello](recipes/hello) | Greeting | A small Alpine image for checking tool restore, OCI export and registry publication. Read the baked greeting with `cat /proof.txt` inside the container. |
| [Core](recipes/core) | Server, Studio | The upstream Core shell composition with SQLite and the matching Studio. This reference recipe applies the Core configuration to the published Essentials images and carries their baked package inventory. |
| [Essentials](recipes/essentials) | Server, Studio | The published Essentials composition and matching Studio, with the original runtime configuration. |

The workflow builds each image for Linux AMD64 and ARM64. Core and Essentials use the published [Essentials host preview](https://hub.docker.com/r/elsaworkflows/elsa-essentials-host/tags?name=4.0.0-preview.3397) and [Studio preview](https://hub.docker.com/r/elsaworkflows/elsa-studio/tags?name=4.0.0-preview.861) from the same [Elsa Foundation revision](https://github.com/elsa-workflows/elsa-foundation/tree/964c4c4e15a36ffce7c1f2c72e51cd0f6f906ed6/docker/profiles). The [Foundation profile docs](https://github.com/elsa-workflows/elsa-foundation/tree/964c4c4e15a36ffce7c1f2c72e51cd0f6f906ed6/docker/profiles) describe the stock profiles and their deployment settings.

## Build locally

Install the .NET SDK in [global.json](global.json), Docker with Buildx, and Python 3. The script restores the repository's pinned Rivetline CLI 1.0.0 from NuGet.org and creates a disposable Buildx builder.

```bash
git clone https://github.com/elsa-workflows/elsa-recipes.git
cd elsa-recipes
bash ci/build.sh hello artifacts/hello
bash ci/build.sh core artifacts/core
```

Open `build-receipt.json` in the output directory for each target's archive, platform and digest. The directory also contains the exact lock and the repository commit used by the build. Each build needs access to its pinned upstream OCI bases.

## Change a recipe

1. Edit `recipes/<name>/distribution.recipe.json` and any files in its `context/` directory.
2. Run `bash ci/build.sh <name> artifacts/<name>-new --resolve` into a fresh output directory.
3. Review the new lock, copy it back to `recipes/<name>/distribution.lock.json`, and commit it with the recipe and context changes.
4. Open a pull request. CI replays the checked-in lock and uploads the verified archives as workflow artifacts.
5. For a new recipe, add its name to both matrices in [the workflow](.github/workflows/distributions.yml). Name targets `<role>-amd64` and `<role>-arm64` so publication can pair the platforms.

## Publish from GitHub Actions

On pushes or manual runs from the canonical repository’s `main`, the workflow publishes Hello, Core and Essentials to [elsaworkflows/elsa-recipe-images](https://hub.docker.com/r/elsaworkflows/elsa-recipe-images). The Foundation Core + Scheduling example stays build-only. Pull requests build without Docker Hub credentials.

The publish step uses the organization’s `DOCKER_USERNAME` and `DOCKER_PASSWORD` Actions secrets. The account must have write access to this repository on Docker Hub. A missing credential fails the publish job. Only the publishing step receives these values, and its temporary sign-in directory is removed on exit.

Publication checks the receipt and archive hashes before importing images. It confirms the registry returns the expected manifests for both platforms. Tags include the recipe, role, Git commit, Actions run and attempt, for example `core-server-sha-<commit>-<run>-<attempt>`. A successful workflow uploads a `published-images-<recipe>` artifact with the image references and registry index digests. Use those digests to deploy the same images that CI published.

For a new consumer repository, follow the [Rivetline CI guide](https://rivetline-feedz-to-oci.sfmskywalker.chatgpt.site/) for GitHub Actions and Azure DevOps.
