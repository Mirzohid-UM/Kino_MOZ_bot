import { useState } from 'react'

import { commentMovie, rateMovie } from '../services/api'
import AdminComment from './AdminComment'
import Stars from './Stars'

const MAX_LEN = 500
const STATUS = {
  pending: '⏳ Izohingiz tekshirilmoqda.',
  approved: '✅ Izohingiz e’lon qilingan.',
  rejected: '❌ Izohingiz rad etilgan. Tahrirlab, qayta yuborishingiz mumkin.',
}

// Baho (1-10, yulduzlar) va izohlar. Har bir kinoga bitta izoh: qayta yozilsa
// tahrirlanadi va admin tekshirgandan keyin chiqadi.
function MovieFeedback({ movie, initData, isAdmin, onRated }) {
  const [avg, setAvg] = useState(movie.rating_avg)
  const [count, setCount] = useState(movie.rating_count || 0)
  const [mine, setMine] = useState(movie.my_rating)
  const [rating, setRating] = useState(false)
  const [myComment, setMyComment] = useState(movie.my_comment)
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(movie.my_comment?.text || '')
  const [sending, setSending] = useState(false)
  const [notice, setNotice] = useState('')
  const [comments, setComments] = useState(movie.comments || [])

  async function rate(score) {
    if (rating || !initData) return
    setRating(true)
    setNotice('')
    try {
      const response = await rateMovie(movie.id, initData, score)
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Baho saqlanmadi.')
      setAvg(result.rating_avg)
      setCount(result.rating_count)
      setMine(result.my_rating)
      onRated?.()
    } catch (error) {
      setNotice(`❌ ${error.message}`)
    } finally {
      setRating(false)
    }
  }

  async function submit(event) {
    event.preventDefault()
    const body = text.trim()
    if (!body || sending || !initData) return
    setSending(true)
    setNotice('')
    try {
      const response = await commentMovie(movie.id, initData, body)
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || 'Izoh yuborilmadi.')
      setMyComment(result.my_comment)
      setText(result.my_comment.text)
      // Tahrir tasdiqlanguncha ro'yxatda ko'rinmaydi.
      if (result.my_comment.status !== 'approved') {
        setComments((current) => current.filter((c) => !c.mine))
      }
      setEditing(false)
      setNotice(result.message)
    } catch (error) {
      setNotice(`❌ ${error.message}`)
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="feedback">
      <div className="rating-head">
        <h3>⭐ Baho</h3>
        <span className="rating-avg">
          {count > 0 ? `${avg.toFixed(1)}/10 · ${count} ta baho` : 'Hali baho yo‘q'}
        </span>
      </div>
      {count > 0 && <Stars value={avg} />}

      <p className="muted rating-mine">
        {mine ? `Sizning bahoyingiz: ${mine}/10` : 'Yulduzni bosib baho bering:'}
      </p>
      <Stars value={mine} onRate={rate} disabled={rating} />

      <h3 className="comments-title">💬 Izohlar ({comments.length})</h3>

      {myComment && !editing ? (
        <div className="my-comment">
          <p>{myComment.text}</p>
          <small className="muted">{STATUS[myComment.status]}</small>
          <button type="button" onClick={() => setEditing(true)}>
            ✏️ Tahrirlash
          </button>
        </div>
      ) : (
        <form className="comment-form" onSubmit={submit}>
          <textarea
            value={text}
            onChange={(event) => setText(event.target.value.slice(0, MAX_LEN))}
            placeholder="Kino haqida izohingizni yozing..."
            rows={3}
            maxLength={MAX_LEN}
          />
          <div className="comment-form-row">
            <span className="muted">{text.length}/{MAX_LEN}</span>
            <button
              type="submit"
              className="primary-button comment-send"
              disabled={sending || !text.trim()}
            >
              {sending ? 'Yuborilmoqda...' : 'Yuborish'}
            </button>
          </div>
          <p className="muted">Har bir kinoga bitta izoh. Admin tekshirgandan keyin chiqadi.</p>
        </form>
      )}

      {notice && <div className="notice-message">{notice}</div>}

      <ul className="comment-list">
        {comments.map((c) => (
          <li key={c.id} className={c.pinned ? 'pinned' : ''}>
            <b>
              {c.pinned && '📌 '}
              {c.name}
              {c.mine && ' (siz)'}
            </b>
            {c.edited && <small className="muted"> · tahrirlangan</small>}
            <p>{c.text}</p>
            {c.admin_reply && (
              <div className="admin-reply">
                <b>Admin</b>
                <p>{c.admin_reply}</p>
              </div>
            )}
            {isAdmin && (
              <AdminComment
                comment={c}
                initData={initData}
                onChange={(fields) =>
                  setComments((current) =>
                    current.map((x) => (x.id === c.id ? { ...x, ...fields } : x)),
                  )
                }
                onDelete={() =>
                  setComments((current) => current.filter((x) => x.id !== c.id))
                }
              />
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

export default MovieFeedback
