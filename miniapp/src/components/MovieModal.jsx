
import { getYouTubeEmbedUrl, isSafeHttpUrl } from '../utils/youtube'

function MovieModal({
  selectedMovie,
  detailLoading,
  detailError,
  watching,
  watchNotice,
  onClose,
  onWatch,
}) {
  return (
    <div
      className="movie-modal-backdrop"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <section
        className="movie-modal"
        role="dialog"
        aria-modal="true"
        aria-label="Kino tafsilotlari"
      >
        <button
          className="modal-close"
          onClick={onClose}
          aria-label="Yopish"
        >
          ×
        </button>

        {detailLoading && (
          <div className="modal-loading">
            <div className="loader" />
            <p>Kino ma’lumotlari olinmoqda...</p>
          </div>
        )}

        {detailError && (
          <div className="notice-message">
            {detailError}
          </div>
        )}

        {selectedMovie && (
          <>
            <div className="modal-poster">
              {selectedMovie.poster_url ? (
                <img
                  src={selectedMovie.poster_url}
                  alt={selectedMovie.title}
                />
              ) : (
                <div className="modal-poster-fallback">
                  🎬
                  <span>KINO MOZ</span>
                </div>
              )}
            </div>

            <div className="modal-movie-info">
              <span className="eyebrow">KINO MOZ COLLECTION</span>

              <h2>{selectedMovie.title}</h2>

              <div className="detail-meta">
                {selectedMovie.release_year || 'Yili noma’lum'}
                {selectedMovie.duration_minutes
                  ? ` · ${selectedMovie.duration_minutes} daqiqa`
                  : ''}
              </div>

              {selectedMovie.genres?.length > 0 && (
                <div className="genre-list">
                  {selectedMovie.genres.map((genre) => (
                    <span key={genre}>{genre}</span>
                  ))}
                </div>
              )}

              <p className="detail-description">
                {selectedMovie.description ||
                  'Bu kino haqida tavsif hozircha mavjud emas.'}
              </p>

              {selectedMovie.trailer_url &&
                (getYouTubeEmbedUrl(selectedMovie.trailer_url) ||
                  isSafeHttpUrl(selectedMovie.trailer_url)) && (
                <div className="trailer-section">
                  <h3>🎞️ Kino tizeri</h3>

                  {getYouTubeEmbedUrl(selectedMovie.trailer_url) ? (
                    <iframe
                      src={getYouTubeEmbedUrl(
                        selectedMovie.trailer_url
                      )}
                      title={`${selectedMovie.title} tizeri`}
                      allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                      allowFullScreen
                    />
                  ) : isSafeHttpUrl(selectedMovie.trailer_url) ? (
                    <a
                      href={selectedMovie.trailer_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="trailer-link"
                    >
                      ▶️ Tizerni ochish
                    </a>
                  ) : null}
                </div>
              )}

              <button
                className="primary-button watch-button"
                onClick={onWatch}
                disabled={watching}
              >
                {watching
                  ? 'Kino yuborilmoqda...'
                  : '▶️ Telegram orqali kinoni ko‘rish'}
              </button>

              {watchNotice && (
                <div className="notice-message">
                  {watchNotice}
                </div>
              )}

              <p className="security-note">
                🔒 Kino Telegram shaxsiy chatiga yuboriladi.
              </p>
            </div>
          </>
        )}
      </section>
    </div>
  )
}

export default MovieModal
