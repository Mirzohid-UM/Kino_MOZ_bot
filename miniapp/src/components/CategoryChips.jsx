// Bo'limlar: Hammasi, Kinolar, Multfilmlar, Anime, K-drama, Hind, Turk.
// Kinosi yo'q bo'limlar ko'rsatilmaydi; tanlangani bo'sh bo'lib qolsa ham turadi.
function CategoryChips({ categories, value, onChange }) {
  const visible = (categories || []).filter((c) => c.count > 0 || c.key === value)
  // Faqat bitta bo'lim bo'lsa (hammasi oddiy kino), tugmalar ma'nosiz.
  if (visible.length < 2) return null

  const chips = [{ key: '', name: 'Hammasi' }, ...visible]
  return (
    <nav className="category-chips" aria-label="Bo‘limlar">
      {chips.map((c) => (
        <button
          key={c.key || 'all'}
          type="button"
          aria-pressed={value === c.key}
          className={value === c.key ? 'active' : ''}
          onClick={() => onChange(c.key)}
        >
          {c.name}
        </button>
      ))}
    </nav>
  )
}

export default CategoryChips
