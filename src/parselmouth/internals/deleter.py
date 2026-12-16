"""
One-shot invalidation of mapping records.
"""

import asyncio
import logging
import re
from typing import Optional

from parselmouth.internals.channels import SupportedChannels
from parselmouth.internals.conda_forge import get_all_packages_by_subdir
from parselmouth.internals.remover import remove_from_s3
from parselmouth.internals.s3 import IndexMapping, s3_client
from parselmouth.internals.subdirs import DEFAULT_SUBDIRS

# How many of the selected filenames to log per subdir
SAMPLE_SIZE = 5


def select_records(
    packages: dict[str, dict],
    index: IndexMapping,
    names: Optional[set[str]] = None,
    only_null: bool = False,
    match: Optional[re.Pattern[str]] = None,
) -> dict[str, str]:
    """
    Select the indexed records that satisfy all of the given filters.

    `packages` are the repodata records keyed by filename. `match` is searched
    in the filename and in each entry of `depends`.

    Returns a mapping of sha256 -> filename.
    """
    selected: dict[str, str] = {}
    for filename, package in packages.items():
        sha256 = package.get("sha256")
        entry = index.root.get(sha256) if sha256 else None
        if not sha256 or entry is None:
            continue
        if names and package.get("name") not in names:
            continue
        if only_null and entry.pypi_normalized_names is not None:
            continue
        if match and not any(
            match.search(text) for text in (filename, *package.get("depends", []))
        ):
            continue
        selected[sha256] = filename
    return selected


def delete_main(
    names: Optional[list[str]] = None,
    channel: SupportedChannels = SupportedChannels.CONDA_FORGE,
    subdirs: Optional[list[str]] = None,
    dry_run: bool = True,
    only_null: bool = False,
    match: Optional[str] = None,
) -> None:
    """
    Delete the mapping records that satisfy all of the given filters from R2
    and drop them from the channel index, so the next updater run re-extracts
    them.
    """
    if not names and not match:
        raise ValueError("Refusing to select every record: pass names or match")

    target_names = set(names or [])
    pattern = re.compile(match) if match else None
    target_subdirs = subdirs if subdirs else DEFAULT_SUBDIRS

    existing_mapping_data = s3_client.get_channel_index(channel=channel)
    assert existing_mapping_data, f"No index found for channel {channel}"

    to_remove: dict[str, str] = {}

    for subdir in target_subdirs:
        try:
            repodatas = get_all_packages_by_subdir(subdir, channel)
        except Exception as e:
            logging.warning(f"Could not fetch repodata for {subdir} on {channel}: {e}")
            continue

        selected: dict[str, str] = {}
        for packages in repodatas.values():
            selected.update(
                select_records(
                    packages, existing_mapping_data, target_names, only_null, pattern
                )
            )
        if selected:
            sample = ", ".join(sorted(selected.values())[:SAMPLE_SIZE])
            logging.warning(f"{subdir}: {len(selected)} records, e.g. {sample}")
        to_remove.update(selected)

    logging.warning(
        f"Found {len(to_remove)} mapping records to delete for "
        f"names={sorted(target_names)} only_null={only_null} match={match!r} "
        f"on channel {channel}"
    )

    if dry_run:
        logging.warning("Dry-run: not deleting anything")
        return

    if not to_remove:
        return

    asyncio.run(remove_from_s3(list(to_remove)))

    # Fetching repodata and deleting takes minutes. Start from the current index
    # so that records added by an updater run in the meantime are kept.
    current_mapping_data = s3_client.get_channel_index(channel=channel)
    assert current_mapping_data, f"No index found for channel {channel}"
    for sha in to_remove:
        current_mapping_data.root.pop(sha, None)
    s3_client.upload_index(current_mapping_data, channel=channel)

    logging.warning(
        f"Deleted {len(to_remove)} records on {channel}; "
        "next updater run will re-extract them."
    )
