import { useState, useRef, useEffect, useMemo, useCallback } from 'react'
import ProcCard from './components/ProcCard.jsx'
import { createMatchJob, getMatchJob } from './api.js'
import styles from './App.module.css'

const POLL_MS = 700

const STEP_IDS = ['parsing', 'searching', 'ml_scoring', 'finalizing']

function stepDone(phase, idx) {
  if (phase === 'done') return true
  const pi = STEP_IDS.indexOf(phase)
  if (pi < 0) return false
  return pi > idx
}

function stepActive(phase, idx, stepId) {
  if (phase === stepId) return true
  if ((phase === 'queued' || !phase) && idx === 0) return true
  return false
}

function flattenMatches(result, productId) {
  if (!result?.results) return []
  const out = []
  for (const block of result.results) {
    const p = block.product
    if (productId && p?.product_id !== productId) continue
    for (const m of block.matches || []) {
      out.push({ ...m, product: p })
    }
  }
  out.sort((a, b) => (b.scores?.final ?? 0) - (a.scores?.final ?? 0))
  return out
}

function catalogRows(result) {
  if (!result?.results) return []
  return result.results.map(block => ({
    product_id: block.product?.product_id,
    name: block.product?.name || '—',
    category: block.product?.category || '—',
    match_count: (block.matches || []).length,
  }))
}

const IconSearch = () => (
  <svg className={styles.navIcon} viewBox="0 0 16 16" fill="none" aria-hidden>
    <circle cx="6.5" cy="6.5" r="4.5" stroke="currentColor" strokeWidth="1.3" />
    <path d="M10 10l3.5 3.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
  </svg>
)

const IconList = () => (
  <svg className={styles.navIcon} viewBox="0 0 16 16" fill="none" aria-hidden>
    <rect x="1" y="2" width="14" height="2.5" rx="1" fill="currentColor" />
    <rect x="1" y="6.5" width="14" height="2.5" rx="1" fill="currentColor" opacity=".6" />
    <rect x="1" y="11" width="9" height="2.5" rx="1" fill="currentColor" opacity=".4" />
  </svg>
)

const IconLogo = () => (
  <svg viewBox="0 0 18 18" fill="none" aria-hidden>
    <path d="M3 9h12M9 3l6 6-6 6" stroke="#fff" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

export default function App() {
  const [reportReady, setReportReady] = useState(false)
  const [tab, setTab] = useState('match')
  const [jobPhase, setJobPhase] = useState(null)
  const [jobMessage, setJobMessage] = useState('')
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)
  const [file, setFile] = useState(null)
  const [drag, setDrag] = useState(false)
  const [busy, setBusy] = useState(false)
  const [filter, setFilter] = useState('all')
  const [productFilterId, setProductFilterId] = useState(null)
  const inputRef = useRef()
  const pollRef = useRef(null)

  const stopPoll = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current)
      pollRef.current = null
    }
  }, [])

  useEffect(() => () => stopPoll(), [stopPoll])

  const resetToUpload = () => {
    stopPoll()
    setReportReady(false)
    setJobPhase(null)
    setJobMessage('')
    setResult(null)
    setError(null)
    setFile(null)
    setFilter('all')
    setProductFilterId(null)
    setTab('match')
    setBusy(false)
  }

  const flatMatches = useMemo(
    () => flattenMatches(result, productFilterId),
    [result, productFilterId],
  )

  const allLotsCount = useMemo(() => flattenMatches(result, null).length, [result])

  const visible = useMemo(() => {
    if (!flatMatches.length) return []
    if (filter === 'high') return flatMatches.filter(m => m.relevance === 'high')
    if (filter === 'medium') return flatMatches.filter(m => m.relevance === 'medium')
    return flatMatches
  }, [flatMatches, filter])

  const catalog = useMemo(() => catalogRows(result), [result])

  const filteredProductName = useMemo(() => {
    if (!productFilterId || !result?.results) return null
    const row = result.results.find(b => b.product?.product_id === productFilterId)
    return row?.product?.name || null
  }, [productFilterId, result])

  const handleDrop = e => {
    e.preventDefault()
    setDrag(false)
    const f = e.dataTransfer.files[0]
    if (f) {
      setFile(f)
      setError(null)
    }
  }

  const handleFile = e => {
    const f = e.target.files[0]
    if (f) {
      setFile(f)
      setError(null)
    }
  }

  const runJob = async () => {
    if (!file) return
    setBusy(true)
    setError(null)
    setJobMessage('Отправка файла…')
    setJobPhase('parsing')
    try {
      const { job_id: jid } = await createMatchJob(file)

      const tick = async () => {
        try {
          const j = await getMatchJob(jid)
          setJobPhase(j.phase)
          setJobMessage(j.message || '')
          if (j.status === 'completed' && j.result) {
            stopPoll()
            setResult(j.result)
            setReportReady(true)
            setTab('match')
            setProductFilterId(null)
            setFilter('all')
            setBusy(false)
          } else if (j.status === 'failed') {
            stopPoll()
            setError(j.error || 'Ошибка формирования отчёта')
            setBusy(false)
          }
        } catch (err) {
          stopPoll()
          setError(err.message)
          setBusy(false)
        }
      }

      await tick()
      pollRef.current = setInterval(tick, POLL_MS)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  const openProductLots = pid => {
    setProductFilterId(pid)
    setTab('match')
    setFilter('all')
  }

  const title =
    tab === 'match'
      ? productFilterId
        ? 'Лоты по товару'
        : 'Подходящие закупки'
      : 'Каталог товаров'

  /* ── Landing: только загрузка ── */
  if (!reportReady) {
    return (
      <div className={styles.landing}>
        <div className={styles.landingInner}>
          <div className={styles.landingBrand}>
            <div className={styles.landingLogo}>
              <IconLogo />
            </div>
            <div>
              <div className={styles.landingTitle}>Roseltorg</div>
              <div className={styles.landingSub}>Портал поставщика · подбор закупок по номенклатуре</div>
            </div>
          </div>

          <section className={`card ${styles.uploadCard}`}>
            <h2 className={styles.uploadTitle}>Загрузите номенклатурную матрицу</h2>
            <p className={styles.uploadHint}>
              CSV с разделителем <code>;</code>:{' '}
              <code>id; Категория; Наименование; Характеристики</code>
            </p>

            <div
              className={`${styles.dropzone} ${drag ? styles.over : ''} ${file ? styles.hasFile : ''}`}
              onDragOver={e => {
                e.preventDefault()
                setDrag(true)
              }}
              onDragLeave={() => setDrag(false)}
              onDrop={handleDrop}
              onClick={() => !busy && inputRef.current?.click()}
            >
              <input
                ref={inputRef}
                type="file"
                accept=".csv"
                style={{ display: 'none' }}
                disabled={busy}
                onChange={handleFile}
              />
              {file ? (
                <>
                  <span className={styles.fileEmoji}>📄</span>
                  <span className={styles.fileName}>{file.name}</span>
                  <span className={styles.fileSize}>{(file.size / 1024).toFixed(1)} KB</span>
                </>
              ) : (
                <>
                  <span className={styles.uploadArrow}>↑</span>
                  <span className={styles.dropText}>Перетащите CSV или нажмите для выбора</span>
                </>
              )}
            </div>

            {error && <div className={styles.error}>{error}</div>}

            {busy && (
              <div className={styles.statusBlock}>
                <div className={styles.statusMessage}>{jobMessage}</div>
                <ol className={styles.stepList}>
                  {[
                    { id: 'parsing', label: 'Разбор файла' },
                    { id: 'searching', label: 'Поиск релевантных закупок' },
                    { id: 'ml_scoring', label: 'Сопоставление (ML)' },
                    { id: 'finalizing', label: 'Формирование отчёта' },
                  ].map((s, i) => {
                    const done = stepDone(jobPhase, i)
                    const active = stepActive(jobPhase, i, s.id)
                    return (
                      <li
                        key={s.id}
                        className={`${styles.stepItem} ${done ? styles.stepDone : ''} ${active ? styles.stepActive : ''}`}
                      >
                        <span className={styles.stepDot}>{done ? '✓' : i + 1}</span>
                        {s.label}
                      </li>
                    )
                  })}
                </ol>
              </div>
            )}

            <button
              className={`btn btn-primary ${styles.submitBtn}`}
              onClick={runJob}
              disabled={!file || busy}
            >
              {busy ? 'Формирование отчёта…' : 'Сформировать отчёт'}
            </button>
          </section>
        </div>
      </div>
    )
  }

  const summary = result?.summary

  /* ── После отчёта: сайдбар + контент ── */
  return (
    <div className={styles.shell}>
      <aside className={styles.sidebar}>
        <div className={styles.sideLogo}>
          <div className={styles.sideLogoMark}>
            <IconLogo />
          </div>
          <div>
            <div className={styles.sideLogoText}>Roseltorg</div>
            <div className={styles.sideLogoSub}>Портал поставщика</div>
          </div>
        </div>

        <nav className={styles.nav}>
          <button
            type="button"
            className={`${styles.navItem} ${tab === 'match' ? styles.navOn : ''}`}
            onClick={() => setTab('match')}
          >
            <IconSearch />
            Подходящие закупки
            {summary && <span className={styles.navBadge}>{allLotsCount}</span>}
          </button>
          <button
            type="button"
            className={`${styles.navItem} ${tab === 'catalog' ? styles.navOn : ''}`}
            onClick={() => {
              setTab('catalog')
              setProductFilterId(null)
            }}
          >
            <IconList />
            Каталог товаров
            {summary && (
              <span className={`${styles.navBadge} ${styles.navBadgeMuted}`}>
                {summary.total_products}
              </span>
            )}
          </button>
        </nav>

        <div className={styles.sideFooter}>
          <button type="button" className="btn btn-outline" onClick={resetToUpload}>
            Новая загрузка
          </button>
        </div>
      </aside>

      <div className={styles.main}>
        <header className={styles.topbar}>
          <h1 className={styles.pageTitle}>{title}</h1>
        </header>

        <div className={styles.content}>
          {tab === 'catalog' && (
            <section>
              <p className={styles.catalogHint}>
                Товары из загруженной номенклатуры. Нажмите строку, чтобы открыть лоты, сопоставленные с этим товаром.
              </p>
              <div className={styles.tableWrap}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>Название</th>
                      <th>Категория</th>
                      <th>Совпадений</th>
                    </tr>
                  </thead>
                  <tbody>
                    {catalog.map(row => (
                      <tr
                        key={row.product_id}
                        className={styles.tableRow}
                        onClick={() => openProductLots(row.product_id)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={e => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault()
                            openProductLots(row.product_id)
                          }
                        }}
                      >
                        <td>
                          <strong>{row.name}</strong>
                        </td>
                        <td>{row.category}</td>
                        <td className={styles.matchCount}>{row.match_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {tab === 'match' && summary && (
            <section className={styles.matchSection}>
              {productFilterId && (
                <div className={styles.filterBanner}>
                  <span>
                    Лоты для товара: <strong>{filteredProductName || productFilterId}</strong>
                  </span>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => setProductFilterId(null)}
                  >
                    Все подходящие закупки
                  </button>
                </div>
              )}

              <div className={styles.summaryRow}>
                <span className={styles.summaryItem}>
                  <strong>{summary.matched}</strong> из <strong>{summary.total_products}</strong> позиций с совпадениями
                </span>
                <span className={styles.summaryItem}>
                  Средний балл:{' '}
                  <strong>{Math.round((summary.avg_score ?? 0) * 100)}%</strong>
                </span>
                <span className={styles.summaryItem}>
                  Время: <strong>{summary.processing_time_sec} с</strong>
                </span>
              </div>

              <div className={styles.chips}>
                {[
                  { id: 'all', label: `Все (${flatMatches.length})` },
                  { id: 'high', label: `Высокие (${flatMatches.filter(m => m.relevance === 'high').length})` },
                  {
                    id: 'medium',
                    label: `Средние (${flatMatches.filter(m => m.relevance === 'medium').length})`,
                  },
                ].map(f => (
                  <button
                    key={f.id}
                    type="button"
                    className={`${styles.chip} ${filter === f.id ? styles.chipActive : ''}`}
                    onClick={() => setFilter(f.id)}
                  >
                    {f.label}
                  </button>
                ))}
              </div>

              {visible.length === 0 ? (
                <div className="empty-state">
                  <h3>Нет совпадений</h3>
                  <p>Попробуйте снять фильтр или загрузить другую номенклатуру.</p>
                </div>
              ) : (
                <div className={styles.grid}>
                  {visible.map((m, i) => (
                    <div key={`${m.procurement_id}-${i}`}>
                      {m.product && (
                        <div className={styles.productTag}>
                          {m.product.category} · {m.product.name}
                        </div>
                      )}
                      <ProcCard match={m} showSave={false} isSaved={false} onSave={() => {}} onClick={() => {}} />
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}
        </div>
      </div>
    </div>
  )
}
