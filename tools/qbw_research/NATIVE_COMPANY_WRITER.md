# Building and checking a fresh SA11 research image

The writer assembles a new file from a SQLite snapshot and a typed schema. It never uses a source QBW as a template. Its checks establish consistency under the research codecs. SQL Anywhere and QuickBooks Desktop have not been shown to accept these images. Use disposable synthetic data only. Keep generated files, calibration and validation evidence outside Git.

## Reproduce from a clean checkout

Use Python 3.11 or newer, pytest, and separate working copies of the original qbw_synth and qbw_tools source packages. The [README](README.md) describes their patch history. This procedure starts with unpatched copies. Replace the first two paths. Set R from the SlowBooks repository root.

```sh
set -eu
GEN=/absolute/path/to/qbw_synth
TOOLS=/absolute/path/to/qbw_tools
R="$PWD/tools/qbw_research"
for stem in qbsynth-1.1.0 qbsynth-native-discovery-writer; do
  (cd "$GEN" && git apply --check "$R/patches/$stem.patch" && git apply "$R/patches/$stem.patch")
done
for stem in performance integrity compressed-header system-rows bootstrap-allocation discovery; do
  patch="$R/patches/qbw-native-decoder-$stem.patch"
  (cd "$TOOLS" && git apply --check "$patch" && git apply "$patch")
done
export QBW_DECODER_DIR="$TOOLS/decoder"
export PYTHONPATH="$GEN:$QBW_DECODER_DIR:$R"
(cd "$GEN" && python -m pytest -q)
(cd "$TOOLS" && python -m unittest discover -s tests -v)
python -m unittest discover -s "$R" -v
```

For a single full run use the command below after applying the patches. It checks the package roots, isolates the module search path and requires a nonempty passing result with zero skips from each suite. It runs the original generator and decoder suites plus the combined research directory and the integration bridge. A source-only fork checkout lacks the separately supplied packages. The runner reports missing prerequisites before starting any tests. Supply `--without-bridge` in place of `--bridge DIR` only for a partial run.

```sh
python "$R/run_qbw_tests.py" --generator "$GEN" --tools "$TOOLS" --bridge /absolute/path/to/integration
```

```sh
lab=$(mktemp -d)
for size in small large; do
  python "$TOOLS/bench/generate.py" "$lab" "$size"
  python "$R/native_company_writer.py" "$lab/$size.sqlite" "$lab/$size-fresh.qbw" \
    --id-indexes --seed 1 --created-at 2026-01-01T00:00
  python "$TOOLS/decoder/qbw2012.py" "$lab/$size-fresh.qbw" "$lab/$size-read.sqlite" --research-fixture
  python "$R/verify_discovery.py" "$lab/$size.sqlite" "$lab/$size-read.sqlite"
  python "$R/verify_company_indexes.py" "$lab/$size-fresh.qbw"
  python "$R/rebuild_company.py" "$lab/$size-fresh.qbw" "$lab/$size-rebuilt.qbw" \
    --seed 173 --created-at 2026-01-02T00:00
  python "$TOOLS/decoder/qbw2012.py" "$lab/$size-rebuilt.qbw" "$lab/$size-again.sqlite" --research-fixture
  python "$R/verify_discovery.py" "$lab/$size.sqlite" "$lab/$size-again.sqlite"
done
python "$R/verify_discovery_matrix.py" "$lab/small.sqlite"
python "$R/benchmark_company_links.py" "$lab/large.sqlite"
```

The benchmark generator also emits its own older QBW. Only the new files with the `-fresh.qbw` suffix exercise this writer. The optional research flag records provenance in the SQLite report. No calibration file is supplied. The older matrix exercises three other layout profiles with separate calibration. Remove the disposable lab after review.

## Input contract

Read-only SQLite is opened inside a transaction. The writer checks integrity and, when present, requires complete decoder reports and catalog counts. Default data types come from qbsynth field rules. Pass `--definitions path.json` for arbitrary supported column names or additional secondary indexes. If supplied, schemas must cover every data table in source column order. For example, a two-column table can use these definitions.

```json
{
  "schemas": {
    "lines": [
      {"name":"line_id","domain":2,"width":4,"scale":0,"nullable":false},
      {"name":"net_amt","domain":3,"width":18,"scale":2,"nullable":true}
    ]
  },
  "indexes": [
    {"table":"lines","columns":["line_id"],"name":"by_line","unique":true}
  ]
}
```

Declared SQLite primary keys, UNIQUE constraints and ordinary indexes are read from the schema. ASC and DESC flags come from the key columns of each SQLite index. Optional `--id-indexes` adds a nonunique key on the first column ending in `_id` only on tables without another key. This cannot recover keys lost to a previous conversion. Extra indexes can specify `"descending":[false,true]` for a two-column ascending then descending key. The Boolean list is in key order.

Character weights are explicit. An additional index can carry `"collations":{"0":{"a":17,"A":17,"b":28}}`. Alternatively the top-level definitions object can contain `"collations":{"items":{"PK_items":{"0":{"A":10,"B":20}}}}`. Use the contents of that outer collations property as the `--collations` file for verification and rebuild. Index names are local to a table. Primary names use the prefix `PK_` followed by the source table name. Secondary names come from SQLite or the supplied definitions. The position is zero-based. Each character requires a nonzero single-byte weight. Missing, unused, inconsistent and duplicate definitions are rejected. No vendor collation is inferred.

SQLite expressions, partial indexes, unsupported collations and generated columns fail closed. Unique keys reject repeated NULL values. Money uses exact integer or decimal text. Inline binary values may appear as reversible CP1252 strings in the standalone export. Comparison maps them back to bytes by domain.

### Foreign keys

The writer resolves references after discovering all tables. It accepts immediate SQLite relationships with implicit simple matching and NO ACTION on update and delete. Parent and child columns must have compatible domains, widths and scales. The target must identify one ascending, non-null primary key or declared UNIQUE constraint in exact order. Omitted target columns resolve to the primary key. An ordinary unique index alone is ineligible. Parent text weights propagate to the dependent key. Self-references, parents declared after children and partially NULL composite references are covered. The current conservative DDL check rejects explicit MATCH and deferral clauses. SQLite foreign_key_check catches orphans before assembly.

The ISYSFKEY key consists of foreign_table_id and foreign_index_id. Each entry references primary_table_id and primary_index_id. The generated policy uses match_type 1, check_on_commit N and nulls Y. ISYSIDX category 2 identifies the dependent tree. ISYSIDXCOL carries the zero-based sequence, one-based child column ID, A/D direction and one-based parent column ID for references. Non-primary referenced UNIQUE constraints use unique code 2. The verifier reconstructs every complete non-null child tuple and looks for it in the parent key set. This catches orphaned rows even if the index itself was correctly rebuilt. The synthetic link benchmark projects IDs and dates from four invoice and bill tables and adds the constraints in an isolated database. It deletes that projection before invoking the independent file verifier.

### Independent verification and reconstruction

`verify_company_indexes.py` reads the supported generated profile with the patched decoder. It has no dependency on the writer's allocation plan, source SQLite file or seed. It verifies the previous eight-catalog profile and the nine-catalog profile. It checks each key, all reachable pages, row links, counted slots, long chains and system objects. It emits aggregate JSON. Its source_equivalence_verified flag stays false because this standalone verifier has no reference snapshot.

`rebuild_company.py` extracts logical user schemas, indexes, key directions and relationships from the independently verified catalog. The ordinary reader's SQLite output must agree with a separate typed record walk. The builder allocates fresh pages and trees from those records and checks the result with both readers again before publishing. It checks that the source digest stayed unchanged. Changing seed and creation time allows verification across physically different images. The earlier eight-catalog profile is upgraded by adding an empty foreign-key catalog. No production file repair or engine acceptance is implied.

## Physical layout and checks

- Page size is 4096 bytes. The generated profile stores format words at 0x18, page count at 0x1c, creation minutes at 0x2a, collation names at 0x16c, secondary magic at 0x2b8 and the repeating SA11 signature starting at 0x2c4. Collation packing is provisional. The header contains no seed, generator label or verification digest. Keep the CLI JSON digest and provenance separately.
- The allocator reserves a regional page at 1 modulo 4064. Seven planes start at byte 20. Plane zero marks free pages. Planes one through four describe row space categories. Later unknown planes remain clear. Marker 20 references live ISYSTAB pages. This implementation targets index roots with marker 21. Its native interpretation remains unresolved.
- Nine self-describing catalogs cover tables, columns, objects, logical and physical indexes, key columns, foreign keys, dbspace and dbfile. The allocator regenerates the catalog suffix until the rows describe their own final page sets, counts and roots, with a 16-pass limit. No source page IDs are reused. The dbspace is single-file. Creator and unknown store flags are zero. No users, privileges, credentials, transaction history or log are synthesized.
- Row slots start at byte 28. Long payloads use chains of up to 10,000 chunks of 380 bytes. The short chunks leave independent blank-space evidence for high-byte text and binary data. Five rotation choices recur on free pages. The reader discovers the per-file profile. A file-wide multiplier is a property of this generated variant only. Twelve free pages provide empty row-space observations.
- Logical index pages use marker 5, payload size and count at +20/+22, owner and physical ID at +24/+28, observed threshold bytes at +36 and compressed entries at +48 through byte 4079. Entries store flags, shared prefix length, suffix length and suffix, followed by a little-endian child page for internal entries. Real keys carry a seven-byte row reference. The writer derives separators, upper and lower fences, duplicate run endpoints and terminal sentinels. A single leaf has depth one. Leaf header counts use expanded references, while catalog key counts use distinct values. For a descending component the generated convention complements each encoded byte, including the tag and text terminator. The row reference always sorts ascending. SQLite ordering tests verify this convention for the tested domains. Its physical compatibility with SQL Anywhere requires engine confirmation.
- The verifier independently discovers fill and rotation, decodes every physical page, compares all logical bytes, checks allocation and catalog membership, and walks trees against reopened typed rows. It rejects unreachable or duplicate pages, wrong key order, mismatched references and count disagreements. A fresh SQLite export must match input schemas and normalized record multisets including duplicate multiplicities. A private staged file is published via an exclusive hard link after all checks. Use a new destination on a filesystem supporting hard links. The decoder has process-global profile state. Use a separate process per concurrent conversion.

## Engine acceptance remains open

Engine root linkage, checkpoint and recovery state, page integrity fields, database and security catalogs, native text sort rules, optimizer statistics, long-key pages and several flags still need independent evidence. The current header leaves unknown fields zero. Do not enable production posting or promise Desktop compatibility. Test a disposable, non-sensitive company with the matching licensed engine and use [the SQL Anywhere checks](SA11_VALIDATION.md) and [the Desktop validation procedure](QUICKBOOKS_VALIDATION.md). A clean independent Verify Data run, a controlled edit, save, close and reopen, and reconciliation with authoritative reports are separate requirements. The offline SDK tests use simulated responses. The native writer does not implement QBB.
