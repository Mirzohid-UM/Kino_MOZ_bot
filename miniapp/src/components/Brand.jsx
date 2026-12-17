// Sarlavha: logotip va o'ng tomonda ixtiyoriy belgi (masalan, obuna muddati).
function Brand({ badge }) {
  return (
    <header className="brand-header">
      <div className="brand-mark" aria-hidden="true">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <rect x="3" y="4" width="18" height="16" rx="2" />
          <path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4" />
        </svg>
      </div>
      <div className="brand-name">
        <strong>Kino MOZ</strong>
      </div>
      {badge && <div className="brand-badge">{badge}</div>}
    </header>
  )
}

export default Brand
