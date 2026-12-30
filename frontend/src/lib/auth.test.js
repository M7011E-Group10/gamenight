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

  it('treats a malformed access token as having no roles', async () => {
    localStorage.setItem('gamenight_access_token', 'not-a-jwt')

    const { hasRealmRole } = await import('./auth.js')

    expect(hasRealmRole('host')).toBe(false)
  })

  describe('returning from Keycloak with a valid callback', () => {
    beforeEach(() => {
      window.history.replaceState({}, '', '/?code=callback-code&state=expected-state')
      sessionStorage.setItem('gamenight_oauth_state', 'expected-state')
      sessionStorage.setItem('gamenight_pkce_verifier', 'verifier')
    })

    afterEach(() => {
      window.history.replaceState({}, '', '/')
    })

    it('exchanges the code and stores the tokens', async () => {
      fetch.mockResolvedValue({
        ok: true,
        json: async () => ({
          access_token: 'access',
          refresh_token: 'refresh',
          id_token: 'id',
        }),
      })

      const { initializeAuth } = await import('./auth.js')
      await expect(initializeAuth()).resolves.toBe(true)

      const [url, options] = fetch.mock.calls[0]
      expect(url).toMatch(/\/realms\/gamenight\/protocol\/openid-connect\/token$/)
      expect(Object.fromEntries(options.body)).toMatchObject({
        grant_type: 'authorization_code',
        code: 'callback-code',
        code_verifier: 'verifier',
      })
      expect(localStorage.getItem('gamenight_access_token')).toBe('access')
      expect(localStorage.getItem('gamenight_refresh_token')).toBe('refresh')
      expect(localStorage.getItem('gamenight_id_token')).toBe('id')
    })

    it('removes the one-time code and PKCE secrets afterwards', async () => {
      fetch.mockResolvedValue({
        ok: true,
        json: async () => ({ access_token: 'access' }),
      })

      const { initializeAuth } = await import('./auth.js')
      await initializeAuth()

      expect(window.location.search).toBe('')
      expect(sessionStorage.getItem('gamenight_oauth_state')).toBeNull()
      expect(sessionStorage.getItem('gamenight_pkce_verifier')).toBeNull()
    })

    it('reports why Keycloak refused the code and stores no token', async () => {
      fetch.mockResolvedValue({
        ok: false,
        json: async () => ({ error_description: 'Code not valid' }),
      })

      const { initializeAuth } = await import('./auth.js')

      await expect(initializeAuth()).rejects.toThrow('Code not valid')
      expect(localStorage.getItem('gamenight_access_token')).toBeNull()
    })
  })

  describe('redirects to Keycloak', () => {
    let assign

    beforeEach(() => {
      // jsdom cannot navigate, so record where the browser would have gone.
      assign = vi.fn()
      vi.stubGlobal('location', {
        protocol: 'http:',
        hostname: 'localhost',
        origin: 'http://localhost',
        pathname: '/',
        search: '',
        assign,
      })
    })

    it('starts login with a PKCE challenge derived from the stored verifier', async () => {
      const { startLogin } = await import('./auth.js')
      await startLogin()

      const url = new URL(assign.mock.calls[0][0])
      const verifier = sessionStorage.getItem('gamenight_pkce_verifier')
      const digest = await crypto.subtle.digest(
        'SHA-256',
        new TextEncoder().encode(verifier)
      )
      expect(url.pathname).toBe('/realms/gamenight/protocol/openid-connect/auth')
      expect(url.searchParams.get('code_challenge_method')).toBe('S256')
      expect(url.searchParams.get('code_challenge')).toBe(
        Buffer.from(digest).toString('base64url')
      )
      expect(url.searchParams.get('state')).toBe(
        sessionStorage.getItem('gamenight_oauth_state')
      )
    })

    it('clears every token on logout and ends the Keycloak session', async () => {
      localStorage.setItem('gamenight_access_token', 'access')
      localStorage.setItem('gamenight_refresh_token', 'refresh')
      localStorage.setItem('gamenight_id_token', 'id')

      const { logout } = await import('./auth.js')
      logout()

      expect(localStorage).toHaveLength(0)
      const url = new URL(assign.mock.calls[0][0])
      expect(url.pathname).toBe('/realms/gamenight/protocol/openid-connect/logout')
      expect(url.searchParams.get('id_token_hint')).toBe('id')
    })
  })
})
