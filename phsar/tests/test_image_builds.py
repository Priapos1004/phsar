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
