import { useRef, type HTMLAttributes, type MouseEvent, type ReactNode } from 'react'

import { cn } from '@/lib/utils'

const INTERACTIVE = 'a,button,input,select,textarea,label,summary,[role="button"],[contenteditable="true"]'

// Posición de la última pulsación del ratón, para distinguir un clic de un arrastre que selecciona texto.
let pressedAt: { x: number; y: number } | null = null
if (typeof document !== 'undefined') {
  document.addEventListener('mousedown', event => { pressedAt = { x: event.clientX, y: event.clientY } }, true)
}

/**
 * El clic termina una selección de texto: el ratón se movió entre pulsar y soltar (arrastre)
 * o es un doble o triple clic (selección de palabra o línea). En ese caso no debe abrir ni cerrar nada.
 */
export function isTextSelectionClick(event: MouseEvent) {
  if (event.detail > 1) return true
  if (!pressedAt || event.detail === 0) return false
  return Math.hypot(event.clientX - pressedAt.x, event.clientY - pressedAt.y) > 4
}

/** Para `<summary>` (junto con la clase `select-text`): evita abrir o cerrar el `<details>` cuando el clic termina una selección de texto. */
export function keepDetailsOnSelection(event: MouseEvent<HTMLElement>) {
  if (isTextSelectionClick(event)) event.preventDefault()
}

type DisclosureRowProps = Omit<HTMLAttributes<HTMLDivElement>, 'onClick' | 'onToggle'> & {
  open: boolean
  onToggle: () => void
  /** Id del panel que se despliega. */
  controls?: string
  /** Nombre accesible del botón que despliega. */
  label?: string
  /** Contenido del botón que despliega (chevrón, «Ver más»…). */
  toggle: ReactNode
  toggleClassName?: string
}

/**
 * Cabecera desplegable cuyo texto se puede seleccionar y copiar.
 * Un clic en cualquier punto la abre o la cierra, salvo que termine una selección de texto (arrastre o doble clic).
 * El control accesible por teclado es el botón interno, que lleva `aria-expanded`.
 */
export function DisclosureRow({ open, onToggle, controls, label, toggle, toggleClassName, className, children, ...props }: DisclosureRowProps) {
  return <div
    {...props}
    className={cn('cursor-pointer select-text has-[[data-disclosure-toggle]:focus-visible]:ring-2 has-[[data-disclosure-toggle]:focus-visible]:ring-inset has-[[data-disclosure-toggle]:focus-visible]:ring-ring', className)}
    onClick={event => {
      if (event.defaultPrevented || isTextSelectionClick(event)) return
      const target = event.target as Element
      if (target !== event.currentTarget && target.closest(INTERACTIVE)) return
      onToggle()
    }}
  >
    {children}
    <button
      type="button"
      data-disclosure-toggle=""
      aria-expanded={open}
      aria-controls={controls}
      aria-label={label}
      className={cn('shrink-0 rounded-sm focus-visible:outline-none', toggleClassName)}
      onClick={event => { event.stopPropagation(); onToggle() }}
    >{toggle}</button>
  </div>
}

/**
 * Cierre al pulsar el fondo de un panel modal. Solo cierra si la pulsación empezó y terminó en el fondo,
 * para que seleccionar texto dentro del panel y soltar fuera no lo cierre.
 */
export function useBackdropClose(onClose: () => void) {
  const pressedOnBackdrop = useRef(false)
  return {
    onMouseDown: (event: MouseEvent<HTMLElement>) => { pressedOnBackdrop.current = event.target === event.currentTarget },
    onClick: (event: MouseEvent<HTMLElement>) => {
      if (event.target === event.currentTarget && pressedOnBackdrop.current) onClose()
      pressedOnBackdrop.current = false
    },
  }
}
