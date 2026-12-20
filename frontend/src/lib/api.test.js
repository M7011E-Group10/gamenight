import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'

vi.mock('./auth.js', () => ({
  getAccessToken: () => 'access-token',
}))

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: vi.fn().mockResolvedValue(body),
  }
}

describe('GameNight API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_NIGHT_ID', 'night-1')
    vi.stubGlobal('fetch', vi.fn())
  })

  afterEach(() => {
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
    vi.resetModules()
  })

  it('loads nominations, tallies and the current vote', async () => {
    const fetchMock = vi.mocked(fetch)
    fetchMock
      .mockResolvedValueOnce(jsonResponse({
        id: 'night-1',
        title: 'Friday',
        date: '2099-12-12T19:00:00Z',
      }))
      .mockResolvedValueOnce(jsonResponse([
        { id: 'night-1', title: 'Friday', date: '2099-12-12T19:00:00Z' },
      ]))
      .mockResolvedValueOnce(jsonResponse([
        { id: 'nomination-1', game_name: 'Hades' },
      ]))
      .mockResolvedValueOnce(jsonResponse({
        total_votes: 3,
        candidates: [
          { nomination_id: 'nomination-1', vote_count: 3 },
        ],
      }))
      .mockResolvedValueOnce(jsonResponse({
        nomination_id: 'nomination-1',
      }))

    const { loadDashboard } = await import('./api.js')
    const dashboard = await loadDashboard()

    expect(fetchMock).toHaveBeenCalledTimes(5)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/nights/night-1')
    expect(fetchMock.mock.calls[1][0]).toBe('/api/nights')
    expect(fetchMock.mock.calls[2][0]).toContain('/api/nominations?night_id=night-1')
    expect(fetchMock.mock.calls[3][0]).toContain('/api/votes?night_id=night-1')
    expect(fetchMock.mock.calls[4][0]).toContain('/api/votes/me?night_id=night-1')
    expect(dashboard).toMatchObject({
      night: { id: 'night-1' },
      votes: { 'nomination-1': 3 },
      totalVotes: 3,
      myVote: 'nomination-1',
    })
    expect(fetchMock.mock.calls[2][1].headers).toMatchObject({
      Accept: 'application/json',
      Authorization: 'Bearer access-token',
    })
  })

  it('treats a missing personal vote as no selection', async () => {
    const fetchMock = vi.mocked(fetch)
    fetchMock
      .mockResolvedValueOnce(jsonResponse({
        id: 'night-1',
        date: '2099-12-12T19:00:00Z',
      }))
      .mockResolvedValueOnce(jsonResponse([
        { id: 'night-1', date: '2099-12-12T19:00:00Z' },
      ]))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse({ total_votes: 0, candidates: [] }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Vote not found' }, 404))

    const { loadDashboard } = await import('./api.js')
    const dashboard = await loadDashboard()

    expect(dashboard.myVote).toBeNull()
  })

  it('selects the newest night when no night id is configured', async () => {
    vi.stubEnv('VITE_NIGHT_ID', '')
    const fetchMock = vi.mocked(fetch)
    fetchMock
      .mockResolvedValueOnce(jsonResponse([
        { id: 'latest-night', date: '2099-12-12T19:00:00Z' },
      ]))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse({ total_votes: 0, candidates: [] }))
      .mockResolvedValueOnce(jsonResponse({}, 404))

    const { loadDashboard } = await import('./api.js')
    const dashboard = await loadDashboard()

    expect(fetchMock.mock.calls[0][0]).toBe('/api/nights')
    expect(dashboard.night.id).toBe('latest-night')
    expect(fetchMock.mock.calls[1][0]).toContain('night_id=latest-night')
    expect(dashboard.nights).toHaveLength(1)
  })

  it('loads a selected night and all available dates', async () => {
    vi.stubEnv('VITE_NIGHT_ID', '')
    const fetchMock = vi.mocked(fetch)
    fetchMock
      .mockResolvedValueOnce(jsonResponse({
        id: 'night-2',
        date: '2099-12-14T18:00:00Z',
      }))
      .mockResolvedValueOnce(jsonResponse([
        { id: 'night-1', date: '2099-12-12T19:00:00Z' },
        { id: 'night-2', date: '2099-12-14T18:00:00Z' },
      ]))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse({ total_votes: 0, candidates: [] }))
      .mockResolvedValueOnce(jsonResponse({}, 404))

    const { loadDashboard } = await import('./api.js')
    const dashboard = await loadDashboard('night-2')

    expect(fetchMock.mock.calls[0][0]).toBe('/api/nights/night-2')
    expect(dashboard.night.id).toBe('night-2')
    expect(dashboard.nights).toHaveLength(2)
  })

  it('rejects metadata responses from the nights endpoint', async () => {
    vi.stubEnv('VITE_NIGHT_ID', '')
    vi.mocked(fetch).mockResolvedValueOnce(
      jsonResponse({ service: 'game-night-service', prefix: '/api/nights' })
    )

    const { loadDashboard } = await import('./api.js')

    await expect(loadDashboard()).rejects.toThrow(
      'Game-night API returnerade ett oväntat svar'
    )
  })

  it('creates a game night with the backend request shape', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ id: 'night-1' }, 201))

    const { createGameNight } = await import('./api.js')
    await createGameNight({
      title: 'Friday',
      date: '2099-12-12T19:00:00.000Z',
      location: 'Discord',
    })

    expect(fetch).toHaveBeenCalledWith('/api/nights', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({
        title: 'Friday',
        date: '2099-12-12T19:00:00.000Z',
        location: 'Discord',
        description: null,
      }),
    }))
  })

  it('casts a vote with the backend request shape', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({
      nomination_id: 'nomination-2',
    }))

    const { castVote } = await import('./api.js')
    await castVote('night-1', 'nomination-2')

    expect(fetch).toHaveBeenCalledWith('/api/votes', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({
        night_id: 'night-1',
        nomination_id: 'nomination-2',
      }),
    }))
  })

  it('reports backend validation failures with their status', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(
      jsonResponse({ detail: 'This game is already nominated' }, 409)
    )

    const { createNomination } = await import('./api.js')
    await expect(createNomination('night-1', {
      steam_app_id: 1145360,
      name: 'Hades',
    })).rejects.toMatchObject({
      message: 'This game is already nominated',
      status: 409,
    })
  })
})