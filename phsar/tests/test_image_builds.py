import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_the_release_rebuilds_every_image_s_last_stage():
    """build-images.yml rebuilds the stage named `runtime` on every release, so the
    `apt-get upgrade` in it never comes from cache. If a Dockerfile's last stage carries
    another name nothing fails: the release ships last release's packages again."""
    workflow = (REPO / ".github/workflows/build-images.yml").read_text()
    assert re.search(r"^\s*no-cache-filters: runtime$", workflow, re.M)

    dockerfiles = re.findall(r"^\s*dockerfile: \./(\S+)$", workflow, re.M)
    assert dockerfiles
    for path in dockerfiles:
        stages = re.findall(r"^FROM .+$", (REPO / path).read_text(), re.M)
        assert stages[-1].endswith(" AS runtime"), path


def test_the_daily_scan_holds_the_deployed_images_to_the_release_gate():
    """An image the release builds and the daily scan leaves out goes unwatched, and a scan
    rule of its own reports what no release acts on."""
    release = (REPO / ".github/workflows/build-images.yml").read_text()
    scan = (REPO / ".github/workflows/security-scan.yml").read_text()

    built = re.findall(r"^\s*image: (phsar-\S+)$", release, re.M)
    scanned = re.search(r"^\s*image: \[(.+)\]$", scan, re.M)
    assert built and scanned
    assert sorted(built) == sorted(name.strip() for name in scanned[1].split(","))

    rule = re.compile(r"^\s*((?:only-fixed|severity-cutoff): \S+)$", re.M)
    gate = rule.findall(release)
    assert gate and gate == rule.findall(scan)
