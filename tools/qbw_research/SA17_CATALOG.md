# Accounting for the SA17 catalog discrepancy

Run the [public fixture setup](SA17.md) first. In that synthetic lab use Python 3.12, Rust 1.94.0 and the pinned 2xf revision. Never use the fixture assertion on genuine books.

```sh
"$py" -m pip install --only-binary=:all: sa17==202611.24.0 openqbw==0.2.0
"$py" "$R/sa17_catalog.py" "$lab/fixtures/one_currency.qbw"
(cd "$R" && "$py" -m unittest test_sa17_catalog)
```

## What was missing

The generator declared **101 tables**. The sa17 raw table API read all 101 identities and 3,233 rows including 3,153 system rows. The high-level qbw API listed the same names. The raw walk checked all 1,852 column descriptors against the table definitions and compared each table's row count against both ISYSTAB and the generated manifest. The two 2xf APIs share an implementation lineage. Their agreement alone does not establish independent support.

OpenQBW 0.2.0 returned 71 matching names and IDs. Of the 30 omissions **22 tables were empty and eight contained 44 rows**. The table below lists only public synthetic fixture metadata.

| Populated omission | Rows |
| --- | ---: |
| cf_pref_attribute | 30 |
| cf_pref_attribute_value | 4 |
| CF_SYSINFO | 3 |
| ISYSUSER | 2 |
| abmc_invoice_lineitem | 2 |
| abmc_invoice_header | 1 |
| abmc_vendor_user | 1 |
| abmc_audit_header | 1 |

The empty omissions, all with the `abmc_` prefix, were `cf_facts`, `ship_to`, `terms`, `price_level`, `class`, `site`, `unit`, `invoice_inventory_lineitem`, `credit_memo_lineitem`, `sales_order_lineitem`, `purchase_order_lineitem`, `check_header`, `credit_cardcharge_inventory_lineitem`, `inventory_adjust_lineitem`, `inventory_adjust_inventory_lineitem`, `item_assembly_header`, `item_assembly_lineitem`, `item_assembly_inventory_lineitem`, `item_history`, `inventory_transfer_lineitem`, `customer_refund_lineitem` and `sales_receipt_lineitem`.

## Why the distinction matters

**Direct observations.** OpenQBW issued six warnings. Its reported `col_count` differed from the actual number of column descriptors for every one of the 71 shared tables. The [OpenQBW catalog scanner](https://github.com/Sigilweaver/OpenQBW/blob/main/crates/openqbw/src/systable.rs) looks for a record pattern and interprets a trailer byte as a column count. The [2xf fixture generator](https://github.com/2xf-org/qbw/blob/6d2b35fd02e50274496fe5faa8fcded60d29de28/rust/qbw-synthetic/src/synthetic_database.rs) has no explicit column-count field in the 21-field ISYSTAB schema. Its `count` is a row count and ISYSTABCOL describes the columns.

**Limits.** This evidence rules out an empty-table-only filter and missing source definitions as complete explanations. The exact reason for each OpenQBW scan omission is unproven. No additional rows or metadata are inferred from the missing names. Success here denotes agreement with the generator for the pinned fixture. The discrepancy remains in the second reader and the report never asserts complete agreement. Independent Desktop and SQL Anywhere validation remain outstanding.

## Regenerate the expected metadata digest

The digest binds table IDs, names, column counts and live row counts, including the catalog's own rows. It has no role in file interpretation. For an independent reproduction, add an observation immediately before the generator emits each ISYSTAB record in a disposable **copy**. The example uses the same locked dependencies already built during setup. It leaves the original checkout unchanged and uses no reader.

```sh
set -eu
test "$(git -C "$lab/qbw" rev-parse HEAD)" = 6d2b35fd02e50274496fe5faa8fcded60d29de28
probe=$(mktemp -d)
git -C "$lab/qbw" archive HEAD Cargo.toml Cargo.lock rust | tar -x -C "$probe"
(
  cd "$probe"
  "$py" - <<'PY'
from pathlib import Path
src = Path("rust/qbw-synthetic")
target = src / "src/synthetic_database.rs"
old = target.read_text()
anchor = "            listed = listed.row(table_row(entry));"
assert old.count(anchor) == 1
line = '            println!("{} {} {} {}", entry.id, entry.table.name, entry.table.columns.len(), entry.rows);'
target.write_text(old.replace(anchor, line + "\n" + anchor))
(src / "examples/manifest.rs").write_text(
    '//! Observe the public scenario.\nfn main() { let _ = qbw_synthetic::company::one_currency_books().build(); }\n'
)
PY
  cargo +1.94.0 run --locked --offline -q -p qbw-synthetic --example manifest > oracle
  LC_ALL=C sort -n oracle | sha256sum
)
```

The observed digest was `f8fb48ca7d5065c9ff9b825554d5af6ac010d54c5168039394fc6ec552af4c0f`. A different digest warrants review. Do not replace this baseline based only on a new reader's output.
