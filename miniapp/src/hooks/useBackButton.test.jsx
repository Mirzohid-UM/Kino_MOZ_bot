import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, test, vi } from 'vitest'

import { useBackButton } from './useBackButton'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

function Layer({ active, onBack }) {
  useBackButton(active, onBack)
  return null
}

test('back closes the last opened layer and hides when nothing is open', async () => {
  let click
  const button = {
    onClick: (fn) => { click = fn },
    offClick: vi.fn(),
    show: vi.fn(),
    hide: vi.fn(),
  }
  window.Telegram = { WebApp: { BackButton: button } }
  const tab = vi.fn()
  const modal = vi.fn()
  const root = createRoot(document.createElement('div'))
  const render = (tabOpen, modalOpen) =>
    act(async () =>
      root.render(
        <>
          <Layer active={tabOpen} onBack={tab} />
          <Layer active={modalOpen} onBack={modal} />
        </>,
      ),
    )

  await render(true, false)
  await render(true, true)
  click()
  expect(modal).toHaveBeenCalledTimes(1)
  expect(tab).not.toHaveBeenCalled()

  await render(true, false)
  expect(button.hide).not.toHaveBeenCalled()
  click()
  expect(tab).toHaveBeenCalledTimes(1)

  await render(false, false)
  expect(button.hide).toHaveBeenCalledTimes(1)
  act(() => root.unmount())
})
