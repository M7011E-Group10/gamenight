import { getAccessToken } from './auth.js'

const apiBase = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '')
const nightId = window.__GAMENIGHT_CONFIG__?.nightId || import.meta.env.VITE_NIGHT_ID

function authHeaders() {
  const token = getAccessToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

async function request(path, options = {}) {
  const response = await fetch(`${apiBase}${path}`, {
    ...options,
    headers: {
      Accept: 'application/json',
      ...authHeaders(),
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...options.headers,
    },
  })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    const error = new Error(payload.detail || `Begäran misslyckades (${response.status})`)
    error.status = response.status
    throw error
  }
  return response.status === 204 ? null : response.json()
}

function configuredNight(gameNight = null) {
  const selectedId = nightId || gameNight?.id
  if (!selectedId) {
    throw new Error('Det finns ingen aktiv game night att visa.')
  }
  const eventDate = gameNight?.date ? new Date(gameNight.date) : new Date()
  if (Number.isNaN(eventDate.getTime())) {
    throw new Error('Game-nightens datum är ogiltigt.')
  }
  const votingClosesAt = new Date(eventDate.getTime() - 60 * 60 * 1000)
  return {
    id: selectedId,
    title: gameNight?.title || 'Game Night',
    displayDate: new Intl.DateTimeFormat('sv-SE', {
      weekday: 'long',
      day: 'numeric',
      month: 'short',
    }).format(eventDate),
    startTime: new Intl.DateTimeFormat('sv-SE', {
      hour: '2-digit',
      minute: '2-digit',
    }).format(eventDate),
    closesTime: new Intl.DateTimeFormat('sv-SE', {
      hour: '2-digit',
      minute: '2-digit',
    }).format(votingClosesAt),
    votingClosesAt: votingClosesAt.toISOString(),
  }
}

function defaultGameNight(nights) {
  const now = Date.now()
  return (
    nights
      .filter((item) => new Date(item.date).getTime() >= now)
      .sort((left, right) => new Date(left.date) - new Date(right.date))[0] ||
    nights[0] ||
    null
  )
}

export async function loadDashboard(selectedNightId = null) {
  let gameNight = null
  let nights = []
  const requestedNightId = selectedNightId || nightId
  if (!requestedNightId) {
    nights = await request('/api/nights')
    if (!Array.isArray(nights)) {
      throw new Error('Game-night API returnerade ett oväntat svar')
    }
    gameNight = defaultGameNight(nights)
    if (!gameNight) {
      const error = new Error('Ingen game night finns ännu.')
      error.status = 404
      throw error
    }
  } else {
    gameNight = await request(`/api/nights/${encodeURIComponent(requestedNightId)}`)
    nights = await request('/api/nights')
  }
  const night = configuredNight(gameNight)
  const [nominations, tally, myVote] = await Promise.all([
    request(`/api/nominations?night_id=${encodeURIComponent(night.id)}`),
    request(`/api/votes?night_id=${encodeURIComponent(night.id)}`),
    request(`/api/votes/me?night_id=${encodeURIComponent(night.id)}`).catch((error) => {
      if (error.status === 404) return null
      throw error
    }),
  ])

  return {
    nights,
    night,
    nominations,
    votes: Object.fromEntries(
      tally.candidates.map((candidate) => [candidate.nomination_id, candidate.vote_count])
    ),
    totalVotes: tally.total_votes,
    myVote: myVote?.nomination_id || null,
  }
}

export function listGameNights() {
  return request('/api/nights')
}

export function createGameNight({ title, date, location = '', description = '' }) {
  return request('/api/nights', {
    method: 'POST',
    body: JSON.stringify({
      title,
      date,
      location: location || null,
      description: description || null,
    }),
  })
}

export function castVote(currentNightId, nominationId) {
  return request('/api/votes', {
    method: 'POST',
    body: JSON.stringify({ night_id: currentNightId, nomination_id: nominationId }),
  })
}

export function searchGames(query) {
  return request(`/api/nominations/games/search?q=${encodeURIComponent(query)}&limit=8`)
}

export function createNomination(currentNightId, game) {
  return request('/api/nominations', {
    method: 'POST',
    body: JSON.stringify({
      night_id: currentNightId,
      steam_app_id: game.steam_app_id,
    }),
  })
}

function parseEventBlock(block) {
  const lines = block.split('\n')
  const eventType = lines.find((line) => line.startsWith('event:'))?.slice(6).trim()
  const dataLine = lines.find((line) => line.startsWith('data:'))?.slice(5).trim()
  if (!eventType || !dataLine) return null
  try {
    return { eventType, event: JSON.parse(dataLine) }
  } catch (error) {
    console.error('Invalid live event payload', error)
    return null
  }
}

export function connectToLiveUpdates(currentNightId, onEvent) {
  const controller = new AbortController()

  async function connect() {
    try {
      const response = await fetch(
        `${apiBase}/api/live/stream?night_id=${encodeURIComponent(currentNightId)}`,
        { headers: authHeaders(), signal: controller.signal }
      )
      if (!response.ok || !response.body) {
        throw new Error(`Liveflödet svarade ${response.status}`)
      }

      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      while (!controller.signal.aborted) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const blocks = buffer.split('\n\n')
        buffer = blocks.pop() || ''
        blocks.forEach((block) => {
          const parsed = parseEventBlock(block)
          if (parsed) onEvent(parsed)
        })
      }
    } catch (error) {
      if (error.name !== 'AbortError') {
        console.error('Live update connection failed', error)
      }
    }
  }

  connect()
  return () => controller.abort()
}