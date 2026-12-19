"""Fetch the reviewed archives and extract the profile assemblies before Buildx runs."""

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
SOURCES = {
    "elsa-4-preview": "https://f.feedz.io/elsa-workflows/elsa-4/nuget/index.json",
    "elsa-platform-preview": "https://f.feedz.io/elsa-workflows/elsa-3/nuget/index.json",
    "cshells-preview": "https://f.feedz.io/valence-works/cshells/nuget/index.json",
    "nuplane-preview": "https://f.feedz.io/valence-works/nuplane/nuget/index.json",
    "nuget.org": "https://api.nuget.org/v3/index.json",
}


def read_json(name):
    return json.loads((ROOT / "inputs" / name).read_text())


def package_endpoint(source):
    with urlopen(SOURCES[source], timeout=30) as response:
        index = json.load(response)
    return next(
        resource["@id"].rstrip("/") for resource in index["resources"]
        if resource["@type"].startswith("PackageBaseAddress")
    )


def materialize(role, package, endpoints):
    name = package["id"].lower()
    version = package["version"].lower()
    filename = f"{name}.{version}.nupkg"
    folder = ROOT / "archives" / role
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / filename
    endpoint = endpoints[package["feed"]]
    if target.exists():
        data = target.read_bytes()
    else:
        with urlopen(f"{endpoint}/{name}/{version}/{filename}", timeout=60) as response:
            data = response.read()
    actual = "sha512:" + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
    if actual != package["hash"]:
        raise ValueError(f"{filename} differs from the reviewed {package['feed']} archive.")
    if not target.exists():
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as pending:
            pending.write(data)
        Path(pending.name).replace(target)
    return package["id"], target


def main():
    selection = {
        role: read_json(f"{role}.nuplane.lock.json")["packages"]
        for role in ("backend", "studio")
    }
    sources = {package["feed"] for packages in selection.values() for package in packages}
    endpoints = {source: package_endpoint(source) for source in sorted(sources)}
    with ThreadPoolExecutor(max_workers=8) as pool:
        archives = {
            role: dict(pool.map(lambda p: materialize(role, p, endpoints), packages))
            for role, packages in selection.items()
        }

    folder = ROOT / "backend/profile-activities"
    folder.mkdir(exist_ok=True)
    for name, asset in read_json("backend-activities.json").items():
        with ZipFile(archives["backend"][asset["package"]]) as archive:
            data = archive.read(asset["entry"])
        if hashlib.sha256(data).hexdigest() != asset["sha256"]:
            raise ValueError(f"{name} differs from the reviewed activity assembly.")
        (folder / name).write_bytes(data)
    for role, files in archives.items():
        print(f"{role}: verified {len(files)} archives")
    print("Sources:", ", ".join(sorted(sources)))


if __name__ == "__main__":
    main()
