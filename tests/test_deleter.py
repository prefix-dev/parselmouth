import re

import pytest
from typer.testing import CliRunner

from parselmouth.cli import cli
from parselmouth.internals import deleter
from parselmouth.internals.deleter import delete_main, select_records
from parselmouth.internals.s3 import IndexMapping

PACKAGES = {
    "pyyaml-6.0.3-py315ha_0.conda": {
        "name": "pyyaml",
        "sha256": "null-315",
        "depends": ["python >=3.15,<3.16.0a0", "python_abi 3.15.* *_cp315"],
    },
    "pyyaml-6.0.3-py314hb_0.conda": {
        "name": "pyyaml",
        "sha256": "null-314t",
        "depends": ["python_abi 3.14.* *_cp314t"],
    },
    "pyyaml-6.0.3-py314hc_0.conda": {
        "name": "pyyaml",
        "sha256": "mapped-314",
        "depends": ["python_abi 3.14.* *_cp314"],
    },
    "cffi-2.1.1-py315hd_0.conda": {
        "name": "cffi",
        "sha256": "mapped-315",
        "depends": ["python_abi 3.15.* *_cp315"],
    },
    # Has a Python build string, but no dependency on python_abi
    "hamlib-4.7.2-py315he_0.conda": {"name": "hamlib", "sha256": "null-hamlib"},
    "zlib-1.3-h0_0.conda": {"name": "zlib", "sha256": "null-zlib", "depends": []},
    "new-1.0-py315hf_0.conda": {"name": "new", "sha256": "not-indexed"},
    "old-1.0-py315hg_0.conda": {"name": "old"},
}


def make_index() -> IndexMapping:
    return IndexMapping.model_validate(
        {
            p["sha256"]: {
                "pypi_normalized_names": [p["name"]]
                if p["sha256"].startswith("mapped")
                else None,
                "conda_name": p["name"],
                "package_name": filename,
            }
            for filename, p in PACKAGES.items()
            if p.get("sha256") not in (None, "not-indexed")
        }
    )


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"names": {"pyyaml"}}, {"null-315", "null-314t", "mapped-314"}),
        ({"names": {"pyyaml"}, "only_null": True}, {"null-315", "null-314t"}),
        (
            {"only_null": True, "match": re.compile(r"_cp315$|py315")},
            {"null-315", "null-hamlib"},
        ),
        ({"only_null": True, "match": re.compile(r"_cp\d+t$")}, {"null-314t"}),
        ({"match": re.compile(r"_cp315$")}, {"null-315", "mapped-315"}),
        ({"names": {"cffi"}, "only_null": True}, set()),
    ],
)
def test_select_records(filters, expected):
    assert set(select_records(PACKAGES, make_index(), **filters)) == expected


class FakeS3:
    """Serves a newer index on the second read, like after an updater run."""

    def __init__(self):
        self.reads = 0
        self.uploaded = None

    def get_channel_index(self, channel):
        self.reads += 1
        index = make_index()
        if self.reads > 1:
            index.root["added-meanwhile"] = index.root["mapped-314"]
        return index

    def upload_index(self, entry, channel):
        self.uploaded = entry


@pytest.fixture
def fake_s3(monkeypatch):
    fake = FakeS3()
    fake.removed = []

    async def remove(shas):
        fake.removed.extend(shas)

    monkeypatch.setattr(deleter, "s3_client", fake)
    monkeypatch.setattr(deleter, "remove_from_s3", remove)
    monkeypatch.setattr(
        deleter, "get_all_packages_by_subdir", lambda *_: {"main": PACKAGES}
    )
    return fake


def test_delete_keeps_mapped_and_concurrently_added_records(fake_s3):
    delete_main(subdirs=["win-64"], only_null=True, match="py315", dry_run=False)

    assert sorted(fake_s3.removed) == ["null-315", "null-hamlib"]
    assert set(fake_s3.uploaded.root) == {
        "null-314t",
        "mapped-314",
        "mapped-315",
        "null-zlib",
        "added-meanwhile",
    }


def test_dry_run_is_the_default(fake_s3):
    delete_main(subdirs=["win-64"], only_null=True, match="py315")

    assert fake_s3.removed == []
    assert fake_s3.uploaded is None


@pytest.mark.parametrize("args", [["--only-null"], ["--match", "("]])
def test_cli_rejects_unbounded_or_invalid_filters(args, fake_s3):
    result = CliRunner().invoke(cli.app, ["delete", *args, "--no-dry-run"])

    assert result.exit_code == 2
    assert fake_s3.reads == 0
