import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { mount } from '@vue/test-utils'
import { LOOP_GUARD_MS, MIN_GAP_MS, entryScript, liveBuild, mayReload, noteReload, updateHold, useUpdateCheck } from '../src/lib/updateCheck'

const page = (src) => `<!DOCTYPE html><html><head><script type="module" crossorigin src="${src}"></script></head><body><div id="app"></div></body></html>`
const response = (body, { status = 200, redirected = false, type = 'text/html; charset=utf-8' } = {}) => ({
  status,
  redirected,
  headers: new Headers({ 'content-type': type }),
  text: async () => body,
})

describe('build marker', () => {
  it('reads the hashed entry script, and nothing from the dev server', () => {
    const doc = new DOMParser().parseFromString(page('/assets/index-abc.js'), 'text/html')
    expect(entryScript(doc)).toBe('/assets/index-abc.js')
    const dev = new DOMParser().parseFromString(page('/src/main.js'), 'text/html')
    expect(entryScript(dev)).toBeNull()
  })

  it('ignores errors, redirects (to sign-in) and pages without a marker', async () => {
    expect(await liveBuild(response(page('/assets/index-new.js')))).toBe('/assets/index-new.js')
    expect(await liveBuild(response(page('/assets/index-new.js'), { status: 503 }))).toBeNull()
    expect(await liveBuild(response(page('/assets/index-new.js'), { redirected: true }))).toBeNull()
    expect(await liveBuild(response('{"detail":"x"}', { type: 'application/json' }))).toBeNull()
    expect(await liveBuild(response('<html><body>Sign in</body></html>'))).toBeNull()
  })
})

describe('updateHold', () => {
  beforeEach(() => (document.body.innerHTML = '<div id="app"></div><div id="print-area"></div>'))

  it('is safe on a plain page', () => {
    document.getElementById('app').innerHTML = '<input type="search" /><input type="checkbox" />'
    expect(updateHold()).toBeNull()
  })

  it('holds for a focused text field', () => {
    document.getElementById('app').innerHTML = '<input id="q" type="search" />'
    document.getElementById('q').focus()
    expect(updateHold()).toBe('typing')
  })

  it('holds for typed input that is not focused', () => {
    document.getElementById('app').innerHTML = '<textarea id="t"></textarea>'
    document.getElementById('t').value = 'half a message'
    expect(updateHold()).toBe('input')
  })

  it('holds for an open sheet, an editor or a running request', () => {
    for (const html of ['<div role="dialog"></div>', '<div aria-modal="true"></div>', '<form data-update-hold></form>']) {
      document.getElementById('app').innerHTML = html
      expect(updateHold(), html).toBe('open')
    }
  })

  it('holds while a print is still in #print-area', () => {
    document.getElementById('print-area').innerHTML = '<div class="recipe-page"></div>'
    expect(updateHold()).toBe('printing')
  })
})

describe('loop guard', () => {
  it('reloads once per build per minute', () => {
    sessionStorage.clear()
    expect(mayReload('/assets/a.js', sessionStorage, 1000)).toBe(true)
    noteReload('/assets/a.js', sessionStorage, 1000)
    expect(mayReload('/assets/a.js', sessionStorage, 1000 + LOOP_GUARD_MS - 1)).toBe(false)
    expect(mayReload('/assets/b.js', sessionStorage, 2000)).toBe(true)
    expect(mayReload('/assets/a.js', sessionStorage, 1000 + LOOP_GUARD_MS)).toBe(true)
  })
})

describe('useUpdateCheck', () => {
  let live
  let reload
  let wrapper
  const mountIt = () => {
    let api
    wrapper = mount(defineComponent({ setup: () => ((api = useUpdateCheck({ reload })), () => h('div')) }), { attachTo: document.getElementById('app') })
    return api
  }
  const flush = () => new Promise((r) => setTimeout(r, 0))

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
    vi.setSystemTime(100_000)
    sessionStorage.clear()
    document.head.innerHTML = '<script type="module" src="/assets/index-old.js"></script>'
    document.body.innerHTML = '<div id="app"></div><div id="print-area"></div>'
    live = '/assets/index-old.js'
    reload = vi.fn()
    globalThis.fetch = vi.fn(async () => response(page(live)))
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.useRealTimers()
  })

  it('does nothing while the build is unchanged', async () => {
    const { updateReady } = mountIt()
    window.dispatchEvent(new Event('focus'))
    await flush()
    expect(fetch).toHaveBeenCalledOnce()
    expect(reload).not.toHaveBeenCalled()
    expect(updateReady.value).toBe(false)
  })

  it('reloads at once on a new build when nothing is in progress', async () => {
    live = '/assets/index-new.js'
    mountIt()
    window.dispatchEvent(new Event('pageshow'))
    await flush()
    expect(reload).toHaveBeenCalledOnce()
  })

  it('checks at most every 30 s, and polls every 5 minutes', async () => {
    mountIt()
    window.dispatchEvent(new Event('focus'))
    document.dispatchEvent(new Event('visibilitychange'))
    await flush()
    expect(fetch).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(MIN_GAP_MS)
    window.dispatchEvent(new Event('focus'))
    await flush()
    expect(fetch).toHaveBeenCalledTimes(2)
    vi.advanceTimersByTime(5 * 60_000)
    await flush()
    expect(fetch).toHaveBeenCalledTimes(3)
  })

  it('shows the banner when busy, then reloads on the next safe return', async () => {
    live = '/assets/index-new.js'
    document.getElementById('app').insertAdjacentHTML('beforeend', '<div id="sheet" role="dialog"></div>')
    const { updateReady } = mountIt()
    document.dispatchEvent(new Event('visibilitychange'))
    await flush()
    expect(updateReady.value).toBe(true)
    expect(reload).not.toHaveBeenCalled()
    document.getElementById('sheet').remove()
    vi.advanceTimersByTime(5 * 60_000) // the poll doesn't reload mid-read
    await flush()
    expect(reload).not.toHaveBeenCalled()
    document.dispatchEvent(new Event('visibilitychange'))
    await flush()
    expect(reload).toHaveBeenCalledOnce()
  })

  it("doesn't reload twice for the same build within a minute", async () => {
    live = '/assets/index-new.js'
    noteReload(live, sessionStorage)
    const { updateReady } = mountIt()
    window.dispatchEvent(new Event('focus'))
    await flush()
    expect(reload).not.toHaveBeenCalled()
    expect(updateReady.value).toBe(true)
  })

  it('stays quiet when offline', async () => {
    globalThis.fetch = vi.fn(async () => {
      throw new TypeError('offline')
    })
    const { updateReady } = mountIt()
    window.dispatchEvent(new Event('focus'))
    await flush()
    expect(updateReady.value).toBe(false)
    expect(reload).not.toHaveBeenCalled()
  })
})
