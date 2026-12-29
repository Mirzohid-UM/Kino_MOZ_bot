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

function postJson(path, initData, body) {
  return apiRequest(path, initData, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export function rateMovie(movieId, initData, score) {
  return postJson(`/api/movies/${movieId}/rating`, initData, { score })
}

export function commentMovie(movieId, initData, text) {
  return postJson(`/api/movies/${movieId}/comments`, initData, { text })
}

export function deleteComment(commentId, initData) {
  return apiRequest(`/api/comments/${commentId}`, initData, { method: 'DELETE' })
}

export function pinComment(commentId, initData, pinned) {
  return postJson(`/api/comments/${commentId}/pin`, initData, { pinned })
}

export function replyComment(commentId, initData, text) {
  return postJson(`/api/comments/${commentId}/reply`, initData, { text })
}

export function getFacets(initData, category = '') {
  const query = category ? `?category=${encodeURIComponent(category)}` : ''
  return apiRequest(`/api/catalog/facets${query}`, initData)
}

export function deleteMovie(movieId, initData, fromChannel) {
  return apiRequest(
    `/api/movies/${movieId}?channel=${fromChannel ? 'true' : 'false'}`,
    initData,
    { method: 'DELETE' },
  )
}

export function getNewMovies(initData) {
  return apiRequest('/api/catalog/new', initData)
}

export function getWinterMovies(initData) {
  return apiRequest('/api/catalog/winter', initData)
}

export function getRecommended(initData) {
  return apiRequest('/api/catalog/recommended', initData)
}

export function getWatchLater(initData) {
  return apiRequest('/api/watch-later', initData)
}

export function setWatchLater(movieId, initData, saved) {
  return apiRequest(`/api/movies/${movieId}/watch-later`, initData, {
    method: saved ? 'PUT' : 'DELETE',
  })
}

export function getAlerts(initData) {
  return apiRequest('/api/alerts', initData)
}

export function saveAlerts(initData, enabled, genres) {
  return apiRequest('/api/alerts', initData, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled, genres }),
  })
}

export function uploadPoster(movieId, initData, blob) {
  return apiRequest(`/api/movies/${movieId}/poster`, initData, {
    method: 'POST',
    headers: { 'Content-Type': blob.type || 'image/jpeg' },
    body: blob,
  })
}

export function editMovie(movieId, initData, changes) {
  return apiRequest(`/api/movies/${movieId}`, initData, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(changes),
  })
}

// period: 'day' | 'week' | 'month'
export function getTop(initData, period) {
  return apiRequest(`/api/catalog/top?period=${encodeURIComponent(period)}`, initData)
}

export function getRandom(initData) {
  return apiRequest('/api/catalog/random', initData)
}

export function getSeriesList(initData, params, signal) {
  return apiRequest(`/api/series?${params}`, initData, { signal })
}

export function getSeries(seriesId, initData) {
  return apiRequest(`/api/series/${seriesId}`, initData)
}

export function editSeries(seriesId, initData, changes) {
  return apiRequest(`/api/series/${seriesId}`, initData, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(changes),
  })
}

export function deleteSeries(seriesId, initData) {
  return apiRequest(`/api/series/${seriesId}`, initData, { method: 'DELETE' })
}

export function uploadSeriesPoster(seriesId, initData, blob) {
  return apiRequest(`/api/series/${seriesId}/poster`, initData, {
    method: 'POST',
    headers: { 'Content-Type': blob.type || 'image/jpeg' },
    body: blob,
  })
}

export function watchEpisode(episodeId, initData) {
  return apiRequest(`/api/episodes/${episodeId}/watch`, initData, { method: 'POST' })
}
