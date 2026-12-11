# Browser checks

The order flow in a real browser engine, as a phone (iPhone 15 on WebKit, Pixel 7 on Chromium)
and as a computer: picking recipes, the Whole Foods buttons, printing, placing an order,
undoing it and starting a second one. `.github/workflows/e2e.yml` runs them on every push and PR to
main, against the production build served by the backend on :8000 with a throwaway Postgres, and
uploads the Playwright report when they fail.

```bash
# 1. A database and the app with the dev password user (see the main README):
#    COOKBOOK_DATABASE_URL=… COOKBOOK_TEST_USER_EMAIL=dev@cookbook.local COOKBOOK_TEST_USER_PASSWORD=dev-password
make dev &                                   # from the repo root: API on :8001, http://localhost:5173
# 2. The checks:
make e2e                                     # or: cd e2e && pnpm exec playwright test
```

`select.spec.js` (the corner box on a recipe card checks and unchecks) stubs the API, so it needs
only `pnpm dev` in `frontend/` and also runs against the live site:
`E2E_BASE_URL=https://cookbook.markcheli.com pnpm exec playwright test select.spec.js`.

`update.spec.js` (a new build reloads the page by itself, or shows the banner while you're
typing) stubs the API too but needs a production build, whose entry script has a hash:
`pnpm build && pnpm exec vite preview --port 5173` in `frontend/`, then `pnpm exec playwright test update.spec.js`.

`E2E_BASE_URL`, `E2E_EMAIL` and `E2E_PASSWORD` point it elsewhere. Full-page screenshots of each
step land in `e2e/screenshots/`. Amazon is stubbed; `window.print` is replaced by a recorder that
checks each print runs inside the tap, which is what iPhone Safari requires.
