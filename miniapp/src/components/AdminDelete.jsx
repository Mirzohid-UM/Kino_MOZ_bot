import { useState } from 'react'

import { deleteMovie } from '../services/api'

// Faqat admin ko'radi: kinoni botdan yoki kanaldan ham o'chirish (tasdiq bilan).
function AdminDelete({ movieId, label, initData, onDeleted }) {
  const [confirm, setConfirm] = useState(null) // null | 'bot' | 'channel'
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function run() {
    setBusy(true)
    setError('')
    try {
      const response = await deleteMovie(movieId, initData, confirm === 'channel')
      const result = await response.json().catch(() => ({}))
      if (response.status === 404) {
        // Allaqachon o'chirilgan (masalan, post kanalda yo'q edi).
        onDeleted(movieId)
        return
      }
      if (!response.ok) {
        throw new Error(result.detail || 'O‘chirib bo‘lmadi.')
      }
      onDeleted(movieId)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <div className="admin-delete">
      <span className="muted">🛠 Admin{label ? ` · ${label}` : ''}</span>
      {!confirm ? (
        <div className="admin-delete-row">
          <button type="button" onClick={() => setConfirm('bot')}>
            🗂 Botdan o‘chirish
          </button>
          <button type="button" className="danger" onClick={() => setConfirm('channel')}>
            🗑 Kanaldan ham o‘chirish
          </button>
        </div>
      ) : (
        <div className="admin-delete-row">
          <p>
            {confirm === 'channel'
              ? 'Post kanaldan va bazadan o‘chadi. Qaytarib bo‘lmaydi.'
              : 'Kino bazadan o‘chadi, kanaldagi post qoladi.'}
          </p>
          <button type="button" className="danger" onClick={run} disabled={busy}>
            {busy ? 'O‘chirilmoqda...' : 'Ha, o‘chirish'}
          </button>
          <button type="button" onClick={() => setConfirm(null)} disabled={busy}>
            Bekor
          </button>
        </div>
      )}
      {error && <div className="notice-message">{error}</div>}
    </div>
  )
}

export default AdminDelete
