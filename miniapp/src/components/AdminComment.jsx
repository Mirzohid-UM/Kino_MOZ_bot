import { useState } from 'react'

import { deleteComment, pinComment, replyComment } from '../services/api'

// Admin: izohga javob yozadi, qadaydi yoki o'chiradi. Bahoga ta'sir qilmaydi.
function AdminComment({ comment, initData, onChange, onDelete }) {
  const [mode, setMode] = useState('')
  const [reply, setReply] = useState(comment.admin_reply || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function run(request, done) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const response = await request()
      if (!response.ok) {
        const result = await response.json().catch(() => ({}))
        throw new Error(result.detail || 'Bajarilmadi.')
      }
      setMode('')
      done()
    } catch (e) {
      setError(`❌ ${e.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="admin-comment">
      <div className="admin-comment-row">
        <button type="button" disabled={busy} onClick={() => setMode(mode === 'reply' ? '' : 'reply')}>
          ↩️ Javob
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            run(
              () => pinComment(comment.id, initData, !comment.pinned),
              () => onChange({ pinned: !comment.pinned }),
            )
          }
        >
          {comment.pinned ? '📌 Yechish' : '📌 Qadash'}
        </button>
        {mode === 'delete' ? (
          <button
            type="button"
            className="danger"
            disabled={busy}
            onClick={() => run(() => deleteComment(comment.id, initData), onDelete)}
          >
            Ha, o‘chirish
          </button>
        ) : (
          <button type="button" disabled={busy} onClick={() => setMode('delete')}>
            🗑 O‘chirish
          </button>
        )}
      </div>

      {mode === 'reply' && (
        <form
          className="comment-form"
          onSubmit={(event) => {
            event.preventDefault()
            run(
              () => replyComment(comment.id, initData, reply),
              () => onChange({ admin_reply: reply.trim() || null }),
            )
          }}
        >
          <textarea
            value={reply}
            onChange={(event) => setReply(event.target.value)}
            placeholder="Admin javobi (bo‘sh qoldirilsa, javob olib tashlanadi)"
            rows={2}
            maxLength={500}
          />
          <div className="admin-comment-row">
            <button type="submit" disabled={busy}>
              Saqlash
            </button>
          </div>
        </form>
      )}
      {error && <div className="notice-message">{error}</div>}
    </div>
  )
}

export default AdminComment
