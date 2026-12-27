import logging
import re
from pathlib import Path
from typing import Optional

from conda_forge_metadata.types import ArtifactData
from packaging.version import parse

from parselmouth.internals.s3 import MappingEntry
from parselmouth.internals.utils import normalize

dist_info_pattern = r"([^/]+)-(\d+[^/]*)\.dist-info\/METADATA"
egg_info_pattern = r"([^/]+?)-(\d+[^/]*)\.egg-info\/PKG-INFO"

dist_pattern_compiled = re.compile(dist_info_pattern)
egg_pattern_compiled = re.compile(egg_info_pattern)

# Matches paths that start with one of the canonical site-packages
# locations of a conda environment:
#   - "site-packages/"                        (noarch packages)
#   - "lib/pythonX.Y/site-packages/"          (Linux / macOS)
#   - "lib/pythonX.Yt/site-packages/"         (Linux / macOS, free-threaded)
#   - "Lib/site-packages/" or "lib/site-packages/" (Windows, Python <= 3.14)
#   - "lib/python/site-packages/" or "Lib/python/site-packages/" (Windows, Python >= 3.15)
site_packages_prefix_pattern = re.compile(
    r"^(?:site-packages|[Ll]ib/(?:python(?:\d+(?:\.\d+)?t?)?/)?site-packages)/"
)


def check_if_is_direct_url(package_name: str, url: str | list[str] | None) -> bool:
    if not url:
        return False
    urls: list[str]
    if not isinstance(url, str):
        logging.warning(f"{package_name} contains multiple urls")
        urls = url
    else:
        urls = [url]

    if all(
        u.startswith("https://pypi.io/packages/")
        or u.startswith("https://pypi.org/packages/")
        or u.startswith("https://pypi.python.org/packages/")
        for u in urls
    ):
        return False

    return True


def get_pypi_names_and_version(files: list[str]) -> dict[str, str]:
    """
    Return a dictionary of normalized names to it's version
    """
    package_names: dict[str, str] = {}
    for file_name in files:
        file_path = Path(file_name)
        # Reject anything outside the conda environment's own site-packages,
        # e.g. a bundled Python shipped under share/.../bundledpythonunix/.
        # Those dist-info entries belong to a private interpreter and must
        # not be advertised as PyPI names provided by the conda package.
        if not site_packages_prefix_pattern.match(file_name):
            continue
        # sometimes, packages like setuptools have some stuff vendored
        # that our regex will catch:
        # site-packages/setuptools/_vendor/zipp-3.19.2.dist-info/RECORD
        # but in reality we don't want to include itages:
        if "_vendor" in file_path.parts or "_vendored" in file_path.parts:
            continue
        match = dist_pattern_compiled.search(file_name) or egg_pattern_compiled.search(
            file_name
        )
        if match:
            package_name = match.group(1)
            if not package_name:
                continue

            version = match.group(2)
            if "-py" in version:
                index_of_py = version.index("-py")
                version = version[:index_of_py]

            pkg_version = None

            try:
                pkg_version = parse(version)
            except Exception:
                if "-" in version:
                    index_of_dash = version.rfind("-")
                    version = version[:index_of_dash]

            if pkg_version:
                version = str(pkg_version)

            package_names[normalize(package_name)] = version

    return package_names


def extract_artifact_mapping(artifact: ArtifactData, package_name: str) -> MappingEntry:
    pypi_names_and_versions = get_pypi_names_and_version(artifact["files"])
    pypi_normalized_names = (
        [name for name in pypi_names_and_versions] if pypi_names_and_versions else None
    )
    source: Optional[dict] = artifact["rendered_recipe"].get("source", None)
    is_direct_url: Optional[bool] = None

    if source and isinstance(source, list):
        source = artifact["rendered_recipe"]["source"][0]
        is_direct_url = check_if_is_direct_url(
            package_name,
            source.get("url"),
        )

    conda_name = artifact["name"]

    if not is_direct_url or not source:
        direct_url = None
    else:
        url = source.get("url", None)
        direct_url = [str(url)] if isinstance(url, str) else url

    return MappingEntry.model_validate(
        {
            "pypi_normalized_names": pypi_normalized_names,
            "versions": pypi_names_and_versions if pypi_names_and_versions else None,
            "conda_name": str(conda_name),
            "package_name": package_name,
            "direct_url": direct_url,
        }
    )
