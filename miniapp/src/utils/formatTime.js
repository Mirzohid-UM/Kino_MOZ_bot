export function formatTime(seconds) {
  const value = Math.max(0, Number(seconds) || 0)
  const hours = Math.floor(value / 3600)
  const minutes = Math.ceil((value % 3600) / 60)

  if (hours && minutes) return `${hours} soat ${minutes} daqiqa`
  if (hours) return `${hours} soat`
  if (minutes) return `${minutes} daqiqa`
  return '1 daqiqadan kam'
}

// Sarlavhadagi qisqa belgi uchun: "12 kun", bir kundan kam bo'lsa formatTime.
export function shortRemaining(seconds) {
  const value = Math.max(0, Number(seconds) || 0)
  if (value >= 86400) return `${Math.floor(value / 86400)} kun`
  return formatTime(value)
}
