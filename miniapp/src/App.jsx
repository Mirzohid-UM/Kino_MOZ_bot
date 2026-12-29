import { useCallback, useEffect, useRef, useState } from 'react'
import './App.css'
import './theme.css'
import { shortRemaining } from './utils/formatTime'
import { useTelegram } from './hooks/useTelegram'
import { useBackButton } from './hooks/useBackButton'
import {
  getMe,
  getMovies,
  requestSubscription,
  getMovie,
  watchMovie,
  getFacets,
  getNewMovies,
  getRecommended,
  getWinterMovies,
  getWatchLater,
  getRandom,
} from './services/api'
import Brand from './components/Brand'
import MovieModal from './components/MovieModal'
import CatalogFilters from './components/CatalogFilters'
import MovieRow from './components/MovieRow'
import Footer from './components/Footer'
import SubscriptionGate from './components/SubscriptionGate'
import MovieCard from './components/MovieCard'
import HomeHero from './components/HomeHero'
import TopTen from './components/TopTen'
import CategoryChips from './components/CategoryChips'
import SectionTabs from './components/SectionTabs'
import SeriesSection from './components/SeriesSection'
import BottomNav from './components/BottomNav'
import SearchSection from './components/SearchSection'
import ProfileSection from './components/ProfileSection'
import { isNewYearSeason } from './utils/season'
// Botdagi "Izohlar" va "Yangi kino" tugmalari: ?movie=<id> shu kinoni ochadi.
const LINKED_MOVIE = Number(
  new URLSearchParams(window.location.search).get('movie'),
)
const DEMO_PREVIEW = import.meta.env.VITE_DEMO_PREVIEW === 'true'
const NEW_YEAR = isNewYearSeason()



function App() {
  const [state, setState] = useState({
    loading: true,
    kind: 'loading',
    data: null,
  })

  const [sending, setSending] = useState(false)
  const [notice, setNotice] = useState('')
  const [tab, setTab] = useState('home')
  const [searchQuery, setSearchQuery] = useState('')
  // Admin tahriri yoki o'chirishidan keyin qidiruv natijasi qayta olinadi.
  const [contentVersion, setContentVersion] = useState(0)
  const [catalogOffset, setCatalogOffset] = useState(0)
  const [movies, setMovies] = useState([])
  const [catalogLoading, setCatalogLoading] = useState(false)
  const [catalogError, setCatalogError] = useState('')
  const [hasMore, setHasMore] = useState(true)
  const [catalogRetry, setCatalogRetry] = useState(0)
  const [genre, setGenre] = useState('')
  const [decade, setDecade] = useState(null)
  const [year, setYear] = useState(null)
  const [category, setCategory] = useState('')
  const [section, setSection] = useState('films')
  const [facets, setFacets] = useState({ genres: [], decades: [], years: [] })
  const [newMovies, setNewMovies] = useState([])
  const [winterMovies, setWinterMovies] = useState([])
  const [recommended, setRecommended] = useState([])
  const [recommendedBasis, setRecommendedBasis] = useState('genres')
  const [watchLater, setWatchLater] = useState([])
  const [laterVersion, setLaterVersion] = useState(0)
  // Ko'rilgan yoki baholangan kinodan keyin tavsiyalar qayta olinadi.
  const [tasteVersion, setTasteVersion] = useState(0)
  const [selectedMovieId, setSelectedMovieId] = useState(null)
  const [selectedMovie, setSelectedMovie] = useState(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [watching, setWatching] = useState(false)
  const [watchNotice, setWatchNotice] = useState('')
  const [randomBusy, setRandomBusy] = useState(false)
  const [randomNotice, setRandomNotice] = useState('')

  const { initData } = useTelegram()

  // Telegram "←": avval ochiq kino oynasi yopiladi, keyin Bosh sahifaga qaytiladi.
  useBackButton(tab !== 'home', () => setTab('home'))
  useBackButton(selectedMovieId !== null, () => setSelectedMovieId(null))

  const loadMe = useCallback(async () => {
    if (!initData) {
      if (DEMO_PREVIEW) {
        setState({
          loading: false,
          kind: 'gate',
          data: {
            user: { first_name: 'Demo foydalanuvchi' },
            subscription: { active: false },
            request: {
              pending: false,
              waiting: false,
              cooldown: false,
            },
          },
        })
      } else {
        setState({
          loading: false,
          kind: 'telegram-only',
          data: null,
        })
      }
      return
    }

    try {
      const response = await getMe(initData)

      if (response.status === 401) {
        setState({
          loading: false,
          kind: 'auth-error',
          data: null,
        })
        return
      }

      if (!response.ok) {
        throw new Error('Server bilan bog‘lanishda xatolik.')
      }

      const data = await response.json()

      setState({
        loading: false,
        kind: data.subscription.active ? 'active' : 'gate',
        data,
      })
    } catch (error) {
      console.error('Profile loading failed:', error)

      setState({
        loading: false,
        kind: 'server-error',
        data: null,
      })
    }
  }, [initData])

  // Birinchi yuklash bir marta.
  useEffect(() => {
    const initialTimer = window.setTimeout(() => {
      void loadMe()
    }, 0)
    return () => window.clearTimeout(initialTimer)
  }, [loadMe])

  // Polling faqat obuna kutilayotganda (gate) va 30 soniyada bir.
  // Avval har 15 soniyada barcha foydalanuvchilar bazaga yozardi.
  const isGate = state.kind === 'gate'
  useEffect(() => {
    if (!isGate) return
    const pollingTimer = window.setInterval(() => {
      void loadMe()
    }, 30000)
    return () => window.clearInterval(pollingTimer)
  }, [isGate, loadMe])
 useEffect(() => {
  if (state.kind !== 'active' || !initData) return

  let cancelled = false
  const controller = new AbortController()

  const timer = window.setTimeout(async () => {
    setCatalogLoading(true)
    setCatalogError('')

    try {
      const params = new URLSearchParams({
        limit: '24',
        offset: String(catalogOffset),
      })

      if (genre) params.set('genre', genre)
      if (decade) params.set('decade', String(decade))
      if (year) params.set('year', String(year))
      if (category) params.set('category', category)

      const response = await getMovies(
          initData,
          params,
          controller.signal
      )

      if (response.status === 401) {
        setState({
          loading: false,
          kind: 'auth-error',
          data: null,
        })
        return
      }

      if (response.status === 403) {
        setState((current) => ({
          ...current,
          kind: 'gate',
        }))
        return
      }

      if (!response.ok) {
        throw new Error('Kinolarni yuklashda xatolik.')
      }

      const result = await response.json()

      if (cancelled) return

      setMovies((current) => {
        if (catalogOffset === 0) return result.items
        // Takroriy kinolarni (bir xil id) qayta qo'shmaymiz.
        const seen = new Set(current.map((movie) => movie.id))
        return [
          ...current,
          ...result.items.filter((movie) => !seen.has(movie.id)),
        ]
      })

      setHasMore(result.items.length === 24)
    } catch (error) {
      if (!cancelled && error.name !== 'AbortError') {
        setCatalogError(error.message)
      }
    } finally {
      if (!cancelled) {
        setCatalogLoading(false)
      }
    }
  }, 0)

  return () => {
    cancelled = true
    window.clearTimeout(timer)
    controller.abort()
  }
}, [state.kind, initData, catalogOffset, catalogRetry, genre, decade, year, category])

  // Yangi qo'shilgan 10 kino (xato bo'lsa bu qator shunchaki chiqmaydi).
  useEffect(() => {
    if (state.kind !== 'active' || !initData) return
    let cancelled = false
    getNewMovies(initData)
      .then((response) => (response.ok ? response.json() : null))
      .then((result) => {
        if (!cancelled && result) setNewMovies(result.items || [])
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [state.kind, initData, catalogRetry])

  // Yangi yil mavsumida qishki kinolar qatori.
  useEffect(() => {
    if (!NEW_YEAR || state.kind !== 'active' || !initData) return
    let cancelled = false
    getWinterMovies(initData)
      .then((response) => (response.ok ? response.json() : null))
      .then((result) => {
        if (!cancelled && result) setWinterMovies(result.items || [])
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [state.kind, initData, catalogRetry])

  // Tavsiyalar: tarix bo'lmasa bo'sh keladi va bo'lim chiqmaydi.
  useEffect(() => {
    if (state.kind !== 'active' || !initData) return
    let cancelled = false
    getRecommended(initData)
      .then((response) => (response.ok ? response.json() : null))
      .then((result) => {
        if (cancelled || !result) return
        setRecommended(result.items || [])
        setRecommendedBasis(result.basis)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [state.kind, initData, catalogRetry, tasteVersion])

  // "Keyin ko'raman" ro'yxati: qo'shilsa yoki olinsa qayta yuklanadi.
  useEffect(() => {
    if (state.kind !== 'active' || !initData) return
    let cancelled = false
    getWatchLater(initData)
      .then((response) => (response.ok ? response.json() : null))
      .then((result) => {
        if (!cancelled && result) setWatchLater(result.items || [])
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [state.kind, initData, catalogRetry, laterVersion])

  // Janr va yil tugmalari tanlangan bo'lim bo'yicha (xato bo'lsa filtrlar chiqmaydi).
  useEffect(() => {
    if (state.kind !== 'active' || !initData) return
    let cancelled = false
    getFacets(initData, category)
      .then((response) => (response.ok ? response.json() : null))
      .then((result) => {
        if (!cancelled && result) setFacets(result)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [state.kind, initData, category])

  async function handleRequest() {
    if (sending) return

    if (DEMO_PREVIEW && !initData) {
      setNotice(
        'Bu demo rejimi. Haqiqiy so‘rov Telegram ichida yuboriladi.'
      )
      return
    }

    if (!initData) return

    setSending(true)
    setNotice('')

    try {
      const response = await requestSubscription(initData)

      const data = await response.json()

      if (!response.ok) {
        throw new Error(
          data.detail || 'So‘rovni yuborishda xatolik yuz berdi.'
        )
      }

      setNotice(data.message || 'So‘rovingiz qayta ishlandi.')

      await loadMe()
    } catch (error) {
      console.error('Subscription request failed:', error)
      setNotice(error.message || 'Xatolik yuz berdi. Qayta urinib ko‘ring.')
    } finally {
      setSending(false)
    }
  }
  async function openMovie(movieId) {
   if (!initData) return

  setSelectedMovieId(movieId)
  setSelectedMovie(null)
  setDetailError('')
  setWatchNotice('')
  setDetailLoading(true)

  try {
    const response = await getMovie(movieId, initData)

    if (response.status === 401) {
      setState({
        loading: false,
        kind: 'auth-error',
        data: null,
      })
      return
    }

    if (response.status === 403) {
      await loadMe()
      return
    }

    const result = await response.json()

    if (!response.ok) {
      throw new Error(result.detail || 'Kino ma’lumotlari olinmadi.')
    }

    setSelectedMovie(result)
  } catch (error) {
    setDetailError(error.message)
  } finally {
    setDetailLoading(false)
   }
  }

  // Havoladagi kino bir marta ochiladi (katalog qayta yuklansa takrorlanmaydi).
  const linkedOpened = useRef(false)
  useEffect(() => {
    if (state.kind !== 'active' || linkedOpened.current) return
    if (!Number.isInteger(LINKED_MOVIE) || LINKED_MOVIE <= 0) return
    const timer = window.setTimeout(() => {
      linkedOpened.current = true
      void openMovie(LINKED_MOVIE)
    }, 0)
    return () => window.clearTimeout(timer)
  })

   async function handleWatch(variantId) {
     if (!selectedMovieId || watching || !initData) return

  setWatching(true)
  setWatchNotice('')

  try {
    const response = await watchMovie(variantId || selectedMovieId, initData)

    const result = await response.json()

    if (response.status === 404) {
      // Post kanalda yo'q edi: server kinoni bazadan o'chirdi.
      // Kartochkani ro'yxatdan olib tashlaymiz.
      const goneId = variantId || selectedMovieId
      setMovies((current) => current.filter((m) => m.id !== goneId))
      setNewMovies((current) => current.filter((m) => m.id !== goneId))
      setWinterMovies((current) => current.filter((m) => m.id !== goneId))
      setCatalogRetry((value) => value + 1)
      throw new Error(
        'Bu kino kanaldan o‘chib ketgan ekan, ro‘yxatdan olib tashlandi.'
      )
    }

    if (!response.ok) {
      throw new Error(
        result.detail || 'Kinoni yuborishda xatolik.'
      )
    }

    setWatchNotice(result.message)
    setTasteVersion((value) => value + 1)
  } catch (error) {
    setWatchNotice(`❌ ${error.message}`)
  } finally {
    setWatching(false)
  }
}
  async function handleRandom() {
    if (randomBusy || !initData) return
    setRandomBusy(true)
    setRandomNotice('')
    try {
      const response = await getRandom(initData)
      const result = response.ok ? await response.json() : null
      const movie = result?.items?.[0]
      if (movie) await openMovie(movie.id)
      else setRandomNotice('Hozircha tasodifiy kino topilmadi.')
    } catch {
      setRandomNotice('Server bilan bog‘lanib bo‘lmadi.')
    } finally {
      setRandomBusy(false)
    }
  }

  const data = state.data
  const request = data?.request || {}

  const buttonDisabled =
    sending ||
    request.cooldown ||
    (request.pending && request.waiting)

  let buttonText = '🔐 Adminga ruxsat so‘rash'

  if (sending) {
    buttonText = 'So‘rov yuborilmoqda...'
  } else if (request.cooldown) {
    buttonText = 'Vaqtincha cheklangan'
  } else if (request.pending && request.waiting) {
    buttonText = 'Qayta eslatish uchun kuting'
  } else if (request.pending) {
    buttonText = '🔔 Adminlarga qayta eslatish'
  }

  if (state.loading) {
    return (
      <main className="app-shell center-screen">
        <div className="loader" />
        <p className="muted">Kino MOZ yuklanmoqda...</p>
      </main>
    )
  }

  if (state.kind === 'telegram-only') {
    return (
      <main className="app-shell center-screen">
        <Brand />

        <div className="lock-icon">📱</div>

        <h1>Telegram ichida oching</h1>

        <p className="muted">
          Kino MOZ Mini App faqat Telegram bot orqali ochilganda ishlaydi.
        </p>
      </main>
    )
  }

  if (state.kind === 'auth-error') {
    return (
      <main className="app-shell center-screen">
        <Brand />
        <div className="lock-icon">🔒</div>
        <h1>Sessiya yaroqsiz</h1>
        <p className="muted">
          Telegram orqali Mini App'ni qayta oching.
        </p>
        <button className="primary-button" onClick={loadMe}>
          Qayta tekshirish
        </button>
      </main>
    )
  }

  if (state.kind === 'server-error') {
    return (
      <main className="app-shell center-screen">
        <Brand />
        <div className="lock-icon">⚠️</div>
        <h1>Server bilan aloqa yo‘q</h1>
        <p className="muted">
          Internet yoki server ulanishida muammo yuz berdi.
        </p>
        <button className="primary-button" onClick={loadMe}>
          Qayta urinish
        </button>
      </main>
    )
  }

  const subscribed = state.kind === 'active'
  const badge = subscribed
    ? `Obuna: ${shortRemaining(data.subscription.remaining_seconds)}`
    : undefined

  const isAdmin = Boolean(data?.user?.is_admin)
  const inApp = (subscribed || state.kind === 'gate') && Boolean(initData)

  function changeTab(next) {
    setTab(next)
    window.scrollTo(0, 0)
  }
  const bottomNav = inApp ? <BottomNav value={tab} onChange={changeTab} /> : null

  const movieModal = selectedMovieId !== null && (
      <MovieModal
        selectedMovie={selectedMovie}
        detailLoading={detailLoading}
        detailError={detailError}
        watching={watching}
        watchNotice={watchNotice}
        onClose={() => setSelectedMovieId(null)}
        onWatch={handleWatch}
        initData={initData}
        isAdmin={Boolean(state.data?.user?.is_admin)}
        onLaterChanged={() => setLaterVersion((value) => value + 1)}
        onRated={() => setTasteVersion((value) => value + 1)}
        onEdited={(ids, updated) => {
          if (!updated) return
          setContentVersion((value) => value + 1)
          // Oyna, katalog va "Yangi" qatorida darhol yangilanadi.
          const changed = new Set(ids)
          const fields = {
            title: updated.title,
            release_year: updated.release_year,
            genres: updated.genres,
          }
          const apply = (list) =>
            list.map((m) => (changed.has(m.id) ? { ...m, ...fields } : m))
          setSelectedMovie((current) =>
            current ? { ...current, ...fields, description: updated.description } : current,
          )
          setMovies(apply)
          setNewMovies(apply)
          setWinterMovies(apply)
          setRecommended(apply)
          setWatchLater(apply)
        }}
        onPosterChanged={(ids, posterUrl) => {
          // Yangi poster: oyna, katalog va "Yangi" qatorida darhol ko'rinadi.
          setContentVersion((value) => value + 1)
          const changed = new Set(ids)
          const apply = (list) =>
            list.map((m) => (changed.has(m.id) ? { ...m, poster_url: posterUrl } : m))
          setSelectedMovie((current) =>
            current ? { ...current, poster_url: posterUrl } : current,
          )
          setMovies(apply)
          setNewMovies(apply)
          setWinterMovies(apply)
          setRecommended(apply)
          setWatchLater(apply)
        }}
        onDeleted={(deletedId) => {
          setSelectedMovieId(null)
          setContentVersion((value) => value + 1)
          // Variant o'chsa, katalogdagi kartochka boshqa variant bilan qolishi
          // mumkin: ro'yxatni qayta yuklaymiz.
          setMovies((current) => current.filter((m) => m.id !== deletedId))
          setNewMovies((current) => current.filter((m) => m.id !== deletedId))
          setWinterMovies((current) => current.filter((m) => m.id !== deletedId))
          setCatalogRetry((value) => value + 1)
        }}
       />)

  if (inApp && tab !== 'home') {
    return (
      <main className="app-shell has-nav">
        <Brand badge={badge} />
        {tab === 'search' ? (
          <SearchSection
            initData={initData}
            isAdmin={isAdmin}
            query={searchQuery}
            onQuery={setSearchQuery}
            canSearchMovies={subscribed}
            refreshKey={`${catalogRetry}:${contentVersion}`}
            onOpenMovie={openMovie}
            onDenied={loadMe}
          />
        ) : (
          <ProfileSection
            initData={initData}
            user={data.user}
            subscription={data.subscription}
            subscribed={subscribed}
            watchLater={watchLater}
            onOpenMovie={openMovie}
            request={request}
            buttonDisabled={buttonDisabled}
            buttonText={buttonText}
            sending={sending}
            notice={notice}
            onRequest={handleRequest}
          />
        )}
        {movieModal}
        <Footer />
        {bottomNav}
      </main>
    )
  }

  // Seriallar bepul: obunasiz foydalanuvchi ham ko'radi.
  if (inApp && section === 'series') {
    return (
      <main className="app-shell has-nav">
        <Brand badge={badge} />
        <SectionTabs value={section} onChange={setSection} />
        <SeriesSection initData={initData} isAdmin={isAdmin} />
        <Footer />
        {bottomNav}
      </main>
    )
  }

  if (state.kind === 'active') {
    return (
      <main className="app-shell has-nav">
        <Brand badge={badge} />
        <SectionTabs value={section} onChange={setSection} />

        <section className="catalog-section">
  <CategoryChips
    categories={facets.categories}
    value={category}
    onChange={(value) => {
      setCatalogOffset(0)
      setGenre('')
      setDecade(null)
      setYear(null)
      setCategory(value)
    }}
  />
  {!genre && !decade && !year && !category && (
    <>
      {NEW_YEAR && (
        <MovieRow
          title="🎄 Yangi yil kinolari"
          hint="Qishki kayfiyat"
          movies={winterMovies}
          onOpen={openMovie}
        />
      )}
      <HomeHero movie={newMovies[0]} onOpen={openMovie} />
      <TopTen initData={initData} refreshKey={catalogRetry} onOpen={openMovie} />
      <MovieRow
        title="Eng yangilari"
        badge="YANGI"
        movies={newMovies.slice(1)}
        onOpen={openMovie}
      />
      <MovieRow
        title="Sizga yoqishi mumkin"
        hint={
          recommendedBasis === 'popular'
            ? 'Yuqori baholangan va yangi'
            : 'Siz ko‘rgan janrlar bo‘yicha'
        }
        movies={recommended}
        onOpen={openMovie}
      />
      <button
        type="button"
        className="random-button"
        onClick={handleRandom}
        disabled={randomBusy}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M16 3h5v5M4 20 21 3M21 16v5h-5M15 15l6 6M4 4l5 5" /></svg>
        {randomBusy ? 'Tanlanmoqda...' : 'Tasodifiy kino'}
      </button>
      {randomNotice && <p className="muted random-notice">{randomNotice}</p>}
    </>
  )}
  <h2 className="catalog-title">
    {facets.categories?.find((c) => c.key === category)?.name || 'Barcha kinolar'}
  </h2>
  <CatalogFilters
    facets={facets}
    genre={genre}
    decade={decade}
    year={year}
    onGenre={(value) => {
      setCatalogOffset(0)
      setGenre(value)
    }}
    onDecade={(value) => {
      setCatalogOffset(0)
      setDecade(value)
      setYear(null)
    }}
    onYear={(value) => {
      setCatalogOffset(0)
      setYear(value)
      setDecade(null)
    }}
  />
  {catalogError && (
    <div className="notice-message">
      {catalogError}
      <button
        onClick={() => setCatalogRetry((value) => value + 1)}>
        Qayta urinish
      </button>
    </div>
  )}
    {!catalogLoading && movies.length === 0 && !catalogError && (
    <div className="empty-catalog">
      <span>🎞️</span>
      <h3>Kino topilmadi</h3>
      <p className="muted">
        Boshqa bo‘lim yoki filtrni tanlang.
      </p>
    </div>
  )}
<div className="movie-grid">
  {movies.map((movie) => (
    <MovieCard
      key={movie.id}
      movie={movie}
      onClick={() => openMovie(movie.id)}
    />
  ))}
</div>
  {catalogLoading && (
    <div className="catalog-loading">
      <div className="loader" />
      <span>Kinolar yuklanmoqda...</span>
    </div>
  )}
  {!catalogLoading && movies.length > 0 && hasMore && (
    <button
      className="load-more"
      onClick={() => {
        setCatalogOffset((value) => value + 24)
      }}>
      Yana kinolarni ko‘rish ↓
    </button>
   )}
      {!hasMore && movies.length > 0 && (
      <p className="catalog-end">
        Barcha mavjud kinolar ko‘rsatildi.
      </p>
    )}
    </section>
        {movieModal}
        <Footer />
        {bottomNav}
 </main>
    )
  }
  return (
  <SubscriptionGate
    nav={bottomNav}
    tabs={initData ? <SectionTabs value={section} onChange={setSection} /> : null}
    request={request}
    sending={sending}
    notice={notice}
    buttonDisabled={buttonDisabled}
    buttonText={buttonText}
    onRequest={handleRequest}
  />)}
export default App