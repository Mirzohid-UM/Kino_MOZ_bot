// Pastki panel: Bosh sahifa, Qidiruv, Profil.
const ICONS = {
  home: <path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z" />,
  search: (
    <>
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-3.5-3.5" />
    </>
  ),
  profile: (
    <>
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21c0-4 3.6-6 8-6s8 2 8 6" />
    </>
  ),
}

const TABS = [
  { key: 'home', name: 'Bosh sahifa' },
  { key: 'search', name: 'Qidiruv' },
  { key: 'profile', name: 'Profil' },
]

function BottomNav({ value, onChange }) {
  return (
    <nav className="bottom-nav" aria-label="Asosiy menyu">
      {TABS.map((t) => (
        <button
          key={t.key}
          type="button"
          className={value === t.key ? 'active' : ''}
          aria-current={value === t.key ? 'page' : undefined}
          onClick={() => onChange(t.key)}
        >
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor"
            strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            {ICONS[t.key]}
          </svg>
          <span>{t.name}</span>
        </button>
      ))}
    </nav>
  )
}

export default BottomNav
