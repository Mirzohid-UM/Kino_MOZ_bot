export function formatTime(seconds) {
  const value = Math.max(0, Number(seconds) || 0)
  const hours = Math.floor(value / 3600)
  const minutes = Math.ceil((value % 3600) / 60)

  if (hours && minutes) return `${hours} soat ${minutes} daqiqa`
  if (hours) return `${hours} soat`
  if (minutes) return `${minutes} daqiqa`
  return '1 daqiqadan kam'
}
