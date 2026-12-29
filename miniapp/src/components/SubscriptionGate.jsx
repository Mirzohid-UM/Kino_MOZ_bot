
import { formatTime } from '../utils/formatTime'
import Brand from './Brand'
import Footer from './Footer'

function SubscriptionGate({
  nav,
  tabs,
  request,
  sending,
  notice,
  buttonDisabled,
  buttonText,
  onRequest,
}) {
  return (
    <main className={nav ? 'app-shell has-nav' : 'app-shell'}>
      <Brand />
      {tabs}

      <div className="welcome-block">
        <span className="eyebrow">KINO MOZ PREMIUM</span>
        <h1>
          Kino olami
          <br />
          <span>sizni kutmoqda.</span>
        </h1>
        <p className="muted">
          Sevimli filmlaringizni toping va tomosha qilishdan zavqlaning.
        </p>
      </div>

      <section className="gate-card">
        <div className="lock-orbit">
          <div className="lock-icon">🔐</div>
          <div className="orbit orbit-one" />
          <div className="orbit orbit-two" />
        </div>

        <span className="status-label">
          <span className="status-dot" />
          OBUNA TALAB QILINADI
        </span>

        <h2>Sizda obuna yo‘q</h2>

        <p className="gate-description">
          Kino katalogidan foydalanish uchun admin tomonidan ruxsat olishingiz
          kerak.
        </p>

        <div className="feature-list">
          <div>
            <span>🎬</span>
            <span>Minglab kinolar katalogi</span>
          </div>
          <div>
            <span>🎞️</span>
            <span>Posterlar va tizerlar</span>
          </div>
          <div>
            <span>⭐</span>
            <span>Sevimli kinolaringiz</span>
          </div>
        </div>

        {request.pending && (
          <div className="request-status">
            <div className="status-icon">⏳</div>
            <div>
              <strong>So‘rovingiz yuborilgan</strong>
              <p>Adminlar javobini kuting.</p>
              {request.request_id && (
                <small>Request ID: {request.request_id}</small>
              )}
            </div>
          </div>
        )}

        {request.cooldown && (
          <p className="warning-message">
            So‘rov yuborish vaqtincha cheklangan.
            <br />
            Qolgan vaqt: {formatTime(request.cooldown_remaining)}
          </p>
        )}

        {request.waiting && !request.cooldown && (
          <p className="waiting-message">
            Qayta eslatish uchun yana{' '}
            {formatTime(request.wait_remaining)} kuting.
          </p>
        )}

        <button
          className="primary-button"
          onClick={onRequest}
          disabled={buttonDisabled}
        >
          {sending && <span className="button-spinner" />}
          {buttonText}
          {!sending && !buttonDisabled && <span>→</span>}
        </button>

        {notice && (
          <div className="notice-message">
            {notice}
          </div>
        )}

        <p className="security-note">
          🔒 Ruxsat so‘rovingiz xavfsiz tarzda adminlarga yuboriladi.
        </p>
      </section>

      <Footer />
      {nav}
    </main>
  )
}

export default SubscriptionGate
