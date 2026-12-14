"""Cache transport for security.yml. Only successful main pushes supply build identity."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

from release_process_evidence import validate_build

WORKFLOW = ".github/workflows/security.yml"
INPUTS = ["scripts/ffmpeg-parity", "scripts/python/media_bundle.py",
          "scripts/python/release_process_evidence.py"]
BIN = ("ffmpeg", "ffprobe", "versions.json", "ffmpeg-static-xml.json", "linked-origins.json",
       "ffmpeg.link.json", "ffprobe.link.json")
TAGS = ("base2-media-inspector:security", "base2-media-inspector:acceptance")
ROOT = Path(os.environ.get("RUNNER_TEMP", "."))
BUNDLE = ROOT / "media.zip"
INDEX = ROOT / "media-index.json"


def require(condition):
    if not condition:
        raise ValueError("invalid media evidence")


def command(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=120)


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def build_steps(text):
    # Bind whole recipe steps. Logging-only step IDs and unrelated jobs are immaterial.
    names = ("Build the authenticated Expat-free FFmpeg in the same runner",
             "Bind the FFmpeg runtime verdict to its exact binaries",
             "Stage verified FFmpeg media inspector inputs",
             "Build immutable production media inspector image",
             "Build media inspector acceptance image from the same inputs")
    blocks = text.split("\n      - name: ")
    result = []
    for name in names:
        matches = [block for block in blocks if block.startswith(name + "\n")]
        require(len(matches) == 1 and "\n        run: |" in matches[0])
        result.append(re.sub(r"(?m)^        id: [\w-]+\n", "", matches[0]).rstrip())
    return result[0].encode(), "\n".join(result[1:]).encode()


def fingerprint():
    # Hash the complete tracked context including modes, lockfiles, upstream commit,
    # download checksums, pinned base images, workflow arguments and both targets.
    require(not command("git", "status", "--porcelain", "--ignored", "--", WORKFLOW, "api", *INPUTS))
    inputs = command("git", "ls-tree", "-rz", "HEAD", "--", *INPUTS)
    require(all(name.encode() in inputs for name in INPUTS))
    require(b"160000 commit " not in inputs)
    tools = command("docker", "buildx", "version") + command(
        "docker", "version", "--format", "{{.Server.Version}}")
    context = command("git", "ls-tree", "-rz", "HEAD", "--", "api")
    require(b"api/Dockerfile.media-inspector-alpine" in context and b"160000 commit " not in context)
    compiler, images = build_steps(Path(WORKFLOW).read_text())
    return dict(imageInputs=digest(inputs + context + images), inputs=digest(inputs + compiler), toolchain=digest(tools),
                platform="linux-amd64", trust="trusted-branch")


def native(spec):
    return {k: spec[k] for k in ("inputs", "toolchain", "platform", "trust")}


def key(spec):
    return "media-v1-" + digest(json.dumps(native(spec), sort_keys=True).encode())[7:]


def metadata(path):
    return json.loads(command("gh", "api", "repos/{owner}/{repo}/" + path))


def lookup(spec):
    repo = os.environ["GITHUB_REPOSITORY"]
    name = key(spec)
    listing = metadata("actions/artifacts?per_page=100&name=" + name)
    for item in sorted(listing["artifacts"], key=lambda a: a["id"], reverse=True):
        if item["name"] != name or item["expired"] or item["workflow_run"]["head_branch"] != "main":
            continue
        run = metadata("actions/runs/" + str(item["workflow_run"]["id"]))
        if (run["event"] != "push" or run["head_branch"] != "main"
                or run["path"] != WORKFLOW or run["conclusion"] != "success"
                or run["head_repository"]["full_name"] != repo
                or run["repository"]["full_name"] != repo or run["run_attempt"] != 1):
            continue
        require(item["workflow_run"]["head_sha"] == run["head_sha"])
        require(0 < item["size_in_bytes"] <= 16384)
        raw = command("gh", "api", f"repos/{{owner}}/{{repo}}/actions/artifacts/{item['id']}/zip")
        require(digest(raw) == item["digest"])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            require(archive.namelist() == [INDEX.name])
            require(archive.infolist()[0].file_size <= 8192)
            index = json.loads(archive.read(INDEX.name))
        comparison = metadata("compare/" + run["head_sha"] + "...main?per_page=1")
        require(comparison["status"] in ("ahead", "identical"))
        commit = metadata("git/commits/" + run["head_sha"])
        expected = dict(native(spec), source=run["head_sha"], tree=commit["tree"]["sha"])
        require(re.fullmatch("sha256:[a-f0-9]{64}", index["imageInputs"]))
        require(index["run"] == run["id"] and index["expected"] == expected)
        require(re.fullmatch("sha256:[a-f0-9]{64}", index["build"]["artifactDigest"]))
        return index
    return None


def output(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        print(f"{name}={value}", file=stream)


def files():
    paths = {name: ROOT / "base2-ffmpeg-bin" / name for name in BIN}
    paths["Dockerfile.candidate"] = ROOT / "base2-ffmpeg-receipts/Dockerfile.candidate"
    return paths


def image_ids():
    ids = []
    for tag in TAGS:
        value = command("docker", "image", "inspect", "--format", "{{.Id}}", tag).decode().strip()
        require(re.fullmatch("sha256:[a-f0-9]{64}", value))
        ids.append(value)
    return ids


def pack(spec):
    require(os.environ["GITHUB_EVENT_NAME"] == "push" and os.environ["GITHUB_REF"] == "refs/heads/main"
            and os.environ["GITHUB_REPOSITORY"] == "woodkill00/base2" and os.environ["GITHUB_RUN_ATTEMPT"] == "1")
    expected = dict(native(spec), source=os.environ["GITHUB_SHA"],
                    tree=command("git", "rev-parse", "HEAD^{tree}").decode().strip())
    require(command("git", "rev-parse", "HEAD").decode().strip() == expected["source"])
    ids = image_ids()
    parent = json.loads(INDEX.read_text())["build"]["artifactDigest"] if INDEX.exists() and os.environ.get("NATIVE_HIT") == "true" else None
    BUNDLE.unlink(missing_ok=True)
    with zipfile.ZipFile(BUNDLE, "x") as archive:
        for name, path in files().items():
            require(path.is_file() and not path.is_symlink())
            archive.write(path, name)
        with archive.open("images.tar", "w", force_zip64=True) as target:
            with subprocess.Popen(["docker", "save", *TAGS], stdout=subprocess.PIPE) as proc:
                shutil.copyfileobj(proc.stdout, target)
                require(proc.wait() == 0)
    with BUNDLE.open("rb") as stream:
        build = dict(expected, artifactDigest="sha256:" + hashlib.file_digest(stream, "sha256").hexdigest())
    validate_build(expected, build, BUNDLE)
    index = dict(nativeParent=parent, run=int(os.environ["GITHUB_RUN_ID"]), expected=expected, build=build, images=ids, imageInputs=spec["imageInputs"])
    INDEX.write_text(json.dumps(index, sort_keys=True))
    output("cache", key(spec) + "-" + build["artifactDigest"][7:])


def restore(spec, index):
    require(not BUNDLE.is_symlink() and BUNDLE.is_file())
    require(all(index["expected"][k] == value for k, value in native(spec).items()))
    validate_build(index["expected"], index["build"], BUNDLE)
    with zipfile.ZipFile(BUNDLE) as archive:
        require(archive.namelist() == [*files(), "images.tar"])
        for name, path in files().items():
            path.parent.mkdir(exist_ok=True)
            with path.open("xb") as out:
                out.write(archive.read(name))
            if name in ("ffmpeg", "ffprobe"):
                path.chmod(0o755)
        if index["imageInputs"] != spec["imageInputs"]:
            print("Verified native tools only. Rebuilding Alpine images.")
            return
        with archive.open("images.tar") as source:
            with subprocess.Popen(["docker", "load", "--quiet"], stdin=subprocess.PIPE,
                                  stdout=subprocess.DEVNULL) as proc:
                shutil.copyfileobj(source, proc.stdin)
                proc.stdin.close()
                require(proc.wait() == 0)
    require(image_ids() == index["images"])
    output("images", "verified")


def main(mode):
    snapshot = ROOT / "media-inputs.json"
    if mode == "lookup":
        spec = fingerprint()
        snapshot.write_text(json.dumps(spec))
        output("name", key(spec))
        try:
            index = lookup(spec)
        except (ValueError, KeyError, TypeError, subprocess.SubprocessError, OSError, zipfile.BadZipFile):
            print("Media index unavailable or invalid. Using isolated build.")
            return
        if index:
            output("index", digest(json.dumps(index, sort_keys=True).encode()))
            INDEX.write_text(json.dumps(index))
            output("cache", key(spec) + "-" + index["build"]["artifactDigest"][7:])
        return
    spec = json.loads(snapshot.read_text())
    if mode == "pack":
        pack(spec)
    elif mode == "restore":
        index = json.loads(INDEX.read_text())
        require(digest(json.dumps(index, sort_keys=True).encode()) == os.environ["INDEX_DIGEST"])
        restore(spec, index)
        print("Verified main media bundle", index["build"]["artifactDigest"])
    else:
        raise ValueError("unknown mode")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception:
        sys.exit("Media bundle validation or transfer failed. Inspect the failed workflow step.")
