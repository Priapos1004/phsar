import json
import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.nodb

REPO = Path(__file__).resolve().parents[2]


def test_the_release_rebuilds_every_image_s_last_stage():
    """build-images.yml rebuilds the stage named `runtime` on every release, so the
    `apt-get upgrade` in it never comes from cache. If a Dockerfile's last stage carries
    another name nothing fails: the release ships last release's packages again."""
    workflow = (REPO / ".github/workflows/build-images.yml").read_text()
    assert re.search(r"^\s*no-cache-filters: runtime$", workflow, re.M)

    # Every Dockerfile an image context can hold, rather than the ones the matrix names
    # today: a new image is held to this before its first release.
    for path in [REPO / "phsar/Dockerfile", *REPO.glob("phsar/*/Dockerfile")]:
        stages = re.findall(r"^FROM .+$", path.read_text(), re.M)
        assert stages[-1].endswith(" AS runtime"), path


def test_the_daily_scan_holds_the_deployed_images_to_the_release_gate():
    """An image the release builds and the daily scan leaves out goes unwatched, and a scan
    rule of its own reports what no release acts on."""
    release = (REPO / ".github/workflows/build-images.yml").read_text()
    scan = (REPO / ".github/workflows/security-scan.yml").read_text()

    build = yaml.safe_load(release)["jobs"]["build"]
    matrix = build["strategy"]["matrix"]
    # The name list is every image built: an `include` entry would add one past it.
    assert "include" not in matrix
    ver = next(step for step in build["steps"] if step.get("id") == "ver")
    assert ver["env"]["IMAGE"] == "phsar-${{ matrix.name }}"
    scanned = yaml.safe_load(scan)["jobs"]["images"]["strategy"]["matrix"]["image"]
    assert sorted(f"phsar-{name}" for name in matrix["name"]) == sorted(scanned)

    rule = re.compile(r"^\s*((?:only-fixed|severity-cutoff): \S+)$", re.M)
    gate = rule.findall(release)
    assert gate and gate == rule.findall(scan)


def test_the_images_build_with_ci_s_node_bun_and_uv():
    """CI takes node and bun from package.json and uv from backend-test.yml; the images
    take theirs from their Dockerfiles. A bump on one side alone ships a toolchain no pull
    request ran, and only the tag build would show it."""
    package = json.loads((REPO / "phsar/frontend/package.json").read_text())
    frontend = (REPO / "phsar/frontend/Dockerfile").read_text()
    node = re.search(r"^ARG NODE_MAJOR=(\d+)$", frontend, re.M)
    bun = re.search(r"oven/bun:([\d.]+)-slim@sha256:", frontend)
    assert node and bun
    assert package["engines"]["node"] == f"^{node[1]}"
    assert package["packageManager"] == f"bun@{bun[1]}"

    backend = (REPO / "phsar/Dockerfile").read_text()
    ci = (REPO / ".github/workflows/backend-test.yml").read_text()
    image_uv = re.search(r"astral-sh/uv:([\d.]+)@sha256:", backend)
    ci_uv = re.findall(r"^\s+version: '([\d.]+)'$", ci, re.M)
    assert image_uv and ci_uv == [image_uv[1]]
