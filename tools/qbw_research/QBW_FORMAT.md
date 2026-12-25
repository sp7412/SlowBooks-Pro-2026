# QBW file format research and bidirectional export (revision 0.5)

**Status: experimental, observed SQL Anywhere 11-era structures. Not a vendor specification.** This document describes the algorithms in the contributed research decoder and the qbsynth v1 writer. No private company file, records, credentials, or calibration material are included. Synthetic compatibility is not evidence of native QuickBooks Desktop compatibility. No production import or export should be enabled based solely on this document.

## Revision 0.5 evidence

- **Reproduced on generated SA17 input.** The [catalog walk](SA17_CATALOG.md) accounted for all 101 source table definitions, 1,852 columns and 3,233 rows. Of 30 tables omitted by OpenQBW, eight contained 44 rows. The two 2xf APIs share code. Their results cannot resolve every difference in the separate reader.
- **Observed in this synthetic accounting profile.** [Staging](MIGRATION_STAGE.md) preserves the actual reciprocal source links separately from the normalized control lines. A source target may be a document detail posting. No rule for other engine builds is implied.
- **Synthetic wrapper test.** [QBB bundles](QBB_IMPORT.md) preserve logical streams including nested and empty entries. No additional compression method, Desktop restore or engine write has been verified.

## Revision 0.4 scope additions

| Profile | Evidence | Limits |
| --- | --- | --- |
| SA17 format 3.201.12 | [Synthetic reproduction](SA17.md) on 79 pages using the 2xf public generator and reader. The independent ledger check matched 10 postings and two applications. | The second reader listed 71 of 101 table names and issued warnings. The observed format words alone cannot select an engine build. No engine or Desktop verification. |
| QBB compound storage | [Vendor container specification and community wrapper observations](QBB_IMPORT.md). Synthetic v3 and v4 containers yielded the same 323,584 company bytes under two compound readers. | Auxiliary streams, wrapper version semantics, recovery and restoration remain outside the tested profile. |
| Desktop SDK | [Documented qbXML and simulated request/response tests](SDK_EXPORT.md). | An application-controlled write into an existing disposable copy cannot validate source-free generation. |

The page-count word at offset 0x1C in the generated SA11 profile is not a universal invariant. [OpenQBW section 3](https://github.com/Sigilweaver/OpenQBW/blob/main/SPECIFICATION.md) records a hint for its corpus. The SA17 adapter compares the reader's page geometry with the snapshot length and checks accounting evidence separately.

```text
QBB wrapper --> company stream --> private QBW snapshot
                                             |
                     SA17 reader + register and ledger checks
                                             |
                          private stage --> review --> discard
```

## Revision 0.3 evidence map

The following scope applies to all sections below, including historical notes. A generated invariant describes this implementation only. Where a field is inferred from a sample, its native meaning remains provisional. The current [writer specification](NATIVE_COMPANY_WRITER.md) supersedes earlier generator defaults.

| Evidence category | Scope and limits |
| --- | --- |
| Vendor documented | SQL Anywhere 11.0.1 utility options, critical-page checksums, privileges and log/checkpoint behavior. See [vendor references](QUICKBOOKS_VALIDATION.md#what-the-engine-must-supply). Utility documentation does not specify binary field offsets. |
| Directly observed | Historical research records the 4096-byte geometry, 512-byte sectors, signatures, row directories, stashed bytes, forwarding slots and observed page kinds. No new genuine file was read in this revision. |
| Independently reproduced | The public row walker agrees on generated logical data pages, typed values and long chains using supplied schemas. Separate parsers check generated ordinary and extension ownership, index routing, ordering and references. These parsers share research assumptions. Prior physical round trips are recorded separately. |
| Verified through engine behavior | None for freshly written candidates. Neither the database server nor Desktop has accepted one in this lab. |
| Provisional hypothesis | Page-zero interpretations, special maps, allocation planes beyond observed free-space patterns, field widths, flag meanings, separator rules, counts and collation weights outside the generated profile. The generated foreign-key catalog and descending convention require vendor trials. |
| Unknown | Native bootstrap linkage, marker 21 meaning, remaining page classes, integrity and recovery metadata, complete required catalogs, native long keys, additional builds, authentication state and QuickBooks application invariants. Do not synthesize credentials or infer support from a matching fingerprint. |

```text
SQLite rows + explicit schema
   |-- ordinary slots --> long descriptors --> extension slots
   |-- index root --> separator children --> leaf references --> ordinary slots
   |-- catalog rows <--> page sets and counts (repeat until stable)
   +-- regional maps + reserved free pages
                 |
        logical checks --> physical encoding --> private image
                                                  |
                    independent discovery <-------+
                     |-- ownership + index audit
                     +-- SQLite multiset comparison --> exclusive publication
```

For example, two identical records occupy two different physical slots. An index may share their key prefix, but both row references must resolve. Losing one copy fails comparison even if the distinct values agree. For a nullable composite foreign key, the generated simple-match rule exempts a tuple containing NULL. An entirely non-null tuple must appear in the referenced unique key. These are tested writer rules. They do not establish native optimizer or recovery behavior.

## Evidence levels

- **Implemented:** present in decoder/writer code; may still be incomplete or incorrect for another native version.
- **Synthetic verified:** generated fixtures survive row/page decoding and accounting checks, including a 3,400-page fixture with 298,190 rows; baseline and optimized native decoder exports have identical SQLite dump hashes.
- **Native hypothesis:** an interpretation of existing research, not a universal statement about QBW. Genuine source-file completeness and independently opened exports remain unverified.
- **Unknown:** never fill in unknown bytes or silently infer a field. Preserve source and provenance and reject unsupported versions.

### Layout and fingerprint

All offsets here are zero-based. Integers are little-endian unless explicitly stated. Page size is 4,096 bytes (0x1000), page number is the physical zero-based page index, sectors are 512 bytes; page 0 is special. The identification string observed at offset 0x2C4 is `Sybase Inc., Copyright (c)20`. This is a heuristic, not evidence of product edition, credentials, encryption, or supported version. Native page 0 and version metadata are not fully understood. qbsynth v1 adds its own JSON at 0x400 (1024-byte NUL-padded area): format `qbsynth-qbw`, version 1, key_seed, pages, note, optionally body_sha256. The digest covers pages 1 onward, detects corruption, and is not an authentication mechanism. A synthetic file is deliberately recognizable as synthetic.

| Physical region | Bytes | Meaning in research |
|---|---:|---|
| 0x000–0xDFF | 3584 | Sectors 0–6, fill transform and rotation |
| 0xE00–0xFEF | 496 | Sector 7 transformed body |
| 0xFF0–0xFFF | 16 | Stored trailer; byte at 0xFF2 masked with 0xBF gives observed type |
| type 5, 7 | | Row candidates |
| type 1 | | Index candidates; not all variants decoded |

Different physical pages may represent other structures, free space, allocation, or historical/deleted data. A row scan is not a complete database-engine implementation.

## Physical-to-logical decode

Source: `decoder/fill11.py`, `rowpage11.py`, `sector7.py`, `page11.py`. For page p and sector s, stored body byte i is modeled as (plain[i] + K + p + s + i*T[(p+s+1)//2]) mod 256. The table T and base K are learned from fitting repeated zero/fill patterns and anchors. Odd index inverses help vote for steps; suspect anchors can be repaired using candidate row header geometry. Trailer bytes are not transformed. This is research into byte encoding, not a claim of encryption or authentication.

For sectors 0–6, locate the little-endian page number in the circular sector 0; use a unique candidate or the expected logical header marker at +16 when ambiguous. With q=0 for odd p and q=1 for even p, predicted rotation = (r0 - 2*floor((s+q)/2)) mod 512. The learned boundary allows a +256 correction below cut (typically 41 or 42); boundary alternatives are tested. Left rotate the sector by its recovered rotation. Sector 7 rotation is derived from sector 6 (odd page: same; even: minus 2 mod 512, with boundary correction).

Sector 7 has another model: for the 496-byte body, each correction is (residual[i] - d*C[r7][i]) mod 256, with d odd in 1..255 and learned C vector values 0..16. Append the unmodified physical trailer and left-rotate by r7. If t=(496-r7) mod 512 and t<=480, reorder as rotated[:t] + rotated[496:512] + rotated[t+16:496]. Learn C from pure sectors with a unique admissible d, then vote and refine vectors from candidates. The decoder scores structurally chained rows and plausible text/zero bytes, and can use sufficiently confident nearby d hints to disambiguate. This is heuristic: preserve counts and uncertainty. The performance change replaces per-byte Python arithmetic with exact independent integer lanes and byte admissibility tables; it preserves candidate scores and tie selection. Native C vectors are not bundled in the contributed archive; missing calibration must fail, not silently invent bytes.

qbsynth has a known deterministic seed-derived synthetic C table and rotations, not a native calibration. Its writer validates the encoded page against the synthetic reader and retries ambiguous rotations. Do not conflate the synthetic key seed with a user's QuickBooks password, encryption key, or real authentication.

## Logical row pages

Source: `page11.py`, `schema11.py`, `qbsynth/qbw/container.py`.

| Offset | Size | Meaning |
|---|---:|---|
| 0 | 4 | Page number |
| 4 | 2 | Unknown |
| 6–15 | 10 | Header bytes stashed at 4082–4091, reconstructed by parser |
| 16 | 1 | Logical type: 0x04 row, 0x05 index |
| 17 | 1 | Kind (not universally interpreted) |
| 18–19 | 2 | Header bytes stashed at 4080–4081 |
| 20 | 2 | Low slot field |
| 22 | 2 | Slot count |
| 24 | 4 | Owner/table ID |
| 28 onward | 2 each | Slot offsets relative to 28; zero means absent |

The row parser restores the stashed bytes, checks page type and bounds, and accepts a row only when its length ends at the next live slot or the expected row area boundary (4092; conservative limit 0xE00 if sector 7 not recovered). A normal row starts with u16 total length, u8 flags; flag 0x40 may introduce an additional header byte. Null bitmap uses high bit first and only nullable columns; a set bit means value present. Present values follow column ID order. The research walker may try dropping up to sixteen trailing columns for historic layouts; padding to nine bytes must be zero. That fallback is a decoding heuristic, not proof that a row is complete.

A nine-byte row with flags&4 is a forwarding stub (target u32 page at +3, u16 slot at +7); it is not a business record. Long-value chunks are separately identified. qbsynth emits simple rows, all generated columns nullable, no forwarding records, no native allocation/tree structures.

## Catalog

Source: `catalog11.py`, `schema11.py`, `systable_tag.py`. Observed catalog owners 1 and 2 correspond to ISYSTAB and ISYSTABCOL. After stripping supported extra row header, table ID at +4, name length at +54, name at +55. Column row fields: +4 table ID (u32), +8 column ID (u32), +12 domain (u16), +14 marker 1, +15 Y/N nullable, +16 width (u32), +20 scale (u16), +22 object ID (u64), +30 max identity (u64), +38 name length, +39 name. Decoder resolves competing column definitions by frequency, then highest object ID. This resolution is not authoritative across versions.

A separate SYSTABLE tag scan searches raw and logical data: tag prefix 05 00 00 00, +4 ID, +8 zeros, +12 timestamp, +16 zeros, +20 name length, +21 name; observed table ID/row count/page count at relative -30/-24/-12. Newest stamp per name, decoded logical evidence preferred to raw. Catalog counts can be stale or missing; report disagreement and investigate, never treat an estimated row count as a proof of completeness. qbsynth tables start at owner 100 and use generated catalog rows.

## Value and row encoding

| Domain | Native decoder interpretation | Synthetic writer v1 |
|---|---|---|
| 1,2,20 | Signed LE 16/32/64-bit | 2 only |
| 22,19,21,23,24 | Unsigned LE 16/8/32/64/8-bit | 19 only |
| 4,5 | IEEE float32/float64 | No |
| 3,27 | Decimal base-100 variable length | 3, exact cents only |
| 6 | u32 minutes since 1600-02-29 | Date only |
| 13,14 | u32 minutes + u32 microseconds | 13, whole seconds only |
| 7–12,28 | Variable-width character/binary domains, long refs | 7, inline CP1252 only |

NUMERIC: byte k = digit count; control sign bit 0x80 and exponent (ctrl&0x7F)-64; k least-significant-first base-100 digits, each 0..99. Value = signed coefficient times 100 to exponent. Synthetic zero is 00 81. No float conversion, rounding, empty-string-to-zero, or sub-cent loss is allowed for verified export. Native decoder exports decimals as strings. Text uses Windows-1252, preserving the five undefined byte positions as Latin-1 code points. For width<=255 text uses one-byte length; width>255 can use short length or FF followed by big-endian u16 length. Out-of-row forms have bit 0x80, inline prefix length low seven bits, then a descriptor: flags, u32 total, u32 first page, u16 unknown, u16 slot. Flag 0x40 indicates compression with u32 uncompressed size; observed compressed payload has a 14-byte header then zlib data. Chunk row starts u16 len/u8 flags; flag 4 introduces a next-page u32 with continuation slot 0. Long chains are bounded, incomplete data marked. A compressed byte blob retained on decompression failure is not verified logical content. Synthetic writer does not create external chunks or arbitrary binary. Unknown fields, unsupported types, sub-cent or fractional-second values need explicit design rather than lossy export.

## Indexes and native writer gaps

Source: `writer/idx_pages.py`, `idx_keys.py`, `idx4_rebuild.py`. Observed type-1 page logical +16=5, +17 kind, +20 used bytes from 48, +22 count (internal; leaf interpretation unclear), +24 owner, +28 index number, +32..47 metadata. Entries use flags byte, prefix length, suffix length, suffix, and for internal entries a u32 LE child page. Keys are prefix compressed. Observed leaf row reference: 0x60 followed by u32 BE page and u16 BE slot*2 (low-bit meaning unresolved). Candidate value encoding: 0x40 null/0x60 present, signed BE with sign-bit flipped, unsigned BE, date BE minutes, text collation weights terminated by NUL. Numeric/float keys, timestamp, collation variants, duplicate runs, separator rules, flags including 0x20, sentinel E0, fence 0x80, and internal maxima require further evidence. Research index assembly is not a general-purpose native writer. Page allocation/free-space maps, roots, catalog links, history/deletion semantics, header/version requirements and engine-specific integrity fields remain unresolved.

## End-to-end validation and export contract

1. Decode a copy of the native source read-only; record version evidence, catalog, row counts, failed rows, incomplete chunks, skipped structures. No private file or its data goes into the repository.
2. Use the decoded snapshot, not a statistical profile, as the generator's input. A profile can create a similar company but cannot reproduce exact transactions, IDs or values. Preserve all supported tables, column names/order, nulls, duplicates, full values and relationships. Unsupported types/precision and catalog mismatch must reject rather than silently drop or coerce. Recreated export report is separate from data; preserve original report as provenance locally.
3. Write a clearly labeled qbsynth v1 container, never overwrite the source, decode it with the reader, and compare every supported row/column, count and exact normalized value. Only exact cents and midnight date representation can normalize; no silent rounding or null substitution. This gate is **decoded semantic equivalence**, not binary identity or completeness of native decoding.
4. Independently reconcile original and rebuilt ledgers: chart of accounts, journals, transaction lines, AR/AP links and balances, customer/vendor histories, bank and inventory data where mapped. Compare missing tables, failed rows, orphan links, balance and totals. Use native QuickBooks reports as an independent oracle where available. Avoid exporting private identifiers and values in logs or PRs.
5. For SlowBooks Pro, implement explicit accounting-domain mapping from a transactional export snapshot, with versioned target capabilities, provenance, preview and unsupported-data report, no destructive writes, isolated staging, output integrity and audit log. Expose separate export labels for the synthetic research container and true native QBW. Production export should require appropriate authorization and no silent drops. A complete native writer must generate compatible page 0, indexes, catalogs, allocation and integrity structures; then a supported QuickBooks Desktop version must open the file and run Verify Data and reconcile the same reports. Re-save and re-import independently. Until that test passes, native export remains research-only; do not present a synthetic .qbw as QuickBooks-ready.

## Regression evidence and remaining blockers

The contributed fixtures allow tests of generation, page transforms, rows, catalogs, accounting, malformed input, and data-preserving optimization. The 13.9 MB large fixture had identical baseline/optimized SQL dumps and no undecoded rows or incomplete long values. A separate synthetic calibration fixture tested the learning algorithm; it is not a genuine company file. Subsequent authorized private file trials recovered additional native rows with a separately sourced calibration candidate, but still reported incomplete records/long values and catalog discrepancies. A lossless decoded-snapshot envelope round-trip preserved the extracted values, not the original native file. See [NATIVE_WRITER_STATUS.md](NATIVE_WRITER_STATUS.md) for the code, independent public research, and exact distinction between those outcomes. Exact native compatibility and true native export are not established.

All native validation should use temporary private copies, remove the copy and derived outputs after validation when requested, and retain only aggregate status; never commit real books or derived financial data.


## SA11 integrity and index-root follow-up

- Width-255 text values can use FF followed by a big-endian u16 byte count even when shorter than 255 bytes. Three once-rejected system rows fit this encoding. Ordinary representation takes precedence; the alternative is tested only after failure with the complete schema and exact row length.
- A minimum-size nine-byte physical row may have one unused nonzero byte after a complete eight-byte typed payload. Relaxation is limited to this exact size/full schema; other nonzero trailing bytes remain rejected.
- Compressed out-of-row values require a complete zlib stream, checksum and exact declared uncompressed length (bounded to 64 MiB). A failed stream remains incomplete. For a single chunk, alternate learned sector-7 multipliers may be tested; only a unique checksum-confirmed payload, trusted row length and no continuation flag are accepted. The logical page and other rows are unchanged. Chunk traversal checks bounds and cycles. General multi-page correction is unresolved.
- **Native root evidence:** after stripping the optional extra row byte, corroborated owner-4 records have +4 u32 table/owner, +8 u32 physical index ID, +12 u32 candidate root page number, little-endian. Count a candidate only when the target is type 1 and its independently unrotated sector-zero header has the referenced page ID, marker 5 at +16, matching owner at +24 and index at +28. In one genuine trial 1,089 distinct owner/index pairs and referenced pages satisfied this test, with no conflicting confirmed pairs. This supports a physical-index catalog interpretation, not full tree reachability or proof that other candidate slots are catalog records. See [SQL Anywhere 11 SYSPHYSIDX](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.0/dbreference_en11/views-s-407d92806.html), documenting physical index root and internal allocation/long-value bitmap fields.
- Native coverage is separate from normal-export row failures. Unnamed owners and missing schemas are not traversed by the normal exporter. The probe counts their pages, owners and trusted slots without exporting values; a trusted slot is not proof of a live data row.
- The vendor documents [block-of-eight table-page allocations and free-page bitmap scans](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.0/dbusage_en11/queryopt-sect2-5356438.html), but not the binary bitmap codec. The research allocator uses fresh contiguous synthetic IDs, explicit catalog lists and index roots and independent owner/coverage validation. Its manifest is not native page-0, the native directory or allocation bitmap. Native bitmaps and root wiring remain open.


## Native bootstrap catalogs and sparse bitmaps — follow-up

The normal export omitted owners whose names or schemas were absent from the ISYSTAB/ISYSTABCOL walks. A read-only audit now associates all 24 such owners in the authorized trial with matching SYS* views in the same file, using existing column definitions where present and narrowly defined bootstrap layouts where omitted. In the audit (separate from accounting export) 15,827 records passed full-schema walks. Five SYSUSER slots and 35 owner-1 slots remain unclassified; no credential values are printed or added to the accounting export.

Corroborated bootstrap layouts (offsets after optional extra byte is removed; not a universal guarantee for other versions):

- Owner 3 is consistent with ISYSIDX: use same-file SYSIDX typed columns except compatibility-only file_id. The table/index/object/physical-index link fields cross-check against other catalog rows. The width-128 index-name field also demonstrably supports FF + big-endian u16 byte length; ordinary short text interpretation still takes precedence, and the fallback must fully consume the row within declared width.
- Owner 4 is consistent with ISYSPHYSIDX: use SYSPHYSIDX typed fields followed by nullable long binary allocation_bitmap and long_value_bitmap. The +4 table ID, +8 physical index ID and +12 root page field are now corroborated for all 1,122 records against matching physical page headers and map membership.
- Owner 5 is consistent with ISYSIDXCOL; all 1,468 typed records link to a logical index. Owner 60 matches SYSOBJECT; all 6,264 independently known column object IDs occur in it. Owner 6 has a missing leading foreign_table_id definition; the same-file SYSFKEY view supplies it and all 528 records then match both referenced logical indexes. Owner 70 matches SYSDBFILE with an appended nullable internal lob_map, corroborated by a valid bitmap. These are documented, independently checked hypotheses, not proof of full system catalog. See [SYSIDXCOL](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/sysixcol345.html), [SYSPHYSIDX](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.0/dbreference_en11/views-s-407d92806.html), and [SYSDBFILE](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/sysdbfile-sys-view.html).

### Sparse bitmap binary format

Observed complete allocation and long-value descriptors resolve to the following little-endian structure:

- Offset 0: u32 bit capacity, not a count of allocated pages. The logical extent is ceil(capacity / 32) words.
- Each subsequent u32 control encodes repeat count in bits 7..31, fill value in bit 6 (0 = clear words, 1 = all-ones words), and following literal-word count in bits 0..5. Consume repeat words then the indicated number of u32 literal masks. Position advances by both counts; bit 0 is the least significant bit in each word. Complete stream ends exactly at the declared word extent, without set bits beyond capacity.
- Zero-capacity all-clear map is four zero bytes. Sparse final clear runs are supported. Strict bounds reject truncation, empty/redundant trailing controls, capacity overruns and excessive set detail. The research encoder emits a deterministic equivalent encoding, not a claim to reproduce native byte choices.
- This is supported by 2,244 physical-index and 350 table allocation/long-value bitmap streams. The 1,122 physical-index allocations match 2,916 independently validated type-1/type-3 marker-5 headers exactly, including all 1,122 roots. Type-3 pages need the same marker-5 check; a row-marker-4 anchor disambiguator is inappropriate. Of 175 complete table map pairs, 170 matched the union of row-page headers. Two mapped page references were unmatched and 38 header pages were unmapped. No conflicting bitmap keys were seen.
- In owner-1 ISYSTAB rows, use same-file SYSTAB columns excluding compatibility file_id and table_type_str, inserting the two nullable long binary maps just after server_type and before pct_free. 381 rows strictly decoded and matched known table names, with 175 non-null map pairs and 206 null pairs. 35 owner-1 slots remained unclassified. Native allocation maps and long-value maps independently establish that page kinds 0x11..0x14 are dedicated long-value pages, not ordinary rows; keep them accessible for chunk resolution, exclude them from typed row export. This removed 202 apparent/false typed rows from the trial. Prior count matches in two affected catalogs were coincidental and are now reported as differences rather than concealed.
- Compressed value alternate header: an additional two header bytes may precede the zlib stream (16 total instead of 14). Descriptor length still counts 14 + stream bytes; accept the 16-byte case only when the complete chain is exactly descriptor length + 2 and strict zlib checksum/EOF/length checks agree. The final formerly incomplete multi-chunk value verified this way.

Historical trial: database-wide allocation and bootstrap metadata remained unresolved at this point. The updated results below supersede those gaps.

## Native SA11 bootstrap and database allocation (2026-12-24; supersedes preceding trial)

**Evidence boundary:** one authorized genuine SA11-era company file, aggregate observations only. No company values, source bytes, keys, credentials, source-identifying checksums, or private calibration are included. Version-specific observations are not universal QBW guarantees.

### Superblock and regional map layout

Page 0 is read without sector unrotation. The observed little-endian fields are format u32 at 0x10 = 3; magic u32 at 0x14 = 0xDA7ABA5E; two u16 version fields at 0x18 = (201,12); physical page count u32 at 0x1c. The verified count equals the actual file size divided by 4096. For this recognized layout, type-9 map pages start at physical page 1 and repeat every 4064 physical pages. Their independently located page-number anchor has marker 2 at logical offset 16. The first 508-byte plane starts at logical offset 20, and each LSB-first bit addresses the map page number plus its zero-based bit index. A set bit means **free**, including stale pages whose old headers and rows are intact. Out-of-file bits, missing map pages, and self-free references are rejected. Recognized but invalid maps fail closed rather than falling back to stale rows.

There are eight adjacent 508-byte planes. The first seven end at offset 3576 and require only unrotation of sectors 0–6. Plane 0 is free allocation. Planes 1–4 are nested page-space categories: all 11,585 live marker-4 row headers agree exactly with membership predicate (kind & 15) < plane number, for plane numbers 1–4. Index categories are not fully interpreted. In the private trial, seven plane set-bit counts were respectively 108, 1094, 1845, 2890, 7728, 0, 1155; no bits were outside the file. Plane 6's 1,155 entries all refer to long-kind-20 row pages; its meaning within that subset and the meaning of plane 5 remain unknown. Plane 7 crosses the sector-7 correction and header stash; each of the four regional pages had exactly one all-zero candidate, which is only an observation, not a general decoder for nonzero eighth planes. Do not assign undocumented bit semantics.

### Bootstrap rows, forwarding, and sparse metadata maps

Physical type 1 normally carries index pages; the rare marker-4 pages with owners 1 and 2 are true bootstrap catalog row pages. Require the independently anchored row marker, owner, plausible slot count, and trusted row chain. They contributed 39 missing names and 69 column definitions, including domain 31 (variable-length binary page-list bitmap). The recovered native ISYSTAB fields are table_id, dbspace_id, count, creator, table_page_count, ext_page_count, commit_action, share_type, object_id, last_modified_at, table_name, table_type, replicate, server_type, tab_page_list, ext_page_list, pct_free, clustered_index_id, encrypted, last_modified_tsn. ISYSPHYSIDX ends with allocation_bitmap and long_value_bitmap, both domain 31. This replaces the view-derived guesses for these schemas. 457 named tables have schema definitions; all 6,340 recovered column object IDs are present in ISYSOBJECT. Security catalogs are decoded only for structural aggregate audit and excluded from the normal export.

An ordinary row can instead contain a nine-byte forwarding stub: u16 length 9, flag 0x04, u32 target page and u16 target slot. Follow same-owner trusted live targets, including extension pages of kinds 0x11–0x14, reject absent or cross-owner targets, cycles, duplicate roots, and chunk conflicts. Do not interpret unreferenced extension chunks as table rows. 178 pointers resolved; 141 accounting records were recovered relative to the previous overbroad extension-page exclusion. The short binary domain also uses a 0x80 zero-prefix 13-byte out-of-row descriptor despite width <=255; attempt only after ordinary decoding fails and validate the declared length and complete chain. Five previously unclassified security catalog records passed structural decoding.

Catalog maps use the earlier sparse run codec, now also observed embedded at logical +24 on special marker-20/21 pages. Two type-8 marker-20 maps exactly cover the 20 owner-1 live pages. The type-5 marker-21 sparse map points to two validated index pages; its engine purpose is unverified. Type-5 marker-11/20 auxiliary pages may be claimed in a table map without marker-4 row headers. Such metadata is identified separately by anchored marker and catalog ownership, not asserted to contain rows. Four regional free maps mark 108 pages, including 48 stale row headers. All 237 complete table-map pairs (474 sparse maps) and all 1,122 physical index-map pairs (2,244 sparse maps) match the reconstructed live ownership sets; 220 other table-map pairs are null. All 2,916 index pages and 1,122 root headers match. Zero free-page claim conflicts. All 14,625 physical pages are accounted for by validated row/index headers, auxiliary claims, free maps/free pages, superblock and other anchored metadata headers. This is physical coverage, not full semantic interpretation of every metadata payload.

### Re-encoding boundary

The source-layout research encoder reconstructs native row bytes from SQLite values using original row flags, null bitmap padding, trailing-column layout, length form, numeric control/exponent, timestamp minute bias, and long descriptors. It preserves the original slot positions and stashed bytes, inverses sector rotation and the calibrated sector-7 correction, then reapplies additive fill. For an unchanged, reconciled snapshot it reproduced all 125,763 accounting rows (18,564,261 row bytes), 4,932 uncompressed long values (19,305,786 payload bytes) and verified 90 compressed values against their original representations. 10,989 row/chunk pages were re-encoded. It published a byte-identical 14,625-page research file only after the exclusive verification gate. A separate native reader run matched all 105 data tables, 125,763 rows and 6,337,830 cells. This is **not** an independent native writer: original index/catalog/metadata layouts, unknown bytes and compressed representations remain source-template material. Adding records or changing amounts is refused because index and database engine invariants have not been independently regenerated. A genuine QuickBooks Desktop open and Verify Data trial remains mandatory.


## Discovery-first profile and source-free research construction (2026-12-24)

Separate *format invariants*, *per-file observations*, and *test oracles*. The reader does not require a generator label or seed. The source-free fixture writer emits the native-shaped format/magic/count at the known offsets and a normal SA11 fingerprint at a variable offset; it deliberately writes **no generator marker or seed in the file header**. Its external manifest records fixture provenance, profile and the exact SHA-256. Header evidence identifies an SA11 **candidate**, not the creating application, authenticity or QuickBooks interoperability. Legacy tagged qbsynth v1 input remains separately recognized. The new fixture's catalog includes artificial schema-described layout fields and is not an actual complete engine catalog.

- **Additive fill:** for adjacent known little-endian page-number bytes at physical indexes (i,j=i+1), solve (T=((R_j-P_j)-(R_i-P_i)) mod 256); (base=(R_i-P_i-iT)mod256); (K=(base-pn)mod256). Independently corroborate all four anchor bytes and supported marker/header geometry (including wrap across the 512-byte boundary). Compare candidates across sampled page anchors and independent pure-fill progressions. Repair shared step slots only with consistent evidence; unresolved ties are errors in the CLI. Keys are not printed.
- **Sector rotations:** sector-zero anchor directly measures r0. Compare both parity phases and both half-sector orientations over observed row lengths on sectors 1–6; enumerate cutoff candidates, retain ties, and apply observed row-chain checks. Never assume the one boundary from the original company is universal. Sector-seven correction C7 remains a distinct observed or supplied local calibration; candidate multiplier and row chains still need validation. The synthetic oracle has no real-company C7.
- **Catalog discovery:** a physical owner must contain the self-describing ISYSTAB/ISYSTABLE name, and the referenced ISYSTABCOL owner must describe both catalog schemas. Reject competing identities. Extract typed count and complete sparse allocation/extension maps with matching ownership; partial maps cannot prove a stale page is free. Resolve same-file object/index roles and corroborate index map candidates against roots and physical headers. Export excludes engine/security catalog values independent of owner ID.
- **Regional free maps:** locate anchored marker-2 map pages and derive region spacing; for a single-region case the established geometry is a prior rather than a measured interval. Search supported payload offsets, base candidates and both bit orders, corroborate claimed-live pages, stale row headers and nested category planes against all live row headers. Competing free sets are refused; multiple models with identical membership are explicitly reported. Seven-plane prefix is available; remaining plane semantics are not assumed. The prior genuine 4064-page region remains evidence for that file, not a universal fixture setting.
- **Source-free construction:** generate new catalog identifiers, physical row placements, sparse bitmap streams, region maps, trailer kinds, long-value chains and typed values from supported schemas. The writer fixture reference validation uses an external profile, while the research decoder determines layout without that profile. It is not a complete SQL Anywhere engine writer. Known row/long-value and regional-map primitives independently re-encode typed values (including exact decimals); unchanged-source native replay independently verifies inverse rotations against original physical bytes. No standalone genuine native index/root/engine bootstrap is asserted.

Marker-free fixture matrix, same 30-table generated SQLite source (11,245 records; 121,536 cells per case):

| Profile | Pages | Region spacing | Offset | Base delta | Bit order | Phase xor | Cutoff | Stale/free excluded |
|---|---:|---:|---:|---:|---|---:|---:|---:|
| 123 | 256 | 64 | 28 | -1 | MSB | 1 | 25 | 71 |
| 456 | 288 | 96 | 44 | 0 | LSB | 0 | 61 | 104 |
| 789 | 256 | 128 | 36 | -1 | LSB | 1 | 86 | 73 |

All three discovered unique free-map models and exact phase/cutoff; table counts, normalized record multisets, SQLite integrity and accounting checks matched. The local C7 oracle was supplied separately (nonzero varied C7 for two profiles, zero C7 for one); no seed, map geometry or rotation profile was supplied to the reader. This is evidence of structural robustness on varied independent research data, not evidence of multiple genuine QuickBooks versions. The previously authorized genuine source was not reopened or restored.

## Fresh physical company images

The [current writer specification](NATIVE_COMPANY_WRITER.md#physical-layout-and-checks) describes page-zero fields, the nine generated catalogs, self-referential allocation, special maps, primary and secondary trees, long chunks and reader validation. Use [the latest test results](NATIVE_WRITER_STATUS.md#independent-image-rebuilds-and-relational-indexes) to distinguish implemented research behavior from unverified engine semantics. The earlier calibration-assisted discovery matrix uses a separate writer.

### Foreign keys and sort direction

See [ISYSFKEY and its linked key columns](NATIVE_COMPANY_WRITER.md#foreign-keys) and [independent rebuild checks](NATIVE_COMPANY_WRITER.md#independent-verification-and-reconstruction). The SQL Anywhere 11 public [SYSFKEY](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/views-s-40792805.html) and [SYSIDXCOL](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/sysixcol345.html) views describe logical fields. The generated descending component convention is tested against SQLite sort order. Vendor byte equivalence remains unverified.
