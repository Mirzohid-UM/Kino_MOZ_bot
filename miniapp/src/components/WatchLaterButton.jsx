import { useState } from 'react'

import { setWatchLater } from '../services/api'

// Kinoni "Keyin ko'raman" ro'yxatiga qo'shadi yoki oladi.
function WatchLaterButton({ movie, initData, onChanged }) {
  const [saved, setSaved] = useState(Boolean(movie.in_watch_later))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function toggle() {
    if (busy || !initData) return
    setBusy(true)
    setError('')
    try {
      const response = await setWatchLater(movie.id, initData, !saved)
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Saqlanmadi.')
      setSaved(result.in_watch_later)
      onChanged?.()
    } catch (e) {
      setError(`❌ ${e.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button
        type="button"
        className={saved ? 'later-button saved' : 'later-button'}
        onClick={toggle}
        disabled={busy}
        aria-pressed={saved}
      >
        {saved ? '✓ Keyin ko‘raman ro‘yxatida' : '🔖 Keyin ko‘raman'}
      </button>
      {error && <div className="notice-message">{error}</div>}
    </>
  )
}

export default WatchLaterButton
