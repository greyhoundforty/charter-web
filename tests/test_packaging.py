"""Guards against the files that ship and build Charter drifting out of step with each other."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / 'Dockerfile').read_text()
DOCKERIGNORE = (ROOT / '.dockerignore').read_text().split()
CI = (ROOT / '.github/workflows/ci.yml').read_text()
README = (ROOT / 'README.md').read_text()


def modules_in_the_repository():
    return sorted(p.name for p in ROOT.glob('*.py'))


def modules_copied_into_the_image():
    line = next(row for row in DOCKERFILE.splitlines() if row.startswith('COPY app.py'))
    return sorted(line.removeprefix('COPY ').removesuffix(' ./').split())


def test_every_top_level_module_is_copied_into_the_image():
    """A missing module means an image that builds but crashes on start, which is what happened once."""
    assert modules_copied_into_the_image() == modules_in_the_repository()


def test_every_copied_module_and_folder_is_allowed_by_dockerignore():
    for module in modules_in_the_repository():
        assert f'!{module}' in DOCKERIGNORE, f'{module} is not allowed by .dockerignore'
    for folder in re.findall(r'^COPY (\w+) \1$', DOCKERFILE, re.M):
        assert (ROOT / folder).is_dir() and f'!{folder}/' in DOCKERIGNORE, folder
    assert DOCKERIGNORE[0] == '*'                          # an allowlist, so nothing leaks in by accident


def test_the_dockerfile_installs_what_requirements_pins():
    assert 'COPY requirements.txt .' in DOCKERFILE and 'pip install --no-cache-dir -r requirements.txt' in DOCKERFILE


def dockerfile_beads():
    version = re.search(r'download/v([\d.]+)/beads_', DOCKERFILE)
    amd64 = re.search(r'amd64\) hash=([0-9a-f]{64});;', DOCKERFILE)
    assert version and amd64, 'the Dockerfile no longer pins Beads in the expected form; update this test with it'
    return version.group(1), amd64.group(1)


def test_ci_installs_the_same_beads_release_and_checksum_as_the_image():
    version, amd64 = dockerfile_beads()
    assert re.search(rf'BD_VERSION: "{re.escape(version)}"', CI), 'CI and the Dockerfile pin different Beads versions'
    assert re.search(rf'BD_SHA256: "{amd64}"', CI), 'CI and the Dockerfile pin different Beads checksums'
    assert re.search(rf'`bd` {re.escape(version)}\b', README), 'the README names a different Beads version'


def test_ci_runs_the_checks_the_readme_tells_contributors_to_run():
    assert 'ruff check .' in CI and 'python -m pytest' in CI
    assert 'ruff check .' in README and 'python -m pytest' in README


def test_ci_tests_the_python_versions_the_readme_names():
    matrix = re.search(r'python: \[([^\]]*)\]', CI).group(1)
    for version in re.findall(r'"([\d.]+)"', matrix):
        assert re.search(rf'\b{re.escape(version)}\b', README), f'README does not mention Python {version}'
    assert '3.12' in matrix and '3.13' in matrix


def test_ci_builds_the_docker_image_and_checks_it_runs():
    assert re.search(r'^\s+run: docker build ', CI, re.M) and re.search(r'^\s+docker run ', CI, re.M)
    assert re.search(r"grep -qi '\^x-frame-options: DENY'", CI), 'the job no longer checks the security headers'
    assert re.search(r'= 403 \] \|\| fail "the host allowlist"', CI), 'the job no longer checks the host allowlist'


def test_ci_has_least_privilege_and_cancels_superseded_runs():
    assert re.search(r'^permissions:\n  contents: read$', CI, re.M)
    # only pull requests are cancelled; a push to main always runs to completion
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in CI
