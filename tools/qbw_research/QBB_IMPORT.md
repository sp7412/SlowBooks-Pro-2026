# QBB company stream import

This offline tool extracts the company payload from a restricted backup
profile. It cannot restore a company, validate all database pages, recover
an interrupted transaction, import attachments or reconstruct missing streams.
Use trusted disposable synthetic inputs in a private directory outside Git.
An extracted company can contain sensitive accounting records. Do not send
the payload to the web application or commit it.

## Usage

Run from `tools/qbw_research` with Python 3.12. The first two commands need
only the standard library. The last two need the [SA17 setup](SA17.md).

```sh
umask 077
lab=$(mktemp -d)
python qbb_import.py "$BACKUP"
python qbb_import.py "$BACKUP" --extract "$lab/new.qbw"
python qbb_import.py "$BACKUP" --sa17
SLOWBOOKS_QBW_PREVIEW=1 python migration_stage.py sa17 "$BACKUP" "$lab/new.stage"
```

Default inspection discards the private copy. Extraction requires a new
destination on a local filesystem with hard links. The source is snapshotted
and the output bytes are rechecked before publication. A successful extraction
only establishes the wrapper, decompression and minimum QBW geometry checks.
Use `--sa17` separately to require a reconciled projection. Inspect both the
exit status and the report. [Migration](MIGRATION_STAGE.md) reads the
temporary company directly and leaves no persistent extracted QBW.

## Scope and evidence

- **Vendor documented container.** The Microsoft
  [MS-CFB specification](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cfb/53989ce4-7b05-4f8d-829b-d08d6148375b)
  describes compound storage, directory entries, FAT, miniFAT and DIFAT.
  The importer accepts v3 with 512-byte sectors and v4 with 4096-byte sectors.
  These sizes describe the wrapper, independent of the inner 4096-byte pages.
- **Community observation.** [OpenQBW section 1.1](https://github.com/Sigilweaver/OpenQBW/blob/main/SPECIFICATION.md#11-zlib-qbw-backup-wrapper)
  describes two backups. The root `Compression_Header` begins with
  `Compression_Format=Deflate_ZLIB;`. The root `file_COMPANY_FILE` is a
  zlib stream. The bytes after the compression prefix are uninterpreted.
  The inner file must be page-aligned with little-endian format 3 at offset
  16 and magic 0xDA7ABA5E at offset 20. Other compression methods, portable
  copies and password-protected wrappers are outside this profile.
- **Implementation limits.** Input and output are each limited to 64 MiB.
  Directory, miniFAT and compression header limits are 1 MiB, 4 MiB and
  64 KiB respectively. The directory walk rejects cycles, ambiguous names,
  nested target streams, cross-linked sectors, unknown allocations and
  inconsistent lengths. An incomplete, concatenated or trailing zlib stream
  fails. Some valid variants may be refused. No path from the archive is
  used on disk. Other streams are counted and omitted.
- **Reproduced on synthetic data.** Run the commands below after the SA17
  fixture setup. The lab builds both wrapper geometries in memory. The
  [olefile](https://github.com/decalage2/olefile) parser independently locates
  the same bytes. The test checks exact extraction, seven account balances,
  all ten posting amounts, two open-document states, both payment links and
  staging rollback. Three unsuitable fixtures must leave no stage. No Intuit
  backup or engine was used. A successful result cannot establish native
  restore compatibility.

```sh
"$py" -m pip install --only-binary=:all: olefile==0.47
(cd "$R" && "$py" -m unittest -v test_qbb_import)
SLOWBOOKS_QBW_PREVIEW=1 "$py" "$R/qbb_lab.py" "$lab/fixtures"
```
