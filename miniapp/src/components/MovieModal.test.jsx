import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import MovieModal from './MovieModal'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const movie = {
  id: 5,
  title: 'Renfild',
  genres: [],
  variants: [],
  comments: [],
  rating_count: 0,
  my_rating: null,
  my_comment: null,
  in_watch_later: false,
}

let host
let root

beforeEach(() => {
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.restoreAllMocks()
})

function render(props) {
  act(() =>
    root.render(
      <MovieModal selectedMovie={movie} initData="x" isAdmin onClose={() => {}} {...props} />,
    ),
  )
}

test.each([
  ['sifatsiz', []],
  ['ikki sifatli', [{ id: 5, label: '1080p' }, { id: 4, label: '720p' }]],
])('admin bloklari har amaldan keyin bittadan qoladi (%s)', (_, variants) => {
  const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
  const selectedMovie = { ...movie, variants }
  for (let i = 0; i < 7; i += 1) {
    // Har amal oynani yangi ma'lumot bilan qayta chizadi.
    render({
      selectedMovie: { ...selectedMovie, title: `Renfild ${i}` },
      watching: i % 2 === 0,
      watchNotice: i % 3 ? 'ok' : '',
    })
  }
  for (const block of ['.admin-delete', '.admin-edit', '.admin-poster', '.feedback']) {
    expect(host.querySelectorAll(block), block).toHaveLength(1)
  }
  expect(errors).not.toHaveBeenCalled()
})
