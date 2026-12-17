import { useEffect, useState } from 'react'
import { getTop } from '../services/api'

const PERIODS = [
  ['day', 'Kunlik'],
  ['week', 'Haftalik'],
  ['month', 'Oylik'],
]

// Top-10: tanlangan davrda eng ko'p odam ko'rgan kinolar.
// Hali hech kim ko'rmagan bo'lsa (yoki xato bo'lsa) bo'lim chiqmaydi.
function TopTen({ initData, refreshKey, onOpen }) {
  const [period, setPeriod] = useState('week')
  const [items, setItems] = useState({})

  useEffect(() => {
    if (!initData) return
    let cancelled = false
    getTop(initData, period)
      .then((response) => (response.ok ? response.json() : null))
      .then((result) => {
        if (cancelled || !result) return
        const list = result.items || []
        setItems((current) => ({ ...current, [period]: list }))
        // Haftada hech kim ko'rmagan bo'lsa, oylikka o'tamiz.
        if (period === 'week' && list.length === 0) setPeriod('month')
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [initData, period, refreshKey])

  const movies = items[period]
  const empty = (key) => items[key] && items[key].length === 0
  // Hafta ham, oy ham bo'sh: hali statistika yo'q, bo'lim chiqmaydi.
  if (empty('week') && empty('month')) return null

  return (
    <section className="top-ten" aria-label="Top-10">
      <div className="top-ten-head">
        <h3>Top-10</h3>
        <div className="top-ten-tabs" role="tablist" aria-label="Davr">
          {PERIODS.map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={period === value}
              className={period === value ? 'active' : ''}
              onClick={() => setPeriod(value)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {movies && movies.length === 0 && (
        <p className="muted top-ten-empty">Bu davrda hali hech narsa ko‘rilmagan.</p>
      )}
      <ol className="top-ten-row">
        {(movies || []).map((movie, index) => (
          <li key={movie.id}>
            <button type="button" onClick={() => onOpen(movie.id)} aria-label={`${index + 1}. ${movie.title}`}>
              <span className="top-ten-rank" aria-hidden="true">{index + 1}</span>
              <span className="top-ten-poster">
                <span className="top-ten-fallback">{movie.title}</span>
                {movie.poster_url && (
                  <img
                    src={movie.poster_url}
                    alt=""
                    loading={index < 3 ? 'eager' : 'lazy'}
                    onError={(event) => {
                      event.currentTarget.style.display = 'none'
                    }}
                  />
                )}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </section>
  )
}

export default TopTen
