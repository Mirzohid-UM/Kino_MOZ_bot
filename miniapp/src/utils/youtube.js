export function getYouTubeEmbedUrl(rawUrl) {
  if (!rawUrl) return null

  try {
    const url = new URL(rawUrl)
    const host = url.hostname.toLowerCase()

    let videoId = ''

    if (host === 'youtu.be') {
      videoId = url.pathname.slice(1)
    } else if (
      host === 'youtube.com' ||
      host.endsWith('.youtube.com') ||
      host === 'youtube-nocookie.com'
    ) {
      videoId =
        url.searchParams.get('v') ||
        url.pathname.match(/\/(?:embed|shorts)\/([^/]+)/)?.[1] ||
        ''
    }

    if (!/^[a-zA-Z0-9_-]{11}$/.test(videoId)) {
      return null
    }

    return `https://www.youtube-nocookie.com/embed/${videoId}`
  } catch {
    return null
  }
}

// Faqat http(s) havolalarni ochamiz: "javascript:" kabi havolalar
// Mini App ichida kod ishga tushirib yuborishi mumkin.
export function isSafeHttpUrl(rawUrl) {
  try {
    const url = new URL(String(rawUrl || '').trim())
    return url.protocol === 'https:' || url.protocol === 'http:'
  } catch {
    return false
  }
}
