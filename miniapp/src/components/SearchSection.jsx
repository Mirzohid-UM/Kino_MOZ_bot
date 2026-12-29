import { useEffect, useState } from 'react'

import { getMovies, getSeriesList } from '../services/api'
import MovieCard from './MovieCard'
import { SeriesCard, SeriesPage } from './SeriesSection'

const EMPTY = { key: null, movies: [], series: [], error: '' }

// Qidiruv bo'limi: bitta maydondan kinolar (obuna bilan) va seriallar (bepul).
function SearchSection({
  initData,
  isAdmin,
  query,
  onQuery,
  canSearchMovies,
  refreshKey,
  onOpenMovie,
  onDenied,
}) {
  const [result, setResult] = useState(EMPTY)
  const [openSeries, setOpenSeries] = useState(null)

  const text = query.trim()
  const key = `${text}|${canSearchMovies}|${refreshKey}`

  useEffect(() => {
    if (!text) return
    const controller = new AbortController()

    // Yozish tugashini biroz kutamiz: har harfda so'rov yuborilmaydi.
    const timer = window.setTimeout(async () => {
      try {
        const [movies, series] = await Promise.all([
          canSearchMovies
            ? getMovies(
                initData,
                new URLSearchParams({ limit: '24', offset: '0', q: text }),
                controller.signal,
              )
            : null,
          getSeriesList(
            initData,
            new URLSearchParams({ limit: '24', q: text }),
            controller.signal,
          ),
        ])

        if (movies && (movies.status === 401 || movies.status === 403)) {
          onDenied()
          return
        }
        if ((movies && !movies.ok) || !series.ok) {
          throw new Error('Qidiruvda xatolik. Qayta urinib ko‘ring.')
        }

        const movieBody = movies ? await movies.json() : { items: [] }
        const seriesBody = await series.json()
        if (controller.signal.aborted) return
        setResult({ key, movies: movieBody.items, series: seriesBody.items, error: '' })
      } catch (error) {
        if (controller.signal.aborted) return
        setResult({ ...EMPTY, key, error: error.message })
      }
    }, 350)

    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
    // onDenied har renderda yangi funksiya: u o'zgarsa qayta qidirmaymiz.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initData, text, canSearchMovies, key])

  function updateSeries(id, changes) {
    setResult((prev) => ({
      ...prev,
      series: prev.series.map((item) =>
        item.id === id
          ? {
              ...item,
              name: changes.name ?? item.name,
              year: 'year' in changes ? changes.year : item.year,
              poster_url: changes.poster_url ?? item.poster_url,
            }
          : item,
      ),
    }))
  }

  function removeSeries(id) {
    setResult((prev) => ({ ...prev, series: prev.series.filter((item) => item.id !== id) }))
  }

  if (openSeries) {
    return (
      <SeriesPage
        initData={initData}
        seriesId={openSeries}
        isAdmin={isAdmin}
        onChanged={updateSeries}
        onDeleted={removeSeries}
        onBack={() => setOpenSeries(null)}
        backLabel="← Qidiruv"
      />
    )
  }

  const loading = Boolean(text) && result.key !== key
  const shown = text && !loading ? result : EMPTY
  const nothing =
    text && !loading && !shown.error && !shown.movies.length && !shown.series.length

  return (
    <section className="catalog-section search-section">
      <form
        className="catalog-search"
        onSubmit={(event) => {
          event.preventDefault()
          document.activeElement?.blur()
        }}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
        <input
          type="search"
          aria-label="Kino yoki serial qidirish"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          placeholder="Kino yoki serial nomi"
          maxLength={100}
        />
      </form>

      {!canSearchMovies && (
        <p className="muted search-note">
          Seriallar bepul. Kinolarni qidirish uchun obuna kerak.
        </p>
      )}
      {!text && (
        <p className="catalog-end">Nomini lotin yoki kirillda yozing.</p>
      )}
      {loading && (
        <div className="catalog-loading">
          <div className="loader" />
          <span>Qidirilmoqda...</span>
        </div>
      )}
      {shown.error && <div className="notice-message">{shown.error}</div>}
      {nothing && (
        <div className="empty-catalog">
          <h3>Hech narsa topilmadi</h3>
          <p className="muted">Boshqa nom bilan qidirib ko‘ring.</p>
        </div>
      )}

      {shown.movies.length > 0 && (
        <>
          <h2 className="catalog-title">Kinolar</h2>
          <div className="movie-grid">
            {shown.movies.map((movie) => (
              <MovieCard key={movie.id} movie={movie} onClick={() => onOpenMovie(movie.id)} />
            ))}
          </div>
        </>
      )}
      {shown.series.length > 0 && (
        <>
          <h2 className="catalog-title">Seriallar</h2>
          <div className="series-grid">
            {shown.series.map((item) => (
              <SeriesCard key={item.id} item={item} onOpen={setOpenSeries} />
            ))}
          </div>
        </>
      )}
    </section>
  )
}

export default SearchSection
