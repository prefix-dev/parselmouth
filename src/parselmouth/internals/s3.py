import io
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional, Annotated
from dotenv import load_dotenv
import boto3
import boto3.exceptions
from botocore.config import Config
from botocore.exceptions import ClientError


from pydantic import BaseModel, RootModel

from parselmouth.internals.channels import SupportedChannels
from parselmouth.internals.types import (
    PyPIName,
    PyPISourceUrl,
    PyPIVersion,
    CondaFileName,
    CondaPackageName,
)

CURRENT_VERSION = "v0"
RELATIONS_VERSION = "v1"

# Name of the main index file
INDEX_FILE = "index.json"

# Relations table files
RELATIONS_TABLE_FILE = "relations.jsonl.gz"
RELATIONS_METADATA_FILE = "metadata.json"
PYPI_TO_CONDA = "pypi-to-conda"

# Legacy compressed mapping files (consumed by pixi and other downstream tools).
# Published under conda-mapping.prefix.dev as a trusted alternative to
# raw.githubusercontent.com (see prefix-dev/pixi#5980).
LEGACY_COMPRESSED_PREFIX = "compressed-v0"
LEGACY_COMPRESSED_FILE = "compressed_mapping.json"
LEGACY_COMPRESSED_CACHE_CONTROL = "max-age=3600, public"
LEGACY_COMPRESSED_CONTENT_TYPE = "application/json"

# Small per-channel status file, meant to be polled by a status page.
STATUS_PREFIX = "status-v1"
STATUS_FILE = "last_generation.json"
# Keep it short so the status page sees fresh data.
STATUS_CACHE_CONTROL = "max-age=60, public"


class MappingEntry(BaseModel):
    """
    Mapping entry that corresponds to a single conda file hash:
    conda_hash -> MappingEntry
    """

    # List of normalized names
    pypi_normalized_names: list[PyPIName] | None = None
    # List of versions, there will normally be a unique version for each name
    versions: dict[PyPIName, PyPIVersion] | None = None
    # Name of the package on conda
    conda_name: CondaPackageName
    # Name of the file on conda
    # todo: we should change this to FileName
    package_name: CondaFileName
    # List of direct urls to the package
    # these are used when the package is not on a PyPI index
    direct_url: list[PyPISourceUrl] | None = None


type CondaFileHash = Annotated[str, "Sha256 of the conda package"]


class IndexMapping(RootModel):
    """
    The index mapping is a mapping of hashes to `MappingEntry`
    """

    root: dict[CondaFileName, MappingEntry]


class S3:
    """
    This class is responsible for uploading and downloading files from S3.
    It's used to upload the index mapping and the mapping between PyPI and Conda and vice versa.
    """

    def __init__(self, client=None, bucket_name: Optional[str] = None) -> None:
        """
        Initialize S3 client.

        Args:
            client: Optional boto3 S3 client to use (for testing with moto)
            bucket_name: Optional bucket name override
        """
        if client is not None:
            # Use provided client (for testing)
            self._s3_client = client
            self.bucket_name = bucket_name or os.getenv("R2_PREFIX_BUCKET", "conda")
        else:
            # Create production client
            loaded = load_dotenv()
            if not loaded:
                logging.warning(
                    "no .env file was loaded. S3 requests may fail until R2_PREFIX_* keys are set."
                )

            account_id = os.getenv("R2_PREFIX_ACCOUNT_ID", "default")
            access_key_id = os.getenv("R2_PREFIX_ACCESS_KEY_ID", "")
            access_key_secret = os.getenv("R2_PREFIX_SECRET_ACCESS_KEY", "")
            self.bucket_name = bucket_name or os.getenv("R2_PREFIX_BUCKET", "conda")

            boto_config = Config(
                max_pool_connections=50,
            )

            # Check for custom S3 endpoint (for local MinIO testing)
            # Support both R2_PREFIX_ENDPOINT and standard AWS_ENDPOINT_URL
            endpoint_url = os.getenv("R2_PREFIX_ENDPOINT") or os.getenv(
                "AWS_ENDPOINT_URL"
            )
            if endpoint_url:
                # Custom S3-compatible endpoint (e.g., MinIO at http://localhost:9000)
                logging.info(f"Using custom S3 endpoint: {endpoint_url}")
                s3_client = boto3.client(
                    service_name="s3",
                    endpoint_url=endpoint_url,
                    aws_access_key_id=access_key_id,
                    aws_secret_access_key=access_key_secret,
                    config=boto_config,
                )
            else:
                # Default: Cloudflare R2 endpoint
                s3_client = boto3.client(
                    service_name="s3",
                    endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
                    aws_access_key_id=f"{access_key_id}",
                    aws_secret_access_key=f"{access_key_secret}",
                    region_name="eeur",  # Must be one of: wnam, enam, weur, eeur, apac, auto
                    config=boto_config,
                )
            self._s3_client = s3_client

    def get_channel_index(self, channel: SupportedChannels) -> Optional[IndexMapping]:
        """
        Get the full index mapping for a channel, so this will contain all the hashes and their mapping entries.
        """
        assert self._s3_client
        index_obj_key = f"hash-{CURRENT_VERSION}/{channel}/{INDEX_FILE}"
        try:
            response = self._s3_client.get_object(
                Bucket=self.bucket_name, Key=index_obj_key
            )
        except self._s3_client.exceptions.NoSuchKey:
            return None

        return IndexMapping.model_validate_json(response["Body"].read().decode("utf-8"))

    def upload_mapping(self, entry: MappingEntry, file_name: str):
        """
        Upload a single mapping entry to S3.
        """
        output = entry.model_dump_json()
        output_as_file = io.BytesIO(output.encode("utf-8"))

        self._s3_client.upload_fileobj(
            output_as_file, self.bucket_name, f"hash-{CURRENT_VERSION}/{file_name}"
        )

    def list_mapping_hashes(self) -> set[str]:
        """
        List the hashes of all uploaded mapping entries, across all channels.
        """
        prefix = f"hash-{CURRENT_VERSION}/"

        def list_prefix(hex_prefix: str) -> list[str]:
            paginator = self._s3_client.get_paginator("list_objects_v2")
            return [
                obj["Key"].removeprefix(prefix)
                for page in paginator.paginate(
                    Bucket=self.bucket_name, Prefix=prefix + hex_prefix
                )
                for obj in page.get("Contents", [])
            ]

        # There are millions of objects and a page holds at most 1000 of them,
        # so split the listing by the first two characters of the hash.
        hashes: set[str] = set()
        with ThreadPoolExecutor(max_workers=32) as executor:
            for keys in executor.map(list_prefix, (f"{i:02x}" for i in range(256))):
                hashes.update(keys)
        return hashes

    def upload_index(self, entry: IndexMapping, channel: SupportedChannels):
        output = entry.model_dump_json()
        output_as_file = io.BytesIO(output.encode("utf-8"))

        self._s3_client.upload_fileobj(
            output_as_file,
            self.bucket_name,
            f"hash-{CURRENT_VERSION}/{channel}/{INDEX_FILE}",
        )

    # ===== Relations Table Methods =====

    def upload_relations_table(
        self,
        table_data: bytes,
        channel: SupportedChannels,
    ) -> None:
        """
        Upload the master relations table (JSONL format, gzipped).

        This is the single source of truth for package relations.
        URL: /relations-{RELATIONS_VERSION}/{channel}/relations.jsonl.gz
        """
        key = f"relations-{RELATIONS_VERSION}/{channel}/{RELATIONS_TABLE_FILE}"
        logging.info(f"Uploading relations table to {key}")

        self._s3_client.upload_fileobj(
            io.BytesIO(table_data),
            self.bucket_name,
            key,
        )

    def upload_relations_metadata(
        self,
        metadata: dict[str, Any],
        channel: SupportedChannels,
    ) -> None:
        """
        Upload metadata about the relations table.

        URL: /relations-{RELATIONS_VERSION}/{channel}/metadata.json
        """
        key = f"relations-{RELATIONS_VERSION}/{channel}/{RELATIONS_METADATA_FILE}"
        logging.info(f"Uploading relations metadata to {key}")

        # Use json.dumps with default handler for datetime objects
        output = json.dumps(metadata, indent=2, default=str)
        self._s3_client.upload_fileobj(
            io.BytesIO(output.encode("utf-8")),
            self.bucket_name,
            key,
        )

    def upload_pypi_lookup_file(
        self,
        pypi_name: PyPIName,
        data: bytes,
        channel: SupportedChannels,
        content_hash: Optional[str] = None,
    ) -> None:
        """
        Upload a single PyPI -> Conda lookup file.

        These are derived from the relations table and cached for fast lookups.
        URL: /pypi-to-conda-{RELATIONS_VERSION}/{channel}/{pypi_name}.json

        Args:
            pypi_name: The PyPI package name
            data: The JSON data to upload
            channel: The conda channel
            content_hash: Optional SHA256 hash to store as metadata for change detection
        """
        key = f"{PYPI_TO_CONDA}-{RELATIONS_VERSION}/{channel}/{pypi_name}.json"

        # Prepare extra args with metadata if hash provided
        extra_args = {}
        if content_hash:
            extra_args["Metadata"] = {"content-hash": content_hash}

        self._s3_client.upload_fileobj(
            io.BytesIO(data),
            self.bucket_name,
            key,
            ExtraArgs=extra_args if extra_args else None,
        )

    def get_pypi_lookup_file(
        self,
        pypi_name: PyPIName,
        channel: SupportedChannels,
    ) -> Optional[bytes]:
        """
        Download a single PyPI -> Conda lookup file.

        Returns:
            The JSON data as bytes, or None if not found
        """
        key = f"{PYPI_TO_CONDA}-{RELATIONS_VERSION}/{channel}/{pypi_name}.json"

        try:
            response = self._s3_client.get_object(
                Bucket=self.bucket_name,
                Key=key,
            )
            return response["Body"].read()
        except self._s3_client.exceptions.NoSuchKey:
            return None

    def list_pypi_lookup_files(
        self,
        channel: SupportedChannels,
    ) -> set[PyPIName]:
        """
        List all PyPI lookup filenames for a channel (without .json suffix).

        Used to detect stale lookup files that should be deleted.
        """
        prefix = f"{PYPI_TO_CONDA}-{RELATIONS_VERSION}/{channel}/"
        lookup_names: set[PyPIName] = set()

        try:
            paginator = self._s3_client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket_name, Prefix=prefix):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    file_name = key[len(prefix) :]
                    if file_name.endswith(".json"):
                        file_name = file_name[:-5]
                    lookup_names.add(file_name)
        except boto3.exceptions.Boto3Error as exc:
            logging.error(f"Failed to list PyPI lookup files for {channel}: {exc}")

        return lookup_names

    def get_pypi_lookup_file_hash(
        self,
        pypi_name: PyPIName,
        channel: SupportedChannels,
    ) -> Optional[str]:
        """
        Get the content hash of a PyPI lookup file using HEAD request (no download).

        This is much faster than downloading the file to compute the hash.

        Returns:
            The SHA256 hash stored in metadata, or None if file doesn't exist or has no metadata
        """
        key = f"{PYPI_TO_CONDA}-{RELATIONS_VERSION}/{channel}/{pypi_name}.json"

        try:
            response = self._s3_client.head_object(
                Bucket=self.bucket_name,
                Key=key,
            )
            # S3 metadata keys are lowercase in the response
            metadata = response.get("Metadata", {})
            return metadata.get("content-hash")
        except self._s3_client.exceptions.NoSuchKey:
            return None
        except ClientError as e:
            # Handle 404 errors from S3-compatible services that may not use NoSuchKey
            error_code = e.response.get("Error", {}).get("Code", "")
            if error_code in ("404", "NoSuchKey", "NotFound"):
                return None
            # Re-raise unexpected errors
            raise

    def delete_pypi_lookup_file(
        self,
        pypi_name: PyPIName,
        channel: SupportedChannels,
    ) -> None:
        """
        Delete a PyPI lookup file from S3.
        """
        key = f"{PYPI_TO_CONDA}-{RELATIONS_VERSION}/{channel}/{pypi_name}.json"
        self._s3_client.delete_object(Bucket=self.bucket_name, Key=key)

    def pypi_lookup_exists(
        self,
        pypi_name: PyPIName,
        channel: SupportedChannels,
    ) -> bool:
        """
        Check if a PyPI lookup file exists in S3.

        Returns:
            True if the file exists, False otherwise
        """
        key = f"{PYPI_TO_CONDA}-{RELATIONS_VERSION}/{channel}/{pypi_name}.json"

        try:
            self._s3_client.head_object(
                Bucket=self.bucket_name,
                Key=key,
            )
            return True
        except self._s3_client.exceptions.NoSuchKey:
            return False
        except ClientError as e:
            # Handle 404 errors from S3-compatible services that may not use NoSuchKey
            error_code = e.response.get("Error", {}).get("Code", "")
            if error_code in ("404", "NoSuchKey", "NotFound"):
                return False
            # Log unexpected errors but return False to be safe
            logging.warning(f"Unexpected error checking PyPI lookup existence: {e}")
            return False

    # ===== Legacy compressed mapping uploads =====

    def upload_legacy_compressed_mapping(self, data: bytes) -> None:
        """
        Upload the top-level legacy compressed mapping consumed by pixi.

        Key: compressed-v0/compressed_mapping.json
        """
        key = f"{LEGACY_COMPRESSED_PREFIX}/{LEGACY_COMPRESSED_FILE}"
        self._s3_client.upload_fileobj(
            io.BytesIO(data),
            self.bucket_name,
            key,
            ExtraArgs={
                "CacheControl": LEGACY_COMPRESSED_CACHE_CONTROL,
                "ContentType": LEGACY_COMPRESSED_CONTENT_TYPE,
            },
        )

    def upload_channel_compressed_mapping(
        self,
        data: bytes,
        channel: SupportedChannels,
    ) -> None:
        """
        Upload the per-channel legacy compressed mapping.

        Key: compressed-v0/{channel}/compressed_mapping.json
        """
        key = f"{LEGACY_COMPRESSED_PREFIX}/{channel}/{LEGACY_COMPRESSED_FILE}"
        self._s3_client.upload_fileobj(
            io.BytesIO(data),
            self.bucket_name,
            key,
            ExtraArgs={
                "CacheControl": LEGACY_COMPRESSED_CACHE_CONTROL,
                "ContentType": LEGACY_COMPRESSED_CONTENT_TYPE,
            },
        )

    def upload_status(
        self,
        status: dict[str, Any],
        channel: SupportedChannels,
    ) -> None:
        """
        Upload the "last generation" status file for a channel.

        Key: status-v1/{channel}/last_generation.json
        """
        key = f"{STATUS_PREFIX}/{channel}/{STATUS_FILE}"
        self._s3_client.upload_fileobj(
            io.BytesIO(json.dumps(status, indent=2).encode("utf-8")),
            self.bucket_name,
            key,
            ExtraArgs={
                "CacheControl": STATUS_CACHE_CONTROL,
                "ContentType": "application/json",
            },
        )

    def get_status(self, channel: SupportedChannels) -> Optional[dict[str, Any]]:
        """
        Download the "last generation" status file, or None if it doesn't exist yet.
        """
        key = f"{STATUS_PREFIX}/{channel}/{STATUS_FILE}"
        try:
            response = self._s3_client.get_object(Bucket=self.bucket_name, Key=key)
        except self._s3_client.exceptions.NoSuchKey:
            return None
        return json.loads(response["Body"].read().decode("utf-8"))

    def get_relations_table(
        self,
        channel: SupportedChannels,
    ) -> Optional[bytes]:
        """
        Download the master relations table.

        Returns:
            The compressed JSONL data, or None if not found
        """
        key = f"relations-{RELATIONS_VERSION}/{channel}/{RELATIONS_TABLE_FILE}"

        try:
            response = self._s3_client.get_object(
                Bucket=self.bucket_name,
                Key=key,
            )
            return response["Body"].read()
        except self._s3_client.exceptions.NoSuchKey:
            logging.warning(f"Relations table not found: {key}")
            return None


s3_client = S3()
