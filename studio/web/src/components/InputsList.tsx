// A request's facts in plain words: "Amount (USD): $50,000.00", "Payee type: Third party".
import { INPUT_ORDER, formatValue, labelFor } from '../labels'
import styles from './InputsList.module.css'

export function InputsList({ inputs, highlight = [] }: { inputs: Record<string, unknown>; highlight?: string[] }) {
  const fields = [...INPUT_ORDER, ...Object.keys(inputs).filter((k) => !INPUT_ORDER.includes(k)).sort()]
  return (
    <dl className={styles.list} data-testid="inputs">
      {fields.map((field) => {
        const flagged = highlight.includes(field)
        return (
          <div key={field} className={`${styles.item} ${flagged ? styles.flagged : ''}`}>
            <dt>{labelFor(field)}</dt>
            <dd>{formatValue(field, field in inputs ? inputs[field] : undefined)}</dd>
          </div>
        )
      })}
    </dl>
  )
}
