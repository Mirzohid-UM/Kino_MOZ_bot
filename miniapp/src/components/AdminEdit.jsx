import { useState } from 'react'

import { editMovie } from '../services/api'

const GENRES = [
  'Jangari', 'Sarguzasht', 'Ilmiy-fantastik', 'Triller', 'Fentezi', 'Drama',
  'Komediya', 'Kriminal', 'Oilaviy', 'Qo\'rqinchli', 'Multfilm', 'Sirli',
  'Romantik', 'Tarixiy', 'Urush', 'Hujjatli', 'Musiqiy', 'Vestern', 'TV film',
]
const MAX_GENRES = 6

const MOVIE_NOTE =
  'Kanaldagi post matni o‘zgarmaydi: faqat bot va ilova ma’lumoti. Eski nom bilan qidirsa ham topiladi.'

// Faqat admin: nom, tavsif, yil va janrlarni tahrirlash (kino yoki serial).
function AdminEdit({ movie, initData, onSaved, send = editMovie, note = MOVIE_NOTE }) {
  const [open, setOpen] = useState(false)
  const [title, setTitle] = useState(movie.title || '')
  const [description, setDescription] = useState(movie.description || '')
  const [year, setYear] = useState(movie.release_year ? String(movie.release_year) : '')
  const [genres, setGenres] = useState(movie.genres || [])
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')

  function toggleGenre(name) {
    setGenres((current) =>
      current.includes(name)
        ? current.filter((g) => g !== name)
        : current.length < MAX_GENRES
          ? [...current, name]
          : current,
    )
  }

  async function save(event) {
    event.preventDefault()
    const changes = {}
    if (title.trim() !== (movie.title || '')) changes.title = title.trim()
    if (description.trim() !== (movie.description || '')) {
      changes.description = description.trim() || null
    }
    const yearNum = year ? Number(year) : null
    if (yearNum !== (movie.release_year || null)) changes.release_year = yearNum
    if (genres.join('|') !== (movie.genres || []).join('|')) changes.genres = genres

    if (!Object.keys(changes).length) {
      setNotice('O‘zgarish yo‘q.')
      return
    }
    if ('title' in changes && !changes.title) {
      setNotice('❌ Nom bo‘sh bo‘lmasin.')
      return
    }
    if (yearNum && (yearNum < 1888 || yearNum > 2100)) {
      setNotice('❌ Yil 1888–2100 oralig‘ida bo‘lsin.')
      return
    }

    setBusy(true)
    setNotice('')
    try {
      const response = await send(movie.id, initData, changes)
      const result = await response.json().catch(() => ({}))
      if (!response.ok) {
        const detail = Array.isArray(result.detail)
          ? result.detail[0]?.msg
          : result.detail
        throw new Error(detail || 'Saqlanmadi.')
      }
      setNotice('✅ Saqlandi.')
      setOpen(false)
      onSaved(result.ids || [movie.id], result.movie || result.series)
    } catch (err) {
      setNotice(`❌ ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  if (!open) {
    return (
      <div className="admin-edit">
        <button type="button" onClick={() => setOpen(true)}>
          ✏️ Nom, tavsif, yil, janrni tahrirlash
        </button>
        {notice && <span className="muted">{notice}</span>}
      </div>
    )
  }

  return (
    <form className="admin-edit admin-edit-form" onSubmit={save}>
      <label>
        Nomi
        <input value={title} maxLength={150} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <label>
        Tavsif
        <textarea
          value={description}
          maxLength={2000}
          rows={5}
          onChange={(e) => setDescription(e.target.value)}
        />
      </label>
      <label>
        Yili
        <input
          value={year}
          inputMode="numeric"
          maxLength={4}
          placeholder="masalan 2010"
          onChange={(e) => setYear(e.target.value.replace(/\D/g, ''))}
        />
      </label>
      <div className="admin-edit-genres">
        <span>Janrlar ({genres.length}/{MAX_GENRES})</span>
        <div>
          {GENRES.map((g) => (
            <button
              key={g}
              type="button"
              className={genres.includes(g) ? 'filter-chip active' : 'filter-chip'}
              onClick={() => toggleGenre(g)}
              aria-pressed={genres.includes(g)}
            >
              {g}
            </button>
          ))}
        </div>
      </div>
      <p className="muted">{note}</p>
      <div className="admin-edit-actions">
        <button type="submit" className="primary" disabled={busy}>
          {busy ? 'Saqlanmoqda...' : '💾 Saqlash'}
        </button>
        <button type="button" onClick={() => setOpen(false)} disabled={busy}>
          Bekor
        </button>
      </div>
      {notice && <span className="muted">{notice}</span>}
    </form>
  )
}

export default AdminEdit
