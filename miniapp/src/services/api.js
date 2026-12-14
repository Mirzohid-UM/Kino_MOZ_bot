async function apiRequest(path, initData, options = {}) {
  return fetch(path, {
    ...options,
    headers: {
      ...options.headers,
      Authorization: `tma ${initData}`,
    },
  })
}

export function getMe(initData) {
  return apiRequest('/api/me', initData)
}

export function getMovies(initData, params, signal) {
  return apiRequest(`/api/movies?${params}`, initData, { signal })
}

export function requestSubscription(initData) {
  return apiRequest('/api/subscription/request', initData, {
    method: 'POST',
  })
}

export function getMovie(movieId, initData) {
  return apiRequest(`/api/movies/${movieId}`, initData)
}

export function watchMovie(movieId, initData) {
  return apiRequest(`/api/movies/${movieId}/watch`, initData, {
    method: 'POST',
  })
}
