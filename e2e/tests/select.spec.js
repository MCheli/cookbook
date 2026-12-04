import { expect, test } from '@playwright/test'

// The box in a recipe card's top-right corner shows whether the recipe is picked, and tapping the
// box picks it too. The home page is public and the API is stubbed here, so this needs only the
// frontend (npm run dev, no backend or sign-in) and also runs against the live site.

const WHITE = 'rgb(255, 255, 255)'
const GREEN = 'rgb(45, 90, 39)' // herb-600
const RECIPE = {
  id: 1,
  slug: 'test-pasta',
  title: 'Test Pasta',
  emoji: '🍝',
  method: 'stovetop',
  method_label: 'Stovetop',
  source: 'manual',
  status: 'published',
  visibility: 'public',
  is_mine: false,
  servings_text: '4',
  prep_text: '10 min',
  cook_text: '20 min',
  tags: ['pasta'],
  ingredient_names: ['pasta'],
}

test.beforeEach(async ({ context }) => {
  await context.route(/\/api\//, (route) => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/auth/config') return route.fulfill({ json: { google_configured: false, demo_mode: false, demo_url: null } })
    if (path === '/api/auth/session') return route.fulfill({ json: { user: null } })
    if (path === '/api/recipes') return route.fulfill({ json: [RECIPE] })
    return route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
  })
})
const shot = (page, testInfo, name) =>
  page.screenshot({ path: `screenshots/${testInfo.project.name}-${name}.png`, fullPage: false })

async function expectChecked(card, box, checked) {
  await expect(card).toHaveAttribute('aria-pressed', String(checked))
  await expect(box).toHaveAttribute('data-checked', String(checked))
  if (checked) {
    // The box is filled green with a white check (it once stayed white: the check was invisible).
    await expect(box).toHaveCSS('background-color', GREEN)
    await expect(box).toHaveCSS('color', WHITE)
    await expect(box).toHaveText('✓')
    await expect(card).toHaveCSS('border-top-color', GREEN) // after the card's colour transition
  } else {
    await expect(box).toHaveCSS('background-color', WHITE)
    await expect(box).toHaveText('')
  }
}

test('the corner box checks when a recipe is picked, and tapping it toggles', async ({ page }, testInfo) => {
  await page.goto('/')
  const box = page.getByTestId('select-box').first()
  const card = page.locator('[role="button"][aria-pressed]', { has: box }).first()
  await expect(box).toBeVisible()
  await expectChecked(card, box, false)

  // Tap the card: the box checks.
  await card.locator('h3').click()
  await expectChecked(card, box, true)
  await shot(page, testInfo, 'select-checked')

  // Tap the box itself: it unchecks, then checks again.
  await box.click()
  await expectChecked(card, box, false)
  await box.click()
  await expectChecked(card, box, true)

  // Tap the card again: it unchecks.
  await card.locator('h3').click()
  await expectChecked(card, box, false)
  await shot(page, testInfo, 'select-unchecked')
})
