import { useState } from 'react'

import { deleteSeries } from '../services/api'

// Faqat admin: serialni botdan o'chirish (tasdiq bilan). Kanal postlari qoladi.
function AdminSeriesDelete({ seriesId, name, initData, onDeleted }) {
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function run() {
    setBusy(true)
    setError('')
    try {
      const response = await deleteSeries(seriesId, initData)
      // 404: allaqachon o'chirilgan.
      if (!response.ok && response.status !== 404) {
        const result = await response.json().catch(() => ({}))
        throw new Error(result.detail || 'O‘chirib bo‘lmadi.')
      }
      onDeleted(seriesId)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <div className="admin-delete">
      <span className="muted">🛠 Admin</span>
      {!confirm ? (
        <div className="admin-delete-row">
          <button type="button" className="danger" onClick={() => setConfirm(true)}>
            🗑 Serialni o‘chirish
          </button>
        </div>
      ) : (
        <div className="admin-delete-row">
          <p>
            “{name}” hamma qismlari bilan botdan o‘chadi. Kanaldagi postlar qoladi.
          </p>
          <button type="button" className="danger" onClick={run} disabled={busy}>
            {busy ? 'O‘chirilmoqda...' : 'Ha, o‘chirish'}
          </button>
          <button type="button" onClick={() => setConfirm(false)} disabled={busy}>
            Bekor
          </button>
        </div>
      )}
      {error && <div className="notice-message">{error}</div>}
    </div>
  )
}

export default AdminSeriesDelete
