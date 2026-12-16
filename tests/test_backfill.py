import asyncio
import hashlib

import boto3
import pytest
from moto import mock_aws

from parselmouth.internals import updater
from parselmouth.internals.backfill import main as backfill
from parselmouth.internals.channels import SupportedChannels
from parselmouth.internals.s3 import S3, IndexMapping, MappingEntry

CHANNEL = SupportedChannels.CONDA_FORGE


def entry(name: str, mapped: bool = True) -> MappingEntry:
    return MappingEntry(
        pypi_normalized_names=[name] if mapped else None,
        conda_name=name,
        package_name=f"{name}-1.0-0.conda",
    )


def sha(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="test-bucket")
        s3 = S3(client=client, bucket_name="test-bucket")
        names = ["present", "missing", "missing-null"]
        s3.upload_index(
            IndexMapping(
                root={sha(n): entry(n, mapped=n != "missing-null") for n in names}
            ),
            CHANNEL,
        )
        # Differs from the index, to notice when it gets overwritten
        s3.upload_mapping(entry("do-not-touch"), sha("present"))
        yield s3


def stored(s3: S3, name: str) -> MappingEntry:
    body = s3._s3_client.get_object(Bucket="test-bucket", Key=f"hash-v0/{sha(name)}")
    return MappingEntry.model_validate_json(body["Body"].read())


def test_list_mapping_hashes_ignores_the_index(s3):
    assert s3.list_mapping_hashes() == {sha("present")}


def test_dry_run_is_the_default(s3):
    assert backfill(CHANNEL, s3=s3) == 2
    assert s3.list_mapping_hashes() == {sha("present")}


def test_backfill_uploads_only_missing_objects(s3):
    index = s3.get_channel_index(CHANNEL)

    assert backfill(CHANNEL, dry_run=False, s3=s3) == 2

    assert stored(s3, "missing") == entry("missing")
    assert stored(s3, "missing-null") == entry("missing-null", mapped=False)
    assert stored(s3, "present") == entry("do-not-touch")
    assert s3.get_channel_index(CHANNEL) == index
    assert backfill(CHANNEL, s3=s3) == 0


def test_backfill_fails_when_an_upload_fails(s3, monkeypatch):
    def denied(entry, file_name):
        raise PermissionError("Access Denied")

    monkeypatch.setattr(s3, "upload_mapping", denied)
    with pytest.raises(RuntimeError, match="2 of 2 uploads failed"):
        backfill(CHANNEL, dry_run=False, s3=s3)


@pytest.mark.parametrize("denied", [True, False])
def test_updater_fails_when_an_upload_fails(denied, monkeypatch):
    """Otherwise the index gets entries whose hash objects do not exist."""

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def upload_fileobj(self, file, bucket, key):
            if denied and key.endswith(sha("b")):
                raise PermissionError("Access Denied")

    monkeypatch.setattr(
        updater.aioboto3.Session, "client", lambda *_args, **_kwargs: Client()
    )
    names_mapping = IndexMapping(root={sha(n): entry(n) for n in "abc"})

    if denied:
        with pytest.raises(RuntimeError, match="1 of 3 uploads to S3 failed"):
            asyncio.run(updater.upload_to_s3(names_mapping))
    else:
        asyncio.run(updater.upload_to_s3(names_mapping))
