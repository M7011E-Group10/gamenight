import { useEffect, useMemo, useState } from 'react'
import './App.css'
import {
  castVote,
  connectToLiveUpdates,
  createGameNight,
  createNomination,
  listGameNights,
  loadDashboard,
  searchGames,
} from './lib/api.js'
import { initializeAuth, logout, startLogin } from './lib/auth.js'

function formatCountdown(isoDate) {
  if (!isoDate) return 'Inte satt'
  const milliseconds = new Date(isoDate).getTime() - Date.now()
  if (milliseconds <= 0) return 'Stängd'
  const hours = Math.floor(milliseconds / 3_600_000)
  const days = Math.floor(hours / 24)
  const remainingHours = hours % 24
  return days > 0 ? `${days}d ${remainingHours}h` : `${remainingHours}h`
}

function GameIcon({ name, size = 20 }) {
  const paths = {
    home: <><path d="m3 10 9-7 9 7" /><path d="M5 9v11h14V9" /><path d="M9 20v-6h6v6" /></>,
    sparkles: <><path d="m12 3 1.4 4.1L17.5 8.5l-4.1 1.4L12 14l-1.4-4.1-4.1-1.4 4.1-1.4L12 3Z" /><path d="m19 13 .9 2.6 2.6.9-2.6.9L19 20l-.9-2.6-2.6-.9 2.6-.9L19 13Z" /></>,
    vote: <><path d="M4 4h16v16H4z" /><path d="m8 12 2.5 2.5L16 9" /></>,
    calendar: <><path d="M5 3v3M19 3v3M3 9h18" /><rect x="3" y="5" width="18" height="16" rx="2" /></>,
    trophy: <><path d="M8 4h8v5a4 4 0 0 1-8 0V4Z" /><path d="M8 6H5v2a3 3 0 0 0 3 3M16 6h3v2a3 3 0 0 1-3 3M12 13v4M8 21h8M9 17h6v4" /></>,
    search: <><circle cx="11" cy="11" r="7" /><path d="m20 20-4-4" /></>,
    bell: <><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" /></>,
    plus: <path d="M12 5v14M5 12h14" />,
    clock: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
    users: <><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" /><circle cx="9" cy="7" r="4" /><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75" /></>,
    check: <path d="m5 12 4 4L19 6" />,
    arrow: <><path d="M5 12h14M13 6l6 6-6 6" /></>,
    game: <><path d="M7 8h10a5 5 0 0 1 4.8 6.4l-1 3.5a2 2 0 0 1-3.3.8L15 16H9l-2.5 2.7a2 2 0 0 1-3.3-.8l-1-3.5A5 5 0 0 1 7 8Z" /><path d="M7 12v3M5.5 13.5h3M16 12.5h.01M18 14.5h.01" /></>,
    activity: <path d="M3 12h4l3-8 4 16 3-8h4" />,
  }

  return (
    <svg
      className="icon"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name]}
    </svg>
  )
}

function UserAvatar({ initials, color }) {
  return (
    <span className="avatar" style={{ '--avatar-color': color }}>
      {initials}
    </span>
  )
}

function MainNavigation({ activePage, onNavigate, nominationCount, night }) {
  const links = [
    ['overview', 'Översikt', 'home'],
    ['vote', 'Rösta', 'vote'],
    ['nominations', 'Nomineringar', 'sparkles'],
    ['schedule', 'Schema', 'calendar'],
  ]

  return (
    <aside className="sidebar">
      <button className="brand" onClick={() => onNavigate('overview')} aria-label="Gå till översikten">
        <span className="brand-mark"><GameIcon name="game" size={22} /></span>
        <span>Game<span>Night</span></span>
      </button>

      <nav className="main-nav" aria-label="Huvudmeny">
        <p className="nav-label">Meny</p>
        {links.map(([id, label, icon]) => (
          <button
            key={id}
            className={`nav-item ${activePage === id ? 'is-active' : ''}`}
            onClick={() => onNavigate(id)}
          >
            <GameIcon name={icon} />
            <span>{label}</span>
            {id === 'vote' && nominationCount > 0 && (
              <span className="nav-badge">{nominationCount}</span>
            )}
          </button>
        ))}
      </nav>

      <div className="sidebar-event">
        <span className="event-dot" />
        <div>
          <strong>Nästa game night</strong>
          <p>{night ? `${night.displayDate} ${night.startTime}` : 'Ingen planerad träff'}</p>
        </div>
      </div>

      <div className="sidebar-footer">
        <UserAvatar initials="GN" color="#d8f36a" />
        <div>
          <strong>Inloggad</strong>
          <span>GameNight-medlem</span>
        </div>
      </div>
    </aside>
  )
}

function GameNightHeader({ onSearch, onLogout }) {
  return (
    <header className="topbar">
      <label className="search-box">
        <GameIcon name="search" size={18} />
        <input onChange={(event) => onSearch(event.target.value)} placeholder="Sök efter spel..." />
        <kbd>⌘ K</kbd>
      </label>
      <button className="logout-button" onClick={onLogout}>Logga ut</button>
    </header>
  )
}

function NightSummaryCard({ icon, label, value, meta }) {
  return (
    <article className="stat-card">
      <span className="stat-icon"><GameIcon name={icon} size={19} /></span>
      <div>
        <p>{label}</p>
        <strong>{value}</strong>
        <span>{meta}</span>
      </div>
    </article>
  )
}

function CurrentNightBanner({ night, onVote }) {
  return (
    <section className="night-hero">
      <div className="night-hero__content">
        <span className="eyebrow eyebrow--light"><span className="live-dot" /> Omröstning pågår</span>
        <h2>Veckans <br />Game Night</h2>
        <p>Rösta på spelet du vill spela med gänget. Vinnaren låses när röstningen stänger.</p>
        <div className="hero-meta">
          <span><GameIcon name="calendar" size={16} /> {night.displayDate}</span>
          <span><GameIcon name="clock" size={16} /> {night.startTime}</span>
          <span><GameIcon name="users" size={16} /> Aktiv omröstning</span>
        </div>
        <button className="button button--lime" onClick={onVote}>
          Lägg din röst
          <GameIcon name="arrow" size={18} />
        </button>
      </div>
      <div className="night-hero__visual" aria-hidden="true">
        <GameIcon name="game" size={72} />
        <strong>{night.displayDate} {night.startTime}</strong>
        <span>{night.title}</span>
      </div>
    </section>
  )
}

function NominationCard({ nomination, votes, totalVotes, selected, onVote, disabled }) {
  const percentage = totalVotes ? Math.round((votes / totalVotes) * 100) : 0

  return (
    <article className={`game-card ${selected ? 'game-card--selected' : ''}`}>
      <div className="game-card__image">
        <span className="game-placeholder"><GameIcon name="game" size={32} /></span>
        <span className="game-card__category">{nomination.category || 'PC'}</span>
        {selected && <span className="selected-check"><GameIcon name="check" size={15} /></span>}
      </div>
      <div className="game-card__body">
        <div className="game-card__heading">
          <div>
            <h3>{nomination.game_name}</h3>
            <p>Nominerad av {nomination.nominated_by_name}</p>
          </div>
          <strong>{percentage}%</strong>
        </div>
        <div className="vote-track" aria-label={`${votes} röster, ${percentage} procent`}>
          <span style={{ width: `${percentage}%` }} />
        </div>
        <div className="game-card__footer">
          <span><GameIcon name="users" size={14} /> {votes} röster</span>
          <button
            className={`vote-button ${selected ? 'is-selected' : ''}`}
            onClick={() => onVote(nomination.id)}
            disabled={disabled || selected}
          >
            {selected ? 'Din röst' : 'Rösta'}
          </button>
        </div>
      </div>
    </article>
  )
}

function NominationList({ nominations, votes, selectedVote, onVote, busy, search, night }) {
  const visible = nominations.filter((nomination) =>
    nomination.game_name.toLowerCase().includes(search.toLowerCase())
  )

  return (
    <section className="content-section candidates-section" id="voting">
      <div className="section-heading">
        <div>
          <span className="eyebrow">Veckans nominerade</span>
          <h2>Välj kvällens spel</h2>
          {night && <p className="selected-night-label">{night.displayDate} {night.startTime}</p>}
        </div>
        <span className="section-count">{nominations.length} spel</span>
      </div>
      {visible.length > 0 ? (
        <div className="game-grid">
          {visible.map((nomination) => (
            <NominationCard
              key={nomination.id}
              nomination={nomination}
              votes={votes[nomination.id] || 0}
              totalVotes={Object.values(votes).reduce((sum, count) => sum + count, 0)}
              selected={selectedVote === nomination.id}
              onVote={onVote}
              disabled={busy}
            />
          ))}
        </div>
      ) : (
        <div className="empty-state">
          <GameIcon name="search" size={28} />
          <strong>Inga spel matchar sökningen</strong>
          <p>Prova ett annat spelnamn.</p>
        </div>
      )}
    </section>
  )
}

function LiveActivityPanel({ activities, nominations, votes }) {
  const totalVotes = Object.values(votes).reduce((sum, count) => sum + count, 0)
  const leader = nominations
    .map((nomination) => ({
      name: nomination.game_name,
      votes: votes[nomination.id] || 0,
    }))
    .sort((left, right) => right.votes - left.votes || left.name.localeCompare(right.name))[0]
  const leaderPercentage = leader && totalVotes
    ? Math.round((leader.votes / totalVotes) * 100)
    : 0

  return (
    <aside className="activity-panel">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">Live</span>
          <h2>Aktivitet</h2>
        </div>
        <span className="live-label"><span /> Uppdateras</span>
      </div>
      <div className="activity-list">
        {activities.length === 0 && (
          <p className="activity-empty">Inga nya händelser ännu.</p>
        )}
        {activities.map((activity, index) => (
          <div className="activity-item" key={activity.id}>
            <span className={`activity-icon activity-icon--${activity.type}`}>
              <GameIcon name={activity.type === 'vote' ? 'check' : 'sparkles'} size={15} />
            </span>
            <div>
              <p>{activity.text}</p>
              <span>{activity.time}</span>
            </div>
            {index === 0 && <span className="activity-new">Ny</span>}
          </div>
        ))}
      </div>
      <div className="activity-leader">
        <div className="activity-leader__icon"><GameIcon name="trophy" /></div>
        <div>
          <span>Ledande just nu</span>
          <strong>{leader?.name || 'Inget spel ännu'}</strong>
        </div>
        <b>{leaderPercentage}%</b>
      </div>
    </aside>
  )
}

function GameNightDashboard({ data, votes, selectedVote, onVote, activities, busy, search }) {
  return (
    <>
      <section className="page-intro">
        <div>
          <p className="date-label">{data.night.displayDate}</p>
          <h1>Redo för game night?</h1>
          <p>Här är läget inför nästa spelkväll.</p>
        </div>
      </section>
      <CurrentNightBanner night={data.night} onVote={() => document.getElementById('voting')?.scrollIntoView({ behavior: 'smooth' })} />
      <section className="stats-grid" aria-label="Veckans statistik">
        <NightSummaryCard icon="sparkles" label="Nominerade spel" value={data.nominations.length} meta="Tillgängliga för röstning" />
        <NightSummaryCard icon="vote" label="Inlagda röster" value={data.totalVotes} meta="Registrerade röster" />
        <NightSummaryCard icon="clock" label="Röstningen stänger" value={formatCountdown(data.night.votingClosesAt)} meta={data.night.closesTime} />
      </section>
      <div className="dashboard-lower">
        <NominationList
          nominations={data.nominations}
          votes={votes}
          selectedVote={selectedVote}
          onVote={onVote}
          busy={busy}
          search={search}
          night={data.night}
        />
        <LiveActivityPanel
          activities={activities}
          nominations={data.nominations}
          votes={votes}
        />
      </div>
    </>
  )
}

function VoteAndNominationPage({
  page,
  nominations,
  votes,
  onNominate,
  onVote,
  selectedVote,
  night,
  nights,
  onCreateNight,
  onSelectNight,
}) {
  const pageCopy = {
    vote: {
      eyebrow: 'Din röst gör skillnad',
      title: 'Rösta på nästa spel',
      description: 'Du kan byta kandidat fram till att röstningen stänger.',
    },
    nominations: {
      eyebrow: 'Förslå nästa hit',
      title: 'Nomineringar',
      description: 'Utforska spelgängets aktuella förslag eller lägg till ett nytt.',
    },
    schedule: {
      eyebrow: 'Välj datum först',
      title: 'Spelschema',
      description: 'Välj ett datum. Därefter gäller nomineringar och röster endast för den spelkvällen.',
    },
  }
  const copy = pageCopy[page]

  if (page === 'vote' || page === 'nominations') {
    return (
      <section className="standalone-page">
        <div className="page-intro page-intro--standalone">
          <div>
            <p className="eyebrow">{copy.eyebrow}</p>
            <h1>{copy.title}</h1>
            <p>{copy.description}</p>
          </div>
          {page === 'nominations' && (
            <button className="button button--primary" onClick={onNominate}>
              <GameIcon name="plus" size={18} /> Nominera spel
            </button>
          )}
        </div>
        <NominationList
          nominations={nominations}
          votes={votes}
          selectedVote={selectedVote}
          onVote={onVote}
          busy={false}
          search=""
          night={night}
        />
      </section>
    )
  }

  return (
    <section className="standalone-page">
      <div className="page-intro page-intro--standalone">
        <div>
          <p className="eyebrow">{copy.eyebrow}</p>
          <h1>{copy.title}</h1>
          <p>{copy.description}</p>
        </div>
        <button className="button button--primary" onClick={onCreateNight}>
          <GameIcon name="plus" size={18} /> Föreslå datum
        </button>
      </div>
      <div className="date-list">
        {nights.map((item) => {
          const date = new Date(item.date)
          const selected = item.id === night.id
          return (
            <button
              key={item.id}
              className={`date-option ${selected ? 'is-selected' : ''}`}
              onClick={() => onSelectNight(item.id)}
            >
              <GameIcon name="calendar" />
              <span>
                <strong>{item.title}</strong>
                <small>
                  {new Intl.DateTimeFormat('sv-SE', {
                    weekday: 'long',
                    day: 'numeric',
                    month: 'long',
                    hour: '2-digit',
                    minute: '2-digit',
                  }).format(date)}
                </small>
              </span>
              {selected && <span className="date-selected">Vald</span>}
            </button>
          )
        })}
      </div>
    </section>
  )
}

function NominateGameDialog({ onClose, onSubmit, busy }) {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState([])
  const [searching, setSearching] = useState(false)

  async function handleSearch(value) {
    setQuery(value)
    if (value.trim().length < 2) {
      setResults([])
      return
    }
    setSearching(true)
    try {
      setResults(await searchGames(value))
    } catch (error) {
      setResults([])
      console.error(error)
    } finally {
      setSearching(false)
    }
  }

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={onClose}>
      <section className="modal" role="dialog" aria-modal="true" aria-labelledby="nomination-title" onMouseDown={(event) => event.stopPropagation()}>
        <button className="modal-close icon-button" onClick={onClose} aria-label="Stäng">×</button>
        <span className="modal-icon"><GameIcon name="sparkles" size={24} /></span>
        <p className="eyebrow">Lägg till ett spel</p>
        <h2 id="nomination-title">Nominera ett spel</h2>
        <p>Sök i Steam-katalogen och välj ett spel för veckans omröstning.</p>
        <label className="modal-search">
          <GameIcon name="search" size={19} />
          <input
            autoFocus
            value={query}
            onChange={(event) => handleSearch(event.target.value)}
            placeholder="Sök efter spelnamn..."
          />
        </label>
        <div className="search-results">
          {searching && <p className="search-message">Söker i Steam...</p>}
          {!searching && query.length >= 2 && results.length === 0 && <p className="search-message">Inga spel hittades.</p>}
          {results.map((game) => (
            <button key={game.steam_app_id} onClick={() => onSubmit(game)} disabled={busy}>
              <span className="search-game-icon"><GameIcon name="game" size={18} /></span>
              <span><strong>{game.name}</strong><small>Steam App {game.steam_app_id}</small></span>
              <GameIcon name="plus" size={18} />
            </button>
          ))}
        </div>
        <div className="modal-note">Du kan nominera upp till tre spel per game night.</div>
      </section>
    </div>
  )
}

function StatusMessage({ message, onClose }) {
  useEffect(() => {
    const timeout = window.setTimeout(onClose, 4000)
    return () => window.clearTimeout(timeout)
  }, [onClose])

  return (
    <div className="toast" role="status">
      <span><GameIcon name="check" size={16} /></span>
      <p>{message}</p>
    </div>
  )
}

function KeycloakLoginPage({ error, onLogin }) {
  return (
    <main className="login-page">
      <section className="login-card">
        <span className="brand-mark"><GameIcon name="game" size={22} /></span>
        <p className="eyebrow">GameNight</p>
        <h1>Logga in för att fortsätta</h1>
        <p>Autentisera med Keycloak för att se nomineringar, rösta och följa liveuppdateringar.</p>
        {error && <p className="login-error">{error}</p>}
        <button className="button button--primary" onClick={onLogin}>Logga in med Keycloak</button>
      </section>
    </main>
  )
}

function NoGameNightPage({ onCreate }) {
  return (
    <main className="login-page">
      <section className="login-card">
        <span className="brand-mark"><GameIcon name="calendar" size={22} /></span>
        <p className="eyebrow">Ingen aktiv game night</p>
        <h1>Skapa det första tillfället</h1>
        <p>
          Det finns inga game nights i systemet ännu. Föreslå ett datum för att öppna nominering och röstning.
        </p>
        <button className="button button--primary" onClick={onCreate}>
          Föreslå datum
        </button>
      </section>
    </main>
  )
}

function DataLoadErrorPage({ message }) {
  return (
    <main className="login-page">
      <section className="login-card">
        <span className="brand-mark"><GameIcon name="activity" size={22} /></span>
        <p className="eyebrow">Backenddata saknas</p>
        <h1>Game Night kunde inte hämtas</h1>
        <p>{message}</p>
        <button className="button button--primary" onClick={() => window.location.reload()}>
          Försök igen
        </button>
      </section>
    </main>
  )
}

function CreateGameNightDialog({ onClose, onSubmit, busy }) {
  const [title, setTitle] = useState('Game Night')
  const [date, setDate] = useState('')
  const [location, setLocation] = useState('')

  async function submit(event) {
    event.preventDefault()
    await onSubmit({ title, date: new Date(date).toISOString(), location })
  }

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={onClose}>
      <form className="modal" onSubmit={submit} onMouseDown={(event) => event.stopPropagation()}>
        <button type="button" className="modal-close icon-button" onClick={onClose} aria-label="Stäng">×</button>
        <p className="eyebrow">Ny spelkväll</p>
        <h2>Föreslå datum</h2>
        <label className="form-field">
          Titel
          <input value={title} onChange={(event) => setTitle(event.target.value)} required />
        </label>
        <label className="form-field">
          Datum och tid
          <input type="datetime-local" value={date} onChange={(event) => setDate(event.target.value)} required />
        </label>
        <label className="form-field">
          Plats
          <input value={location} onChange={(event) => setLocation(event.target.value)} />
        </label>
        <button className="button button--primary" type="submit" disabled={busy}>Skapa</button>
      </form>
    </div>
  )
}

function GameNightApp() {
  const [authReady, setAuthReady] = useState(false)
  const [authenticated, setAuthenticated] = useState(false)
  const [authError, setAuthError] = useState('')
  const [loading, setLoading] = useState(true)
  const [activePage, setActivePage] = useState('overview')
  const [search, setSearch] = useState('')
  const [modalOpen, setModalOpen] = useState(false)
  const [createNightOpen, setCreateNightOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState('')
  const [data, setData] = useState({
    night: null,
    nominations: [],
    votes: {},
    totalVotes: 0,
  })
  const [selectedVote, setSelectedVote] = useState(null)
  const [activities, setActivities] = useState([])
  const [nights, setNights] = useState([])
  const [noGameNight, setNoGameNight] = useState(false)
  const [loadError, setLoadError] = useState('')
  const votes = useMemo(() => data.votes, [data.votes])
  const activeNightId = data.night?.id

  useEffect(() => {
    initializeAuth()
      .then((loggedIn) => {
        setAuthenticated(loggedIn)
        setAuthReady(true)
      })
      .catch((error) => {
        setAuthError(error.message)
        setAuthenticated(false)
        setAuthReady(true)
      })
  }, [])

  useEffect(() => {
    if (!authenticated) return undefined
    let active = true
    loadDashboard()
      .then((dashboard) => {
        if (!active) return
        setData(dashboard)
        setNights(dashboard.nights)
        setLoadError('')
        setNoGameNight(false)
        setSelectedVote(dashboard.myVote || null)
        setActivities(
          dashboard.nominations
            .slice()
            .reverse()
            .slice(0, 3)
            .map((nomination, index) => ({
              id: nomination.id,
              type: 'nomination',
              text: `${nomination.game_name} nominerades av ${nomination.nominated_by_name || 'en medlem'}`,
              time: index === 0 ? 'senaste' : 'tidigare',
            }))
        )
      })
      .catch((error) => {
        if (error.status === 401) {
          setAuthenticated(false)
          setAuthError('Din inloggning har upphört. Logga in igen.')
        } else {
          setNoGameNight(error.status === 404)
          setLoadError(error.message)
          setToast(`Kunde inte hämta data: ${error.message}`)
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [authenticated])

  useEffect(() => {
    if (!activeNightId) return undefined
    return connectToLiveUpdates(activeNightId, ({ eventType, event }) => {
      loadDashboard()
        .then((dashboard) => {
          setData(dashboard)
          const changedGame = dashboard.nominations.find(
            (nomination) => nomination.id === event.data?.nomination_id
          )
          const text = eventType === 'game.nominated'
            ? `${event.data?.game_name || 'Ett spel'} nominerades`
            : `${changedGame?.game_name || 'Ett spel'} fick uppdaterade röster`
          setActivities((current) => [
            { id: event.event_id || Date.now(), type: eventType.includes('vote') ? 'vote' : 'nomination', text, time: 'just nu' },
            ...current.slice(0, 3),
          ])
        })
        .catch((error) => {
          setToast(`Liveuppdatering misslyckades: ${error.message}`)
        })
    })
  }, [activeNightId])

  async function handleSelectNight(nightIdToSelect) {
    setLoading(true)
    try {
      const dashboard = await loadDashboard(nightIdToSelect)
      setData(dashboard)
      setSelectedVote(dashboard.myVote || null)
      setNights(dashboard.nights)
      setLoadError('')
    } catch (error) {
      setLoadError(error.message)
    } finally {
      setLoading(false)
    }
  }

  async function handleVote(nominationId) {
    setBusy(true)
    const previous = selectedVote
    const previousTotal = data.totalVotes
    const nextVotes = { ...votes }
    if (previous) nextVotes[previous] = Math.max(0, (nextVotes[previous] || 0) - 1)
    nextVotes[nominationId] = (nextVotes[nominationId] || 0) + 1
    setSelectedVote(nominationId)
    setData((current) => ({ ...current, votes: nextVotes, totalVotes: current.totalVotes + (previous ? 0 : 1) }))
    try {
      await castVote(data.night.id, nominationId)
      const dashboard = await loadDashboard()
      setData(dashboard)
      setSelectedVote(dashboard.myVote || nominationId)
      setToast(previous ? 'Din röst har uppdaterats.' : 'Din röst är registrerad.')
      const game = dashboard.nominations.find((nomination) => nomination.id === nominationId)
      setActivities((current) => [
        { id: Date.now(), type: 'vote', text: `Du röstade på ${game?.game_name || 'ett spel'}`, time: 'just nu' },
        ...current.slice(0, 3),
      ])
    } catch (error) {
      setSelectedVote(previous)
      setData((current) => ({ ...current, votes, totalVotes: previousTotal }))
      setToast(`Rösten kunde inte sparas: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function handleNomination(game) {
    setBusy(true)
    try {
      const nomination = await createNomination(data.night.id, game)
      setData((current) => ({
        ...current,
        nominations: [...current.nominations, nomination],
      }))
      setModalOpen(false)
      setToast(`${game.name} har nominerats.`)
      setActivities((current) => [
        { id: Date.now(), type: 'nomination', text: `Du nominerade ${game.name}`, time: 'just nu' },
        ...current.slice(0, 3),
      ])
    } catch (error) {
      setToast(`Nomineringen misslyckades: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function handleCreateNight(values) {
    setBusy(true)
    try {
      const createdNight = await createGameNight(values)
      const updatedNights = await listGameNights()
      const dashboard = await loadDashboard(createdNight.id || updatedNights[0]?.id)
      setData(dashboard)
      setNights(updatedNights)
      setSelectedVote(dashboard.myVote || null)
      setNoGameNight(false)
      setCreateNightOpen(false)
      setToast('Game night har skapats.')
    } catch (error) {
      setToast(`Game night kunde inte skapas: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  function navigate(page) {
    setActivePage(page)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  if (!authReady || loading && authenticated) {
    return (
      <main className="loading-page">
        <p>Laddar GameNight...</p>
      </main>
    )
  }

  if (!authenticated) {
    return <KeycloakLoginPage error={authError} onLogin={() => startLogin().catch((error) => setAuthError(error.message))} />
  }

  if (loadError && !noGameNight && !data.night) {
    return <DataLoadErrorPage message={loadError} />
  }

  if (noGameNight) {
    return (
      <>
        <NoGameNightPage
          onCreate={() => setCreateNightOpen(true)}
        />
        {createNightOpen && (
          <CreateGameNightDialog
            onClose={() => setCreateNightOpen(false)}
            onSubmit={handleCreateNight}
            busy={busy}
          />
        )}
        {toast && <StatusMessage message={toast} onClose={() => setToast('')} />}
      </>
    )
  }

  return (
    <div className="app-shell">
      <MainNavigation
        activePage={activePage}
        onNavigate={navigate}
        nominationCount={data.nominations.length}
        night={data.night}
      />
      <main className="main-area">
        <GameNightHeader onSearch={setSearch} onLogout={logout} />
        <div className="page-content">
          {data.night && (activePage === 'overview' ? (
            <GameNightDashboard
              data={data}
              votes={votes}
              selectedVote={selectedVote}
              onVote={handleVote}
              activities={activities}
              busy={busy}
              search={search}
            />
          ) : (
            <VoteAndNominationPage
              page={activePage}
              nominations={data.nominations}
              votes={votes}
              onNominate={() => setModalOpen(true)}
              onVote={handleVote}
              selectedVote={selectedVote}
              night={data.night}
              nights={nights}
              onCreateNight={() => setCreateNightOpen(true)}
              onSelectNight={handleSelectNight}
            />
          ))}
        </div>
      </main>
      {modalOpen && (
        <NominateGameDialog
          onClose={() => setModalOpen(false)}
          onSubmit={handleNomination}
          busy={busy}
        />
      )}
      {createNightOpen && data.night && (
        <CreateGameNightDialog
          onClose={() => setCreateNightOpen(false)}
          onSubmit={handleCreateNight}
          busy={busy}
        />
      )}
      {toast && <StatusMessage message={toast} onClose={() => setToast('')} />}
    </div>
  )
}

export default GameNightApp