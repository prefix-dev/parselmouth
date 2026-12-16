"""
Upload the hash objects that are in a channel index but missing in the bucket.
"""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from parselmouth.internals.channels import SupportedChannels
from parselmouth.internals.s3 import S3, s3_client

# Matches `max_pool_connections` of the S3 client
MAX_WORKERS = 50
# How many of the missing filenames to log
SAMPLE_SIZE = 10


def main(
    channel: SupportedChannels = SupportedChannels.CONDA_FORGE,
    dry_run: bool = True,
    s3: Optional[S3] = None,
) -> int:
    """
    Upload the missing hash objects of `channel` and return how many there were.

    Existing objects and the index are never changed.
    """
    s3 = s3 or s3_client

    # Read the index before listing the objects: the updater uploads objects
    # first, so everything in this index should already have one.
    index = s3.get_channel_index(channel=channel)
    assert index, f"No index found for channel {channel}"

    existing = s3.list_mapping_hashes()
    missing = {sha: entry for sha, entry in index.root.items() if sha not in existing}

    logging.warning(
        f"{len(missing)} of {len(index.root)} records on {channel} have no hash object"
    )
    if missing:
        sample = sorted(entry.package_name for entry in missing.values())[:SAMPLE_SIZE]
        logging.warning(f"For example: {', '.join(sample)}")

    if dry_run:
        logging.warning("Dry-run: not uploading anything")
        return len(missing)

    failed = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {
            executor.submit(s3.upload_mapping, entry, sha): sha
            for sha, entry in missing.items()
        }
        for done, future in enumerate(as_completed(futures), start=1):
            if error := future.exception():
                failed += 1
                logging.error(f"Could not upload {futures[future]}: {error}")
            if done % 1000 == 0:
                logging.warning(f"Done {done} from {len(missing)}")

    if failed:
        raise RuntimeError(f"{failed} of {len(missing)} uploads failed")

    logging.warning(f"Uploaded {len(missing)} hash objects on {channel}")
    return len(missing)
