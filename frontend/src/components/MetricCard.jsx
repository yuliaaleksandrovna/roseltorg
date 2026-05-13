import styles from './MetricCard.module.css'

export default function MetricCard({ label, value, sub, accent }) {
  return (
    <div className={`card ${styles.card}`} style={accent ? { borderTop: `3px solid ${accent}` } : {}}>
      <div className={styles.value}>{value ?? '—'}</div>
      <div className={styles.label}>{label}</div>
      {sub && <div className={styles.sub}>{sub}</div>}
    </div>
  )
}
