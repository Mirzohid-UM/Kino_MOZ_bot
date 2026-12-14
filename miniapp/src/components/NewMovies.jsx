// "Yangi qo'shilganlar": oxirgi 10 kino, katta posterlar bilan gorizontal qator.
function NewMovies({ movies, onOpen }) {
  if (!movies?.length) return null

  return (
    <section className="new-movies" aria-label="Yangi qo‘shilgan kinolar">
      <div className="new-movies-head">
        <h3>🆕 Yangi qo‘shilganlar</h3>
        <span className="muted">{movies.length} ta</span>
      </div>
      <div className="new-movies-row">
        {movies.map((movie, index) => (
          <button
            key={movie.id}
            type="button"
            className="new-movie"
            onClick={() => onOpen(movie.id)}
          >
            <div className="new-movie-poster">
              <div className="poster-fallback">
                <span>🎬</span>
                <small>KINO MOZ</small>
              </div>
              {movie.poster_url && (
                <img
                  src={movie.poster_url}
                  alt={movie.title}
                  loading={index < 3 ? 'eager' : 'lazy'}
                  onError={(event) => {
                    event.currentTarget.style.display = 'none'
                  }}
                />
              )}
              <span className="new-badge">YANGI</span>
              {movie.rating_count > 0 && (
                <span className="new-rating">⭐ {movie.rating_avg.toFixed(1)}</span>
              )}
            </div>
            <strong>{movie.title}</strong>
            <small className="muted">
              {movie.release_year || ''}
              {movie.genres?.length > 0 &&
                `${movie.release_year ? ' · ' : ''}${movie.genres[0]}`}
            </small>
          </button>
        ))}
      </div>
    </section>
  )
}

export default NewMovies
