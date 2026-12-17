// Bosh sahifadagi katta blok: eng yangi kino (premyera).
function HomeHero({ movie, onOpen }) {
  if (!movie) return null
  const meta = [movie.release_year, ...(movie.genres || []).slice(0, 2)]
    .filter(Boolean)
    .join(' · ')

  return (
    <section className="home-hero" aria-label="Premyera">
      {movie.poster_url && (
        <img
          className="home-hero-img"
          src={movie.poster_url}
          alt=""
          onError={(event) => {
            event.currentTarget.style.display = 'none'
          }}
        />
      )}
      <span className="home-hero-label">PREMYERA</span>
      <div className="home-hero-body">
        <h2>{movie.title}</h2>
        {meta && <p>{meta}</p>}
        <button type="button" className="home-hero-play" onClick={() => onOpen(movie.id)}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <path d="M7 4.5v15l12-7.5z" />
          </svg>
          Ko‘rish
        </button>
      </div>
    </section>
  )
}

export default HomeHero
