import { useState } from 'react'

import { getAlerts, saveAlerts } from '../services/api'

// Yangi kino xabarlari: janr tanlash va butunlay o'chirish. Sozlama panel
// ochilganda olinadi, har bir bosish darhol saqlanadi.
function GenreAlerts({ initData }) {
  const [open, setOpen] = useState(false)
  const [settings, setSettings] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function run(request) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const response = await request()
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Saqlanmadi.')
      setSettings((current) => ({ ...current, ...result }))
    } catch (e) {
      setError(`❌ ${e.message}`)
    } finally {
      setBusy(false)
    }
  }

  function toggleOpen() {
    setOpen(!open)
    if (!open && !settings) void run(() => getAlerts(initData))
  }

  function toggleGenre(genre) {
    const chosen = settings.genres.includes(genre)
      ? settings.genres.filter((g) => g !== genre)
      : [...settings.genres, genre]
    void run(() => saveAlerts(initData, true, chosen))
  }

  const on = settings?.enabled && settings.genres.length > 0

  return (
    <section className="genre-alerts">
      <button
        type="button"
        className="later-button"
        onClick={toggleOpen}
        aria-expanded={open}
      >
        🔔 Yangi kino xabarlari {open ? '▴' : '▾'}
      </button>

      {open && settings && (
        <div className="genre-alerts-body">
          <p className="muted">
            Janr tanlang: shu janrda yangi kino qo‘shilsa, bot sizga yozadi.
          </p>
          <div className="genre-alerts-chips" role="group" aria-label="Kuzatiladigan janrlar">
            {settings.available.map((genre) => {
              const active = settings.genres.includes(genre)
              return (
                <button
                  key={genre}
                  type="button"
                  className={active ? 'filter-chip active' : 'filter-chip'}
                  onClick={() => toggleGenre(genre)}
                  disabled={busy}
                  aria-pressed={active}
                >
                  {genre}
                </button>
              )
            })}
          </div>
          {settings.genres.length > 0 && (
            <button
              type="button"
              className="later-button"
              disabled={busy}
              onClick={() =>
                run(() => saveAlerts(initData, !settings.enabled, settings.genres))
              }
            >
              {on ? '🔕 Xabarlarni o‘chirish' : '🔔 Xabarlarni yoqish'}
            </button>
          )}
          {settings.genres.length > 0 && !settings.enabled && (
            <p className="muted">Xabarlar hozir o‘chirilgan.</p>
          )}
        </div>
      )}
      {error && <div className="notice-message">{error}</div>}
    </section>
  )
}

export default GenreAlerts
