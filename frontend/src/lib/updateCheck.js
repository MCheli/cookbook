import { onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * A Home Screen web app resumes where it left off instead of reloading, so a deploy can go
 * unseen for days. When the app comes back to the foreground (visibilitychange, pageshow, focus)
 * and every few minutes while it's shown, fetch index.html and compare its hashed entry script
 * with the one this page loaded. If a newer build is live, reload at once when nothing is in
 * progress (updateHold); otherwise show the banner and reload at the next safe return.
 * No service worker: index.html and the manifest are served no-cache, /assets/ immutable.
 */
export const POLL_MS = 5 * 60_000
export const MIN_GAP_MS = 30_000
export const LOOP_GUARD_MS = 60_000
const GUARD_KEY = 'cookbook:update-reload'

/** The build marker: the hashed entry script's path, or null (dev server, foreign page). */
export function entryScript(doc) {
  const el = doc.querySelector('script[type="module"][src*="/assets/"]')
  return el ? el.getAttribute('src') : null
}

/** The live build's marker from a fetch of '/', or null for anything but a plain 200 page. */
export async function liveBuild(res) {
  if (!res || res.status !== 200 || res.redirected) return null
  if (!(res.headers.get('content-type') || '').startsWith('text/html')) return null
  return entryScript(new DOMParser().parseFromString(await res.text(), 'text/html'))
}

const TEXT_TYPES = /^(text|search|email|url|tel|number|password|date|time|datetime-local|month|week)$/
const isTextField = (el) =>
  !!el &&
  (el.isContentEditable ||
    el.tagName === 'TEXTAREA' ||
    el.tagName === 'SELECT' ||
    (el.tagName === 'INPUT' && TEXT_TYPES.test(el.type || 'text')))

/**
 * Why a reload now would lose something, or null when it's safe: a focused text field, an open
 * dialog or sheet, anything marked data-update-hold (an editor, a running request), a print
 * still in #print-area, or a text field holding typed input.
 */
export function updateHold(doc = document) {
  if (isTextField(doc.activeElement)) return 'typing'
  if (doc.querySelector('[data-update-hold], [role="dialog"], [aria-modal="true"], dialog[open]')) return 'open'
  if (doc.getElementById('print-area')?.childElementCount) return 'printing'
  for (const el of doc.querySelectorAll('input, textarea')) {
    if (isTextField(el) && !el.disabled && !el.readOnly && el.value && el.value !== el.defaultValue) return 'input'
  }
  return null
}

/** Loop guard: false if this tab already reloaded for this build in the last minute. */
export function mayReload(build, storage, now = Date.now()) {
  try {
    const last = JSON.parse(storage.getItem(GUARD_KEY) || 'null')
    return !(last && last.build === build && now - last.at < LOOP_GUARD_MS)
  } catch {
    return true
  }
}

export function noteReload(build, storage, now = Date.now()) {
  try {
    storage.setItem(GUARD_KEY, JSON.stringify({ build, at: now }))
  } catch {
    // private mode: no guard, but the banner still shows
  }
}

export function useUpdateCheck({ reload = () => window.location.reload() } = {}) {
  const updateReady = ref(false)
  const loaded = entryScript(document)
  let pending = null
  let last = 0
  let timer = null

  function applyUpdate() {
    if (!pending) return
    if (updateHold(document) || !mayReload(pending, window.sessionStorage)) {
      updateReady.value = true
      return
    }
    noteReload(pending, window.sessionStorage)
    reload()
  }

  // event: visibilitychange, pageshow or focus; none for the poll, which never applies a held
  // update (a page that was busy reloads when it next comes back, not mid-read).
  async function check(event) {
    if (!loaded || document.visibilityState !== 'visible') return
    if (pending) return event && applyUpdate()
    if (Date.now() - last < MIN_GAP_MS) return
    last = Date.now()
    try {
      const live = await liveBuild(await fetch('/', { cache: 'no-store', credentials: 'same-origin' }))
      if (live && live !== loaded) {
        pending = live
        applyUpdate()
      }
    } catch {
      // offline or mid-deploy: try again next time
    }
  }

  onMounted(() => {
    document.addEventListener('visibilitychange', check)
    window.addEventListener('pageshow', check)
    window.addEventListener('focus', check)
    timer = setInterval(() => check(), POLL_MS)
  })
  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', check)
    window.removeEventListener('pageshow', check)
    window.removeEventListener('focus', check)
    clearInterval(timer)
  })
  return { updateReady, reload: () => reload(), check }
}
