import { useEffect } from 'react'

import { isNewYearSeason } from '../utils/season'

// Yengil qor (faqat CSS transform, 22 dona) va chiroqli zarlar.
const FLAKES = Array.from({ length: 22 }, (_, i) => ({
  left: `${(i * 47 + 3) % 100}%`,
  size: 3 + (i % 3) * 1.5,
  duration: `${10 + (i % 5) * 2.5}s`,
  delay: `-${(i * 2.3) % 17}s`,
}))

function NewYearDecor() {
  const on = isNewYearSeason()

  useEffect(() => {
    if (!on) return undefined
    document.body.classList.add('new-year')
    return () => document.body.classList.remove('new-year')
  }, [on])

  if (!on) return null
  return (
    <div aria-hidden="true">
      <div className="garland">
        {Array.from({ length: 16 }, (_, i) => (
          <i key={i} />
        ))}
      </div>
      <div className="snow">
        {FLAKES.map((f, i) => (
          <span
            key={i}
            style={{
              left: f.left,
              width: f.size,
              height: f.size,
              animationDuration: f.duration,
              animationDelay: f.delay,
            }}
          />
        ))}
      </div>
    </div>
  )
}

export default NewYearDecor
