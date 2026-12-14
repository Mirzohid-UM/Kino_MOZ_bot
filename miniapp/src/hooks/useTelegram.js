import { useEffect } from 'react'

const tg = window.Telegram?.WebApp

export function useTelegram() {
  useEffect(() => {
    try {
      tg?.ready()
      tg?.expand()
      tg?.setHeaderColor?.('#090711')
      tg?.setBackgroundColor?.('#090711')
    } catch (error) {
      console.warn('Telegram appearance setup failed:', error)
    }
  }, [])

  return {
    tg,
    initData: tg?.initData || '',
  }
}
