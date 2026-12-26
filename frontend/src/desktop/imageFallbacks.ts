// Keep the existing layout and alt text when external artwork cannot load.
const badges = new Map<string, string>()

function badge(label: string) {
  const cached = badges.get(label)
  if (cached) return cached

  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 128
  const context = canvas.getContext('2d')
  if (!context) return
  context.fillStyle = '#292839'
  context.beginPath()
  context.roundRect(6, 6, 116, 116, 25)
  context.fill()
  context.fillStyle = '#d5d3e3'
  if (label) {
    context.font = 'bold 38px system-ui'
    context.textAlign = 'center'
    context.textBaseline = 'middle'
    context.fillText(label, 64, 64, 108)
  } else {
    context.beginPath()
    context.arc(64, 48, 17, 0, 2 * Math.PI)
    context.fill()
    context.beginPath()
    context.ellipse(64, 83, 29, 15, 0, Math.PI, 2 * Math.PI)
    context.closePath()
    context.fill()
  }
  const source = canvas.toDataURL('image/png')
  badges.set(label, source)
  return source
}

function teamLabel(source: string) {
  const match = /^https:\/\/a\.espncdn\.com\/i\/teamlogos\/nfl\/500\/([a-z]{1,4})\.png$/i.exec(source)
  return match?.[1].toUpperCase() ?? ''
}

export function installSnapshotImageFallbacks() {
  const replaced = new WeakMap<HTMLImageElement, { original: string; fallback: string }>()
  // Image errors do not bubble, so capture errors from dynamically rendered routes.
  document.addEventListener('error', event => {
    const target = event.target
    if (!(target instanceof HTMLImageElement) || !target.src.startsWith('https://')) return
    const original = target.src
    const fallback = badge(teamLabel(original))
    if (!fallback) return
    replaced.set(target, { original, fallback })
    target.src = fallback
  }, true)

  window.addEventListener('online', () => {
    for (const image of document.images) {
      const sources = replaced.get(image)
      if (sources && image.src === sources.fallback) image.src = sources.original
    }
  })
}
