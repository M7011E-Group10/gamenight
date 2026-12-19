import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'

describe('Keycloak authentication', () => {
  beforeEach(() => {
    vi.resetModules()
    localStorage.clear()
    sessionStorage.clear()
    vi.stubGlobal('fetch', vi.fn())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('recognizes an existing access token', async () => {
    localStorage.setItem('gamenight_access_token', 'stored-token')

    const { initializeAuth, getAccessToken } = await import('./auth.js')

    await expect(initializeAuth()).resolves.toBe(true)
    expect(getAccessToken()).toBe('stored-token')
  })

  it('rejects a callback with mismatched OAuth state', async () => {
    window.history.replaceState({}, '', '/?code=callback-code&state=wrong-state')
    sessionStorage.setItem('gamenight_oauth_state', 'expected-state')
    sessionStorage.setItem('gamenight_pkce_verifier', 'verifier')

    const { initializeAuth } = await import('./auth.js')

    await expect(initializeAuth()).rejects.toThrow(
      'OAuth-svaret kunde inte verifieras'
    )
    expect(fetch).not.toHaveBeenCalled()
  })

  it('detects realm roles from the access token', async () => {
    const payload = btoa(JSON.stringify({
      realm_access: { roles: ['member', 'host'] },
    })).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
    localStorage.setItem('gamenight_access_token', `header.${payload}.signature`)

    const { hasRealmRole } = await import('./auth.js')

    expect(hasRealmRole('host')).toBe(true)
    expect(hasRealmRole('admin')).toBe(false)
  })
})