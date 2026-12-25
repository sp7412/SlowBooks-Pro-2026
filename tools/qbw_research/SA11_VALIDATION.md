# SQL Anywhere 11 validation of a disposable generated file

This optional Windows lab check requires an already running, licensed SQL Anywhere 11 database and its matching ODBC driver. The repository tests simulate ODBC. No successful engine open or QuickBooks compatibility has been demonstrated. The current writer leaves engine state unresolved, including recovery metadata, page checksums and principals. An engine failure to open the candidate is a failed experiment. Preserve that result and stop.

## Procedure

1. Use a local isolated lab with non-sensitive generated data. Save the writer's SHA-256, then make an ordinary, separate copy of that output on a local fixed disk. Keep the original closed. Never use a production company, a link, a network drive, or a file needing recovery.
2. Have the lab operator open only the disposable copy with the SQL Anywhere 11 read-only database option `-r`. Stop on any warning, repair, recovery or upgrade request. Allow no other connections. The tool does not start or stop the server.
3. Use an existing trusted Windows ODBC DSN configured solely for that running copy over shared memory with automatic startup and network fallback disabled. The authorized connection needs VALIDATE or DBA authority, access to the catalog views, and SELECT on every data table. The DSN must connect without prompting. Driver settings and Windows authorization remain outside the tool. Never put connection strings, passwords or tokens into arguments, files or logs. The program checks the connection's properties after connecting. It cannot prevent a misconfigured DSN from contacting another server.
4. Use Python 3.10+ of the same bitness as the driver, with the same native reader and generator import paths as `verify_company_indexes.py`. Run from the directory containing `validate_sa11.py`. Replace the example alias and digest placeholder. Pass the same `--collations weights.json` as the independent verifier if text index weights are required.

```powershell
python validate_sa11.py C:\Lab\scratch.qbw --dsn LocalSA11 --sha256 <writer-sha256>
```

The alias accepts 1–32 ASCII letters, digits, dots, underscores and hyphens, starting with a letter, digit or underscore. The digest is 64 lowercase hexadecimal characters. Close the database after the check and dispose of the copy in the lab. Keep engine and driver diagnostics private.

## Evidence and limits

Before connecting, the tool verifies the digest and uses the independent image verifier. It requires data tables and at least one data index. On entry and exit it checks the product and version, root file path and identity, page size and count, local drive, shared memory, read-only status and sole connection. It compares base-table IDs and names, column definitions, logical and physical indexes, key order, roots, statistics and foreign-key links against the decoded image. Only simple ASCII names are accepted for SQL identifiers.

The tool runs `VALIDATE DATABASE`, the full `VALIDATE TABLE` form on each catalog and user table, and separate primary-key, foreign-key and secondary-index checks. It also compares exact user table row counts. An inaccessible internal table, an unresolved owner, a driver warning, a truncated or extra result, a changed file or any missing check fails the run. There is no fallback to express checks. Output contains a failure category or a digest, engine version and aggregate checks. Exit zero applies only to that disposable file and engine session. Verify any server-side messages separately. ODBC cannot attest to messages never returned by the driver.

This check does not compare accounting values to source records, confirm QuickBooks acceptance, test writable recovery or certify other engine versions. The unsigned JSON does not establish provenance. A failed or missing check provides no engine acceptance evidence.

## Primary references

- [SQL Anywhere 11 VALIDATE syntax, scope and authority](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/validate-statement.html)
- [Read-only database option](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.0/dbadmin_en11/r-database-dbserver.html)
- [Database properties](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/database-properties-perfapp.html), [connection properties](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/connection-properties.html) and [server properties](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.0/dbadmin_en11/server-properties-perfapp.html)
- [System views](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/rf-system-views.html)
- [Microsoft SQLConnect](https://learn.microsoft.com/en-us/sql/odbc/reference/syntax/sqlconnect-function), [SQLGetData](https://learn.microsoft.com/en-us/sql/odbc/reference/syntax/sqlgetdata-function) and [SQLMoreResults](https://learn.microsoft.com/en-us/sql/odbc/reference/syntax/sqlmoreresults-function)
