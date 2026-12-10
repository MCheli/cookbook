import { expect, test } from '@playwright/test'

// The new-version check (frontend/src/lib/updateCheck.js). It needs a production build, since the
// dev server's entry script has no hash: `pnpm build && pnpm preview` in frontend/, then
// E2E_BASE_URL=http://localhost:4173 pnpm exec playwright test update.spec.js --project=iphone.
// The API is stubbed and the check's fetch of '/' is answered with a page naming a newer build.

// The page checks once as it loads (pageshow) and then at most every 30 s, so each test moves the
// clock past that before it brings the page back to the front.
const later = (page) => page.clock.fastForward(31_000)

test.beforeEach(async ({ context, page }) => {
  await page.clock.install()
  await context.route(/\/api\//, (route) => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/auth/config') return route.fulfill({ json: { google_configured: false, demo_mode: false, demo_url: null } })
    if (path === '/api/auth/session') return route.fulfill({ json: { user: null } })
    if (path === '/api/recipes') return route.fulfill({ json: [] })
    return route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
  })
})

// From now on the check sees a newer build; page loads themselves still get the real index.html.
async function deployNewBuild(page) {
  await page.route(
    (url) => url.pathname === '/',
    async (route) => {
      if (route.request().resourceType() !== 'fetch') return route.fallback()
      const res = await route.fetch()
      const body = (await res.text()).replace(/\/assets\/index-[\w-]+\.js/, '/assets/index-NEWBUILD.js')
      return route.fulfill({ response: res, body })
    },
  )
}

// A mark on the window: gone after a reload.
const mark = (page, value) => page.evaluate((v) => (window.__mark = v), value)
const marked = (page) => page.evaluate(() => window.__mark ?? null)

test('reloads by itself when a new build is live and nothing is in progress', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByPlaceholder('Search recipes or ingredients')).toBeVisible()
  await mark(page, 'before')
  await deployNewBuild(page)
  await later(page)
  await Promise.all([page.waitForEvent('load'), page.evaluate(() => window.dispatchEvent(new Event('focus')))])
  expect(await marked(page)).toBeNull()
  // The live page still names the old build (the stub), so the loop guard stops a second reload
  // and the banner offers it instead.
  await mark(page, 'after')
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByTestId('update-banner')).toBeVisible()
  expect(await marked(page)).toBe('after')
})

test('waits while typing: banner first, reload on the next safe return', async ({ page }) => {
  await page.goto('/')
  const search = page.getByPlaceholder('Search recipes or ingredients')
  await search.click()
  await mark(page, 'typing')
  await deployNewBuild(page)
  await later(page)
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByTestId('update-banner')).toBeVisible()
  expect(await marked(page)).toBe('typing')
  await search.blur()
  await page.screenshot({ path: `screenshots/${test.info().project.name}-update-banner.png` })
  await page.unrouteAll() // the reloaded page is the new build: no banner after it
  await Promise.all([
    page.waitForEvent('load'),
    page.evaluate(() => document.dispatchEvent(new Event('visibilitychange'))),
  ])
  expect(await marked(page)).toBeNull()
  await expect(page.getByPlaceholder('Search recipes or ingredients')).toBeVisible()
  await expect(page.getByTestId('update-banner')).toBeHidden()
})
