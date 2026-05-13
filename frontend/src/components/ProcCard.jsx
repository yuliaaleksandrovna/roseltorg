import styles from './ProcCard.module.css'

const RELEVANCE = { high: 'Высокое', medium: 'Среднее', low: 'Низкое' }

export default function ProcCard({ match, isSaved, onSave, onClick, showSave = true }) {
  const { scores, relevance } = match

  return (
    <div className={`card ${styles.card}`} onClick={onClick} role="button">
      <div className={styles.header}>
        <span className={`badge badge-${relevance}`}>{RELEVANCE[relevance]}</span>
        <span className={styles.platform}>{match.platform}</span>
        {showSave && (
          <button
            className={`${styles.saveBtn} ${isSaved ? styles.saved : ''}`}
            onClick={e => { e.stopPropagation(); onSave(match) }}
            title={isSaved ? 'Убрать из сохранённых' : 'Сохранить'}
          >
            {isSaved ? '♥' : '♡'}
          </button>
        )}
      </div>

      <div className={styles.title}>{match.lot_subject || match.procedure_name || '—'}</div>
      {match.lot_subject && match.procedure_name && (
        <div className={styles.sub}>{match.procedure_name}</div>
      )}

      <div className={styles.meta}>
        <span>{match.unit_name}</span>
        {match.okpd_code && <span>ОКПД: {match.okpd_code}</span>}
        {match.publish_date && <span>{match.publish_date}</span>}
      </div>

      <div className={styles.scores}>
        <ScoreBar label="BM25"     value={scores.bm25} />
        <ScoreBar label="Сем."     value={scores.semantic} />
        <ScoreBar label="ОКПД"     value={scores.okpd} />
        <div className={styles.finalScore}>
          <span>Итог</span>
          <strong>{Math.round(scores.final * 100)}%</strong>
        </div>
      </div>
    </div>
  )
}

function ScoreBar({ label, value }) {
  const pct = Math.round(value * 100)
  return (
    <div className={styles.scoreBar}>
      <span className={styles.scoreLabel}>{label}</span>
      <div className={styles.bar}>
        <div className={styles.fill} style={{ width: `${pct}%` }} />
      </div>
      <span className={styles.scoreVal}>{pct}%</span>
    </div>
  )
}
