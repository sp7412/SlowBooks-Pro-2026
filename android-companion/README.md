# SlowBooks Companion (Android) — development preview

A native Android application for attaching photographs of invoices, bills and
checks to records already saved in SlowBooks Pro. It works directly with your
own SlowBooks server; no additional backend, account provider, AI service, or
cloud storage is required. The existing web/PWA application is unchanged.

**Status:** first integration slice, not a production release. Use a
disposable sample company until the build, live server and physical-device
checks below have passed. This does not include an installable, signed release
APK or an Android store listing.

## Build

Requirements: Android Studio or a JDK 17, Gradle 8.9, Android SDK platform 35
and Build Tools 35, internet access to the Android/Gradle dependency
repositories. The app targets Android 15 (API 35) and runs on Android 8
(API 26) and later. Source is Java and platform UI; AndroidX Core supplies
FileProvider. Use Gradle 8.9 installed locally (this preview does not ship a
Gradle wrapper or wrapper binary).

Open this directory in Android Studio, or from the repository root:

    gradle --project-dir android-companion testDebugUnitTest lintDebug assembleDebug

The debug APK is at `android-companion/app/build/outputs/apk/debug/app-debug.apk`.
Install that only on a test device (e.g. Android Studio Run or adb install).
Debug signing is not suitable for production distribution.

The dependency-free contract checks also run with a local JDK:

    sh android-companion/tests/run-protocol.sh

## Configure your computer and phone

1. Run a supported SlowBooks Server Edition on the computer, and use a
   sample company at first. Configure a HTTPS endpoint with a certificate
   trusted by Android, matching its DNS name or IP SAN. See
   [Server Edition](../docs/server-edition.md). Keep the server on a private
   network or VPN; HTTPS is still required. This app never accepts HTTP or
   bypasses certificate validation. A default HTTP-only LAN setup must be
   configured for trusted HTTPS (e.g. a properly managed reverse proxy)
   before the phone can connect. Do not expose the server or its port to
   the public internet just to make this app connect.
2. Open the intended company in SlowBooks as an administrator. Under
   Settings, Users and security, API Tokens, create a new **bookkeeper** token
   used only by this phone, with a unique label and all optional backup,
   payroll and import grants turned off. The full secret is displayed once.
   Do not use a password, an existing integration token, or the AI relay token.
3. On the phone enter the final HTTPS server origin (including a nonstandard
   port if appropriate), token, and the exact company file shown in API
   Tokens if the server hosts multiple companies. A blank selector initially
   asks for the started company; the returned company file is pinned in
   subsequent requests. Verify the server, company and token label displayed
   by the confirmation dialog before accepting. This version supports ASCII
   company filenames ending in .db (or an empty file name on a non-file
   database). SQLite and PostgreSQL still need device integration tests.
4. Select the type and the **internal numeric ID** of an existing record (not
   its human-facing invoice or check number). This preview uses explicit IDs;
   an administrator can obtain them from the corresponding authenticated API
   response. Compare the displayed record number, payee/vendor/customer,
   amount, date and status to the paper image.
5. Take a full-resolution photograph with the device camera or select an
   existing JPEG, PNG or WebP. Review the preview and attachment target.
   The file-size limit is 50 MiB. Confirm the upload. The app sends the
   original file, then attempts to download and SHA-256-check the stored
   bytes. A successful upload is identified by its attachment ID; view it in
   SlowBooks' existing Attachments UI on the record.
6. If upload is not confirmed, **check the record on the computer** for the
   generated filename before trying again. Do not blindly retry: existing
   attachments intentionally permit identical filenames and the API has no
   idempotency key. The app disables resending that capture after an attempt.
7. To disconnect, forget the connection on the phone **and revoke its token
   in SlowBooks**. In the event of a lost phone, revoke the token immediately
   from another authorized administrator session.

## Request and credential design

| Operation | Existing SlowBooks contract |
| --- | --- |
| Verify token and company | `GET /api/whoami` |
| Look up a bill | `GET /api/bills/{id}` |
| Look up an invoice | `GET /api/invoices/{id}` |
| Look up a written register check | `GET /api/banking/entries/{id}` |
| Look up a vendor/customer payment | `GET /api/bill-payments/{id}`, `GET /api/payments/{id}` |
| Attach bytes | `POST /api/attachments/{entity_type}/{entity_id}`, multipart field `file` |
| Verify bytes | `GET /api/attachments/download/{attachment_id}` |

All requests use the same verified origin, `Authorization: Bearer …`, and
the pinned `X-SlowBooks-Company` selector for file-based companies. The
client rejects redirects, non-HTTPS origins, credentials in URLs, unexpected
company response headers and unexpected token role or label. On each record
lookup and immediately before upload it rechecks `whoami`; it re-reads the
record before posting and rejects a changed displayed summary. The server
itself still authorizes every request. The phone checks the returned
attachment identity and size, then streams the stored image back through
SHA-256 without writing a second copy.

The existing token service generates a random secret and stores its hash;
the app encrypts the token, server URL, company and label together with
AES-256-GCM under a generated non-exportable Android Keystore key. No
browser cookie or SlowBooks password is collected. Backup/device transfer
of app credentials is disabled. The app does not log secrets or images,
and sets FLAG_SECURE on its screens. The device remembers a connection
for at most 30 days according to its local clock, after which a fresh local
connection is required. Forgetting erases the key and encrypted blob; it
does **not** revoke the server-side credential.

The app delegates capture to a camera app using a temporary, narrowly
granted FileProvider URI, or copies selected image bytes into private cache.
It uses a sampled image for preview but not for upload; the original bytes,
including embedded metadata, are sent. Private temporary files are removed
when discarded, when a successful upload is acknowledged, or when the app
starts again. External camera/gallery apps may retain their own copies.
There is no offline queue or background retry.

The server's existing role is a broad bookkeeper role, **not an
attachment-only security boundary**. An extracted token can be used
against other APIs allowed to that role until revoked on the server. This
preview does not implement automatic device pairing, server-enforced token
expiration, refresh/rotation, or device attestation. The 30-day local timer
is not server-side expiry; a leaked token would continue to work. A dedicated
server-enforced mobile grant and lifecycle is needed before general
distribution.

The server's attachment storage is company-local and does not change the
ledger when documents are attached. It is not an immutable evidence archive;
existing attachment delete permissions still apply. OCR, draft entry
creation, matching a check to a subsequent cleared bank line, retention
locks, idempotent uploads, record search, accessibility/device QA and
localized/nonprofit terminology remain future work. No accounting transaction
can be created, paid, reconciled or deleted by the app UI.

Relevant server sources: [auth middleware](../app/main.py),
[token service](../app/services/api_token_service.py),
[token admin routes](../app/routes/api_tokens.py),
[identity](../app/routes/whoami.py),
[attachment routes](../app/routes/attachments.py),
[company file storage](../app/services/file_store.py).

## Acceptance checklist before release

- Build the app, run unit tests and lint with the supported Android toolchain.
- On a physical device, verify HTTPS with a trusted certificate succeeds;
  HTTP, bad certificates, redirects, and a wrong server/role/company fail.
- Make two sample companies with overlapping record IDs. Use separately
  issued tokens and prove lookup/upload cannot cross companies. Test
  omitted/wrong selector and company change between lookup and upload.
- Confirm Android Keystore-backed credential persistence, restart,
  local expiry, disconnect, token revocation on the server and app-data
  removal. Verify no secrets in logcat, app backup, or activity saved state.
- Take a real check/invoice photo, cancel or rotate camera, import an
  existing image, and exercise low memory, malformed/oversized file,
  network timeout and process death. Confirm no automatic repeat upload.
- On each target record type, compare downloaded original bytes to the
  photo's SHA-256, view attachment in existing web UI, and verify ledger
  balances/transaction count did not change. Audit attribution is governed
  by the existing SlowBooks API token and attachment implementation.
- Run integration checks for both SQLite and PostgreSQL. No production
  books or real financial credentials should be used in development tests.
