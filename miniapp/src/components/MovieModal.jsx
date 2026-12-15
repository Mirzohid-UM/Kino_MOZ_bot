
import { useState } from 'react'

import { getYouTubeEmbedUrl, isSafeHttpUrl } from '../utils/youtube'
import MovieFeedback from './MovieFeedback'
import AdminDelete from './AdminDelete'
import AdminPoster from './AdminPoster'
import AdminEdit from './AdminEdit'
import WatchLaterButton from './WatchLaterButton'

function MovieModal({
  selectedMovie,
  detailLoading,
  detailError,
  watching,
  watchNotice,
  onClose,
  onWatch,
  initData,
  isAdmin,
  onDeleted,
  onPosterChanged,
  onEdited,
  onRated,
  onLaterChanged,
}) {
  // Sifat variantlari bo'lsa, standart - eng yuqori sifat (ro'yxatda birinchi).
  const variants = selectedMovie?.variants || []
  const [variantId, setVariantId] = useState(null)
  const chosen =
    variants.find((v) => v.id === variantId) || variants[0] || null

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

              {variants.length > 1 && (
                <div className="quality-picker" role="group" aria-label="Sifat">
                  <span className="muted">🎞 Sifat:</span>
                  {variants.map((v) => (
                    <button
                      key={v.id}
                      type="button"
                      className={
                        chosen?.id === v.id ? 'quality-btn active' : 'quality-btn'
                      }
                      onClick={() => setVariantId(v.id)}
                      aria-pressed={chosen?.id === v.id}
                    >
                      {v.label}
                    </button>
                  ))}
                </div>
              )}

              <button
                className="primary-button watch-button"
                onClick={() => onWatch(chosen?.id)}
                disabled={watching}
              >
                {watching
                  ? 'Kino yuborilmoqda...'
                  : '▶️ Telegram orqali kinoni ko‘rish'}
              </button>

              {selectedMovie.in_watch_later != null && (
                <WatchLaterButton
                  key={`later-${selectedMovie.id}`}
                  movie={selectedMovie}
                  initData={initData}
                  onChanged={onLaterChanged}
                />
              )}

              {watchNotice && (
                <div className="notice-message">
                  {watchNotice}
                </div>
              )}

              <p className="security-note">
                🔒 Kino Telegram shaxsiy chatiga yuboriladi.
              </p>

              {isAdmin && (
                <AdminEdit
                  key={`edit-${selectedMovie.id}`}
                  movie={selectedMovie}
                  initData={initData}
                  onSaved={onEdited}
                />
              )}

              {isAdmin && (
                <AdminPoster
                  movieId={selectedMovie.id}
                  initData={initData}
                  onChanged={onPosterChanged}
                />
              )}

              {isAdmin && (
                <AdminDelete
                  key={`delete-${chosen?.id || selectedMovie.id}`}
                  movieId={chosen?.id || selectedMovie.id}
                  label={variants.length > 1 ? chosen?.label : ''}
                  initData={initData}
                  onDeleted={onDeleted}
                />
              )}

              {/* key'lar shu ro'yxatda takrorlanmasin: bir xil key bo'lsa React
                  har yangilanishda blokni qayta qo'shib boradi. */}
              <MovieFeedback
                key={`feedback-${selectedMovie.id}`}
                movie={selectedMovie}
                initData={initData}
                isAdmin={isAdmin}
                onRated={onRated}
              />
            </div>
          </>
        )}
      </section>
    </div>
  )
}

export default MovieModal
