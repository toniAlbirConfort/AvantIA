import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowLeft, CalendarClock, CalendarPlus, ChevronLeft, ChevronRight, ExternalLink, Eye, Mail, Monitor, Pause, Play, Plus, RefreshCw, RotateCcw, Save, Search, Send, Smartphone, Trash2, UserMinus, UserPlus, X } from 'lucide-react'
import { api } from './api'
import type { CampaignBrevoStats, CampaignPersonResult, CampaignLot, CampaignLotStatus, CampaignOutcome, CampaignTestMessage, CampaignSendStatus, CampaignSendSummary, CampaignContent, CampaignContentFields, CampaignDetail, CampaignLanguage, CampaignOffer, CampaignPreview, CampaignRecipient, CampaignSummary, CampaignTemplate, CampaignWindow, CampaignWindowKind, CampaignWindowSuggestions } from './types'
import { Alert } from './components/ui/alert'
import { Badge } from './components/ui/badge'
import { Button } from './components/ui/button'
import { Card } from './components/ui/card'
import { keepDetailsOnSelection } from './components/ui/disclosure'
import { Input } from './components/ui/input'
import { Select } from './components/ui/select'
import { Skeleton } from './components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './components/ui/table'
import { Textarea } from './components/ui/textarea'

const integer = new Intl.NumberFormat('es-ES', { useGrouping: 'always' } as unknown as Intl.NumberFormatOptions)
const MONTHS = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']
const CONTACT_LABELS = { any: '', email: 'con email', phone: 'con teléfono', opt_in: 'que aceptan campañas' }
const FIELDS: { key: keyof CampaignContentFields; label: string; hint?: string; multiline?: boolean }[] = [
  { key: 'subject', label: 'Asunto' },
  { key: 'preheader', label: 'Texto de vista previa', hint: 'Lo que el cliente ve junto al asunto en la bandeja de entrada.' },
  { key: 'badge', label: 'Etiqueta (opcional)', hint: 'Una frase corta en una etiqueta amarilla encima del titular. Vacía, no aparece.' },
  { key: 'headline', label: 'Titular' },
  { key: 'body', label: 'Mensaje', hint: 'El saludo con el nombre se añade solo. Separa los párrafos con una línea en blanco.', multiline: true },
  { key: 'line_1', label: 'Frase si estuvo en 1 dormitorio', hint: 'Cada cliente recibe, debajo del mensaje, solo la frase del tamaño del apartamento de su última estancia. Vacía, no aparece.' },
  { key: 'line_2', label: 'Frase si estuvo en 2 dormitorios' },
  { key: 'line_3', label: 'Frase si estuvo en 3 dormitorios' },
  { key: 'offer', label: 'Oferta destacada (opcional)', hint: 'Déjala vacía en una campaña solo de disponibilidad. Si la rellenas, aparece en un recuadro con el código y la fecha límite.' },
  { key: 'cta_label', label: 'Texto del botón' },
]
const TEMPLATE_HINTS: Record<CampaignTemplate, string> = {
  recovery: 'Invita a volver a quien no ha reservado este año.',
  escape: 'Presenta las estancias desde 3 noches como una forma nueva de venir: puentes, fines de semana largos o unos días de sol.',
  escape_postcard: 'La misma escapada con aire de postal: fondo arena, botón terracota y un texto centrado en el sol de invierno.',
}
const RECIPIENTS_PAGE = 50
// The example guest of the preview, editable to see each variable and variant of the email.
// ``property`` is one of our apartments (its id), '' for none or SAMPLE_PROPERTY for the made-up one.
type SampleGuest = { first_name: string; property: string; last_stay: string; stays: number; months: number[] }
const SAMPLE_PROPERTY = 'ejemplo'
const SAMPLE_GUEST: SampleGuest = { first_name: 'Ana', property: SAMPLE_PROPERTY, last_stay: '2025-08', stays: 2, months: [7, 8] }
function sampleBody(sample: SampleGuest) {
  const property = sample.property === SAMPLE_PROPERTY ? {} : sample.property ? { last_property_id: sample.property } : { last_property_name: '' }
  return {
    first_name: sample.first_name.trim(), ...property,
    last_stay_start: /^\d{4}-\d{2}$/.test(sample.last_stay) ? `${sample.last_stay}-01` : undefined,
    stays: sample.stays >= 1 && sample.stays <= 99 ? sample.stays : undefined, months: sample.months,
  }
}
const MAX_WINDOWS = 12
const WEEKDAYS = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']
const percent = new Intl.NumberFormat('es-ES', { style: 'percent', maximumFractionDigits: 0 })

function formatDate(value: string | null | undefined, withTime = false) {
  if (!value) return '—'
  const options: Intl.DateTimeFormatOptions = withTime ? { dateStyle: 'medium', timeStyle: 'short' } : { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }
  return new Intl.DateTimeFormat('es-ES', options).format(new Date(withTime ? value : `${value.slice(0, 10)}T12:00:00Z`))
}

function nightsBetween(start: string, end: string) {
  return Math.round((Date.parse(`${end}T12:00:00Z`) - Date.parse(`${start}T12:00:00Z`)) / 86_400_000)
}

function formatRange(start: string, end: string) {
  const nights = nightsBetween(start, end)
  return `${formatDate(start)} – ${formatDate(end)} · ${nights} ${nights === 1 ? 'noche' : 'noches'}`
}

// The period ends the day after its last day.
function lastDay(end: string) {
  const day = new Date(`${end}T12:00:00Z`)
  day.setUTCDate(day.getUTCDate() - 1)
  return day.toISOString().slice(0, 10)
}

function monthList(months: number[] | undefined) {
  if (!months?.length) return ''
  const names = months.map(month => MONTHS[month - 1])
  return names.length < 2 ? names[0] : `${names.slice(0, -1).join(', ')} y ${names[names.length - 1]}`
}

function yearList(years: (number | string)[]) {
  if (years.length < 2) return years.join('')
  return `${years.slice(0, -1).join(', ')} y ${years[years.length - 1]}`
}

export function filtersText(filters: CampaignDetail['filters']) {
  const { month_from: from, month_to: to, target_year: target } = filters
  const wraps = !!from && !!to && from > to
  const months = from && to
    ? from === to ? ` en ${MONTHS[from - 1]}` : ` entre ${MONTHS[from - 1]} y ${MONTHS[to - 1]}`
    : ''
  const years = wraps ? `los inviernos de ${yearList(filters.base_years.map(year => `${year}-${String(year + 1).slice(-2)}`))}` : yearList(filters.base_years)
  const period = wraps ? `${MONTHS[from! - 1]} de ${target} a ${MONTHS[to! - 1]} de ${target + 1}` : String(target)
  const parts = [`Se alojaron${months} en ${years} y no tienen reserva para ${period}`]
  if (filters.min_stays > 1) parts.push(`${filters.min_stays} o más estancias`)
  if (filters.channel) parts.push(`canal habitual ${filters.channel}`)
  if (filters.contact !== 'any') parts.push(CONTACT_LABELS[filters.contact])
  if (filters.q) parts.push(`nombre con «${filters.q}»`)
  return parts.join(' · ')
}

const OUTCOME_LABELS: Record<CampaignOutcome, string> = {
  delivered: 'Entregado', opened: 'Abierto', click: 'Hizo clic', soft_bounce: 'Rebote temporal',
  hard_bounce: 'Rebote', unsubscribed: 'Se dio de baja', spam: 'Marcó como spam',
  blocked: 'Bloqueado por Brevo', invalid: 'Email no válido', deferred: 'Aplazado', error: 'Error de Brevo',
}
const DANGER = 'bg-destructive/15 text-destructive'
const QUIET = 'bg-muted text-muted-foreground'
const OUTCOME_TONES: Record<CampaignOutcome, string> = {
  delivered: QUIET, opened: 'bg-muted text-foreground', click: 'bg-success-bg text-success-ink',
  soft_bounce: QUIET, hard_bounce: DANGER, unsubscribed: QUIET, spam: DANGER,
  blocked: DANGER, invalid: DANGER, deferred: QUIET, error: DANGER,
}
const SEND_LABELS: Record<CampaignSendStatus, string> = {
  sending: 'Sin confirmar', sent: 'Enviado', failed: 'No se envió', skipped: 'Omitido: baja',
}
const SEND_TONES: Record<CampaignSendStatus, string> = { sending: QUIET, sent: QUIET, failed: DANGER, skipped: QUIET }
const STATUS_LABELS: Record<string, string> = { draft: 'Borrador', scheduled: 'Programada', sending: 'Enviando', paused: 'Pausada', sent: 'Enviada' }
const STATUS_TONES: Record<string, string> = { draft: QUIET, scheduled: 'bg-info-bg text-info-ink', sending: 'bg-info-bg text-info-ink', paused: 'bg-warning-bg text-warning-ink', sent: 'bg-success-bg text-success-ink' }

function StatusBadge({ status }: { status: string }) {
  return <Badge className={STATUS_TONES[status] || QUIET}>{STATUS_LABELS[status] || status}</Badge>
}

// What Brevo reported back through the webhook about the emails AvantIA sent.
function BrevoResults({ stats }: { stats: CampaignBrevoStats }) {
  const { counts } = stats
  const testLine = stats.tests?.length ? <TestMessages items={stats.tests} /> : null
  if (!stats.last_event_at) {
    return <div className="grid gap-4"><p className="text-sm text-muted-foreground">Aún no hay resultados de clientes. Cuando se envíe la campaña, Brevo irá informando aquí de las entregas, aperturas, clics, bajas y rebotes.</p>{testLine}</div>
  }
  const rejected = counts.blocked + counts.invalid
  return <div className="grid gap-3">
    <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
      <Metric label="Entregados" value={counts.delivered} detail="Llegaron al buzón" />
      <Metric label="Clics" value={counts.click} detail="Personas que abrieron un enlace" tone="text-success-ink" />
      <Metric label="Aperturas" value={counts.opened} detail="Orientativo: algunos correos las cuentan solos" />
      <Metric label="Bajas y spam" value={counts.unsubscribed + counts.spam} detail={`${integer.format(counts.spam)} marcaron spam · no recibirán más`} tone={counts.spam ? 'text-destructive' : ''} />
    </div>
    <p className="text-xs text-muted-foreground">{integer.format(counts.hard_bounce)} rebotes definitivos y {integer.format(rejected)} direcciones bloqueadas o no válidas (ya no se les escribirá), {integer.format(counts.soft_bounce)} rebotes temporales. Último evento: {formatDate(stats.last_event_at, true)}. Etiqueta en Brevo: <code className="select-all font-mono">{stats.tag}</code>.</p>
    {stats.people?.length ? <PeopleResults items={stats.people} /> : null}
    {testLine}
  </div>
}

// Each guest who was sent the email with what Brevo reported: closed until the team wants it.
const PEOPLE_PAGE_SIZE = 20
const PEOPLE_FILTERS: { key: string; label: string; match: (outcome: CampaignOutcome | null) => boolean }[] = [
  { key: 'all', label: 'Todos', match: () => true },
  { key: 'click', label: 'Hicieron clic', match: outcome => outcome === 'click' },
  { key: 'opened', label: 'Abrieron', match: outcome => outcome === 'opened' },
  { key: 'delivered', label: 'Entregado, sin abrir', match: outcome => outcome === 'delivered' },
  { key: 'bounced', label: 'Rebotes y errores', match: outcome => ['hard_bounce', 'soft_bounce', 'blocked', 'invalid', 'deferred', 'error'].includes(outcome || '') },
  { key: 'left', label: 'Bajas y spam', match: outcome => outcome === 'unsubscribed' || outcome === 'spam' },
  { key: 'none', label: 'Sin noticias', match: outcome => outcome === null },
]

const UNSUBSCRIBE_SOURCES = {
  link: 'Con el enlace de baja del email',
  mail_button: 'Con el botón «Cancelar suscripción» de su correo, sin abrir el email',
  brevo: 'Comunicada por Brevo',
}

function personDetail(item: CampaignPersonResult) {
  if (item.unsubscribe_source) return <>Baja el {formatDate(item.unsubscribed_at, true)}<span className="block text-xs text-muted-foreground">{UNSUBSCRIBE_SOURCES[item.unsubscribe_source]}</span></>
  if (item.links.length) return <>Clic el {formatDate(item.clicked_at, true)}{item.links.map(link => <span key={link} className="block truncate text-xs text-muted-foreground" title={link}>{link.replace(/^https?:\/\//, '')}</span>)}</>
  if (item.reason) return <span className="line-clamp-2 text-xs text-muted-foreground" title={item.reason}>{item.reason}</span>
  if (item.opened_at) return <>Abrió el {formatDate(item.opened_at, true)}</>
  if (item.outcome === null) return <span className="text-muted-foreground">Enviado el {formatDate(item.sent_at, true)}; Brevo aún no ha informado</span>
  return <span className="text-muted-foreground">—</span>
}

function PeopleResults({ items }: { items: CampaignPersonResult[] }) {
  const [filter, setFilter] = useState('all')
  const [page, setPage] = useState(0)
  const current = PEOPLE_FILTERS.find(item => item.key === filter) || PEOPLE_FILTERS[0]
  const matching = items.filter(item => current.match(item.outcome))
  const pages = Math.max(1, Math.ceil(matching.length / PEOPLE_PAGE_SIZE))
  const safePage = Math.min(page, pages - 1)
  const shown = matching.slice(safePage * PEOPLE_PAGE_SIZE, (safePage + 1) * PEOPLE_PAGE_SIZE)
  return <details className="rounded-lg border border-border bg-card">
    <summary className="cursor-pointer select-text px-4 py-3 text-sm font-semibold" onClick={keepDetailsOnSelection}>Cliente a cliente: quién abrió, hizo clic o rebotó ({integer.format(items.length)})</summary>
    <div className="grid gap-3 border-t border-border p-4">
      <div className="flex flex-wrap gap-2" role="group" aria-label="Filtrar por resultado">{PEOPLE_FILTERS.map(option => {
        const count = items.filter(item => option.match(item.outcome)).length
        if (!count && option.key !== 'all') return null
        return <Button key={option.key} type="button" size="sm" variant={filter === option.key ? 'secondary' : 'outline'} aria-pressed={filter === option.key} onClick={() => { setFilter(option.key); setPage(0) }}>{option.label} <span className="tabular-nums text-muted-foreground">{integer.format(count)}</span></Button>
      })}</div>
      <p className="text-xs text-muted-foreground">Cada cliente aparece con su resultado más importante. La apertura es orientativa: algunos correos cargan las imágenes solos y otros las bloquean.</p>
      <div className="overflow-x-auto">
        <Table className="min-w-[44rem]">
          <TableHeader><TableRow><TableHead>Cliente</TableHead><TableHead>Idioma</TableHead><TableHead>Resultado</TableHead><TableHead>Detalle</TableHead><TableHead>Último aviso</TableHead></TableRow></TableHeader>
          <TableBody>{shown.map(item => <TableRow key={item.id}>
            <TableCell className="text-sm"><span className="block font-medium">{item.name}</span>{item.email && <span className="block text-xs text-muted-foreground">{item.email}</span>}</TableCell>
            <TableCell className="text-sm uppercase">{item.language}</TableCell>
            <TableCell>{item.outcome ? <Badge className={OUTCOME_TONES[item.outcome]}>{OUTCOME_LABELS[item.outcome]}</Badge> : <Badge className={QUIET}>Sin noticias</Badge>}</TableCell>
            <TableCell className="max-w-80 text-sm">{personDetail(item)}</TableCell>
            <TableCell className="whitespace-nowrap text-sm tabular-nums">{item.last_at ? formatDate(item.last_at, true) : '—'}</TableCell>
          </TableRow>)}</TableBody>
        </Table>
      </div>
      {pages > 1 && <nav className="flex flex-wrap items-center justify-between gap-2" aria-label="Páginas de clientes">
        <span className="text-xs tabular-nums text-muted-foreground" aria-live="polite">{integer.format(safePage * PEOPLE_PAGE_SIZE + 1)}–{integer.format(safePage * PEOPLE_PAGE_SIZE + shown.length)} de {integer.format(matching.length)} · página {safePage + 1} de {pages}</span>
        <div className="flex gap-2">
          <Button type="button" size="sm" variant="outline" disabled={safePage === 0} onClick={() => setPage(safePage - 1)}><ChevronLeft size={15} aria-hidden="true" /> Anterior</Button>
          <Button type="button" size="sm" variant="outline" disabled={safePage >= pages - 1} onClick={() => setPage(safePage + 1)}>Siguiente <ChevronRight size={15} aria-hidden="true" /></Button>
        </div>
      </nav>}
    </div>
  </details>
}

// The test emails sent to the team, each with what Brevo reported: kept out of the results.
function TestMessages({ items }: { items: CampaignTestMessage[] }) {
  return <Card className="overflow-hidden p-0">
    <div className="px-4 pt-4 pb-2">
      <h3 className="text-sm font-semibold">Pruebas enviadas al equipo</h3>
      <p className="text-xs text-muted-foreground">Lo que Brevo informó de cada prueba. No cuentan en los resultados de la campaña. La apertura solo se registra si el correo carga las imágenes.</p>
    </div>
    <div className="overflow-x-auto">
      <Table className="min-w-[40rem]">
        <TableHeader><TableRow><TableHead>Enviada</TableHead><TableHead>Para</TableHead><TableHead>Qué pasó</TableHead><TableHead>Enlace pulsado</TableHead></TableRow></TableHeader>
        <TableBody>{items.map(item => <TableRow key={`${item.email}-${item.first_at}`}>
          <TableCell className="whitespace-nowrap text-sm tabular-nums">{formatDate(item.first_at, true)}</TableCell>
          <TableCell className="text-sm">{item.email}</TableCell>
          <TableCell><span className="flex flex-wrap gap-1">{item.events.map(event => <Badge key={event} className={OUTCOME_TONES[event] || QUIET}>{OUTCOME_LABELS[event] || event}</Badge>)}</span></TableCell>
          <TableCell className="max-w-72 text-sm">{item.links.length ? item.links.map(link => <span key={link} className="block truncate" title={link}>{link.replace(/^https?:\/\//, '')}</span>) : <span className="text-muted-foreground">—</span>}</TableCell>
        </TableRow>)}</TableBody>
      </Table>
    </div>
  </Card>
}

// A send or a lot only goes after the operator reads what will happen and presses the button.
function ConfirmBox({ title, details, confirmLabel, busy, onConfirm, onCancel }: { title: string; details: string[]; confirmLabel: string; busy: boolean; onConfirm: () => void; onCancel: () => void }) {
  return <div role="alertdialog" aria-labelledby="confirm-send-title" aria-describedby="confirm-send-details" className="grid gap-3 rounded-md border border-warning-ink/40 bg-warning-bg p-4 text-warning-ink" onKeyDown={event => { if (event.key === 'Escape') onCancel() }}>
    <strong id="confirm-send-title" className="text-sm font-semibold">{title}</strong>
    <ul id="confirm-send-details" className="grid list-disc gap-1 pl-5 text-sm">{details.map(item => <li key={item}>{item}</li>)}</ul>
    <div className="flex flex-wrap gap-2">
      <Button autoFocus type="button" disabled={busy} onClick={onConfirm}><Send size={16} aria-hidden="true" /> {busy ? 'Confirmando…' : confirmLabel}</Button>
      <Button type="button" variant="outline" disabled={busy} onClick={onCancel}><X size={16} aria-hidden="true" /> Cancelar</Button>
    </div>
  </div>
}

// Which saved texts go out, so the confirmation shows them before anything is sent.
function textsLine(campaign: CampaignDetail) {
  const label = campaign.templates.find(item => item.code === campaign.template)?.label || campaign.template
  const sample = campaign.content.es?.subject ? `«${campaign.content.es.subject}» (español)` : Object.entries(campaign.content).map(([code, fields]) => fields.subject ? `«${fields.subject}» (${code})` : '').find(Boolean)
  return `Textos guardados: ${label}${sample ? `. Asunto: ${sample}` : ''}.`
}

// Sending: AvantIA sends each guest's email through Brevo, in batches, from the worker.
function SendPanel({ campaign, dirty, onChange, onError }: { campaign: CampaignDetail; dirty: boolean; onChange: (detail: CampaignDetail) => void; onError: (message: string) => void }) {
  const send: CampaignSendSummary = campaign.send
  const [busy, setBusy] = useState(false)
  // The count shown when the operator asked to send: the server refuses it if it changed.
  const [confirming, setConfirming] = useState<number | null>(null)
  const status = campaign.status
  const blocked = !send.sending_enabled ? 'El envío a clientes está desactivado en el servidor (CAMPAIGN_SENDING_ENABLED).'
    : !send.brevo_configured ? 'Falta la clave de API de Brevo en el servidor (BREVO_API_KEY).'
    : dirty ? 'Guarda los cambios antes de enviar.'
    : !send.pending ? 'No queda nadie por enviar.' : ''
  const minutes = Math.max(1, Math.ceil(send.pending / send.per_minute))

  async function start(expected: number) {
    setBusy(true)
    try { onChange(await api<CampaignDetail>(`/api/campaigns/${campaign.id}/send`, { method: 'POST', body: JSON.stringify({ expected }) })); setConfirming(null) }
    catch (err) { onError((err as Error).message); setConfirming(null) } finally { setBusy(false) }
  }

  async function pause() {
    setBusy(true)
    try { onChange(await api<CampaignDetail>(`/api/campaigns/${campaign.id}/pause`, { method: 'POST' })) }
    catch (err) { onError((err as Error).message) } finally { setBusy(false) }
  }

  return <div className="grid gap-3">
    {send.started_at && <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
      <Metric label="Enviados" value={send.sent} detail={send.sent_at ? `Terminó el ${formatDate(send.sent_at, true)}` : `Empezó el ${formatDate(send.started_at, true)}`} tone="text-success-ink" />
      <Metric label="Pendientes" value={send.pending} detail={status === 'sending' ? `Unos ${minutes} min a ${integer.format(send.per_minute)} por minuto` : 'Aún por enviar'} />
      <Metric label="Omitidos" value={send.skipped} detail="Se dieron de baja antes de su envío" />
      <Metric label="Con problema" value={send.failed + send.sending} detail={send.sending ? `${integer.format(send.sending)} sin confirmar: no se reenvían` : 'Brevo rechazó su dirección'} tone={send.failed + send.sending ? 'text-destructive' : ''} />
    </div>}
    {send.error && status === 'paused' && <Alert variant="destructive">Envío pausado: {send.error}</Alert>}
    <div className="flex flex-wrap items-center gap-3">
      {status === 'sending'
        ? <Button type="button" variant="outline" disabled={busy} onClick={() => void pause()}><Pause size={16} aria-hidden="true" /> Pausar envío</Button>
        : status !== 'sent' && status !== 'scheduled' && <Button type="button" disabled={busy || !!blocked} onClick={() => setConfirming(send.pending)}>{status === 'paused' ? <Play size={16} aria-hidden="true" /> : <Send size={16} aria-hidden="true" />} {status === 'paused' ? `Reanudar envío (${integer.format(send.pending)})` : `Enviar a ${integer.format(send.pending)} clientes`}</Button>}
      <p className="text-sm text-muted-foreground">{status === 'sent' ? 'Campaña enviada. Los resultados siguen llegando desde Brevo.'
        : status === 'sending' ? 'Enviando desde AvantIA por Brevo. Puedes cerrar esta página: el envío sigue en el servidor. Pausar cancela también los lotes programados.'
        : status === 'scheduled' ? 'Hay lotes programados: cada uno sale solo a su hora. Para enviar a todos de una vez o editar la campaña, cancela antes los lotes.'
        : blocked || `Cada cliente recibe su versión desde ${campaign.sender}. Antes, envíate una prueba desde la vista previa.`}</p>
    </div>
    {confirming !== null && <ConfirmBox
      title={`${status === 'paused' ? 'Reanudar el envío' : 'Enviar ahora'} «${campaign.name}» a ${integer.format(confirming)} clientes`}
      details={[
        textsLine(campaign),
        `Sale ya por Brevo, desde ${campaign.sender}, a unos ${integer.format(send.per_minute)} por minuto (unos ${minutes} min).`,
        'Cada cliente recibe su versión, en su idioma. No se puede deshacer: solo pausar lo que quede.',
        'Mientras se envía, la campaña no se puede editar.',
      ]}
      confirmLabel={`Confirmar envío a ${integer.format(confirming)} clientes`}
      busy={busy} onConfirm={() => void start(confirming)} onCancel={() => setConfirming(null)} />}
    {status !== 'sent' && <LotPanel campaign={campaign} blocked={blocked} onChange={onChange} onError={onError} />}
  </div>
}

const LOT_LABELS: Record<CampaignLotStatus, string> = { scheduled: 'Programado', sending: 'Enviando', done: 'Enviado', cancelled: 'Cancelado', stopped: 'Interrumpido' }
const LOT_TONES: Record<CampaignLotStatus, string> = { scheduled: 'bg-info-bg text-info-ink', sending: 'bg-info-bg text-info-ink', done: 'bg-success-bg text-success-ink', cancelled: QUIET, stopped: 'bg-warning-bg text-warning-ink' }

// "YYYY-MM-DDTHH:MM" in the browser's time, for a datetime-local input.
function localInput(date: Date) {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function nextSlot() {
  const date = new Date(Date.now() + 15 * 60_000)
  date.setMinutes(Math.ceil(date.getMinutes() / 15) * 15, 0, 0)
  return localInput(date)
}

// Lots: the next N guests still to go, sent on their own at a set day and time.
function LotPanel({ campaign, blocked, onChange, onError }: { campaign: CampaignDetail; blocked: string; onChange: (detail: CampaignDetail) => void; onError: (message: string) => void }) {
  const send = campaign.send
  const free = send.unscheduled
  const [size, setSize] = useState(() => String(Math.min(10, Math.max(1, free))))
  const [when, setWhen] = useState(nextSlot)
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState<{ count: number; at: Date } | null>(null)
  const allAtOnce = campaign.status === 'sending' && !send.lots.some(lot => lot.status === 'sending')
  const reason = allAtOnce ? 'La campaña se está enviando a todos.' : blocked && blocked !== 'No queda nadie por enviar.' ? blocked : !free ? 'Todos los clientes por enviar ya tienen lote.' : ''

  function review(event: FormEvent) {
    event.preventDefault()
    const count = Number(size)
    const at = new Date(when)
    if (!Number.isInteger(count) || count < 1 || count > free) { onError(`El lote debe tener entre 1 y ${integer.format(free)} clientes.`); return }
    if (Number.isNaN(at.getTime())) { onError('Elige el día y la hora del lote.'); return }
    if (at.getTime() < Date.now() - 60_000) { onError('Esa hora ya ha pasado: elige otra.'); return }
    setConfirming({ count, at })
  }

  async function schedule(count: number, at: Date) {
    setBusy(true)
    try {
      const detail = await api<CampaignDetail>(`/api/campaigns/${campaign.id}/lots`, { method: 'POST', body: JSON.stringify({ size: count, at: at.toISOString() }) })
      onChange(detail)
      setSize(String(Math.min(count, Math.max(1, detail.send.unscheduled))))
    } catch (err) { onError((err as Error).message) } finally { setBusy(false); setConfirming(null) }
  }

  async function cancel(lot: CampaignLot) {
    if (!window.confirm(`Cancelar el lote ${lot.number} (${integer.format(lot.size)} clientes, ${formatDate(lot.scheduled_at, true)})? Nadie de ese lote recibirá el email.`)) return
    setBusy(true)
    try { onChange(await api<CampaignDetail>(`/api/campaigns/${campaign.id}/lots/${lot.id}`, { method: 'DELETE' })) }
    catch (err) { onError((err as Error).message) } finally { setBusy(false) }
  }

  return <Card className="grid gap-4 p-4">
    <div className="grid gap-1">
      <h3 className="flex items-center gap-2 text-base font-semibold"><CalendarClock size={18} aria-hidden="true" /> Envío por lotes</h3>
      <p className="text-sm text-muted-foreground">Elige cuántos clientes y cuándo. Cada lote se lleva los siguientes de la lista que aún no tienen lote, en el orden de destinatarios, y sale solo a su hora. Quedan {integer.format(free)} sin lote.</p>
    </div>
    <form className="flex flex-wrap items-end gap-3" onSubmit={review}>
      <label className="grid gap-1 text-xs font-medium">Clientes<Input type="number" min={1} max={Math.max(1, free)} required value={size} onChange={event => setSize(event.target.value)} className="w-28" /></label>
      <label className="grid gap-1 text-xs font-medium">Día y hora<Input type="datetime-local" required value={when} min={localInput(new Date())} onChange={event => setWhen(event.target.value)} /></label>
      <Button type="submit" disabled={busy || !!reason || confirming !== null}><CalendarClock size={16} aria-hidden="true" /> Programar lote</Button>
      {reason && <p className="text-sm text-muted-foreground">{reason}</p>}
    </form>
    {confirming && <ConfirmBox
      title={`Programar un lote de ${integer.format(confirming.count)} clientes de «${campaign.name}»`}
      details={[
        textsLine(campaign),
        confirming.at.getTime() <= Date.now() + 60_000 ? 'Sale en cuanto lo confirmes.' : `Sale solo el ${formatDate(confirming.at.toISOString(), true)}, por Brevo, desde ${campaign.sender}.`,
        `Se lleva los siguientes ${integer.format(confirming.count)} clientes de la lista que aún no tienen lote. Quedarán ${integer.format(free - confirming.count)} sin lote.`,
        'Mientras haya lotes programados, la campaña no se puede editar. Puedes cancelar el lote hasta que empiece.',
      ]}
      confirmLabel={`Confirmar lote de ${integer.format(confirming.count)}`}
      busy={busy} onConfirm={() => void schedule(confirming.count, confirming.at)} onCancel={() => setConfirming(null)} />}
    {send.lots.length > 0 && <div className="overflow-x-auto">
      <Table>
        <TableHeader><TableRow><TableHead>Lote</TableHead><TableHead>Programado para</TableHead><TableHead className="text-right">Clientes</TableHead><TableHead>Estado</TableHead><TableHead className="text-right">Enviados</TableHead><TableHead>Quién</TableHead><TableHead><span className="sr-only">Acciones</span></TableHead></TableRow></TableHeader>
        <TableBody>{send.lots.map(lot => <TableRow key={lot.id}>
          <TableCell className="tabular-nums">{lot.number}</TableCell>
          <TableCell>{formatDate(lot.scheduled_at, true)}</TableCell>
          <TableCell className="text-right tabular-nums">{integer.format(lot.size)}</TableCell>
          <TableCell><Badge className={LOT_TONES[lot.status]}>{LOT_LABELS[lot.status]}</Badge>{lot.error && lot.status !== 'done' && <small className="mt-1 block text-xs text-muted-foreground">{lot.error}</small>}</TableCell>
          <TableCell className="text-right tabular-nums">{lot.status === 'scheduled' ? '—' : integer.format(lot.sent)}</TableCell>
          <TableCell>{lot.names.length > 0
            ? <details><summary className="cursor-pointer select-text text-sm" onClick={keepDetailsOnSelection}>{lot.status === 'scheduled' ? 'Irán' : 'Fueron'} {integer.format(lot.names.length)}</summary><p className="mt-1 max-w-md text-xs text-muted-foreground">{lot.names.join(', ')}</p></details>
            : <span className="text-sm text-muted-foreground">{lot.status === 'scheduled' ? 'Nadie: no queda nadie para este lote' : '—'}</span>}</TableCell>
          <TableCell>{lot.status === 'scheduled' && <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => void cancel(lot)}><X size={15} aria-hidden="true" /> Cancelar</Button>}</TableCell>
        </TableRow>)}</TableBody>
      </Table>
    </div>}
  </Card>
}

function Metric({ label, value, detail, tone }: { label: string; value: number; detail: string; tone?: string }) {
  return <Card className="p-4">
    <span className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{label}</span>
    <strong className={`mt-1 block text-3xl font-semibold tabular-nums ${tone || ''}`}>{integer.format(value)}</strong>
    <small className="text-xs text-muted-foreground">{detail}</small>
  </Card>
}

export function Campaigns({ onRetention }: { onRetention: () => void }) {
  const [campaignId, setCampaignId] = useState<number | null>(() => Number(window.location.pathname.split('/')[2]) || null)

  useEffect(() => {
    const onPopState = () => setCampaignId(Number(window.location.pathname.split('/')[2]) || null)
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  const open = useCallback((id: number | null) => {
    window.history.pushState({}, '', id ? `/campaigns/${id}` : '/campaigns')
    setCampaignId(id)
    window.scrollTo({ top: 0 })
  }, [])

  return campaignId
    ? <CampaignEditor key={campaignId} id={campaignId} onBack={() => open(null)} />
    : <CampaignList onOpen={open} onRetention={onRetention} />
}

function DemoNotice() {
  return <Alert variant="info" role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1">
    <strong className="text-xs font-semibold uppercase tracking-wide">Se envía desde AvantIA</strong>
    <span>AvantIA prepara cada email tal como lo recibirá el cliente y lo envía por Brevo, que solo lo entrega y mide los resultados. Nada sale sin que un administrador lo confirme, al pulsar «Enviar» o al programar un lote.</span>
  </Alert>
}

function CampaignList({ onOpen, onRetention }: { onOpen: (id: number) => void; onRetention: () => void }) {
  const [items, setItems] = useState<CampaignSummary[] | null>(null)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setError('')
    api<{ items: CampaignSummary[] }>('/api/campaigns').then(result => setItems(result.items)).catch(err => setError((err as Error).message))
  }, [])
  useEffect(load, [load])

  return <div className="grid gap-5">
    <div className="flex flex-wrap items-center justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold leading-tight sm:text-3xl">Campañas</h1>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">Emails de ofertas y promociones para los clientes a recuperar. Elige el grupo en «A recuperar» con los filtros que necesites y crea la campaña desde allí.</p>
      </div>
      <Button type="button" onClick={onRetention}><Mail size={16} aria-hidden="true" /> Nueva campaña</Button>
    </div>
    <DemoNotice />
    {error && <Alert variant="destructive" className="flex items-center justify-between gap-4"><span>{error}</span><Button type="button" variant="outline" size="sm" onClick={load}>Reintentar</Button></Alert>}
    {!items && !error && <div className="grid gap-2" role="status" aria-label="Cargando campañas">{Array.from({ length: 3 }, (_, index) => <Skeleton key={index} className="h-20 w-full rounded-md" />)}</div>}
    {items && items.length === 0 && <Card className="grid justify-items-center gap-3 px-5 py-12 text-center">
      <h2 className="text-lg font-semibold">Aún no hay campañas</h2>
      <p className="max-w-lg text-sm leading-6 text-muted-foreground">Ve a «A recuperar», filtra los huéspedes a los que quieres escribir y pulsa «Crear campaña». La audiencia, los textos por idioma y la vista previa de cada email se preparan aquí.</p>
      <Button type="button" variant="outline" onClick={onRetention}>Ir a Clientes a recuperar</Button>
    </Card>}
    {items && items.length > 0 && <Card className="overflow-hidden p-0">
      <div className="overflow-x-auto">
        <Table className="min-w-[52rem]">
          <TableHeader><TableRow>
            <TableHead>Campaña</TableHead><TableHead>Audiencia</TableHead><TableHead className="text-right">Destinatarios</TableHead><TableHead>Oferta</TableHead><TableHead>Estado</TableHead><TableHead>Actualizada</TableHead>
          </TableRow></TableHeader>
          <TableBody>{items.map(item => <TableRow key={item.id}>
            <TableCell><Button type="button" variant="link" className="h-auto min-h-0 p-0 text-left font-semibold whitespace-normal" onClick={() => onOpen(item.id)}>{item.name}</Button><small className="block text-xs text-muted-foreground">{item.created_by ? `Creada por ${item.created_by}` : 'Creada'} el {formatDate(item.created_at, true)}</small></TableCell>
            <TableCell className="max-w-80 text-sm text-muted-foreground">{filtersText(item.filters)}</TableCell>
            <TableCell className="text-right tabular-nums"><strong className="font-semibold">{integer.format(item.included)}</strong><small className="block text-xs text-muted-foreground">de {integer.format(item.candidates)} candidatos</small></TableCell>
            <TableCell className="font-mono text-xs">{item.offer?.code || '—'}</TableCell>
            <TableCell><StatusBadge status={item.status} /></TableCell>
            <TableCell className="whitespace-nowrap text-sm text-muted-foreground">{formatDate(item.updated_at, true)}</TableCell>
          </TableRow>)}</TableBody>
        </Table>
      </div>
    </Card>}
  </div>
}

type PreviewTarget = { kind: 'sample'; language: CampaignLanguage } | { kind: 'recipient'; id: number; name: string }

function CampaignEditor({ id, onBack }: { id: number; onBack: () => void }) {
  const [campaign, setCampaign] = useState<CampaignDetail | null>(null)
  const [name, setName] = useState('')
  const [content, setContent] = useState<CampaignContent>({})
  const [offer, setOffer] = useState<CampaignOffer>({ code: '', valid_until: '', cta_url: '' })
  const [windows, setWindows] = useState<CampaignWindow[]>([])
  const [template, setTemplate] = useState<CampaignTemplate>('recovery')
  const [language, setLanguage] = useState<CampaignLanguage>('es')
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [rebuilding, setRebuilding] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [target, setTarget] = useState<PreviewTarget>({ kind: 'sample', language: 'es' })
  const [sampleBedrooms, setSampleBedrooms] = useState(3)
  const [sample, setSample] = useState<SampleGuest>(SAMPLE_GUEST)
  const [preview, setPreview] = useState<CampaignPreview | null>(null)
  const [previewError, setPreviewError] = useState('')
  const [device, setDevice] = useState<'desktop' | 'mobile'>('desktop')
  const [plainText, setPlainText] = useState(false)
  const [recipientsVersion, setRecipientsVersion] = useState(0)
  const [testTo, setTestTo] = useState('')
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null)
  const focused = useRef<{ field: keyof CampaignContentFields; element: HTMLInputElement | HTMLTextAreaElement } | null>(null)
  const previewRef = useRef<HTMLDivElement>(null)

  // Unsaved changes are never lost silently: closing the tab or going back asks first.
  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  const back = () => { if (!dirty || window.confirm('Hay cambios sin guardar en la campaña. ¿Salir sin guardarlos?')) onBack() }

  const apply = useCallback((detail: CampaignDetail) => {
    setCampaign(detail); setName(detail.name); setContent(detail.content); setOffer(detail.offer); setWindows(detail.windows); setTemplate(detail.template); setDirty(false)
  }, [])

  useEffect(() => {
    api<CampaignDetail>(`/api/campaigns/${id}`).then(detail => {
      apply(detail)
      setTestTo(detail.test_to)
      const first = detail.audience.languages[0]?.sent_as as CampaignLanguage | undefined
      if (first && detail.content[first]) { setLanguage(first); setTarget({ kind: 'sample', language: first }) }
    }).catch(err => setError((err as Error).message))
  }, [id, apply])

  // The preview follows the editor, saved or not.
  useEffect(() => {
    if (!campaign) return
    const timer = window.setTimeout(() => {
      const body = target.kind === 'recipient' ? { template, content, offer, windows, recipient_id: target.id } : { template, content, offer, windows, language: target.language, sample_bedrooms: sampleBedrooms, sample: sampleBody(sample) }
      api<CampaignPreview>(`/api/campaigns/${id}/preview`, { method: 'POST', body: JSON.stringify(body) })
        .then(result => { setPreview(result); setPreviewError('') })
        .catch(err => setPreviewError((err as Error).message))
    }, 350)
    return () => window.clearTimeout(timer)
  }, [campaign, id, template, content, offer, windows, target, sampleBedrooms, sample])

  // While the worker sends, the counters refresh on their own.
  const sending = campaign?.status === 'sending' || campaign?.status === 'scheduled'
  useEffect(() => {
    if (!sending) return
    const timer = window.setInterval(() => {
      api<CampaignDetail>(`/api/campaigns/${id}`).then(detail => {
        setCampaign(detail)
        setRecipientsVersion(value => value + 1)
      }).catch(() => undefined)
    }, 10_000)
    return () => window.clearInterval(timer)
  }, [id, sending])

  // The proposed text of a language, from the texts chosen now (saved or not).
  function proposed(code: CampaignLanguage) {
    return (campaign!.templates.find(item => item.code === template)?.content || campaign!.defaults)[code]
  }

  function updateField(field: keyof CampaignContentFields, value: string) {
    setContent(current => ({ ...current, [language]: { ...(current[language] || proposed(language)), [field]: value } }))
    setDirty(true); setNotice('')
  }

  function insertVariable(variable: string) {
    const token = `{${variable}}`
    const target = focused.current
    const fields = content[language] || proposed(language)
    if (!target) { updateField('body', `${fields.body}${fields.body.endsWith(' ') || !fields.body ? '' : ' '}${token}`); return }
    const value = fields[target.field] ?? ''
    const start = target.element.selectionStart ?? value.length
    const end = target.element.selectionEnd ?? value.length
    updateField(target.field, value.slice(0, start) + token + value.slice(end))
    window.requestAnimationFrame(() => { target.element.focus(); target.element.setSelectionRange(start + token.length, start + token.length) })
  }

  function chooseLanguage(code: CampaignLanguage) {
    setLanguage(code)
    if (target.kind === 'sample') setTarget({ kind: 'sample', language: code })
  }

  function toggleLanguage(code: CampaignLanguage) {
    if (code === campaign!.fallback_language) return
    setContent(current => {
      const next = { ...current }
      if (next[code]) delete next[code]
      else next[code] = { ...proposed(code) }
      return next
    })
    setDirty(true)
  }

  async function save() {
    setSaving(true); setError(''); setNotice('')
    try {
      apply(await api<CampaignDetail>(`/api/campaigns/${id}`, { method: 'PATCH', body: JSON.stringify({ name: name.trim() || campaign!.name, template, content, offer, windows }) }))
      setNotice('Cambios guardados.')
    } catch (err) { setError((err as Error).message) } finally { setSaving(false) }
  }

  // Switching the proposed texts rewrites every language the campaign has, so it asks first,
  // and is saved at once: the campaign keeps the texts chosen, never a choice left unsaved.
  async function changeTemplate(code: CampaignTemplate) {
    const next = campaign!.templates.find(item => item.code === code)
    if (!next || code === template) return
    if (!window.confirm(`Se sustituirán los textos de todos los idiomas por los de «${next.label}» y se guardará la campaña. ¿Continuar?`)) return
    const nextContent = Object.fromEntries(Object.keys(content).map(key => [key, { ...next.content[key as CampaignLanguage] }])) as CampaignContent
    const prefix = { recovery: 'Recuperación ', escape: 'Escapadas ', escape_postcard: 'Escapadas ' }
    const current = name.trim() || campaign!.name
    const nextName = current.startsWith(prefix[template]) ? prefix[code] + current.slice(prefix[template].length) : current
    setSaving(true); setError(''); setNotice('')
    try {
      apply(await api<CampaignDetail>(`/api/campaigns/${id}`, { method: 'PATCH', body: JSON.stringify({ name: nextName, template: code, content: nextContent, offer, windows }) }))
      setNotice(`Textos de «${next.label}» aplicados y guardados.`)
    } catch (err) { setError((err as Error).message) } finally { setSaving(false) }
  }

  async function rebuild() {
    setRebuilding(true); setError(''); setNotice('')
    try {
      const detail = await api<CampaignDetail>(`/api/campaigns/${id}/audience`, { method: 'POST' })
      // The send counter counts the included guests too: take it with the new audience.
      setCampaign(current => current ? { ...current, audience: detail.audience, audience_built_at: detail.audience_built_at, send: detail.send } : detail)
      setRecipientsVersion(value => value + 1)
      setNotice('Audiencia recalculada con los datos actuales.')
    } catch (err) { setError((err as Error).message) } finally { setRebuilding(false) }
  }

  async function remove() {
    if (!window.confirm(`¿Eliminar la campaña «${campaign!.name}»? Se borran sus textos y su audiencia.`)) return
    try { await api(`/api/campaigns/${id}`, { method: 'DELETE' }); onBack() } catch (err) { setError((err as Error).message) }
  }

  function changeWindows(next: CampaignWindow[]) {
    setWindows([...next].sort((a, b) => a.start.localeCompare(b.start) || a.end.localeCompare(b.end)))
    setDirty(true); setNotice('')
  }

  function openPreview() {
    if (!preview) return
    // The email exactly as laid out, full size, in its own tab.
    const url = URL.createObjectURL(new Blob([preview.html], { type: 'text/html' }))
    window.open(url, '_blank', 'noopener')
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
  }

  async function sendTest() {
    setTesting(true); setTestResult(null)
    const body = target.kind === 'recipient' ? { template, content, offer, windows, recipient_id: target.id, to: testTo.trim() } : { template, content, offer, windows, language: target.language, sample_bedrooms: sampleBedrooms, sample: sampleBody(sample), to: testTo.trim() }
    try {
      const result = await api<{ to: string; subject: string; via: string }>(`/api/campaigns/${id}/test-send`, { method: 'POST', body: JSON.stringify(body) })
      setTestResult({ ok: true, message: `Prueba enviada ${result.via === 'brevo' ? 'por Brevo ' : ''}a ${result.to}: «${result.subject}».` })
    } catch (err) { setTestResult({ ok: false, message: (err as Error).message }) } finally { setTesting(false) }
  }

  function showRecipient(recipient: CampaignRecipient) {
    setTarget({ kind: 'recipient', id: recipient.id, name: recipient.display_name })
    // Edit the text this guest will get: their language, or English when it has no text.
    const own = recipient.language as CampaignLanguage
    setLanguage(recipient.language_known && content[own] ? own : campaign!.fallback_language)
    previewRef.current?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' })
  }

  if (error && !campaign) return <div className="grid gap-4"><Button type="button" variant="ghost" className="justify-self-start" onClick={onBack}><ArrowLeft size={16} aria-hidden="true" /> Campañas</Button><Alert variant="destructive">{error}</Alert></div>
  if (!campaign) return <div className="grid gap-3" role="status" aria-label="Cargando campaña"><Skeleton className="h-16 w-full" /><Skeleton className="h-28 w-full" /><Skeleton className="h-96 w-full" /></div>

  const audience = campaign.audience
  const locked = campaign.status !== 'draft'
  const defaults = campaign.templates.find(item => item.code === template)?.content || campaign.defaults
  const fields = content[language] || defaults[language]
  const enabled = !!content[language]
  const countByLanguage = new Map(audience.languages.map(item => [item.language, item.count]))
  // Guests with an unknown language, or one without saved text, get the English version.
  const fallbackCount = audience.fallback

  return <div className="grid gap-5">
    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
      <div className="grid min-w-0 flex-1 gap-2">
        <Button type="button" variant="ghost" size="sm" className="justify-self-start px-2" onClick={back}><ArrowLeft size={16} aria-hidden="true" /> Campañas</Button>
        <label className="grid gap-1 text-xs font-medium text-muted-foreground">Nombre de la campaña
          <Input className="max-w-xl text-lg font-semibold text-foreground" value={name} maxLength={150} onChange={event => { setName(event.target.value); setDirty(true) }} />
        </label>
        <p className="text-xs text-muted-foreground">{campaign.created_by ? `Creada por ${campaign.created_by}` : 'Creada'} el {formatDate(campaign.created_at, true)} · <StatusBadge status={campaign.status} /></p>
      </div>
      {!locked && <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="ghost" onClick={() => void remove()}><Trash2 size={16} aria-hidden="true" /> Eliminar</Button>
        <Button type="button" onClick={() => void save()} disabled={!dirty || saving}><Save size={16} aria-hidden="true" /> {saving ? 'Guardando…' : dirty ? 'Guardar cambios' : 'Guardado'}</Button>
      </div>}
    </div>

    <DemoNotice />
    {locked && <Alert variant="info" role="status">{campaign.status === 'scheduled' && !campaign.send.started_at ? 'La campaña tiene lotes programados: sus textos, fechas y destinatarios no se pueden cambiar. Cancela los lotes para editarla.' : 'La campaña ya se ha empezado a enviar: sus textos, fechas y destinatarios no se pueden cambiar.'}</Alert>}
    {error && <Alert variant="destructive">{error}</Alert>}
    {notice && <Alert variant="success" role="status">{notice}</Alert>}

    <section aria-labelledby="send-title" className="grid gap-3">
      <h2 id="send-title" className="text-lg font-semibold">Envío</h2>
      <SendPanel campaign={campaign} dirty={dirty} onChange={detail => { setCampaign(detail); setError(''); setRecipientsVersion(value => value + 1) }} onError={message => setError(message)} />
    </section>

    <section aria-labelledby="results-title" className="grid gap-3">
      <h2 id="results-title" className="text-lg font-semibold">Resultados en Brevo</h2>
      <BrevoResults stats={campaign.brevo} />
    </section>

    <section aria-labelledby="audience-title" className="grid gap-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="audience-title" className="text-lg font-semibold">1 · Audiencia</h2>
          <p className="text-sm text-muted-foreground">{filtersText(campaign.filters)}. Calculada el {formatDate(campaign.audience_built_at, true)}.</p>
        </div>
        <Button type="button" variant="outline" onClick={() => void rebuild()} disabled={rebuilding || locked}><RefreshCw size={16} aria-hidden="true" className={rebuilding ? 'animate-spin motion-reduce:animate-none' : ''} /> {rebuilding ? 'Recalculando…' : 'Recalcular audiencia'}</Button>
      </div>
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <Metric label="Candidatos" value={audience.candidates} detail="Huéspedes que cumplen los filtros" />
        <Metric label="Recibirán el email" value={audience.included} detail="Ficha única y email propio" tone="text-success-ink" />
        <Metric label="Excluidos" value={audience.excluded} detail="Por ley, por datos o a mano" />
        <Metric label="Idiomas" value={audience.languages.length} detail={fallbackCount ? `${integer.format(fallbackCount)} reciben la versión en inglés` : 'Todos con texto en su idioma'} />
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        <Card className="p-4">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Por qué se excluye a los demás</h3>
          {audience.reasons.length ? <ul className="grid gap-1.5 text-sm">{audience.reasons.map(item => <li key={item.reason} className="flex items-center justify-between gap-3"><span>{item.label}</span><strong className="font-semibold tabular-nums">{integer.format(item.count)}</strong></li>)}</ul> : <p className="text-sm text-muted-foreground">Nadie queda excluido.</p>}
          <p className="mt-3 text-xs leading-5 text-muted-foreground">Se escribe a quien tiene una única ficha de cliente y un email propio (no el de Booking o Airbnb), marque o no «Newsletters» en Avantio. Cada email lleva su enlace de baja y las bajas se respetan siempre.</p>
        </Card>
        <Card className="p-4">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Idioma de los destinatarios</h3>
          {audience.languages.length ? <ul className="grid gap-1.5 text-sm">{audience.languages.map(item => <li key={item.language} className="flex items-center justify-between gap-3"><span>{item.label}{(item.sent_as !== item.language || !content[item.language as CampaignLanguage]) && <small className="ml-2 text-xs text-muted-foreground">recibe la versión en inglés</small>}</span><strong className="font-semibold tabular-nums">{integer.format(item.count)}</strong></li>)}</ul> : <p className="text-sm text-muted-foreground">No hay destinatarios.</p>}
          <p className="mt-3 text-xs leading-5 text-muted-foreground">El idioma sale de la ficha del cliente en Avantio. Si no consta o no hay texto en ese idioma, recibe la versión en inglés.</p>
        </Card>
      </div>
    </section>

    <Windows campaignId={id} windows={windows} initialKind={template === 'recovery' ? 'weeks' : 'escapes'} onChange={changeWindows} />

    <section aria-labelledby="message-title" className="grid gap-3">
      <h2 id="message-title" className="text-lg font-semibold">3 · Mensaje</h2>
      <div className="grid gap-4 xl:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] xl:items-start">
        <div className="grid gap-4">
          <Card className="grid gap-3 p-4">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-primary">Botón y oferta (comunes a todos los idiomas)</h3>
            <p className="text-xs leading-5 text-muted-foreground">La campaña ofrece disponibilidad. El código y la fecha límite son opcionales: déjalos vacíos si no hay descuento.</p>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="grid gap-1 text-xs font-medium">Código promocional<Input className="font-mono uppercase" value={offer.code} maxLength={40} onChange={event => { setOffer({ ...offer, code: event.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, '') }); setDirty(true) }} /></label>
              <label className="grid gap-1 text-xs font-medium">Reservas hasta el<Input type="date" value={offer.valid_until} onChange={event => { setOffer({ ...offer, valid_until: event.target.value }); setDirty(true) }} /></label>
            </div>
            <label className="grid gap-1 text-xs font-medium">Enlace del botón<Input type="url" placeholder="https://" value={offer.cta_url} onChange={event => { setOffer({ ...offer, cta_url: event.target.value }); setDirty(true) }} /></label>
          </Card>

          <Card className="grid gap-4 p-4">
            <label className="grid gap-1 text-xs font-medium sm:max-w-xs">Textos propuestos
              <Select value={template} disabled={saving || locked} onChange={event => void changeTemplate(event.target.value as CampaignTemplate)}>
                {campaign.templates.map(item => <option key={item.code} value={item.code}>{item.label}</option>)}
              </Select>
              <span className="font-normal leading-5 text-muted-foreground">{TEMPLATE_HINTS[template]}</span>
            </label>
            <div className="grid gap-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-primary">Texto por idioma</h3>
              <div className="flex flex-wrap gap-2" role="group" aria-label="Idioma que editas">{campaign.languages.map(item => {
                const count = countByLanguage.get(item.code) || 0
                return <Button key={item.code} type="button" size="sm" variant={language === item.code ? 'secondary' : 'outline'} aria-pressed={language === item.code} className={`h-auto flex-col gap-0 py-1.5 ${content[item.code] ? '' : 'opacity-70'}`} onClick={() => chooseLanguage(item.code)}>
                  <span>{item.label}</span><small className="text-[0.68rem] font-normal text-muted-foreground">{content[item.code] ? `${integer.format(count)} destinatarios` : 'sin texto'}</small>
                </Button>
              })}</div>
            </div>
            {!enabled && <Alert variant="warning">Esta campaña no tiene texto en {campaign.languages.find(item => item.code === language)?.label.toLowerCase()}: quien hable este idioma recibe la versión en inglés. <Button type="button" variant="link" className="h-auto min-h-0 p-0 align-baseline" onClick={() => toggleLanguage(language)}>Añadir este idioma</Button></Alert>}
            {enabled && <>
              <div className="grid gap-1.5">
                <span className="text-xs font-medium">Variables: pulsa para insertarlas donde está el cursor</span>
                <div className="flex flex-wrap gap-1.5">{campaign.variables.map(variable => <Button key={variable.name} type="button" size="sm" variant="outline" className="min-h-8 px-2 font-mono text-xs" title={variable.label} onClick={() => insertVariable(variable.name)}>{`{${variable.name}}`}</Button>)}</div>
              </div>
              {FIELDS.map(field => <label key={field.key} className="grid gap-1 text-xs font-medium">{field.label}
                {field.multiline
                  ? <Textarea rows={11} value={fields[field.key] ?? ''} onFocus={event => { focused.current = { field: field.key, element: event.currentTarget } }} onChange={event => updateField(field.key, event.target.value)} />
                  : <Input value={fields[field.key] ?? ''} onFocus={event => { focused.current = { field: field.key, element: event.currentTarget } }} onChange={event => updateField(field.key, event.target.value)} />}
                {field.hint && <span className="font-normal text-muted-foreground">{field.hint}</span>}
              </label>)}
              <div className="flex flex-wrap gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={() => { setContent(current => ({ ...current, [language]: { ...defaults[language] } })); setDirty(true) }}><RotateCcw size={15} aria-hidden="true" /> Restaurar texto propuesto</Button>
                {language !== campaign.fallback_language && <Button type="button" variant="ghost" size="sm" onClick={() => toggleLanguage(language)}>Quitar este idioma</Button>}
              </div>
            </>}
          </Card>
        </div>

        <div ref={previewRef} className="grid scroll-mt-4 gap-3 xl:sticky xl:top-4">
          <Card className="grid gap-3 p-4">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <label className="grid min-w-56 flex-1 gap-1 text-xs font-medium">Ver el email de
                <Select value={target.kind === 'recipient' ? `r${target.id}` : `s${target.language}`} onChange={event => {
                  const value = event.target.value
                  if (value.startsWith('s')) setTarget({ kind: 'sample', language: value.slice(1) as CampaignLanguage })
                }}>
                  {target.kind === 'recipient' && <option value={`r${target.id}`}>{target.name}</option>}
                  {campaign.languages.filter(item => content[item.code]).map(item => <option key={item.code} value={`s${item.code}`}>Cliente de ejemplo · {item.label}</option>)}
                </Select>
              </label>
              <div className="flex rounded-md border border-border bg-background p-1" role="group" aria-label="Tamaño de la vista previa">
                <Button type="button" size="sm" variant={device === 'desktop' && !plainText ? 'secondary' : 'ghost'} aria-pressed={device === 'desktop' && !plainText} onClick={() => { setDevice('desktop'); setPlainText(false) }}><Monitor size={15} aria-hidden="true" /> Escritorio</Button>
                <Button type="button" size="sm" variant={device === 'mobile' && !plainText ? 'secondary' : 'ghost'} aria-pressed={device === 'mobile' && !plainText} onClick={() => { setDevice('mobile'); setPlainText(false) }}><Smartphone size={15} aria-hidden="true" /> Móvil</Button>
                <Button type="button" size="sm" variant={plainText ? 'secondary' : 'ghost'} aria-pressed={plainText} onClick={() => setPlainText(true)}>Texto</Button>
              </div>
            </div>
            {target.kind === 'sample' && <SampleGuestEditor sample={sample} bedrooms={sampleBedrooms} apartments={campaign.apartments} onChange={setSample} onBedrooms={setSampleBedrooms} />}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="min-w-0 flex-1 text-xs text-muted-foreground">Elige un destinatario en la lista de abajo con «Ver email» para comprobar su versión personalizada.</p>
              <Button type="button" variant="outline" size="sm" disabled={!preview} onClick={openPreview}><ExternalLink size={15} aria-hidden="true" /> Abrir en otra pestaña</Button>
            </div>
          </Card>
          <Card className="grid gap-2 p-4">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-primary">Enviar una prueba</h3>
            <p className="text-xs leading-5 text-muted-foreground">Envía el email que estás viendo, con los cambios sin guardar, y el asunto marcado con [PRUEBA]. Solo a direcciones internas de la empresa o a las autorizadas para pruebas. Su enlace de baja no da de baja a nadie.</p>
            <div className="flex flex-wrap items-end gap-2">
              <label className="grid min-w-56 flex-1 gap-1 text-xs font-medium">Enviar a<Input type="email" value={testTo} maxLength={300} onChange={event => { setTestTo(event.target.value); setTestResult(null) }} /></label>
              <Button type="button" variant="outline" disabled={testing || !testTo.trim() || !preview} onClick={() => void sendTest()}><Send size={16} aria-hidden="true" /> {testing ? 'Enviando…' : 'Enviar prueba'}</Button>
            </div>
            {testResult && <Alert variant={testResult.ok ? 'success' : 'destructive'} role="status">{testResult.message}</Alert>}
          </Card>
          {previewError && <Alert variant="destructive">{previewError}</Alert>}
          {preview && <Card className="overflow-hidden p-0">
            <dl className="grid gap-1 border-b border-border bg-muted/40 px-4 py-3 text-sm">
              <div className="flex gap-2"><dt className="w-14 shrink-0 text-muted-foreground">De</dt><dd className="min-w-0 truncate">{preview.from}</dd></div>
              <div className="flex gap-2"><dt className="w-14 shrink-0 text-muted-foreground">Para</dt><dd className="min-w-0 truncate">{preview.to || 'Cliente de ejemplo'}</dd></div>
              <div className="flex gap-2"><dt className="w-14 shrink-0 text-muted-foreground">Asunto</dt><dd className="min-w-0 font-semibold">{preview.subject || '—'}</dd></div>
              <div className="flex gap-2"><dt className="w-14 shrink-0 text-muted-foreground">Vista</dt><dd className="min-w-0 text-muted-foreground">{preview.preheader || '—'}</dd></div>
            </dl>
            {preview.warnings.length > 0 && <div className="border-b border-border px-4 py-3"><Alert variant="warning" role="status"><ul className="grid gap-1">{preview.warnings.map(item => <li key={item}>{item}</li>)}</ul></Alert></div>}
            {plainText
              ? <pre className="max-h-[75vh] overflow-auto whitespace-pre-wrap bg-white p-5 text-sm leading-6 text-neutral-900">{preview.text}</pre>
              : <div className="bg-neutral-200/60 p-3"><iframe className={`mx-auto block h-[75vh] min-h-[32rem] border-0 bg-white shadow-sm transition-[width] motion-reduce:transition-none ${device === 'mobile' ? 'w-[375px] max-w-full' : 'w-full'}`} title={`Vista previa del email: ${preview.subject}`} sandbox="" referrerPolicy="no-referrer" srcDoc={preview.html} /></div>}
          </Card>}
        </div>
      </div>
    </section>

    <Recipients campaignId={id} version={recipientsVersion} locked={locked} onShow={showRecipient} onChanged={(audience, send) => setCampaign(current => current ? { ...current, audience, send } : current)} />
  </div>
}

function SampleGuestEditor({ sample, bedrooms, apartments, onChange, onBedrooms }: { sample: SampleGuest; bedrooms: number; apartments: CampaignDetail['apartments']; onChange: (sample: SampleGuest) => void; onBedrooms: (bedrooms: number) => void }) {
  const set = (patch: Partial<SampleGuest>) => onChange({ ...sample, ...patch })
  function chooseProperty(value: string) {
    set({ property: value })
    // A real apartment brings its size, so the line and the dates match it.
    const size = apartments.find(item => item.id === value)?.bedrooms
    if (size && size >= 1 && size <= 3) onBedrooms(size)
  }
  const toggleMonth = (month: number) => set({ months: sample.months.includes(month) ? sample.months.filter(item => item !== month) : [...sample.months, month].sort((a, b) => a - b) })
  return <fieldset className="grid gap-3 rounded-md border border-border p-3">
    <legend className="px-1 text-xs font-semibold">Cliente de ejemplo</legend>
    <p className="text-xs text-muted-foreground">Cambia sus datos para ver cada versión del email. Deja el nombre vacío para ver cómo queda sin él. El apartamento no se nombra en el texto: decide la frase de dormitorios y si las fechas dicen que está libre. {'{codigo}'} y {'{valida_hasta}'} salen de la oferta.</p>
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="grid gap-1 text-xs font-medium">{'{nombre}'}<Input value={sample.first_name} maxLength={120} placeholder="Sin nombre" onChange={event => set({ first_name: event.target.value })} /></label>
      <label className="grid gap-1 text-xs font-medium">Apartamento de su última estancia
        <Select value={sample.property} onChange={event => chooseProperty(event.target.value)}>
          <option value={SAMPLE_PROPERTY}>Apartamento de ejemplo</option>
          <option value="">Sin alojamiento</option>
          {apartments.map(item => <option key={item.id} value={item.id}>{item.name}{item.bedrooms ? ` · ${item.bedrooms} dorm.` : ''}</option>)}
        </Select>
      </label>
      <label className="grid gap-1 text-xs font-medium">{'{ultima_estancia}'}<Input type="month" value={sample.last_stay} onChange={event => set({ last_stay: event.target.value })} /></label>
      <label className="grid gap-1 text-xs font-medium">{'{estancias}'}<Input type="number" min={1} max={99} value={sample.stays} onChange={event => set({ stays: Number(event.target.value) })} /></label>
      <label className="grid gap-1 text-xs font-medium">Estuvo en
        <Select value={String(bedrooms)} onChange={event => onBedrooms(Number(event.target.value))}>
          {[1, 2, 3].map(n => <option key={n} value={n}>{n} {n === 1 ? 'dormitorio' : 'dormitorios'}</option>)}
        </Select>
      </label>
    </div>
    <div className="grid gap-1">
      <span className="text-xs font-medium">{'{mes_habitual}'}: meses en que suele venir</span>
      <div className="flex flex-wrap gap-1" role="group" aria-label="Meses en que suele venir">
        {MONTHS.map((label, index) => <Button key={label} type="button" size="sm" variant={sample.months.includes(index + 1) ? 'secondary' : 'ghost'} aria-pressed={sample.months.includes(index + 1)} onClick={() => toggleMonth(index + 1)}>{label.slice(0, 3)}</Button>)}
      </div>
    </div>
    <Button type="button" variant="ghost" size="sm" className="justify-self-start" onClick={() => { onChange(SAMPLE_GUEST); onBedrooms(3) }}><RotateCcw size={15} aria-hidden="true" /> Restablecer el ejemplo</Button>
  </fieldset>
}

function Recipients({ campaignId, version, locked, onShow, onChanged }: { campaignId: number; version: number; locked: boolean; onShow: (recipient: CampaignRecipient) => void; onChanged: (audience: CampaignDetail['audience'], send: CampaignSendSummary) => void }) {
  const [status, setStatus] = useState<'included' | 'excluded'>('included')
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<CampaignRecipient[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState<number | null>(null)
  const requestVersion = useRef(0)

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(search.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [search])

  const load = useCallback(async (offset: number) => {
    const current = ++requestVersion.current
    setLoading(true); setError('')
    const params = new URLSearchParams({ status, offset: String(offset), limit: String(RECIPIENTS_PAGE) })
    if (query) params.set('q', query)
    try {
      const result = await api<{ items: CampaignRecipient[]; total: number }>(`/api/campaigns/${campaignId}/recipients?${params}`)
      if (current !== requestVersion.current) return
      setItems(previous => offset ? [...previous, ...result.items] : result.items); setTotal(result.total)
    } catch (err) { if (current === requestVersion.current) setError((err as Error).message) }
    finally { if (current === requestVersion.current) setLoading(false) }
  }, [campaignId, status, query])

  useEffect(() => { void load(0) }, [load, version])

  async function toggle(recipient: CampaignRecipient) {
    setBusy(recipient.id); setError('')
    try {
      const result = await api<{ recipient: CampaignRecipient; audience: CampaignDetail['audience']; send: CampaignSendSummary }>(`/api/campaigns/${campaignId}/recipients/${recipient.id}`, { method: 'PATCH', body: JSON.stringify({ excluded: recipient.status === 'included' }) })
      setItems(current => current.filter(item => item.id !== recipient.id)); setTotal(value => value - 1)
      onChanged(result.audience, result.send)
    } catch (err) { setError((err as Error).message) } finally { setBusy(null) }
  }

  return <section aria-labelledby="recipients-title" className="grid gap-3">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 id="recipients-title" className="text-lg font-semibold">4 · Destinatarios</h2>
        <p className="text-sm text-muted-foreground">Revisa a quién se escribe. Puedes excluir a cualquiera a mano o abrir su email personalizado.</p>
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <div className="flex rounded-md border border-border bg-background p-1" role="group" aria-label="Destinatarios a mostrar">
          <Button type="button" size="sm" variant={status === 'included' ? 'secondary' : 'ghost'} aria-pressed={status === 'included'} onClick={() => setStatus('included')}>Incluidos</Button>
          <Button type="button" size="sm" variant={status === 'excluded' ? 'secondary' : 'ghost'} aria-pressed={status === 'excluded'} onClick={() => setStatus('excluded')}>Excluidos</Button>
        </div>
        <label className="relative grid gap-1 text-xs font-medium"><span className="sr-only">Buscar destinatario</span>
          <span className="relative"><Search size={16} aria-hidden="true" className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" /><Input className="w-64 pl-9" type="search" placeholder="Nombre o email" value={search} onChange={event => setSearch(event.target.value)} /></span>
        </label>
      </div>
    </div>
    {error && <Alert variant="destructive">{error}</Alert>}
    <Card className="overflow-hidden p-0">
      <div className="overflow-x-auto">
        <Table className="min-w-[60rem]">
          <TableHeader><TableRow>
            <TableHead>Huésped</TableHead><TableHead>Idioma</TableHead><TableHead>Historial</TableHead><TableHead>Última estancia</TableHead>{status === 'excluded' ? <TableHead>Motivo</TableHead> : <TableHead>Envío</TableHead>}<TableHead className="text-right">Acciones</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map(item => <TableRow key={item.id}>
              <TableCell className="max-w-72"><strong className="block truncate font-semibold" title={item.display_name}>{item.display_name}</strong><small className="block truncate text-xs text-muted-foreground">{item.email || 'Sin email'}</small></TableCell>
              <TableCell className="text-sm">{item.language_raw || '—'}{!item.language_known && <small className="block text-xs text-muted-foreground">recibe inglés</small>}</TableCell>
              <TableCell className="whitespace-nowrap text-sm tabular-nums">{item.stays} {item.stays === 1 ? 'estancia' : 'estancias'}<small className="block text-xs text-muted-foreground">{item.years.join(', ')}{item.months?.length ? ` · suele venir en ${monthList(item.months)}` : ''}</small></TableCell>
              <TableCell className="max-w-64 text-sm">{formatDate(item.last_stay_start)}<small className="block truncate text-xs text-muted-foreground" title={item.last_property_name || item.property_name || undefined}>{item.last_property_name || item.property_name || '—'}</small></TableCell>
              {status === 'excluded' ? <TableCell className="text-sm">{item.exclusion_label}</TableCell> : <TableCell className="text-sm">{item.outcome ? <Badge className={OUTCOME_TONES[item.outcome]}>{OUTCOME_LABELS[item.outcome]}</Badge> : item.send_status ? <Badge className={SEND_TONES[item.send_status]} title={item.send_error || undefined}>{SEND_LABELS[item.send_status]}</Badge> : <span className="text-muted-foreground">—</span>}</TableCell>}
              <TableCell className="text-right"><div className="flex justify-end gap-1">
                {(item.status === 'included' || item.exclusion_reason === 'manual') && <Button type="button" variant="ghost" size="sm" onClick={() => onShow(item)}><Eye size={15} aria-hidden="true" /> Ver email</Button>}
                {item.status === 'included' && !locked && <Button type="button" variant="ghost" size="sm" disabled={busy === item.id} onClick={() => void toggle(item)}><UserMinus size={15} aria-hidden="true" /> Excluir</Button>}
                {item.exclusion_reason === 'manual' && !locked && <Button type="button" variant="ghost" size="sm" disabled={busy === item.id} onClick={() => void toggle(item)}><UserPlus size={15} aria-hidden="true" /> Incluir</Button>}
              </div></TableCell>
            </TableRow>)}
            {!loading && items.length === 0 && <TableRow><TableCell colSpan={6} className="py-8 text-center text-sm text-muted-foreground">{query ? 'Nadie coincide con la búsqueda.' : status === 'included' ? 'Nadie recibiría esta campaña con los filtros elegidos.' : 'Nadie queda excluido.'}</TableCell></TableRow>}
          </TableBody>
        </Table>
      </div>
    </Card>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <p className="text-sm text-muted-foreground" aria-live="polite">{loading && !items.length ? 'Cargando…' : `${integer.format(items.length)} de ${integer.format(total)}`}</p>
      {items.length < total && <Button type="button" variant="outline" disabled={loading} onClick={() => void load(items.length)}>{loading ? 'Cargando…' : 'Mostrar más'}</Button>}
    </div>
  </section>
}

function Windows({ campaignId, windows, initialKind, onChange }: { campaignId: number; windows: CampaignWindow[]; initialKind: CampaignWindowKind; onChange: (windows: CampaignWindow[]) => void }) {
  const [kind, setKind] = useState<CampaignWindowKind>(initialKind)
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [formError, setFormError] = useState('')
  const [suggestions, setSuggestions] = useState<CampaignWindowSuggestions | null>(null)
  const [suggestionsError, setSuggestionsError] = useState('')
  const [showAll, setShowAll] = useState(false)

  const loadSuggestions = useCallback(() => {
    setSuggestionsError('')
    setSuggestions(null)
    api<CampaignWindowSuggestions>(`/api/campaigns/${campaignId}/windows/suggestions?kind=${kind}`).then(setSuggestions).catch(err => setSuggestionsError((err as Error).message))
  }, [campaignId, kind])
  useEffect(loadSuggestions, [loadSuggestions])

  const added = new Set(windows.map(item => `${item.start}_${item.end}`))
  const full = windows.length >= MAX_WINDOWS

  function add(window: CampaignWindow) {
    if (added.has(`${window.start}_${window.end}`) || full) return
    onChange([...windows, window])
  }

  function addManual() {
    if (!start || !end) { setFormError('Indica la llegada y la salida.'); return }
    const nights = nightsBetween(start, end)
    if (nights < 1) { setFormError('La salida debe ser posterior a la llegada.'); return }
    if (nights > 60) { setFormError('Cada ventana admite 60 noches como máximo.'); return }
    if (added.has(`${start}_${end}`)) { setFormError('Esas fechas ya están en la campaña.'); return }
    setFormError(''); add({ start, end, source: 'manual' }); setStart(''); setEnd('')
  }

  const weeks = suggestions?.weeks.filter(item => showAll || item.suggested) || []

  return <section aria-labelledby="windows-title" className="grid gap-3">
    <div>
      <h2 id="windows-title" className="text-lg font-semibold">2 · Fechas libres</h2>
      <p className="max-w-3xl text-sm text-muted-foreground">Las fechas que ofrece la campaña. Cada cliente ve hasta tres: primero las de los meses en que suele venir y, entre ellas, las que tienen libre su apartamento habitual. Las fechas sin ningún apartamento libre no se muestran.</p>
    </div>
    <div className="grid gap-4 xl:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] xl:items-start">
      <Card className="grid gap-3 p-4">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-primary">En la campaña ({windows.length} de {MAX_WINDOWS})</h3>
        {windows.length === 0
          ? <p className="text-sm text-muted-foreground">Sin fechas: el email se envía como un anuncio, sin la tabla de fechas. Si quieres ofrecer fechas concretas, añádelas a mano o desde las sugerencias.</p>
          : <ul className="grid gap-2">{windows.map(item => <li key={`${item.start}_${item.end}`} className="flex items-center justify-between gap-3 rounded-md border border-border px-3 py-2">
            <div className="min-w-0 select-text">
              <strong className="block text-sm font-semibold">{formatRange(item.start, item.end)}</strong>
              <small className="text-xs text-muted-foreground">
                {item.label ? `${item.label} · ` : ''}{item.source === 'suggested' ? 'Sugerida' : 'Añadida a mano'}
                {item.units ? ` · ${item.free_units} de ${item.units} apartamentos libres` : ' · la disponibilidad se calcula al guardar'}
              </small>
              {!!item.units && item.free_units === 0 && <small className="block text-xs font-semibold text-warning-ink">Sin apartamentos libres: no se ofrecerá</small>}
            </div>
            <Button type="button" variant="ghost" size="sm" aria-label={`Quitar ${formatRange(item.start, item.end)}`} onClick={() => onChange(windows.filter(other => other !== item))}><X size={15} aria-hidden="true" /> Quitar</Button>
          </li>)}</ul>}
        <div className="grid gap-2 border-t border-border pt-3">
          <span className="text-xs font-semibold">Añadir fechas a mano</span>
          <div className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
            <label className="grid gap-1 text-xs font-medium">Llegada<Input type="date" value={start} onChange={event => { setStart(event.target.value); setFormError('') }} /></label>
            <label className="grid gap-1 text-xs font-medium">Salida<Input type="date" value={end} min={start || undefined} onChange={event => { setEnd(event.target.value); setFormError('') }} /></label>
            <Button type="button" variant="outline" disabled={full} onClick={addManual}><CalendarPlus size={16} aria-hidden="true" /> Añadir</Button>
          </div>
          {formError && <p role="alert" className="text-xs text-destructive">{formError}</p>}
        </div>
      </Card>

      <Card className="grid gap-3 p-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="mb-2 flex w-fit rounded-md border border-border bg-background p-1" role="group" aria-label="Tipo de fechas">
              <Button type="button" size="sm" variant={kind === 'weeks' ? 'secondary' : 'ghost'} aria-pressed={kind === 'weeks'} onClick={() => setKind('weeks')}>Semanas</Button>
              <Button type="button" size="sm" variant={kind === 'escapes' ? 'secondary' : 'ghost'} aria-pressed={kind === 'escapes'} onClick={() => setKind('escapes')}>Escapadas</Button>
            </div>
            <h3 className="text-xs font-semibold uppercase tracking-wide text-primary">{kind === 'escapes' ? 'Escapadas' : 'Semanas'} con apartamentos libres{suggestions ? ` · ${formatDate(suggestions.period.start)} – ${formatDate(lastDay(suggestions.period.end))}` : ''}</h3>
            {suggestions && <p className="mt-1 text-xs leading-5 text-muted-foreground">{kind === 'escapes'
              ? 'Puentes y festivos nacionales y de la Comunitat unidos al fin de semana, y fines de semana largos de jueves a domingo, desde 3 noches.'
              : `De ${WEEKDAYS[suggestions.arrival_weekday]} a ${WEEKDAYS[suggestions.arrival_weekday]}, el día de llegada más habitual.`} Se sugieren las que van por detrás de las reservas del año pasado a estas fechas y las que el año pasado se llenaron y aún tienen sitio.</p>}
          </div>
          <div className="flex rounded-md border border-border bg-background p-1" role="group" aria-label="Fechas a mostrar">
            <Button type="button" size="sm" variant={!showAll ? 'secondary' : 'ghost'} aria-pressed={!showAll} onClick={() => setShowAll(false)}>Sugeridas</Button>
            <Button type="button" size="sm" variant={showAll ? 'secondary' : 'ghost'} aria-pressed={showAll} onClick={() => setShowAll(true)}>Todas</Button>
          </div>
        </div>
        {suggestionsError && <Alert variant="destructive" className="flex items-center justify-between gap-4"><span>{suggestionsError}</span><Button type="button" variant="outline" size="sm" onClick={loadSuggestions}>Reintentar</Button></Alert>}
        {!suggestions && !suggestionsError && <div className="grid gap-2" role="status" aria-label="Cargando semanas"><Skeleton className="h-10 w-full" /><Skeleton className="h-10 w-full" /><Skeleton className="h-10 w-full" /></div>}
        {suggestions && weeks.length === 0 && <p className="text-sm text-muted-foreground">{showAll ? 'No quedan fechas con apartamentos libres en los meses de la campaña.' : 'Ninguna fecha destaca ahora mismo. Pulsa «Todas» para ver todas las que tienen sitio.'}</p>}
        {weeks.length > 0 && <div className="max-h-[28rem] overflow-auto rounded-md border border-border">
          <Table className="min-w-[38rem]">
            <TableHeader><TableRow>
              <TableHead>Fechas</TableHead><TableHead className="text-right">Libres</TableHead><TableHead className="text-right">Vendido</TableHead><TableHead className="text-right">Año pasado</TableHead><TableHead className="text-right"><span className="sr-only">Acciones</span></TableHead>
            </TableRow></TableHeader>
            <TableBody>{weeks.map(item => {
              const isAdded = added.has(`${item.start}_${item.end}`)
              return <TableRow key={`${item.start}_${item.end}`}>
                <TableCell className="select-text text-sm"><strong className="block font-semibold">{formatDate(item.start)} – {formatDate(item.end)}</strong><small className="block text-xs text-muted-foreground">{item.nights} noches{item.label ? ` · ${item.label}` : ''}</small>{item.reasons.map(reason => <small key={reason} className="block text-xs text-muted-foreground">{reason}</small>)}</TableCell>
                <TableCell className="text-right text-sm tabular-nums">{item.free_units} de {item.units}</TableCell>
                <TableCell className="text-right text-sm tabular-nums">{percent.format(item.occupancy)}</TableCell>
                <TableCell className="text-right text-sm tabular-nums">{percent.format(item.last_year_same_date)}<small className="block text-xs text-muted-foreground">al final {percent.format(item.last_year_final)}</small></TableCell>
                <TableCell className="text-right"><Button type="button" variant="ghost" size="sm" disabled={isAdded || full} onClick={() => add({ start: item.start, end: item.end, source: 'suggested', label: item.label })}>{isAdded ? 'Añadida' : <><Plus size={15} aria-hidden="true" /> Añadir</>}</Button></TableCell>
              </TableRow>
            })}</TableBody>
          </Table>
        </div>}
        <p className="text-xs leading-5 text-muted-foreground">«Vendido» son las noches ya vendidas de esas fechas. «Año pasado» es lo que llevaban vendido las mismas fechas hace un año, en este mismo día, y lo que vendieron al final. Sin garajes.</p>
      </Card>
    </div>
  </section>
}
