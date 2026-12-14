
function MovieCard({ movie, onClick }) {
  function handleKeyDown(event) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      onClick()
    }
  }

  return (
    <article
      className="movie-card"
      role="button"
      tabIndex={0}
      onClick={onClick}
      onKeyDown={handleKeyDown}
    >
      <div className="movie-poster">
        <div className="poster-fallback">
          <span>🎬</span>
          <small>KINO MOZ</small>
        </div>

        {movie.poster_url && (
          <img
            src={movie.poster_url}
            alt={movie.title}
            loading="lazy"
            onError={(event) => {
              event.currentTarget.style.display = 'none'
            }}
          />
        )}
      </div>

      <div className="movie-card-info">
        <h3>{movie.title}</h3>

        <div className="movie-meta">
          {movie.rating_count > 0 && `⭐ ${movie.rating_avg.toFixed(1)} · `}
          {movie.release_year || 'Yili noma’lum'}
          {movie.genres?.length > 0 &&
            ` · ${movie.genres.slice(0, 2).join(', ')}`}
        </div>
      </div>
    </article>
  )
}

export default MovieCard
