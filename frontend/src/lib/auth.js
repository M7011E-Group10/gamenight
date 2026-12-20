const runtimeConfig = window.__GAMENIGHT_CONFIG__ || {}
const clientId =
  runtimeConfig.keycloakClientId ||
  import.meta.env.VITE_KEYCLOAK_CLIENT_ID ||
  'gamenight-api'
const realm =
  runtimeConfig.keycloakRealm ||
  import.meta.env.VITE_KEYCLOAK_REALM ||
  'gamenight'
const keycloakUrl = (
  runtimeConfig.keycloakUrl ||
  import.meta.env.VITE_KEYCLOAK_URL ||
  `${window.location.protocol}//${window.location.hostname}:9090`
).replace(/\/$/, '')

let initialization

function base64Url(bytes) {
  return btoa(String.fromCharCode(...bytes))
    .replaceAll('+', '-')
    .replaceAll('/', '_')
    .replace(/=+$/, '')
}

function randomString(length = 64) {
  return base64Url(crypto.getRandomValues(new Uint8Array(length)))
}

async function pkceChallenge(verifier) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))
  return base64Url(new Uint8Array(digest))
}

function redirectUri() {
  return `${window.location.origin}${window.location.pathname}`
}

async function exchangeCode(code, verifier) {
  const response = await fetch(
    `${keycloakUrl}/realms/${realm}/protocol/openid-connect/token`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        grant_type: 'authorization_code',
        client_id: clientId,
        code,
        redirect_uri: redirectUri(),
        code_verifier: verifier,
      }),
    }
  )
  const payload = await response.json().catch(() => ({}))
  if (!response.ok || !payload.access_token) {
    throw new Error(payload.error_description || 'Inloggningen kunde inte slutföras')
  }
  window.localStorage.setItem('gamenight_access_token', payload.access_token)
  if (payload.refresh_token) {
    window.localStorage.setItem('gamenight_refresh_token', payload.refresh_token)
  }
  if (payload.id_token) {
    window.localStorage.setItem('gamenight_id_token', payload.id_token)
  }
}

export function getAccessToken() {
  return window.localStorage.getItem('gamenight_access_token')
}

export function hasRealmRole(role) {
  const token = getAccessToken()
  if (!token) return false
  try {
    const payload = JSON.parse(
      atob(token.split('.')[1].replaceAll('-', '+').replaceAll('_', '/'))
    )
    return payload.realm_access?.roles?.includes(role) === true
  } catch {
    return false
  }
}

export async function initializeAuth() {
  if (!initialization) {
    initialization = (async () => {
      const parameters = new URLSearchParams(window.location.search)
      const code = parameters.get('code')
      if (!code) return Boolean(getAccessToken())

      const state = parameters.get('state')
      const expectedState = window.sessionStorage.getItem('gamenight_oauth_state')
      const verifier = window.sessionStorage.getItem('gamenight_pkce_verifier')
      if (!state || state !== expectedState || !verifier) {
        throw new Error('OAuth-svaret kunde inte verifieras')
      }

      await exchangeCode(code, verifier)
      window.sessionStorage.removeItem('gamenight_oauth_state')
      window.sessionStorage.removeItem('gamenight_pkce_verifier')
      window.history.replaceState({}, '', redirectUri())
      return true
    })()
  }
  return initialization
}

export async function startLogin() {
  const verifier = randomString()
  const state = randomString(24)
  window.sessionStorage.setItem('gamenight_pkce_verifier', verifier)
  window.sessionStorage.setItem('gamenight_oauth_state', state)

  const parameters = new URLSearchParams({
    client_id: clientId,
    redirect_uri: redirectUri(),
    response_type: 'code',
    scope: 'openid profile email',
    state,
    code_challenge: await pkceChallenge(verifier),
    code_challenge_method: 'S256',
  })
  window.location.assign(
    `${keycloakUrl}/realms/${realm}/protocol/openid-connect/auth?${parameters}`
  )
}

export function logout() {
  const idToken = window.localStorage.getItem('gamenight_id_token')
  window.localStorage.removeItem('gamenight_access_token')
  window.localStorage.removeItem('gamenight_refresh_token')
  window.localStorage.removeItem('gamenight_id_token')
  const parameters = new URLSearchParams({
    post_logout_redirect_uri: redirectUri(),
    client_id: clientId,
  })
  if (idToken) parameters.set('id_token_hint', idToken)
  window.location.assign(
    `${keycloakUrl}/realms/${realm}/protocol/openid-connect/logout?${parameters}`
  )
}