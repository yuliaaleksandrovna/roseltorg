const BASE = '/api/backend'

export async function getStats() {
  const res = await fetch(`${BASE}/stats`)
  if (!res.ok) throw new Error('Failed to fetch stats')
  return res.json()
}

/** @param {File} file */
export async function createMatchJob(file, topN = 5, minScore = 0.3) {
  const form = new FormData()
  form.append('file', file)
  form.append('top_n', String(topN))
  form.append('min_score', String(minScore))
  const res = await fetch(`${BASE}/match/jobs`, { method: 'POST', body: form })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || `Server error ${res.status}`)
  }
  return res.json()
}

/** @param {string} jobId */
export async function getMatchJob(jobId) {
  const res = await fetch(`${BASE}/match/jobs/${jobId}`)
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || `Server error ${res.status}`)
  }
  return res.json()
}

/** Legacy sync match — для скриптов */
export async function postMatch(file, topN = 5, minScore = 0.3) {
  const form = new FormData()
  form.append('file', file)
  form.append('top_n', String(topN))
  form.append('min_score', String(minScore))
  const res = await fetch(`${BASE}/match`, { method: 'POST', body: form })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || `Server error ${res.status}`)
  }
  return res.json()
}
