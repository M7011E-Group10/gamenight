import {render, screen, waitFor, within} from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {beforeEach, describe, expect, it, vi} from 'vitest'
import GameNightApp from './App.jsx'
import {
  castVote,
  connectToLiveUpdates,
  createGameNight,
  createNomination,
  listGameNights,
  loadDashboard,
  searchGames,
} from './lib/api.js'
import {initializeAuth, logout, startLogin} from './lib/auth.js'

vi.mock('./lib/auth.js', () => ({
  initializeAuth: vi.fn(),
  startLogin: vi.fn(),
  logout: vi.fn(),
}))

vi.mock('./lib/api.js', () => ({
  castVote: vi.fn(),
  connectToLiveUpdates: vi.fn(),
  createNomination: vi.fn(),
  createGameNight: vi.fn(),
  listGameNights: vi.fn(),
  loadDashboard: vi.fn(),
  searchGames: vi.fn(),
}))

const nominations = [
  {
    id: 'helldivers',
    night_id: 'night-1',
    steam_app_id: 553850,
    game_name: 'Helldivers 2',
    nominated_by_name: 'Albin',
  },
  {
    id: 'hades',
    night_id: 'night-1',
    steam_app_id: 1145360,
    game_name: 'Hades',
    nominated_by_name: 'Elias',
  },
]

const dashboard = {
  nights: [
    {
      id: 'night-1',
      title: 'Fredagens game night',
      date: '2099-12-12T19:00:00.000Z',
    },
    {
      id: 'night-2',
      title: 'Söndagssession',
      date: '2099-12-14T18:00:00.000Z',
    },
  ],
  night: {
    id: 'night-1',
    displayDate: 'lördag 12 dec.',
    startTime: '19:00',
    closesTime: '18:00',
    votingClosesAt: '2099-12-12T18:00:00.000Z',
  },
  nominations,
  votes: {
    helldivers: 2,
    hades: 1,
  },
  totalVotes: 3,
  myVote: 'helldivers',
}

describe('GameNightApp', () => {
  beforeEach(() => {
    initializeAuth.mockResolvedValue(true)
    startLogin.mockResolvedValue()
    loadDashboard.mockResolvedValue(dashboard)
    connectToLiveUpdates.mockReturnValue(vi.fn())
    castVote.mockResolvedValue({})
    createNomination.mockResolvedValue({
      id: 'elden-ring',
      night_id: 'night-1',
      steam_app_id: 1245620,
      game_name: 'Elden Ring',
      nominated_by_name: 'Du',
    })
    createGameNight.mockResolvedValue({})
    listGameNights.mockResolvedValue(dashboard.nights)
    searchGames.mockResolvedValue([
      { steam_app_id: 1245620, name: 'Elden Ring' },
    ])
    window.scrollTo = vi.fn()
  })

  it('shows Keycloak login when the user is not authenticated', async () => {
    initializeAuth.mockResolvedValue(false)

    render(<GameNightApp />)

    expect(await screen.findByRole('heading', {
      name: 'Logga in för att fortsätta',
    })).toBeInTheDocument()
    const loginButton = screen.getByRole('button', {
      name: 'Logga in med Keycloak',
    })
    await userEvent.click(loginButton)
    expect(startLogin).toHaveBeenCalledOnce()
  })

  it('renders dashboard data and calculates the current leader', async () => {
    render(<GameNightApp />)

    expect(await screen.findByRole('heading', {
      name: 'Redo för game night?',
    })).toBeInTheDocument()
    expect(screen.getAllByText('Helldivers 2')).toHaveLength(2)
    const leader = screen.getByText('Ledande just nu').closest('.activity-leader')
    expect(within(leader).getByText('Helldivers 2')).toBeInTheDocument()
    expect(within(leader).getByText('67%')).toBeInTheDocument()
    // The stream is opened in an effect that can run just after the render.
    await waitFor(() => {
      expect(connectToLiveUpdates).toHaveBeenCalledWith(
        'night-1',
        expect.any(Function)
      )
    })
  })

  it('casts a different vote and refreshes the tally', async () => {
    const updatedDashboard = {
      ...dashboard,
      votes: { helldivers: 1, hades: 2 },
      myVote: 'hades',
    }
    loadDashboard
      .mockResolvedValueOnce(dashboard)
      .mockResolvedValueOnce(updatedDashboard)
    const user = userEvent.setup()

    render(<GameNightApp />)
    const hadesCard = (await screen.findByRole('heading', {
      name: 'Hades',
    })).closest('article')
    await user.click(within(hadesCard).getByRole('button', { name: 'Rösta' }))

    await waitFor(() => {
      expect(castVote).toHaveBeenCalledWith('night-1', 'hades')
    })
    expect(await screen.findByText('Din röst har uppdaterats.')).toBeInTheDocument()
    expect(within(hadesCard).getByRole('button', { name: 'Din röst' })).toBeDisabled()
  })

  it('keeps nomination creation on the Nomineringar page', async () => {
    const user = userEvent.setup()
    render(<GameNightApp />)

    await screen.findByRole('heading', { name: 'Redo för game night?' })
    await user.click(screen.getByRole('button', { name: 'Nomineringar' }))
    await user.click(screen.getByRole('button', { name: /Nominera spel/ }))
    await user.type(
      screen.getByPlaceholderText('Sök efter spelnamn...'),
      'Elden'
    )

    const result = await screen.findByRole('button', {
      name: /Elden Ring/,
    })
    await user.click(result)

    expect(searchGames).toHaveBeenCalledWith('Elden')
    expect(createNomination).toHaveBeenCalledWith('night-1', {
      steam_app_id: 1245620,
      name: 'Elden Ring',
    })
    expect(await screen.findByText('Elden Ring har nominerats.')).toBeInTheDocument()
  })

  it('lets a member create the first game night', async () => {
    const noNight = new Error('Ingen game night finns ännu.')
    noNight.status = 404
    loadDashboard
      .mockRejectedValueOnce(noNight)
      .mockResolvedValueOnce(dashboard)
    const user = userEvent.setup()

    render(<GameNightApp />)

    await user.click(await screen.findByRole('button', {
      name: 'Föreslå datum',
    }))
    await user.clear(screen.getByLabelText('Titel'))
    await user.type(screen.getByLabelText('Titel'), 'Spelkväll')
    await user.type(screen.getByLabelText('Datum och tid'), '2099-12-12T19:00')
    await user.type(screen.getByLabelText('Plats'), 'Discord')
    await user.click(screen.getByRole('button', { name: 'Skapa' }))

    expect(createGameNight).toHaveBeenCalledWith({
      title: 'Spelkväll',
      date: new Date('2099-12-12T19:00').toISOString(),
      location: 'Discord',
    })
    expect(await screen.findByRole('heading', {
      name: 'Redo för game night?',
    })).toBeInTheDocument()
  })

  it('keeps backend failures visible instead of rendering an empty dashboard', async () => {
    loadDashboard.mockRejectedValue(new Error('Begäran misslyckades (500)'))

    render(<GameNightApp />)

    expect(await screen.findByRole('heading', {
      name: 'Game Night kunde inte hämtas',
    })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Försök igen' })).toBeInTheDocument()
  })

  it('switches between existing game-night dates', async () => {
    const secondDashboard = {
      ...dashboard,
      night: { ...dashboard.night, id: 'night-2' },
      nominations: [],
      votes: {},
      totalVotes: 0,
      myVote: null,
    }
    loadDashboard
      .mockResolvedValueOnce(dashboard)
      .mockResolvedValueOnce(secondDashboard)
    const user = userEvent.setup()

    render(<GameNightApp />)
    await screen.findByRole('heading', { name: 'Redo för game night?' })
    await user.click(screen.getByRole('button', { name: 'Schema' }))
    await user.click(screen.getByRole('button', { name: /Söndagssession/ }))

    expect(loadDashboard).toHaveBeenLastCalledWith('night-2')
  })

  it('logs out from the sidebar', async () => {
    const user = userEvent.setup()
    render(<GameNightApp />)

    await screen.findByRole('heading', { name: 'Redo för game night?' })
    await user.click(screen.getByRole('button', { name: 'Logga ut' }))

    expect(logout).toHaveBeenCalledOnce()
  })
})