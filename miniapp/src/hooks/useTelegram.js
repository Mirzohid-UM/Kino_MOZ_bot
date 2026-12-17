import { useEffect } from 'react'

const tg = window.Telegram?.WebApp

export function useTelegram() {
  useEffect(() => {
    try {
      tg?.ready()
      tg?.expand()
      tg?.setHeaderColor?.('#0d0e12')
      tg?.setBackgroundColor?.('#0d0e12')
    } catch (error) {
      console.warn('Telegram appearance setup failed:', error)
    }
  }, [])

  return {
    tg,
    initData: tg?.initData || '',
  }
}
