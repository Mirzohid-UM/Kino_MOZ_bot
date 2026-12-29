import { shortRemaining } from '../utils/formatTime'
import GenreAlerts from './GenreAlerts'
import MovieCard from './MovieCard'

// 1766... -> "24.12.2026 15:48" (telefonning o'z vaqt mintaqasida).
function formatDate(seconds) {
  const d = new Date(seconds * 1000)
  const two = (n) => String(n).padStart(2, '0')
  return `${two(d.getDate())}.${two(d.getMonth() + 1)}.${d.getFullYear()} ${two(d.getHours())}:${two(d.getMinutes())}`
}

// Profil bo'limi: kim, obuna holati, saqlangan kinolar va xabarlar sozlamasi.
function ProfileSection({
  initData,
  user,
  subscription,
  subscribed,
  watchLater,
  onOpenMovie,
  request,
  buttonDisabled,
  buttonText,
  sending,
  notice,
  onRequest,
}) {
  const name = user?.first_name || 'Foydalanuvchi'

  return (
    <section className="catalog-section profile-section">
      <div className="profile-card">
        <div className="profile-avatar" aria-hidden="true">
          {name.slice(0, 1).toUpperCase()}
        </div>
        <div>
          <h2>{name}</h2>
          <p className="muted">
            {user?.username && `@${user.username}`}
            {user?.username && user?.id && ' · '}
            {user?.id && `ID ${user.id}`}
          </p>
          {user?.is_admin && <span className="profile-admin">Admin</span>}
        </div>
      </div>

      <div className="profile-card profile-subscription">
        <span className="muted">Obuna</span>
        {subscribed ? (
          <>
            <strong>Faol · {shortRemaining(subscription.remaining_seconds)} qoldi</strong>
            {subscription.expires_at && (
              <span className="muted">{formatDate(subscription.expires_at)} gacha</span>
            )}
          </>
        ) : (
          <>
            <strong>Obuna yo‘q</strong>
            {request.pending && (
              <span className="muted">So‘rovingiz yuborilgan, admin javobini kuting.</span>
            )}
            <button
              type="button"
              className="primary-button"
              onClick={onRequest}
              disabled={buttonDisabled}
            >
              {sending && <span className="button-spinner" />}
              {buttonText}
            </button>
            {notice && <div className="notice-message">{notice}</div>}
          </>
        )}
      </div>

      {subscribed && (
        <>
          <h2 className="catalog-title">Keyin ko‘raman</h2>
          {watchLater.length > 0 ? (
            <div className="movie-grid">
              {watchLater.map((movie) => (
                <MovieCard key={movie.id} movie={movie} onClick={() => onOpenMovie(movie.id)} />
              ))}
            </div>
          ) : (
            <p className="muted">
              Hozircha bo‘sh. Kino oynasidagi “Keyin ko‘raman” tugmasi bilan qo‘shasiz.
            </p>
          )}
          <GenreAlerts initData={initData} />
        </>
      )}
    </section>
  )
}

export default ProfileSection
