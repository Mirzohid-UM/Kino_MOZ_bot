// Janr va yil (o'n yillik) bo'yicha filtr: gorizontal aylantiriladigan tugmalar.
function Chip({ active, onClick, children }) {
  return (
    <button
      type="button"
      className={active ? 'filter-chip active' : 'filter-chip'}
      onClick={onClick}
      aria-pressed={active}
    >
      {children}
    </button>
  )
}

function CatalogFilters({ facets, genre, decade, onGenre, onDecade }) {
  const genres = facets?.genres || []
  const decades = facets?.decades || []
  if (!genres.length && !decades.length) return null

  return (
    <div className="catalog-filters">
      {genres.length > 0 && (
        <div className="filter-row" role="group" aria-label="Janr">
          <Chip active={!genre} onClick={() => onGenre('')}>
            🎭 Barcha janrlar
          </Chip>
          {genres.map((g) => (
            <Chip
              key={g.name}
              active={genre === g.name}
              onClick={() => onGenre(genre === g.name ? '' : g.name)}
            >
              {g.name} <small>{g.count}</small>
            </Chip>
          ))}
        </div>
      )}

      {decades.length > 0 && (
        <div className="filter-row" role="group" aria-label="Yil">
          <Chip active={!decade} onClick={() => onDecade(null)}>
            📅 Barcha yillar
          </Chip>
          {decades.map((d) => (
            <Chip
              key={d.decade}
              active={decade === d.decade}
              onClick={() => onDecade(decade === d.decade ? null : d.decade)}
            >
              {d.decade}-yillar <small>{d.count}</small>
            </Chip>
          ))}
        </div>
      )}
    </div>
  )
}

export default CatalogFilters
