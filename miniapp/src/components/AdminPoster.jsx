import { useRef, useState } from 'react'

import { uploadPoster } from '../services/api'

const MAX_SIDE = 1000

// Rasmni 1000px gacha kichraytirib JPEG qiladi (telefon rasmlari katta bo'ladi).
function shrink(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      const scale = Math.min(1, MAX_SIDE / Math.max(img.width, img.height))
      const canvas = document.createElement('canvas')
      canvas.width = Math.round(img.width * scale)
      canvas.height = Math.round(img.height * scale)
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height)
      URL.revokeObjectURL(url)
      canvas.toBlob(
        (blob) => (blob ? resolve(blob) : reject(new Error('Rasm o‘qilmadi.'))),
        'image/jpeg',
        0.9,
      )
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error('Bu fayl rasm emas.'))
    }
    img.src = url
  })
}

// Faqat admin: kino (hamma sifatlari) yoki serial posterini almashtirish.
function AdminPoster({ movieId, initData, onChanged, upload = uploadPoster }) {
  const input = useRef(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')

  async function handleFile(event) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setBusy(true)
    setNotice('')
    try {
      const blob = await shrink(file)
      const response = await upload(movieId, initData, blob)
      const result = await response.json().catch(() => ({}))
      if (!response.ok) {
        throw new Error(result.detail || 'Poster yuklanmadi.')
      }
      setNotice('✅ Poster yangilandi.')
      onChanged(result.ids || [movieId], result.poster_url)
    } catch (err) {
      setNotice(`❌ ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="admin-poster">
      <input
        ref={input}
        type="file"
        accept="image/*"
        hidden
        onChange={handleFile}
      />
      <button type="button" onClick={() => input.current?.click()} disabled={busy}>
        {busy ? 'Yuklanmoqda...' : '🖼 Posterni almashtirish'}
      </button>
      {notice && <span className="muted">{notice}</span>}
    </div>
  )
}

export default AdminPoster
