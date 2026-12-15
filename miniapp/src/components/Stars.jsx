const SCORES = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

// 10 yulduz = 10 ball. onRate berilsa bosiladi, aks holda faqat ko'rsatadi.
function Stars({ value, onRate, disabled }) {
  const filled = Math.round(value || 0)

  if (!onRate) {
    return (
      <span className="stars" role="img" aria-label={`${value || 0} / 10`}>
        {SCORES.map((n) => (
          <span key={n} className={n <= filled ? 'star on' : 'star'}>
            ★
          </span>
        ))}
      </span>
    )
  }

  return (
    <div className="stars stars-input" role="group" aria-label="Kinoga baho bering">
      {SCORES.map((n) => (
        <button
          key={n}
          type="button"
          className={n <= filled ? 'star on' : 'star'}
          onClick={() => onRate(n)}
          disabled={disabled}
          aria-label={`${n} ball`}
          aria-pressed={filled === n}
        >
          ★
        </button>
      ))}
    </div>
  )
}

export default Stars
