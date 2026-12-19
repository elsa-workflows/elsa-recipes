#!/usr/bin/env python3
"""Qualify the two native images from the merged Core + Scheduling recipe."""
import base64
from contextlib import ExitStack
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import platform
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
from uuid import uuid4

CANDIDATE = "abc6cc541821a2366c6a0e9e1f3507c13d849e34"
FOUNDATION = "964c4c4e15a36ffce7c1f2c72e51cd0f6f906ed6"
ARCHITECTURE = "linux/amd64"
# Studio Foundation supplies Backends and Feature Management. The recipe
# adds JavaScript and Workflows, while pinning two package archives.
MODULES = [
    "Elsa.Studio.Backends",
    "Elsa.Studio.ExpressionEditors.JavaScript",
    "Elsa.Studio.FeatureManagement",
    "Elsa.Studio.Workflows",
]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def record(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def git_sha(path):
    return subprocess.check_output(["git", "-C", path, "rev-parse", "HEAD"], text=True).strip()


def cleanup(*args):
    subprocess.run(["docker", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def blob_path(descriptor):
    algorithm, value = descriptor.split(":")
    require(algorithm == "sha256" and len(value) == 64 and all(c in "0123456789abcdef" for c in value),
            "Invalid OCI blob digest")
    return "blobs/sha256/" + value


def load_image(docker, target, archive, tag, temporary):
    require(digest(archive) == target["archiveSha256"], f"Archive hash differs for {tag}")
    with tarfile.open(archive, "r") as oci:
        index = json.load(oci.extractfile("index.json"))
        entry, = index["manifests"]
        require(entry["digest"] == target["imageManifestDigest"], f"Wrong manifest descriptor for {tag}")
        manifest_bytes = oci.extractfile(blob_path(entry["digest"])).read()
        require("sha256:" + hashlib.sha256(manifest_bytes).hexdigest() == entry["digest"],
                f"Wrong manifest bytes for {tag}")
        manifest = json.loads(manifest_bytes)
        config = manifest["config"]["digest"]
        require(config == target["configDigest"], f"Wrong config descriptor for {tag}")
        config_bytes = oci.extractfile(blob_path(config)).read()
        require("sha256:" + hashlib.sha256(config_bytes).hexdigest() == config, f"Wrong config bytes for {tag}")
        config_doc = json.loads(config_bytes)
        require((config_doc["os"], config_doc["architecture"]) == ("linux", "amd64"),
                f"Wrong OCI platform for {tag}")
    # As in Rivetline's native qualification, bridge the classic Docker reader
    # without changing any manifest, config or layer blob in the OCI archive.
    loadable = temporary / "docker-load.tar"
    shutil.copyfile(archive, loadable)
    with tarfile.open(loadable, "a") as stream:
        data = json.dumps([{"Config": blob_path(config), "RepoTags": [tag],
                            "Layers": [blob_path(layer["digest"]) for layer in manifest["layers"]]}]).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(data)
        stream.addfile(info, io.BytesIO(data))
    try:
        docker("load", "-i", loadable)
    finally:
        loadable.unlink(missing_ok=True)
    loaded = json.loads(docker("image", "inspect", "--format", "{{json .}}", tag))
    require((loaded["Os"], loaded["Architecture"]) == ("linux", "amd64"), f"Wrong loaded platform for {tag}")
    require(loaded["Id"] in (config, entry["digest"]), f"Unexpected loaded image identity for {tag}")
    require(loaded["RootFS"]["Layers"] == config_doc["rootfs"]["diff_ids"], f"Wrong loaded layers for {tag}")
    return {"imageId": loaded["Id"], "manifest": entry["digest"], "config": config,
            "archiveSha256": target["archiveSha256"], "base": target["baseImage"],
            "baseManifest": target["basePlatformDigest"], "packages": len(target["packages"])}


def check_baked_feed(docker, container, directory, packages):
    expected = {(item["id"] + "." + item["version"] + ".nupkg").lower():
                base64.b64decode(item["sha512"], validate=True).hex() for item in packages}
    lines = docker("exec", container, "sh", "-ec", 'sha512sum "$1"/*.nupkg', "sh", directory).splitlines()
    actual = {Path(path).name: hash_value for hash_value, path in (line.split(None, 1) for line in lines)}
    require(actual == expected, f"The archives running from {directory} differ from the lock")
    return len(actual)


def check_scheduling_active(docker, container, packages):
    state = json.loads(docker("exec", container, "cat", "/app/.nuplane/store-state.json"))

    def discoverable(value):
        if isinstance(value, dict):
            if value.get("packageId") == "Elsa.Activities.Scheduling" and value.get("discoverable"):
                yield value
            for child in value.values():
                yield from discoverable(child)
        elif isinstance(value, list):
            for child in value:
                yield from discoverable(child)

    active, = discoverable(state)
    pin, = (item for item in packages if item["id"] == "Elsa.Activities.Scheduling")
    require((active["version"], active["archiveHash"]) == (pin["version"], "sha512:" + pin["sha512"]),
            "The active Scheduling package does not match the reviewed pin")
    return {key: active[key] for key in ("packageId", "version", "archiveHash")}


def check_timer(smoke, tools, container):
    spec = importlib.util.spec_from_file_location("recurring_probe", tools / "essentials-amd64-evidence.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    marker = "foundation-amd64-recurring-" + uuid4().hex
    recurring = probe.prove_trigger(container, "timer", {"interval": "PT15S"}, marker)
    require(marker in smoke.docker("logs", container).splitlines(), "Recurring Timer output is missing")

    marker = "foundation-amd64-fire-now-" + uuid4().hex
    activities = [
        smoke.profile_activity(container, "Elsa.Timer", "authored-timer", {"Interval": "PT15S"}),
        smoke.profile_activity(container, smoke.WRITE_LINE, "write-line", {"text": marker}),
    ]
    root = smoke.profile_activity(container, "Elsa.Sequence", "root", structure={
        "kind": "elsa.sequence.structure", "schemaVersion": "1.0.0", "payload": {"activities": activities}})
    state = dict(rootActivity=root, variables=[], inputs=[], outputs=[])
    draft = smoke.read_json(container, "/design/workflows/definitions/submit", dict(name=marker, state=state))
    snapshot = dict(definitionId=draft["definition"]["id"], snapshotId=str(uuid4()), state=state)
    options = smoke.read_json(container, "/publishing/workflows/drafts/test-run-options", snapshot)
    option, = (o for o in options["options"] if o["driverId"] == "Elsa.Timer" and o["isAvailable"])
    run = smoke.read_json(container, "/publishing/workflows/drafts/test-runs",
                          dict(**snapshot, start=dict(kind="trigger", optionId=option["optionId"], modeId="fire-now")))
    execution = run["workflowExecutionId"]
    path = "/runtime/workflows/instances/" + execution
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        status, body, _ = smoke.request(container, path)
        if status == 200:
            details = json.loads(body)
            instance = details["instance"]
            if instance["status"] in ("Completed", "Finished"):
                require(instance["artifactId"] == run["artifactId"] and instance["runKind"] == "TestRun" and
                        not details["incidents"], "The Timer test did not complete on the submitted artifact")
                require(marker in smoke.docker("logs", container).splitlines(), "The Timer test output is missing")
                events = smoke.read_json(container, path + "/history?name=ActivityCompleted&limit=100")["items"]
                committed = {e["executableNodeId"]: e["historyEventId"] for e in events
                             if e["authority"] == "CommittedTransition" and e.get("physicalCommitId")}
                require({"authored-timer", "write-line"} <= committed.keys(), "Missing committed Timer history")
                return {"recurring": recurring, "fireNow": {"execution": execution, "artifact": run["artifactId"],
                                                           "committed": committed, "output": marker}}
            require(instance["status"] not in ("Faulted", "Cancelled"), "The Timer test failed")
        time.sleep(0.35)
    raise RuntimeError("The immediate Timer test did not complete")


def verify_browser(pair, path, network, password, expected_workflow=None):
    """Run the pinned normal Studio sign-in with additional package and workflow checks."""
    module = path / "core-signin.mjs"
    source = module.read_text()
    start = 'const list = await listResponse.json();'
    require(source.count(start) == 1, "The pinned browser witness layout differs")
    extra = """
  const modules = await context.request.get(studioUrl + "/_elsa/studio/modules");
  assert.equal(modules.status(), 200);
  assert.deepEqual((await modules.json()).modules.map(module => module.id).sort(), %s);
  const known = %s;
  if (known) {
    await page.getByText(known, { exact: true }).waitFor({ state: "visible" });
  }
""" % (json.dumps(MODULES), json.dumps(expected_workflow))
    module.write_text(source.replace(start, start + extra))
    try:
        return pair.run_browser(network, "http://127.0.0.1:13000", "http://127.0.0.1:14000",
                                password, "after-restart" if expected_workflow else "initial")
    finally:
        module.write_text(source)


def qualify(candidate, foundation, build, evidence):
    evidence.mkdir()
    require((platform.system(), platform.machine()) == ("Linux", "x86_64"), "Native Linux x86_64 is required")
    require(git_sha(candidate) == CANDIDATE and git_sha(foundation) == FOUNDATION, "Source revision differs")
    tools = foundation / "tools/docker-profiles"
    sys.path.insert(0, str(tools))
    import core_pair_signin as pair
    import smoke

    docker = smoke.docker
    native_docker = docker("version", "--format", "{{.Server.Os}}/{{.Server.Arch}}")
    require(native_docker == ARCHITECTURE, "Native AMD64 Docker is required")
    example = candidate / "examples/foundation-core-scheduling"
    recipe = example / "distribution.multi-platform.recipe.json"
    lock_path = example / "distribution.multi-platform.lock.json"
    lock = {target["name"]: target for target in read(lock_path)["targets"]}
    receipt = read(build / "build-receipt.json")
    require((build / "repository-commit.txt").read_text().strip() == CANDIDATE, "Build source differs")
    require(receipt["recipeSha256"] == digest(recipe) and receipt["lockSha256"] == digest(lock_path)
            and digest(build / "distribution.lock.json") == digest(lock_path), "Build receipt or lock differs")
    targets = {target["name"]: target for target in receipt["targets"]}
    require(len(receipt["targets"]) == len(targets) == 4 and set(targets) == set(lock), "Build target set differs")

    browser_harness = foundation / "tools/contributor-pair-proof"
    docker("pull", "--platform", ARCHITECTURE, pair.BROWSER_IMAGE)
    require(docker("image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", pair.BROWSER_IMAGE)
            == ARCHITECTURE, "Browser image platform differs")

    with tempfile.TemporaryDirectory(prefix="elsa-native-core-") as temp, ExitStack() as stack:
        temporary = Path(temp)
        images = {}
        image_evidence = {}
        for role in ("backend", "studio"):
            target = targets[role + "-amd64"]
            selected = lock[target["name"]]
            require(target["platform"] == selected["platform"] == ARCHITECTURE and
                    target["baseImage"] == selected["baseImage"] and target["packages"] == selected["packages"],
                    f"The {role} target differs from the merged lock")
            tag = f"rivetline-foundation-{role}:{secrets.token_hex(6)}"
            stack.callback(cleanup, "image", "rm", tag)
            image_evidence[role] = load_image(docker, target, build / target["archive"], tag, temporary)
            images[role] = tag
        record(evidence / "images.json", dict(candidate=CANDIDATE, foundation=FOUNDATION,
               platform=ARCHITECTURE, docker=native_docker, host=platform.machine(),
               recipe=receipt["recipeSha256"], lock=receipt["lockSha256"], targets=image_evidence))
        print("Verified exact native Backend and Studio OCI imports", flush=True)

        nonce = secrets.token_hex(6)
        network = docker("network", "create", "--internal", "rivetline-core-" + nonce)
        stack.callback(cleanup, "network", "rm", network)
        require(docker("network", "inspect", "--format", "{{.Internal}}", network) == "true",
                "The runtime network can reach external feeds")
        volume = docker("volume", "create", "rivetline-core-data-" + nonce)
        stack.callback(cleanup, "volume", "rm", volume)

        tls = temporary / "tls"
        tls.mkdir()
        certificate, key = tls / "cert.pem", tls / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-out", certificate, "-keyout", key], capture_output=True, check=True)
        # Match the upstream smoke's HTTPS probe for Secure production cookies.
        # The temporary host directory is private and the container mount is read-only.
        key.chmod(0o644)
        feature = pair.FEATURES
        server_url, studio_url = "http://127.0.0.1:13000", "http://127.0.0.1:14000"
        password = "Core1!" + secrets.token_hex(16)
        backend = pair.start(stack, "core-server", images["backend"], network, {
            "ASPNETCORE_ENVIRONMENT": "Production",
            "ASPNETCORE_URLS": "http://+:8080;https://+:8443",
            "ASPNETCORE_Kestrel__Certificates__Default__Path": f"{smoke.SMOKE_TLS_DIRECTORY}/cert.pem",
            "ASPNETCORE_Kestrel__Certificates__Default__KeyPath": f"{smoke.SMOKE_TLS_DIRECTORY}/key.pem",
            "ELSA_PROFILE_SMOKE_HTTPS": "1",
            "Cors__AllowedOrigins__0": studio_url,
            f"{feature}FoundationIdentityAspNetCoreIdentity__AllowedReturnUrlOrigins__0": studio_url,
            f"{feature}FoundationIdentityAspNetCoreIdentityEntityFrameworkCore__SeedAdminPassword": password,
            f"{feature}FoundationIdentityAspNetCoreIdentityEntityFrameworkCore__IsDevelopmentOrDemo": "false",
            f"{feature}FoundationIdentityOpenIddict__SigningKey": pair.disposable_signing_key(),
            f"{feature}FoundationIdentityOpenIddict__EncryptionKey": secrets.token_hex(32),
            f"{feature}WorkflowsRuntimeArtifactsEntityFrameworkCorePersistence__RecoveryContinuationSigningKey": secrets.token_hex(32),
            "Logging__LogLevel__Microsoft.EntityFrameworkCore.Database.Command": "Warning",
        }, temporary, mounts=(f"type=volume,source={volume},target=/app/data",
                             f"type=bind,source={tls},target={smoke.SMOKE_TLS_DIRECTORY},readonly"))
        studio = pair.start(stack, "core-studio", images["studio"], network, {
            "ASPNETCORE_ENVIRONMENT": "Production",
            "Studio__BackendBaseUrl": server_url,
            "Studio__BackendServerBaseUrl": "http://core-server:8080",
        }, temporary)
        initial = verify_browser(pair, browser_harness, network, password)
        record(evidence / "studio-before-restart.json", initial)
        print("Studio signed in to the paired Backend and listed workflows", flush=True)

        baked = {
            "backend": check_baked_feed(docker, backend, "/app/profile-packages", targets["backend-amd64"]["packages"]),
            "studio": check_baked_feed(docker, studio, "/studio-profile/packages", targets["studio-amd64"]["packages"]),
        }
        args = SimpleNamespace(username="admin", password=password, timeout=120, variant=smoke.CORE,
                               expect_activity=["Elsa.Timer", smoke.RUN_JAVASCRIPT], omit_activity=["Elsa.HttpEndpoint"],
                               expect_trigger=["timer"], omit_trigger=["http"])
        javascript = smoke.run_workflow(backend, args)
        record(evidence / "javascript.json", javascript)
        print("JavaScript workflow completed with a committed history event", flush=True)
        active = check_scheduling_active(docker, backend, targets["backend-amd64"]["packages"])
        timer = check_timer(smoke, tools, backend)
        record(evidence / "scheduling.json", dict(active=active, **timer))
        print("Baked Scheduling package passed recurring and immediate Timer execution", flush=True)

        resumed = smoke.verify_delayed_run_after_restart(backend, args)
        require(bool(resumed), "No committed resume history event was returned")
        original = smoke.read_json(backend, f"/runtime/workflows/instances/{javascript['executionId']}")["instance"]
        require(original["status"] == javascript["workflowStatus"] and smoke.incident_count(original) == 0,
                "The original JavaScript run was lost after restart")
        docker("exec", backend, "sh", "-ec", "test -s /app/data/elsa-kernel.db")
        after = verify_browser(pair, browser_harness, network, password, javascript["output"].removesuffix("-42"))
        record(evidence / "runtime.json", {
            "platform": ARCHITECTURE, "network": "internal", "bakedArchives": baked,
            "studioModules": MODULES, "browser": initial, "browserAfterBackendRestart": after,
            "javascriptExecutionId": javascript["executionId"], "resumeCommittedHistoryEventId": resumed,
            "sqliteStore": "/app/data/elsa-kernel.db", "result": "passed",
        })
        print("SQLite delay resumed after Backend restart, and Studio found the saved workflow", flush=True)


if __name__ == "__main__":
    qualify(*(Path(argument).resolve() for argument in sys.argv[1:]))
