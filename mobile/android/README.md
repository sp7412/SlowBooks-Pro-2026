# SlowBooks Mobile — connection prototype

This native Android prototype verifies and optionally remembers a dedicated
SlowBooks Server Edition API token. It is **not** a complete accounting client.
The repository LICENSE applies. It adds no server endpoint and makes no changes to the existing authentication
or authorization rules. There is no relay, cloud account, or WebView.

## Connect a device

1. Run SlowBooks Server Edition on a trusted machine. Configure a certificate
   trusted by Android and a direct HTTPS origin (for example,
   `https://books.example.com`). Use a self-hosted VPN and/or a TLS reverse
   proxy for remote access. Do not expose an unencrypted accounting server.
2. In that company's **Settings → Users and security → API Tokens**, use an
   administrator session to create a dedicated **Read-only** token named for
   the device. Leave **Can make backups**, **Can run payroll** and **Can import**
   off. The server only shows the full secret at creation.
3. Enter the HTTPS origin, the exact company filename shown in Settings
   (leave empty for the server's default or a database with no filename),
   and the token. Check the origin before sending the token.
4. Verify the returned company and role before saving. The app sends only
   `GET /api/whoami` with `Authorization: Bearer sbp_…` and, for a named
   company, `X-SlowBooks-Company`. It checks both the response
   `X-SlowBooks-Company-Served` header and `company_file` JSON field.
5. A saved connection can be re-verified against the same server and
   company. For lost or retired devices, revoke the token in the server
   settings immediately. **Forget** removes the local credential and
   its storage key; it does not revoke the server's token.

The prototype accepts only ordinary read-only tokens. The existing
`/api/whoami` endpoint does not return the optional backup/payroll/import
flags, so the administrator must leave those options off when creating
the token. This client does not call any of those endpoints.

## Security choices

- All requests use HTTPS and the platform's normal certificate checks. No
  redirects, arbitrary URL paths, embedded credentials, or cleartext
  fallback; no cookies or session login.
- The server address, company ID and token are encrypted together via
  AES-256-GCM with a non-exportable key in Android Keystore (hardware
  backing depends on the device). The encrypted record is private to the
  application. No token is in the source, URL, logs, or plaintext
  preferences. OS backup is disabled; credential inputs disable state
  saving/autofill; the activity disables screenshots.
- Initial enrollment can discover the default company; later requests must
  verify the same exact company, including an empty ID if that is the
  database's identity. Mismatches, duplicate headers, missing headers and
  malformed responses fail closed. Only printable ASCII company filenames
  are supported in this prototype; other filenames need a future explicit
  encoding contract.
- No persistent accounting data, background sync, analytics or third-party
  service. The app has internet permission only.
- Token validity and revocation are decided on the server. The prototype
  has no automatic token rotation, one-time pairing, biometric unlock,
  self-revocation, offline books or transaction writes. A compromised or
  unlocked device is not protected merely by storing the token encrypted.
  Treat the raw bearer secret like a password.

Related server implementation: [API token routes](../../app/routes/api_tokens.py),
[API token service](../../app/services/api_token_service.py),
[role and company identity route](../../app/routes/whoami.py), and
[Server Edition setup](../../docs/server-edition.md).

## Build and test

Requires JDK 17, Gradle 8.9, and Android SDK platform 35. No Gradle
distribution or Android SDK is vendored. From this directory:

```sh
gradle :app:assembleDebug
sh tests/run.sh
```

The second command is a standalone JVM regression test with fake HTTPS
connections; it does not require Android. The first builds a debug APK at
`app/build/outputs/apk/debug/app-debug.apk`. Install only on a test device
and test with a disposable/sample company. Android 8.0 (API 26) or later
is required.

Before distribution, verify the actual APK and run on physical devices
and emulators with a valid certificate. Verify successful enrollment,
app restart, incorrect credentials, tampered encrypted preferences,
Keystore invalidation, TLS certificate rejection, server token
revocation, wrong-company requests on a multi-company server, and local
forget after revocation. Check that screenshots, backup/restore and
debug logs do not expose the credential. Capture test evidence with
disposable secrets only.
