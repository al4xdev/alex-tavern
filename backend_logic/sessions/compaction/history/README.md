# Input-granularity history operations

These pure children do not implement a compaction/restore operation or own locks/resources.

- partition.run validates the input timeline and a positive keep_recent window. It returns NotNeeded or detached evicted InputRecords plus a kept InputHistory with compacted_through=cutoff-1. Empty-text inputs count as inputs. Adaptive retention, token estimation, progress/status choice and summarization belong to the missing parent, not this partition.
- restore.run admits the immutable checkpoint through checkpoint/admit, partitions current inputs at its max_turn_number, checks the complete current prefix and summary hashes, then stitches original inputs before all later inputs. It restores the previous compacted boundary and clears ONLY the restored checkpoint's automatic binding (source runner3705–3710), including a later empty-text input. Record counts remain text counts for source API/hooks; preserved_through_turn follows input identity.
- checkpoint/admit performs real metadata/range and before-history/summary checksum comparisons. History hashes use the real state/history_encode canonical wire bytes. Both before/current checksum comparisons execute for real.

Source references: runner3388–3434 retention, compaction.py78–123 immutable admission, runner3648–3713 restoration. InputHistory/Watcher/schema33/3 changes and conflicts are declared in docs/design/session-schema.md. Manual restoration keeps source conflict semantics: undo or editing of a retained prefix may fail its after-history hash; do not resurrect missing inputs or weaken that guard to make a fixture pass.

The restore parent is `compaction/restore` (lock, load, top checkpoint read and decoded, this child, `restore/plugin_delta` inversion, per-plugin conflict resolver port, stack pop, one revision advance, state-only publication, restore log, after-commit with a fresh reload). History/summary success alone authorizes none of those effects. Likewise the compaction parent needs privacy-safe public history for the Historian: canonical input anchors are never a summarizer/model payload.
