# SQL Anywhere 11 validation of a disposable generated file

This optional Windows lab check requires an already running, licensed SQL Anywhere 11 database and its matching ODBC driver. The repository tests simulate ODBC. No successful engine open or QuickBooks compatibility has been demonstrated. The current writer leaves engine state unresolved, including recovery metadata, page checksums and principals. An engine failure to open the candidate is a failed experiment. Preserve that result and stop.

## Bind the separate trials to one candidate

Use the [licensed lab control procedure](QUICKBOOKS_VALIDATION.md#sql-anywhere-11-lab-control-and-candidate-validation) first. The current writer creates no database login. Without authorized access, stop after the empty control. With lab access, supply the original writer digest to the utility trial and the ODBC trial. The following PowerShell examples assume that `$bin` is the trusted SQL Anywhere 11 installation directory and `$digest` holds the 64-character lowercase writer SHA-256.

```powershell
python sqlanywhere_lab.py --bin-dir $bin --candidate C:\Lab\generated.qbw --sha256 $digest
```

A digest mismatch stops the candidate trial before the utilities run. The harness checks file identity, size, modification time and content after each validation of the staged copy and rechecks the original at the end. Compare `candidate_sha256` to the ODBC report's `sha256` and require `expected_digest_checked` to be true for a pinned utility trial. The utility exit statuses alone cannot identify the connected database or certify a warning-free run. Shut down the utility lab before starting the ODBC procedure.

## ODBC procedure

1. Use a local isolated lab with non-sensitive generated data. Save the writer's SHA-256, then make an ordinary, separate copy of that output on a local fixed disk. Keep the original closed. Never use a production company, a link, a network drive, or a file needing recovery.
2. Have the lab operator open only the disposable copy with the SQL Anywhere 11 read-only database option `-r`. Stop on any warning, repair, recovery or upgrade request. Allow no other connections. The tool does not start or stop the server.
3. Use an existing trusted Windows ODBC DSN configured solely for that running copy over shared memory with automatic startup and network fallback disabled. The authorized connection needs VALIDATE or DBA authority, access to the catalog views, and SELECT on every data table. The DSN must connect without prompting. Driver settings and Windows authorization remain outside the tool. Never put connection strings, passwords or tokens into arguments, files or logs. The program checks the connection's properties after connecting. It cannot prevent a misconfigured DSN from contacting another server.
4. Use Python 3.10+ of the same bitness as the driver, with the same native reader and generator import paths as `verify_company_indexes.py`. Run from the directory containing `validate_sa11.py`. Use your lab alias and the original writer digest. Pass the same `--collations weights.json` as the independent verifier if text index weights are required.

```powershell
python validate_sa11.py C:\Lab\scratch.qbw --dsn LocalSA11 --sha256 $digest --source C:\Lab\generated.sqlite
```

The alias accepts 1–32 ASCII letters, digits, dots, underscores and hyphens, starting with a letter, digit or underscore. The digest is 64 lowercase hexadecimal characters. Close the database after the check and dispose of the copy in the lab. Keep engine and driver diagnostics private.

## Synthetic source comparison

Supply `--source` for a closed, standalone SQLite snapshot used by the writer. The optional check uses a read-only immutable SQLite connection. It rejects journal and WAL sidecars, checks database integrity and any existing native export report, and compares the data table names, ordered column names, row totals and per-column non-NULL totals against the independently decoded candidate before opening ODBC. The harness checks the source file identity and digest again after ODBC disconnects. It prints neither source values nor the source digest.

The ODBC trial always compares engine row counts and non-NULL counts against the decoded candidate. It uses batches of up to 64 aggregate expressions per query. `column_counts_checked` counts the data columns covered. `source_schema_counts_checked` is false if the SQLite snapshot was omitted. Equal counts can conceal changed values, swapped NULL positions and missing duplicates offset by additional rows. `source_values_verified` stays false. Keep the independent full record comparison and accounting checks in the [writer procedure](NATIVE_COMPANY_WRITER.md).

## Evidence and limits

Before connecting, the tool verifies the digest and uses the independent image verifier. It requires data tables and at least one data index. On entry and exit it checks the product and version, root file path and identity, page size and count, local drive, shared memory, read-only status and sole connection. The engine's system dbspace `FreePages` must agree with the decoded allocation maps. The supported research profile requires `EncryptionScope=NONE`. Both engine identity checks must return consistent CHAR and NCHAR collation names and checksum settings. The report records whether page checksums are enabled. This setting alone establishes neither page validity nor index ordering. The vendor documents that critical pages always have checksums. The validator compares base-table IDs and names, column definitions, logical and physical indexes, key order, roots, statistics and foreign-key links against the decoded image. Only simple ASCII names are accepted for SQL identifiers.

The tool runs `VALIDATE DATABASE`, the full `VALIDATE TABLE` form on each catalog and user table, and separate primary-key, foreign-key and secondary-index checks. An inaccessible internal table, an unresolved owner, a driver warning, a truncated or extra result, a changed file or any missing check fails the run. There is no fallback to express checks. Output contains a failure category or a digest, engine version and aggregate checks. Exit zero applies only to that disposable file and engine session. Verify any server-side messages separately. ODBC cannot attest to messages never returned by the driver.

This check does not compare accounting values to source records, confirm QuickBooks acceptance, test writable recovery or certify other engine versions. The unsigned JSON does not establish provenance. A failed or missing check provides no engine acceptance evidence.

## Primary references

- [SQL Anywhere 11 initialization utility](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/dbinit.html) and [validation utility](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/dbvalid.html). Default validation includes index lookups. The separate `-d` pass checks ownership and checksums and omits data and index validation.
- [SQL Anywhere 11 VALIDATE syntax, scope and authority](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/validate-statement.html)
- [Read-only database option](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.0/dbadmin_en11/r-database-dbserver.html)
- [Database properties](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/database-properties-perfapp.html), [connection properties](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/connection-properties.html) and [server properties](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.0/dbadmin_en11/server-properties-perfapp.html)
- [System views](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/rf-system-views.html)
- [Microsoft SQLConnect](https://learn.microsoft.com/en-us/sql/odbc/reference/syntax/sqlconnect-function), [SQLGetData](https://learn.microsoft.com/en-us/sql/odbc/reference/syntax/sqlgetdata-function) and [SQLMoreResults](https://learn.microsoft.com/en-us/sql/odbc/reference/syntax/sqlmoreresults-function)
