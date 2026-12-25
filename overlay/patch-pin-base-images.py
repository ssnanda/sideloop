#!/usr/bin/env python3
"""Pin the Dockerfile's base images by digest.

BuildKit re-resolves a tag such as debian:trixie-slim on every build. When the
tag moves upstream, every layer after it is invalidated, including the long
AltServer compile, without any change here. Pinned digests make rebuilds
happen only when this file changes.

To update: docker buildx imagetools inspect <image> | grep -m1 Digest
then replace the digest below and rebuild. Runs after patch-backend-info.py.
"""
from pathlib import Path
import re
import sys

if len(sys.argv) != 2:
    sys.exit("Usage: patch-pin-base-images.py <sideloop-checkout>")
dockerfile = Path(sys.argv[1]) / "Dockerfile"

PINS = {  # image -> digest (checked 2026-12-25; debian is the multi-arch index)
    "debian:trixie-slim":
        "sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979",
    "ghcr.io/nyamisty/altserver_builder_alpine_amd64":
        "sha256:b96e411d23a2c8472942990b72fb902f7f08ce290889d40e46ce80ccb1b77dd7",
    "ghcr.io/nyamisty/altserver_builder_alpine_aarch64":
        "sha256:c8f77df8d22e9bf7b668c636fe0a660fb710c1671591c1c3c2d4397192efc5a2",
}

text = dockerfile.read_text()
for image, digest in PINS.items():
    pattern = re.compile(r"^FROM " + re.escape(image) + r"(?:@sha256:[0-9a-f]{64})?(?=[ \n])", re.M)
    text, count = pattern.subn(f"FROM {image}@{digest}", text)
    if count != 1:
        sys.exit(f"Base image pin: expected one FROM {image}, found {count}")
dockerfile.write_text(text)
print("Dockerfile base images pinned by digest.")
