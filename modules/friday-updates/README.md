# friday-updates (Cloudflare Worker + R2)

Self-update host (private, R2-backed) for the Dots app at
`https://updates.fridayos.fyi`. The bucket is private (no public dev URL, no
bucket custom domain); this Worker is the only way in, and its Bearer check
is the lock — there is intentionally **no Cloudflare Access app** here,
because the phone cannot do the browser login.

Allowed requests: GET only (everything else 404, no CORS, no listing):

- `GET /android/latest.json` — update manifest from R2
- `GET /android/<name>.apk` — APK from R2 (`<name>`: letters, digits, dot,
  dash, underscore, `.apk` suffix)

Every request needs `Authorization: Bearer <password>`, compared in constant
time; missing/wrong → `401` with no body. The password is the router manager
password (one password for everything; tracked in friday-os #97). It is set
as the Worker secret `ROUTER_PASSWORD` — never committed.

## One-time setup (owner)

1. Cloudflare dashboard: enable R2 (may ask for a payment method; free tier
   is 10 GB), create the private bucket `friday-updates` (public dev URL off,
   no custom domain on the bucket).
2. Add the custom domain route (already in `wrangler.toml`):
   `updates.fridayos.fyi` on this Worker; keep `workers.dev` and preview
   URLs off.
3. `wrangler secret put ROUTER_PASSWORD` — type the router manager password.
4. Create an R2 API token (Object Read & Write, bucket `friday-updates`
   only) and store it in the GitHub `darren-prod` environment of friday as
   `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `CLOUDFLARE_ACCOUNT_ID`.

## Deploy

```sh
cd modules/friday-updates
wrangler deploy
```

## Release uploads

`.github/workflows/hermes-dots-release.yml` builds the signed release APK,
attaches it to the GitHub release as before, then uploads to R2 through the
S3 endpoint: the APK first, `latest.json` last (so the phone never sees a
manifest pointing at a missing APK). If the R2 secrets are not configured,
the upload step skips with a warning and the GitHub release still publishes.

## Smoke test (signed out)

```sh
curl -si https://updates.fridayos.fyi/android/latest.json | head -1   # HTTP 401
curl -si -H "Authorization: Bearer <password>" \
  https://updates.fridayos.fyi/android/latest.json | head -1          # HTTP 200
```
