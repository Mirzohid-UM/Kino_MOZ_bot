import { useEffect, useRef } from 'react'

// Telegram tepasidagi "←" tugmasi (Android "orqaga" ham shuni bosadi).
// Ochilgan sahifa va oynalar stekda turadi: eng oxirgisi birinchi yopiladi.
const stack = []

function press() {
  stack[stack.length - 1]?.current()
}

export function useBackButton(active, onBack) {
  const handler = useRef(onBack)

  useEffect(() => {
    handler.current = onBack
  })

  useEffect(() => {
    const button = window.Telegram?.WebApp?.BackButton
    if (!active || !button) return undefined

    stack.push(handler)
    if (stack.length === 1) {
      button.onClick(press)
      button.show()
    }
    return () => {
      stack.splice(stack.indexOf(handler), 1)
      if (stack.length === 0) {
        button.offClick(press)
        button.hide()
      }
    }
  }, [active])
}
