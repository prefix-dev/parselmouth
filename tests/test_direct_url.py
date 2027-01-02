from parselmouth.internals.artifact import (
    check_if_is_direct_url,
    extract_artifact_mapping,
)
from parselmouth.internals.check_one import (
    check_if_is_direct_url as check_one_is_direct_url,
)


def test_single_pypi_url_string_is_not_direct_url():
    for url in (
        "https://pypi.org/packages/source/n/numpy/numpy-2.0.0.tar.gz",
        "https://pypi.io/packages/source/n/numpy/numpy-2.0.0.tar.gz",
        "https://pypi.python.org/packages/source/n/numpy/numpy-2.0.0.tar.gz",
    ):
        assert check_if_is_direct_url("numpy", url) is False
        assert check_one_is_direct_url("numpy", url) is False


def test_single_non_pypi_url_string_is_direct_url():
    url = "https://github.com/org/pkg/archive/refs/tags/v1.0.0.tar.gz"
    assert check_if_is_direct_url("pkg", url) is True
    assert check_one_is_direct_url("pkg", url) is True


def test_multiple_urls_handling():
    assert (
        check_if_is_direct_url(
            "pkg",
            [
                "https://pypi.org/packages/source/p/pkg/pkg-1.0.tar.gz",
                "https://pypi.io/packages/source/p/pkg/pkg-1.0.tar.gz",
            ],
        )
        is False
    )
    assert (
        check_if_is_direct_url(
            "pkg",
            [
                "https://pypi.org/packages/source/p/pkg/pkg-1.0.tar.gz",
                "https://github.com/org/pkg/archive/v1.0.tar.gz",
            ],
        )
        is True
    )
    assert check_if_is_direct_url("pkg", None) is False
    assert check_if_is_direct_url("pkg", "") is False


def test_extract_artifact_mapping_omits_direct_url_for_pypi_source_string():
    artifact = {
        "name": "numpy",
        "files": ["lib/python3.13/site-packages/numpy-2.0.0.dist-info/METADATA"],
        "rendered_recipe": {
            "source": [
                {"url": "https://pypi.org/packages/source/n/numpy/numpy-2.0.0.tar.gz"}
            ]
        },
    }
    entry = extract_artifact_mapping(artifact, "numpy-2.0.0-py313.conda")
    assert entry.direct_url is None
    assert entry.pypi_normalized_names == ["numpy"]
