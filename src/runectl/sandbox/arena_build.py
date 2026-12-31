"""The sandbox image: is it here, is it current, and how to get it.

Pulling and building shell out to the `docker` CLI so that their progress reaches the
terminal; the SDK is used for inspection only.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import docker
from docker.errors import APIError, DockerException, ImageNotFound

from runectl.config import SANDBOX_PLATFORM
from runectl.errors import SandboxError
from runectl.sandbox.docker import ARENA_IMAGE

_ARENA_DIR = Path(__file__).resolve().parents[1] / "arena"

# Published images are tagged with the fingerprint of the Dockerfile they were built from.
REGISTRY = "ghcr.io/idalialabs/runectl-arena"

# Put on the image at build time, to tell later which Dockerfile it came from.
FINGERPRINT_LABEL = "dev.idalia.runectl.arena-fingerprint"

_LOADED_IMAGE_RE = re.compile(r"Loaded image(?: ID)?:\s*(\S+)")


def arena_fingerprint(context_dir: Path = _ARENA_DIR) -> str:
    """A short hash of the Dockerfile's instructions; editing a comment does not change it."""
    lines = (context_dir / "Dockerfile").read_text(encoding="utf-8").splitlines()
    kept = [line.rstrip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
    return hashlib.sha256("\n".join(kept).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class ArenaStatus:
    tag: str
    image_id: str | None
    built_fingerprint: str | None
    expected_fingerprint: str
    architecture: str | None = None
    expected_architecture: str = SANDBOX_PLATFORM.split("/")[-1]

    @property
    def present(self) -> bool:
        return self.image_id is not None

    @property
    def stale(self) -> bool:
        """Built from another Dockerfile. An image without the label was supplied by hand: not stale."""
        return self.built_fingerprint not in (None, self.expected_fingerprint)

    @property
    def architecture_mismatch(self) -> bool:
        """An arm64 image starts, but cannot run the x86-64 binaries most challenges ship."""
        return self.present and self.architecture not in (None, self.expected_architecture)


def inspect(
    *, tag: str = ARENA_IMAGE, context_dir: Path = _ARENA_DIR, client: docker.DockerClient | None = None
) -> ArenaStatus:
    """The image's state. A missing image is an answer; only an unreachable daemon raises."""
    expected = arena_fingerprint(context_dir)
    try:
        image = (client or docker.from_env()).images.get(tag)
    except ImageNotFound:
        return ArenaStatus(tag=tag, image_id=None, built_fingerprint=None, expected_fingerprint=expected)
    except (APIError, DockerException) as exc:
        raise SandboxError(f"could not reach Docker: {exc}\nIs it installed and running?") from exc
    architecture = (image.attrs or {}).get("Architecture")
    return ArenaStatus(
        tag=tag,
        image_id=str(image.id),
        built_fingerprint=(image.labels or {}).get(FINGERPRINT_LABEL),
        expected_fingerprint=expected,
        architecture=str(architecture) if architecture else None,
    )


def setup(*, tag: str = ARENA_IMAGE, build_only: bool = False) -> None:
    """Get the image that belongs to this version: the published one if there is one, else build it."""
    reference = f"{REGISTRY}:{arena_fingerprint()}"
    if not build_only and _docker("pull", "--platform", SANDBOX_PLATFORM, reference):
        _tag(reference, tag)
        return
    if not build(tag=tag):
        raise SandboxError("docker build failed; its output is above")


def build(*, tag: str = ARENA_IMAGE, context_dir: Path = _ARENA_DIR) -> bool:
    return _docker(
        "build", "-t", tag,
        # Never the host's own: an arm64 image cannot run x86-64 challenge binaries.
        "--platform", SANDBOX_PLATFORM,
        "--label", f"{FINGERPRINT_LABEL}={arena_fingerprint(context_dir)}",
        str(context_dir),
    )


def load_archive(archive: Path, *, tag: str = ARENA_IMAGE) -> None:
    """Load a `docker save` file and tag what it held as the sandbox image."""
    if not archive.exists():
        raise SandboxError(f"no such image archive: {archive}")
    result = subprocess.run(
        ["docker", "load", "-i", str(archive)], check=False, capture_output=True, text=True
    )
    if result.returncode != 0:
        raise SandboxError(f"docker load failed: {result.stderr.strip() or result.stdout.strip()}")
    loaded = _LOADED_IMAGE_RE.findall(result.stdout)
    if not loaded:
        raise SandboxError(f"docker load reported no images from {archive}")
    if tag not in loaded:
        _tag(loaded[0], tag)


def pull_image(reference: str, *, tag: str = ARENA_IMAGE) -> None:
    """Use an image of the operator's own choosing as the sandbox."""
    if not _docker("pull", "--platform", SANDBOX_PLATFORM, reference):
        raise SandboxError(f"docker pull {reference} failed; its output is above")
    _tag(reference, tag)


def _docker(*args: str) -> bool:
    return subprocess.run(["docker", *args], check=False).returncode == 0


def _tag(source: str, tag: str) -> None:
    if source != tag and not _docker("tag", source, tag):
        raise SandboxError(f"got {source}, but tagging it as {tag} failed")


REMEDY_MESSAGE = (
    "Challenges run inside it. Get it with:\n"
    "  runectl arena setup                   download it, or build it if there is no published one\n"
    "  runectl arena setup --from-file PATH  load a `docker save` file\n"
)

ARCH_WARNING = (
    "warning: {tag} was built for {actual}, but challenge binaries are normally {expected}. "
    "Most pwn and rev binaries will not run in it. Rebuild with `runectl arena setup --build`."
)
