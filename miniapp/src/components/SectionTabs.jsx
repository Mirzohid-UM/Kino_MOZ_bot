// Ilova bo'limlari: Kinolar (obuna bilan) va Seriallar (bepul).
function SectionTabs({ value, onChange }) {
  const tabs = [
    { key: 'films', name: 'Kinolar' },
    { key: 'series', name: 'Seriallar', note: 'bepul' },
  ]
  return (
    <nav className="section-tabs" aria-label="Bo‘lim">
      {tabs.map((t) => (
        <button
          key={t.key}
          type="button"
          aria-pressed={value === t.key}
          className={value === t.key ? 'active' : ''}
          onClick={() => onChange(t.key)}
        >
          {t.name}
          {t.note && <small>{t.note}</small>}
        </button>
      ))}
    </nav>
  )
}

export default SectionTabs
