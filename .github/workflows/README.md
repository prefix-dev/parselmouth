# Workflows parselmouth

We've split up the workflows as there is a limit in how many jobs a single workflow is allowed to spawn.
Conda-forge is able to fill up the limit on it's own.

This could be improved by templating the workflows, we're open to PR's that improve this.

## Re-extracting records

The updaters skip packages that are already in the index. After fixing a bug in the mapping extraction,
run `delete_records.yml` to remove the wrong records; the next updater run adds them again.

1. Run it with `dry_run` (the default) and check the counts in the log.
2. Disable the scheduled updater of the channel, e.g. `gh workflow disable updater_conda_forge.yml`.
   A real run waits for a running updater, but GitHub keeps only one waiting run per concurrency group,
   so the next scheduled updater would cancel it.
3. Run it again with `dry_run` disabled.
4. Enable the updater again, e.g. `gh workflow enable updater_conda_forge.yml`.

The deleted hashes return a 404 until the updater has processed them.

## Uploading missing records

If a package is in the channel index but its hash returns a 404, the updaters do not repair it, because they
skip packages that are already in the index. `upload_missing_records.yml` uploads such records from the index.
It never changes existing records or the index, so the updaters can stay enabled. Do not run it at the same
time as `delete_records.yml`.
