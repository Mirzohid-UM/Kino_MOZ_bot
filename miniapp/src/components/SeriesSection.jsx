import { useEffect, useState } from 'react'
import {
  editSeries,
  getSeries,
  getSeriesList,
  uploadSeriesPoster,
  watchEpisode,
} from '../services/api'
import { useBackButton } from '../hooks/useBackButton'
import AdminEdit from './AdminEdit'
import AdminPoster from './AdminPoster'
import AdminSeriesDelete from './AdminSeriesDelete'

const PAGE = 24

const SERIES_NOTE =
  'Kanaldagi postlar o‘zgarmaydi. Eski nom bilan qidirsa ham topiladi va eski nomli yangi qismlar shu serialga qo‘shiladi.'

// Posteri yo'q serial uchun nomdan doimiy rang (har serial o'z rangida).
function tone(name) {
  let h = 0
  for (const ch of name || '') h = (h * 31 + ch.charCodeAt(0)) % 360
  return `hsl(${h} 32% 24%)`
}

export function SeriesCard({ item, onOpen }) {
  return (
    <button type="button" className="series-card" onClick={() => onOpen(item.id)}>
      <div className="series-cover" style={{ background: tone(item.name) }}>
        <span>{item.name}</span>
        {item.poster_url && (
          <img
            src={item.poster_url}
            alt=""
            loading="lazy"
            onError={(event) => {
              event.currentTarget.style.display = 'none'
            }}
          />
        )}
      </div>
      <div className="series-card-info">
        <h3>{item.name}</h3>
        <p>
          {item.year && `${item.year} · `}
          {item.seasons > 1 && `${item.seasons} fasl · `}
          {item.episodes} qism
        </p>
      </div>
    </button>
  )
}

export function SeriesPage({
  initData,
  seriesId,
  isAdmin,
  onChanged,
  onDeleted,
  onBack,
  backLabel = '← Seriallar',
}) {
  const [result, setResult] = useState({ id: null, detail: null, error: '' })
  const [season, setSeason] = useState(null)
  const [sendingId, setSendingId] = useState(null)
  const [notice, setNotice] = useState('')
  // Bir necha sifatli qism bosilganda sifat tugmalari chiqadi.
  const [picking, setPicking] = useState(null)

  useBackButton(true, onBack)

  useEffect(() => {
    let cancelled = false
    getSeries(seriesId, initData)
      .then(async (response) => {
        const body = await response.json().catch(() => ({}))
        if (cancelled) return
        if (!response.ok) {
          setResult({ id: seriesId, detail: null, error: body.detail || 'Serial yuklanmadi.' })
        } else {
          setResult({ id: seriesId, detail: body, error: '' })
        }
      })
      .catch(() => {
        if (!cancelled) setResult({ id: seriesId, detail: null, error: 'Internet aloqasini tekshiring.' })
      })
    return () => {
      cancelled = true
    }
  }, [seriesId, initData])

  function handleEpisode(episode) {
    if (episode.variants?.length > 1) {
      setNotice('')
      setPicking(episode)
      return
    }
    setPicking(null)
    void handleWatch(episode.id)
  }

  async function handleWatch(id) {
    if (sendingId) return
    setSendingId(id)
    setNotice('')
    try {
      const response = await watchEpisode(id, initData)
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(body.detail || 'Qismni yuborishda xatolik.')
      setNotice(body.message)
    } catch (error) {
      setNotice(`❌ ${error.message}`)
    } finally {
      setSendingId(null)
    }
  }

  function applyChanges(changes) {
    setResult((prev) => ({ ...prev, detail: { ...prev.detail, ...changes } }))
    onChanged(seriesId, changes)
  }

  const loading = result.id !== seriesId
  const detail = loading ? null : result.detail
  const active = detail?.seasons.find((s) => s.number === season) || detail?.seasons[0]

  return (
    <section className="series-page">
      <button type="button" className="series-back" onClick={onBack}>
        {backLabel}
      </button>

      {loading && (
        <div className="catalog-loading">
          <div className="loader" />
          <span>Yuklanmoqda...</span>
        </div>
      )}
      {!loading && result.error && <p className="catalog-end">{result.error}</p>}

      {detail && (
        <>
          <div className="series-head" style={{ background: tone(detail.name) }}>
            {detail.poster_url && (
              <img className="series-poster" src={detail.poster_url} alt={detail.name} />
            )}
            <div>
              <h2>{detail.name}</h2>
              {detail.aliases.length > 0 && <p>{detail.aliases.join(' · ')}</p>}
              <span>
                {detail.year && `${detail.year} · `}
                {detail.seasons.length > 1 && `${detail.seasons.length} fasl · `}
                {detail.episodes} qism · bepul
              </span>
              {detail.genres?.length > 0 && (
                <p className="series-genres">{detail.genres.join(', ')}</p>
              )}
            </div>
          </div>
          {detail.overview && <p className="series-overview">{detail.overview}</p>}

          {isAdmin && (
            <>
              <AdminEdit
                key={detail.id}
                movie={{
                  id: detail.id,
                  title: detail.name,
                  description: detail.overview,
                  release_year: detail.year,
                  genres: detail.genres,
                }}
                initData={initData}
                send={editSeries}
                note={SERIES_NOTE}
                onSaved={(_ids, series) => applyChanges(series)}
              />
              <AdminPoster
                movieId={detail.id}
                initData={initData}
                upload={uploadSeriesPoster}
                onChanged={(_ids, posterUrl) => applyChanges({ poster_url: posterUrl })}
              />
              <AdminSeriesDelete
                key={`delete-${detail.id}`}
                seriesId={detail.id}
                name={detail.name}
                initData={initData}
                onDeleted={(id) => {
                  onDeleted(id)
                  onBack()
                }}
              />
            </>
          )}

          {detail.seasons.length > 1 && (
            <nav className="category-chips season-tabs" aria-label="Fasllar">
              {detail.seasons.map((s) => (
                <button
                  key={s.number}
                  type="button"
                  aria-pressed={active?.number === s.number}
                  className={active?.number === s.number ? 'active' : ''}
                  onClick={() => {
                    setSeason(s.number)
                    setPicking(null)
                  }}
                >
                  {s.number}-fasl
                </button>
              ))}
            </nav>
          )}

          <h3 className="episodes-title">
            {active?.number}-fasl · {active?.episodes.length} qism
          </h3>
          <div className="episode-grid">
            {active?.episodes.map((e) => (
              <button
                key={e.id}
                type="button"
                className="episode-button"
                disabled={Boolean(sendingId)}
                aria-busy={sendingId === e.id}
                aria-pressed={picking?.id === e.id}
                onClick={() => handleEpisode(e)}
              >
                {sendingId === e.id ? '…' : `${e.label}-qism`}
              </button>
            ))}
          </div>
          {picking && (
            <div className="quality-picker" role="group" aria-label="Sifat">
              <span className="muted">🎞 {picking.label}-qism, sifat:</span>
              {picking.variants.map((v) => (
                <button
                  key={v.id}
                  type="button"
                  className="quality-btn"
                  disabled={Boolean(sendingId)}
                  onClick={() => handleWatch(v.id)}
                >
                  {sendingId === v.id ? '…' : v.label}
                </button>
              ))}
            </div>
          )}
          {notice && <p className="series-notice">{notice}</p>}
          <p className="muted series-hint">
            Qism bot orqali shaxsiy chatingizga yuboriladi.
          </p>
        </>
      )}
    </section>
  )
}

function SeriesSection({ initData, isAdmin }) {
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState({ key: null, items: [], total: 0, error: '' })
  const [openId, setOpenId] = useState(null)

  const key = String(offset)

  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) })
    getSeriesList(initData, params, controller.signal)
      .then(async (response) => {
        const body = await response.json().catch(() => ({}))
        if (!response.ok) throw new Error(body.detail || 'Seriallar yuklanmadi.')
        setPage((prev) => ({
          key: String(offset),
          items: offset > 0 ? [...prev.items, ...body.items] : body.items,
          total: body.total,
          error: '',
        }))
      })
      .catch((error) => {
        if (error.name === 'AbortError') return
        setPage((prev) => ({ ...prev, key: String(offset), error: error.message }))
      })
    return () => controller.abort()
  }, [initData, offset])

  // Tahrirdan keyin ro'yxatdagi kartochka ham yangilanadi.
  function updateCard(id, changes) {
    setPage((prev) => ({
      ...prev,
      items: prev.items.map((item) =>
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

  // O'chirilgan serial ro'yxatdan ham ketadi.
  function removeCard(id) {
    setPage((prev) => ({
      ...prev,
      items: prev.items.filter((item) => item.id !== id),
      total: Math.max(0, prev.total - 1),
    }))
  }

  if (openId) {
    return (
      <SeriesPage
        initData={initData}
        seriesId={openId}
        isAdmin={isAdmin}
        onChanged={updateCard}
        onDeleted={removeCard}
        onBack={() => setOpenId(null)}
      />
    )
  }

  const loading = page.key !== key
  const hasMore = page.items.length < page.total

  return (
    <section className="catalog-section series-section">
      <h2 className="catalog-title">Seriallar</h2>

      {page.error && !loading && <p className="catalog-end">{page.error}</p>}
      {!loading && !page.error && page.items.length === 0 && (
        <div className="empty-catalog">
          <h3>Serial topilmadi</h3>
        </div>
      )}

      <div className="series-grid">
        {page.items.map((item) => (
          <SeriesCard key={item.id} item={item} onOpen={setOpenId} />
        ))}
      </div>

      {loading && (
        <div className="catalog-loading">
          <div className="loader" />
          <span>Seriallar yuklanmoqda...</span>
        </div>
      )}
      {!loading && hasMore && (
        <button className="load-more" onClick={() => setOffset((v) => v + PAGE)}>
          Yana seriallar ↓
        </button>
      )}
    </section>
  )
}

export default SeriesSection
