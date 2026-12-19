#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 || ( $# -eq 3 && $3 != --resolve ) ]]; then
    echo "Usage: bash ci/build.sh RECIPE OUTPUT [--resolve]" >&2
    exit 2
fi
recipe=$1
[[ "$recipe" =~ ^[a-z][a-z0-9-]*$ ]] || exit 2

mkdir -p "$2"
output=$(cd "$2" && pwd -P)
cd "$(dirname "$0")/.."
commit=$(git rev-parse HEAD)
recipe_dir="recipes/$recipe"
recipe_name=distribution
if [[ $recipe == foundation-core-scheduling ]]; then
    recipe_dir="examples/$recipe"
    recipe_name=distribution.multi-platform
    python3 "$recipe_dir/prepare.py"
fi
recipe_file="$recipe_dir/$recipe_name.recipe.json"
lock_file="$recipe_dir/$recipe_name.lock.json"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/elsa-recipe.XXXXXX")
scratch=$(cd "$scratch" && pwd -P)
builder_created=false
cleanup() {
    if "$builder_created"; then
        docker buildx rm "$BUILDX_BUILDER" >/dev/null 2>&1 || true
    fi
    rm -rf "$scratch"
}
trap cleanup EXIT

export DOTNET_CLI_HOME="$scratch/dotnet"
export NUGET_PACKAGES="$scratch/packages"
export DOTNET_NOLOGO=1 DOTNET_CLI_TELEMETRY_OPTOUT=1
export RIVETLINE_TOOL_FEED=${RIVETLINE_TOOL_FEED:-https://f.feedz.io/valence-works/rivetline/nuget/index.json}
python3 - "$scratch/NuGet.Config" <<'PY'
import os
import sys
import xml.etree.ElementTree as ET

config = ET.Element("configuration")
sources = ET.SubElement(config, "packageSources")
ET.SubElement(sources, "clear")
ET.SubElement(sources, "add", key="rivetline", value=os.environ["RIVETLINE_TOOL_FEED"])
ET.ElementTree(config).write(sys.argv[1], encoding="utf-8", xml_declaration=True)
PY
dotnet tool restore --configfile "$scratch/NuGet.Config"

if [[ -z ${BUILDX_BUILDER:-} ]]; then
    export BUILDX_BUILDER="elsa-recipes-$$-$RANDOM"
    docker buildx create --name "$BUILDX_BUILDER" --driver docker-container \
        --driver-opt image=moby/buildkit:v0.35.1@sha256:baf6138eb8c37644800c7c913fba051e840ebb9ba13eaf92d92ef9a1712d0b4c >/dev/null
    builder_created=true
fi

if [[ ${3:-} == --resolve ]]; then
    dotnet tool run rivetline -- build --recipe "$recipe_file" --output "$output"
else
    dotnet tool run rivetline -- build --recipe "$recipe_file" \
        --lock "$lock_file" --locked --output "$output"
    cp "$lock_file" "$output/distribution.lock.json"
fi
test -s "$output/build-receipt.json"
printf '%s\n' "$commit" > "$output/repository-commit.txt"
