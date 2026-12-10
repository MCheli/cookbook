# Deploying

Production runs on the 83RR PowerEdge's k3s cluster (since December 2026; it was Docker Compose
and Watchtower before), behind the edge NGINX with the Cloudflare wildcard certificate. The
manifests live in a private GitOps repo that Argo CD syncs. CI publishes
`ghcr.io/mcheli/cookbook:latest` from `main` after tests and an image smoke test (real app and
demo) pass; Argo CD Image Updater follows the digest behind `:latest` and rolls it out (the new pod
is Ready before the old one stops).

## Workloads

| Namespace | What | Notes |
|---|---|---|
| `cookbook` | the app, port 8000 | env from a Secret created on the server; probes on `/api/health` |
| `cookbook` | `cookbook-db`, a CloudNativePG Postgres 16 cluster, db/user `cookbook` | nightly `pg_dump` CronJob |
| `cookbook-demo` | same image, `COOKBOOK_DEMO_MODE=true` | explicit environment only; empties, migrates and reseeds on every start, restarted nightly |
| `cookbook-demo` | `cookbook-demo-db`, its own Postgres 16 cluster | |

Migrations run on start (`alembic upgrade head`). On a fresh database the first
`COOKBOOK_OWNER_EMAILS` address gets the 38 bundled recipes.

## Environment (`COOKBOOK_` prefix)

| Variable | Real | Demo | Notes |
|---|---|---|---|
| `ENV` | `production` | `production` | production refuses default secrets |
| `SITE_URL` | `https://cookbook.markcheli.com` | demo URL | used in schema.org URLs |
| `DATABASE_URL` | `postgresql+asyncpg://cookbook:…@cookbook-db:5432/cookbook` | demo db | |
| `JWT_SECRET` | 64 hex | own | `openssl rand -hex 32` |
| `API_KEY_PEPPER` | 64 hex | own | rotating invalidates API keys |
| `SECRETS_KEY` | 64 hex | own | encrypts users' Anthropic keys; rotating forgets them |
| `COOKIE_SECURE` | `true` | `true` | |
| `ALLOWED_ORIGINS` | site URL | demo URL | |
| `GOOGLE_CLIENT_ID` / `_SECRET` | Google OAuth client | **unset** | demo refuses them |
| `GOOGLE_REDIRECT_URI` | `https://cookbook.markcheli.com/api/auth/google/callback` | unset | must be registered on the OAuth client |
| `OWNER_EMAILS` | Mark's Google address | **unset** | who can publish; first one owns the bundled recipes |
| `DEMO_URL` | `https://cookbook-demo.markcheli.com` | unset | login page links to the demo |
| `DEMO_MODE` | unset | `true` | |
| `AI_MODEL` / `AI_MODEL_SMART` | optional | | defaults `claude-sonnet-5-5` / `claude-opus-5-5` |

There is no server Anthropic key: each user adds their own in Settings.

## NGINX

`cookbook.markcheli.com` proxies to `cookbook:8000` with `client_max_body_size 6M` (photo import)
and `proxy_read_timeout 180s` (AI calls). `cookbook-demo.markcheli.com` proxies to
`cookbook-demo:8000`, `client_max_body_size 1M`, rate-limited like the other demos.

## One-time setup

1. Secrets on the server: the variables above for the app, the demo's own, and the DB owner.
2. Google Cloud console: add the redirect URI to the OAuth client.
3. Cloudflare: proxied A record `cookbook-demo` like the other demos.
4. Nightly reseed: a `kubectl rollout restart` of the demo from the server's crontab.
5. Backups: the `pg_dump` CronJob writes nightly dumps that go to the NAS with the others.
