// Yangi yil bezagi 1-dekabrdan 15-yanvargacha; keyin o'zi o'chadi.
export function isNewYearSeason(date = new Date()) {
  const month = date.getMonth()
  return month === 11 || (month === 0 && date.getDate() <= 15)
}
