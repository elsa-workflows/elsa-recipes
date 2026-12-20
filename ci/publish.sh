#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 4 ]]; then
    echo "Usage: bash ci/publish.sh RECIPE ARTIFACT_DIRECTORY REPOSITORY TAG" >&2
    exit 2
fi
recipe=$1
artifacts=$(cd "$2" && pwd -P)
repository=$3
tag=$4
[[ "$recipe" =~ ^[a-z][a-z0-9-]*$ && "$tag" =~ ^[a-z0-9][a-z0-9.-]*$ ]] || exit 2
cd "$(dirname "$0")/.."
commit=$(git rev-parse HEAD)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/elsa-publish.XXXXXX")
scratch=$(cd "$scratch" && pwd -P)
trap 'rm -rf "$scratch"' EXIT

python3 - "$recipe" "$artifacts" "$commit" > "$scratch/targets.tsv" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys

recipe, artifact_dir, commit = sys.argv[1:]
artifacts = Path(artifact_dir)
recipe_dir = Path("recipes") / recipe
def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            value.update(chunk)
    return "sha256:" + value.hexdigest()

receipt = json.loads((artifacts / "build-receipt.json").read_text())
manifest = json.loads((recipe_dir / "distribution.recipe.json").read_text())
tool = json.loads(Path(".config/dotnet-tools.json").read_text())
if (artifacts / "repository-commit.txt").read_text().strip() != commit:
    raise SystemExit("The artifact was produced from a different checkout.")
if receipt["builderVersion"].split("+", 1)[0] != tool["tools"]["valenceworks.rivetline.cli"]["version"]:
    raise SystemExit("The recipe was built with a different Rivetline version.")
if (receipt["recipeSha256"] != digest(recipe_dir / "distribution.recipe.json")
        or receipt["lockSha256"] != digest(recipe_dir / "distribution.lock.json")
        or receipt["lockSha256"] != digest(artifacts / "distribution.lock.json")):
    raise SystemExit("Recipe or lock evidence does not match the checkout.")

expected = {target["name"]: target["platform"] for target in manifest["targets"]}
targets = receipt["targets"]
if len(targets) != len(expected) or {t["name"]: t["platform"] for t in targets} != expected:
    raise SystemExit("Receipt targets differ from the recipe.")

rows = []
groups = {}
for target in targets:
    name = target["name"]
    match = re.fullmatch(r"([a-z][a-z0-9-]*)-(amd64|arm64)", name)
    image = target["imageManifestDigest"]
    if match is None or not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise SystemExit(f"Invalid target or manifest digest for {name}.")
    role, arch = match.groups()
    path = artifacts / f"{name}.oci.tar"
    if (target["platform"] != f"linux/{arch}" or target["archive"] != path.name
            or digest(path) != target["archiveSha256"]):
        raise SystemExit(f"Invalid OCI archive or platform for {name}.")
    groups.setdefault(role, set()).add(arch)
    rows.append((role, arch, name, image))

if not groups or any(platforms != {"amd64", "arm64"} for platforms in groups.values()):
    raise SystemExit("Each image needs an AMD64 and an ARM64 archive.")
for row in sorted(rows):
    print(*row, sep="\t")
PY

regctl_image=ghcr.io/regclient/regctl:v0.12.0@sha256:bca3e56b307cc7eaae19b9d804a32254f00a042aaa9eabca9b786ac137494100
docker_options=(--rm --user "$(id -u):$(id -g)" --mount "type=bind,source=$artifacts,target=/artifacts,readonly")
regctl_options=()
if [[ -n ${DOCKER_CONFIG:-} && -f "$DOCKER_CONFIG/config.json" ]]; then
    config_dir=$(cd "$DOCKER_CONFIG" && pwd -P)
    docker_options+=(--mount "type=bind,source=$config_dir,target=/docker-config,readonly" --env DOCKER_CONFIG=/docker-config)
fi
if [[ -n ${ELSA_TEST_REGISTRY_NETWORK:-} ]]; then
    docker_options+=(--network "$ELSA_TEST_REGISTRY_NETWORK")
    regctl_options+=(--host "reg=${repository%%/*},tls=disabled")
fi
regctl() {
    docker run "${docker_options[@]}" "$regctl_image" "${regctl_options[@]}" "$@"
}

while IFS=$'\t' read -r role arch target manifest_digest; do
    platform_ref="$repository:$recipe-$role-$tag-$arch"
    regctl image import "$platform_ref" "/artifacts/$target.oci.tar" >&2
    if [[ $(regctl manifest digest "$platform_ref") != "$manifest_digest" ]]; then
        echo "Registry manifest mismatch for $platform_ref" >&2
        exit 1
    fi
done < "$scratch/targets.tsv"

cut -f1 "$scratch/targets.tsv" | sort -u > "$scratch/roles.txt"
while read -r role; do
    ref="$repository:$recipe-$role-$tag"
    refs=()
    while IFS=$'\t' read -r target_role arch target manifest_digest; do
        if [[ "$role" == "$target_role" ]]; then
            refs+=(--ref "$repository@$manifest_digest")
        fi
    done < "$scratch/targets.tsv"
    regctl index create "$ref" "${refs[@]}" >&2
    regctl manifest get "$ref" --format raw-body > "$scratch/index.json"
    index_digest=$(regctl manifest digest "$ref")
    python3 - "$scratch/targets.tsv" "$scratch/index.json" "$role" "$index_digest" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

table, index, role, digest = sys.argv[1:]
if digest != "sha256:" + hashlib.sha256(Path(index).read_bytes()).hexdigest():
    raise SystemExit(f"Registry digest does not match the verified {role} index.")
expected = {
    (f"linux/{arch}", digest)
    for row in Path(table).read_text().splitlines()
    for entry, arch, target, digest in [row.split("\t")]
    if entry == role
}
descriptors = json.loads(Path(index).read_text())["manifests"]
actual = {
    (f'{item["platform"]["os"]}/{item["platform"]["architecture"]}', item["digest"])
    for item in descriptors
}
if actual != expected or len(descriptors) != len(expected):
    raise SystemExit(f"Registry index does not match the two {role} manifests.")
PY
    printf '%s\t%s\n' "$ref" "$index_digest"
done < "$scratch/roles.txt"
