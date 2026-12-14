import { useState } from 'react'

import { commentMovie, rateMovie } from '../services/api'

const SCORES = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
const MAX_LEN = 500

// Baho (1-10) va obunachilar fikrlari. Fikr admin tasdiqlagandan keyin
// ko'rinadi, shuning uchun yuborilgan fikr ro'yxatga darhol qo'shilmaydi.
function MovieFeedback({ movie, initData }) {
  const [avg, setAvg] = useState(movie.rating_avg)
  const [count, setCount] = useState(movie.rating_count || 0)
  const [mine, setMine] = useState(movie.my_rating)
  const [rating, setRating] = useState(false)
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [notice, setNotice] = useState('')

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
      if (!response.ok) throw new Error(result.detail || 'Fikr yuborilmadi.')
      setText('')
      setNotice(result.message)
    } catch (error) {
      setNotice(`❌ ${error.message}`)
    } finally {
      setSending(false)
    }
  }

  const comments = movie.comments || []

  return (
    <div className="feedback">
      <div className="rating-head">
        <h3>⭐ Baho</h3>
        <span className="rating-avg">
          {count > 0 ? `${avg.toFixed(1)}/10 · ${count} ta baho` : 'Hali baho yo‘q'}
        </span>
      </div>

      <div className="rating-scale" role="group" aria-label="Kinoga baho bering">
        {SCORES.map((n) => (
          <button
            key={n}
            type="button"
            className={mine === n ? 'rating-btn active' : 'rating-btn'}
            onClick={() => rate(n)}
            disabled={rating}
            aria-pressed={mine === n}
          >
            {n}
          </button>
        ))}
      </div>
      {mine && <p className="muted rating-mine">Sizning bahoyingiz: {mine}/10</p>}

      <h3 className="comments-title">💬 Fikrlar ({comments.length})</h3>

      <form className="comment-form" onSubmit={submit}>
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value.slice(0, MAX_LEN))}
          placeholder="Kino haqida fikringizni yozing..."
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
        <p className="muted">Fikr admin tekshirgandan keyin chiqadi.</p>
      </form>

      {notice && <div className="notice-message">{notice}</div>}

      <ul className="comment-list">
        {comments.map((c) => (
          <li key={c.id}>
            <b>{c.name}</b>
            <p>{c.text}</p>
          </li>
        ))}
      </ul>
    </div>
  )
}

export default MovieFeedback
