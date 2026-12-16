export type User = { id: number; username: string; role: string; active: boolean }
export type GowaStatus = {
  configured: boolean; service_available: boolean; device_id: string | null; registered: boolean;
  is_connected: boolean; is_logged_in: boolean; phone_number?: string | null
}
export type GowaPairing = { qr_image: string; qr_duration: number }
export type Draft = { id: number; text: string; html_body?: string | null; subject?: string | null; cc?: string | null; status: string; approved_by_id: number | null; approved_at: string | null; sent_at: string | null; error: string | null }
export type ClassificationLabel = 'demand' | 'guest_service' | 'non_demand' | 'uncertain' | 'review'
export type MessageClassification = {
  label: Exclude<ClassificationLabel, 'review'> | null
  predicted_label: Exclude<ClassificationLabel, 'review'> | null
  confidence: 'high' | 'medium' | 'low' | null
  reason: string | null
  needs_review: boolean
  model: string | null
  reviewed_by_id: number | null
  reviewed_at: string | null
  extracted?: { arrival?: string | null; departure?: string | null; guests?: number | null; property_query?: string | null } | null
}
export type AnnotationExpected = { arrival: string | null; departure: string | null; guests: number | null; property_query: string | null; contact_email?: string | null; contact_phone?: string | null; wants_price?: boolean | null }
export type ContactInfo = { source: 'relayed' | 'direct' | 'internal'; relayed_by: string | null; name: string | null; emails: string[]; phones: string[]; wants_price: boolean; message_id?: number; verified?: boolean }
export type MessageAnnotation = {
  intent: string
  label: 'demand' | 'guest_service' | 'non_demand'
  expected: AnnotationExpected | null
  complete: boolean
  note: string | null
  split: 'eval' | 'examples'
  annotated_by_id: number | null
  updated_at: string
}
export type AnnotationIntent = { intent: string; label: 'demand' | 'guest_service' | 'non_demand'; name: string; needs_availability: boolean }
export type AnnotationScore = {
  annotated: number; with_prediction: number; label_accuracy: number | null; label_correct: number
  confusion: Record<string, number>; by_intent: Record<string, { total: number; correct: number }>
  extraction_messages: number; extraction: Record<string, { total: number; correct: number }>
}
export type AnnotationSummary = { total: number; by_intent: Record<string, number>; by_split: Record<string, number>; complete_availability: number; stored_model: AnnotationScore }
export type Message = { id: number; direction: string; body: string; html_body?: string | null; sender: string | null; recipient?: string | null; subject: string | null; source_url: string | null; provider_id: string; created_at: string; classification?: MessageClassification | null; annotation?: MessageAnnotation | null }
export type EmailTranslation = { message_id: number; language: 'es'; body: string }
export type AutoReply = {
  id: number; message_id: number; conversation_id: number; recipient: string;
  mode: 'shadow' | 'sending' | 'sent' | 'failed'; language: string; subject: string; text: string;
  error: string | null; created_at: string
}
export type AutomaticMessageStatus = 'sent' | 'shadow' | 'failed' | 'delivery_unknown'
export type AutomaticMessageChannel = 'email' | 'whatsapp'
export type StaffReply = {
  checked_at: string; last_sent_at: string | null; subject: string | null; in_thread: boolean | null;
  after_auto_reply: boolean; hours_after: number | null
}
export type AutomaticMessage = {
  id: string; kind: string; kind_label: string; channel: AutomaticMessageChannel; status: AutomaticMessageStatus;
  recipient: string; customer_name: string | null; subject: string | null; text: string; language: string | null;
  error: string | null; copy_failed: boolean; conversation_id: number; conversation_kind: string; created_at: string
  staff_reply: StaffReply | null
}
export type AutomaticMessageEmails = {
  conversation_id: number; customer: Message | null; staff: Message | null; staff_error: string | null
}
export type AutomaticMessageList = {
  items: AutomaticMessage[]; total: number; counts: Record<AutomaticMessageStatus, number>;
  sources: { kind: string; label: string; channel: AutomaticMessageChannel }[]
}
export type RegistrationStatus = 'pending' | 'registered' | 'excluded' | 'alerted'
export type RegistrationCheck = {
  id: number; conversation_id: number; message_id: number; customer_email: string | null; customer_name: string | null;
  received_at: string; due_at: string; status: RegistrationStatus; reason: string | null; locator: string | null;
  mode: string | null; checked_at: string | null; alerted_at: string | null; resolved_at: string | null;
  resolved_by_id: number | null; note: string | null; handled_by?: string | null
  staff_reply?: RegistrationStaffReply | null
}
export type RegistrationSuggestion = 'sin_disponibilidad' | 'oferta' | 'huesped_existente' | 'proveedor' | 'no_es_consulta' | 'otro'
export type RegistrationStaffReply = {
  checked_at: string; sent_at: string | null; subject: string | null; sender: string | null; in_thread: boolean | null;
  suggestion: RegistrationSuggestion | null; suggestion_label: string | null; suggestion_reason: string | null;
  suggested_dismiss: string | null
}
export type RegistrationStaffEmail = { conversation_id: number; staff: Message | null; staff_error: string | null }
export type Audit = { action: string; actor_user_id: number | null; detail: Record<string, unknown>; created_at: string }
export type Conversation = {
  id: number; channel: string; kind: string; customer_name: string | null; customer_address: string | null;
  subject: string | null; status: string; priority: string; assigned_user_id: number | null;
  active_classification: ClassificationLabel | null; classification_open: boolean;
  classification_resolved_at: string | null; classification_resolved_by_id?: number | null;
  analysis: Record<string, unknown>; created_at: string; updated_at: string; last_inbound_at: string;
  draft: Draft | null; messages?: Message[]; drafts?: Draft[]; audit?: Audit[];
  auto_replies?: AutoReply[]
  registration?: RegistrationCheck | null
  outside_reply?: { sent_at: string | null; subject: string | null; sender: string | null } | null
  filed_notice?: { filed_at: string | null; reason: string } | null
  booking_task?: { id: number; status: string; extracted: Record<string, unknown> } | null
  contact?: ContactInfo | null
  reply?: ReplyDefaults | null
}
export type ReplyDefaults = { mailbox: string | null; to: string | null; subject: string }
export type EmailSignature = { id: number; mailbox: string; html_body: string; updated_at: string }
export type SignaturesResponse = { mailboxes: string[]; signatures: EmailSignature[] }
export type InboxThread = {
  type: 'thread'; id: number; channel: string; kind: string; customer_name: string | null;
  customer_address: string | null; subject: string | null; status: string; priority: string;
  assigned_user_id: number | null; active_classification: ClassificationLabel | null;
  classification_open: boolean; classification_resolved_at: string | null;
  classification_review_count: number; last_inbound_classification: Exclude<ClassificationLabel, 'review'> | null;
  last_inbound_needs_review: boolean; last_inbound_at: string; message_count: number;
  last_message_at: string | null; preview: string; contact?: ContactInfo | null
  registration_status?: RegistrationStatus | null
}
export type InboxSenderGroup = {
  type: 'sender'; sender: string; display_name: string; address: string; channel: 'email';
  conversation_count: number; last_inbound_at: string
}
export type InboxItem = InboxThread | InboxSenderGroup
export type InboxResponse = { items: InboxItem[]; total: number; offset: number; limit: number }
export type ReservationIssueKind = 'overlap' | 'amounts' | 'inactive' | 'unknown'
export type IssueReservation = {
  locator: string; property_id: string; status: string; status_original: string; created_on: string | null;
  start_date: string; end_date: string; nights: number; guests: number; display_name: string; portal: string | null;
  total: number; net: number; tax: number; paid: number; pending: number
  comments: string | null; handled_by: string | null; agent_locator: string | null
  commission?: number | null; extras_total?: number | null; invoice_total?: number | null; invoice_number?: string | null
}
export type IssueProperty = { id: string; name: string | null; known: boolean; active?: boolean; status_original?: string; building?: string | null; city?: string | null; category?: string }
export type ReservationIssueReview = { by: string | null; at: string; note: string | null }
type IssueBase = { key: string; current: boolean; review: ReservationIssueReview | null; property: IssueProperty }
export type ReservationIssues = {
  batch: { id: number; created_at: string } | null
  overlap: (IssueBase & { reservations: IssueReservation[]; overlap_start: string; overlap_end: string; nights: number })[]
  amounts: (IssueBase & { reservation: IssueReservation; tax_difference: number })[]
  inactive: (IssueBase & { reservation: IssueReservation })[]
  unknown: (IssueBase & { reservation: IssueReservation })[]
  counts: Record<ReservationIssueKind, { total: number; current: number; pending: number }>
}
export type NotificationSeverity = 'critical' | 'action' | 'info'
export type NotificationCounts = { unread: number; by_severity: Record<NotificationSeverity, number> }
export type AppNotification = {
  id: number; kind: string; label: string; severity: NotificationSeverity; audience: 'all' | 'admin' | 'user';
  title: string; body: string | null; link: string | null; status: 'open' | 'dismissed' | 'resolved';
  occurrences: number; created_at: string; last_seen_at: string; resolved_at: string | null; read: boolean; muted: boolean
}
export type NotificationPreference = { kind: string; label: string; severity: NotificationSeverity; audience: AppNotification['audience']; muted: boolean; can_mute: boolean }
export type Summary = { pending: number; delivery_unknown: number; bookings: number; last_import_at: string | null; last_import_rows: number; notifications?: NotificationCounts }
export type ImportIssue = { code: string; customer_id?: string; field?: string; locator?: string; property_id?: string; source_row?: number; source_batch_id?: number | null; locators?: string[] }
export type ImportChange = { key: string; kind: string; fields?: string[] }
export type ImportBatch = { id: number; dataset: string; filename: string; source: string; status: string; rows: number; error: string | null; created_at: string; actor_user_id: number | null; parser_version: string | null; warning_count: number; repair_count?: number; change_count: number }
export type ImportDetail = ImportBatch & { checksum: string; warnings: ImportIssue[]; repairs?: ImportIssue[]; changes: ImportChange[] }
export type ReservationCoverage = { first_arrival: string; last_departure: string; first_created: string | null; last_created: string | null; effective_rows?: number }
export type ImportPreview = { dataset: string; checksum: string; rows: number; effective_rows: number; carried_rows: number; duplicate_of: number | null; coverage: ReservationCoverage | null; warnings: ImportIssue[]; repairs?: ImportIssue[]; changes: ImportChange[] }
export type Property = { id: string; name: string; capacity: number; active: boolean; category: string; building: string | null; city: string | null; address: string | null; status_original: string; source_row: number; batch_id: number }
export type TariffSeason = { rate_plan: string; start_date: string; end_date: string; nightly_rate: string }
export type TariffGroup = { name: string; seasons: TariffSeason[] }
export type PlanningBar = { locator: string; property_id: string; status: string; status_original: string; start_date: string; end_date: string; created_on: string | null; nights: number; adults: number; children: number; infants: number; display_name: string; portal: string | null; total: string; net: string; tax: string; paid: string; pending: string }
export type PlanningData = { start: string; end: string; property_batch: { id: number; filename: string; created_at: string; rows: number } | null; reservation_batch: { id: number; filename: string; created_at: string; rows: number } | null; reservation_coverage: (ReservationCoverage & { effective_rows: number }) | null; reservations_in_range: number; properties: { id: string; name: string; capacity: number; building: string | null; active: boolean; category: string }[]; bars: PlanningBar[]; inquiries: PlanningBar[]; cancellations: PlanningBar[]; warnings: ImportIssue[] }
export type ReservationRecord = PlanningBar & { property_name: string; followup_status?: string | null; followup_kind?: 'pending' | 'dismissed' | 'other' | null; followup_checked_at?: string | null }
export type ReservationPropertyOption = { id: string; name: string }
export type ReservationsResponse = {
  items: ReservationRecord[]
  total: number
  offset: number
  limit: number
  has_snapshot: boolean
  properties: ReservationPropertyOption[]
}
export type AnalysisWindowMetrics = { nights: number; revenue: number; occupancy: number | null; adr: number | null; revpar: number | null }
export type AnalysisYear = AnalysisWindowMetrics & {
  year: number; arrivals: number; median_stay: number | null; median_lead_days: number | null
  cancellation_rate: number | null; long_stay_share: number | null; inquiries: number; bookings_created: number
}
export type AnalysisMonth = AnalysisWindowMetrics & { month: number; state: 'closed' | 'partial' | 'forward' }
export type AnalysisPaceWindow = { on_books: number; occupancy: number | null; final: number | null }
export type AnalysisSegmentRow = {
  key: string; units?: number; nights_change: number | null
  values: Record<string, { nights: number; adr: number | null; share: number | null; occupancy: number | null }>
}
export type ConversionGroup = 'converted' | 'pending' | 'lost' | 'other'
export type ConversionCounts = { total: number; by_status: Record<string, number>; groups: Record<ConversionGroup, { count: number; share: number | null }> }
export type AnalysisConversion = ConversionCounts & { year: number; partial: boolean; same_window: ConversionCounts }
export type AnalysisInsight = { severity: 'warning' | 'info' | 'positive'; title: string; detail: string }
export type ReservationAnalysis =
  | { has_data: false; missing: ('reservations' | 'properties')[] }
  | {
    has_data: true; as_of: string; units: number; years: number[]; window: { start: string; end: string }
    yearly: AnalysisYear[]; monthly: { year: number; months: AnalysisMonth[] }[]
    pace: { year: number; as_of: string; rest_of_year: AnalysisPaceWindow; next_year: AnalysisPaceWindow }[]
    segments: Record<'group' | 'channel' | 'stay' | 'guests' | 'lead', AnalysisSegmentRow[]>
    orphan_gaps: { gaps: number; nights: number }
    data_quality: {
      stale_inquiries: number; unpaid_past_stays: number; unpaid_past_amount: number
      confirmed_past_stays: number; over_capacity: number; zero_value_sold: number
    }
    insights: AnalysisInsight[]
    conversion: AnalysisConversion[]
  }
export type CustomerSummary = { avantio_id: string; display_name: string; email: string | null; phone: string | null; country: string | null; document_number: string | null; customer_class: string | null }
export type CustomersResponse = { items: CustomerSummary[]; total: number; offset: number; limit: number; has_data: boolean; last_import_at: string | null }
export type CustomerDetail = CustomerSummary & {
  first_name: string | null; last_name: string | null; second_last_name: string | null
  birth_date: string | null; sex: string | null; nationality: string | null
  street: string | null; street_number: string | null; door: string | null; postal_code: string | null
  city: string | null; province: string | null; region: string | null
  email_alt: string | null; phone_alt1: string | null; phone_alt2: string | null
  language: string | null; customer_type: string | null; bank_account_masked: string | null
  tax_code: string | null; accounting_account: string | null; notes: string | null
  registered_on: string | null; email_opt_in: boolean | null; stay_period: string | null
  source_row: number; created_at: string; updated_at: string
  source: { batch_id: number; filename: string | null; imported_at: string | null }
  reservations: ReservationRecord[]
}
export type RetentionMatch = 'exact' | 'ambiguous' | 'none'
export type RetentionGuest = {
  key: string; display_name: string; years: number[]; stays: number; nights: number; total: string
  last_stay_start: string; last_stay_end: string; last_locator: string; channel: string | null
  property_id: string | null; property_name: string | null; match: RetentionMatch; candidates: number
  records: number
  avantio_id: string | null; email: string | null; phone: string | null; language: string | null
  country: string | null; email_opt_in: boolean | null
  history: RetentionStay[]
  target_bookings: { locator: string; start_date: string; end_date: string; status: string }[]
  inquiries: RetentionInquiry[]
}
export type RetentionInquiry = {
  locator: string; start_date: string; end_date: string; created_on: string | null
  follow_status: string | null; follow_kind: 'dismissed' | 'pending' | 'other' | null; note: string | null
}
export type RetentionStay = {
  locator: string; start_date: string; end_date: string; nights: number; guests: number
  property_id: string; property_name: string | null; is_garage: boolean; status: string; channel: string
  portal: string | null; created_on: string | null; total: string
}
export type RetentionResponse = {
  items: RetentionGuest[]; total: number; offset: number; limit: number; has_snapshot: boolean
  target_year: number; base_years: number[]; channels: string[]
  summary: { guests: number; linked: number; with_email: number; opt_in: number; open_inquiries: number; dismissed_inquiries: number; lapsed_inquiries: number; owner_cancelled: number; household: number; season_records: number }
  years_available: { year: number; reservations: number }[]
  months: [number, number] | null
}
export type BookedForOthersReservation = {
  locator: string; status: string; created_on: string | null; start_date: string; end_date: string
  nights: number; portal: string | null; occupant: string; total: string
}
export type BookedForOthersConsultation = {
  id: number; conversation_id: number; received_at: string; status: string; reason: string | null; locator: string | null
}
export type BookedForOthersCustomer = {
  avantio_id: string; name: string; customer_class: string | null; count: number; total: string
  last_start: string; reservations: BookedForOthersReservation[]; consultations?: BookedForOthersConsultation[]
}
export type BookedForOthersResponse = {
  has_snapshot: boolean; snapshot_at: string | null; generated_at: string
  summary: {
    reservations: number; with_customer: number; for_others: number; for_others_direct: number
    for_others_intermediaries: number; customers_never_stay: number; single_reservation: number
    customers_also_stay: number; companies: number; consultations: number
  }
  never_stay: BookedForOthersCustomer[]; also_stay: BookedForOthersCustomer[]; companies: BookedForOthersCustomer[]
}
export type CampaignLanguage ='es' | 'en' | 'fr' | 'de' | 'nl' | 'nb'
export type CampaignContentFields = { subject: string; preheader: string; badge?: string; headline: string; body: string; line_1?: string; line_2?: string; line_3?: string; offer: string; cta_label: string }
export type CampaignContent = Partial<Record<CampaignLanguage, CampaignContentFields>>
export type CampaignOffer = { code: string; valid_until: string; cta_url: string }
export type CampaignWindow = { id?: string; start: string; end: string; source: 'manual' | 'suggested'; label?: string; free_units?: number; units?: number }
export type CampaignWindowKind = 'weeks' | 'escapes'
export type CampaignWindowSuggestion = {
  start: string; end: string; nights: number; kind: 'week' | 'holiday' | 'long_weekend'; label: string
  free_units: number; units: number; occupancy: number
  last_year_same_date: number; last_year_final: number; suggested: boolean; reasons: string[]
}
export type CampaignWindowSuggestions = {
  target_year: number; as_of: string; kind: CampaignWindowKind; period: { start: string; end: string }
  arrival_weekday: number; units: number; weeks: CampaignWindowSuggestion[]
}
export type CampaignTemplate = 'recovery' | 'escape' | 'escape_postcard'
export type CampaignFilters = {
  target_year: number; base_years: number[]; min_stays: number; channel: string | null
  contact: 'any' | 'email' | 'phone' | 'opt_in'; q: string; month_from: number | null; month_to: number | null
}
export type CampaignAudience = {
  candidates: number; included: number; excluded: number; fallback: number
  reasons: { reason: string; label: string; count: number }[]
  languages: { language: string; label: string; count: number; sent_as: string }[]
}
export type CampaignSummary = {
  id: number; name: string; status: string; template: CampaignTemplate; filters: CampaignFilters; languages: string[]
  offer: CampaignOffer; included: number; candidates: number; created_by: string | null
  created_at: string; updated_at: string
}
export type CampaignDetail = {
  id: number; name: string; status: string; template: CampaignTemplate; filters: CampaignFilters; content: CampaignContent
  offer: CampaignOffer; windows: CampaignWindow[]; created_by: string | null; created_at: string; updated_at: string
  audience_built_at: string | null; audience: CampaignAudience; sender: string; test_to: string
  brevo: CampaignBrevoStats
  apartments: { id: string; name: string; bedrooms: number | null }[]
  send: CampaignSendSummary
  languages: { code: CampaignLanguage; label: string }[]; fallback_language: CampaignLanguage
  variables: { name: string; label: string }[]; defaults: Record<CampaignLanguage, CampaignContentFields>
  templates: { code: CampaignTemplate; label: string; content: Record<CampaignLanguage, CampaignContentFields> }[]
}
export type CampaignOutcome =
  | 'spam' | 'unsubscribed' | 'hard_bounce' | 'blocked' | 'invalid' | 'click' | 'opened' | 'delivered'
  | 'soft_bounce' | 'deferred' | 'error'
export type CampaignBrevoStats = {
  counts: Record<CampaignOutcome, number>; last_event_at: string | null; tag: string
  test_events: Record<string, number>; tests: CampaignTestMessage[]; people: CampaignPersonResult[]
}
export type CampaignPersonResult = {
  id: number; name: string; email: string | null; language: string; sent_at: string | null
  events: string[]; links: string[]; opened_at: string | null; clicked_at: string | null
  reason: string | null; last_at: string | null; outcome: CampaignOutcome | null
  unsubscribed_at: string | null; unsubscribe_source: 'link' | 'mail_button' | 'brevo' | null
}
export type CampaignTestMessage = {
  email: string; first_at: string; last_at: string; events: CampaignOutcome[]; links: string[]; outcome: CampaignOutcome | null
}
export type CampaignSendStatus = 'sending' | 'sent' | 'failed' | 'skipped'
export type CampaignSendSummary = {
  enabled: boolean; sending_enabled: boolean; brevo_configured: boolean; per_minute: number
  pending: number; sending: number; sent: number; failed: number; skipped: number
  started_at: string | null; sent_at: string | null; error: string | null
  lots: CampaignLot[]; unscheduled: number
}
export type CampaignLotStatus = 'scheduled' | 'sending' | 'done' | 'cancelled' | 'stopped'
export type CampaignLot = {
  id: number; number: number; size: number; status: CampaignLotStatus; scheduled_at: string
  started_at: string | null; finished_at: string | null; error: string | null
  sent: number; processed: number; names: string[]
}
export type CampaignRecipient = {
  outcome: CampaignOutcome | null
  id: number; display_name: string; first_name: string | null; email: string | null
  language: string; language_raw: string | null; status: 'included' | 'excluded'
  exclusion_reason: string | null; exclusion_label: string | null; avantio_id: string | null
  years: number[]; stays: number; nights: number; total: string; last_stay_start: string
  last_stay_end: string; property_name: string | null; channel: string | null; country: string | null
  language_known: boolean; months?: number[]; last_property_name?: string | null
  send_status: CampaignSendStatus | null; sent_at: string | null; send_error: string | null
}
export type CampaignPreview = {
  language: CampaignLanguage; requested_language: string; sample: boolean; from: string; to: string | null
  subject: string; preheader: string; html: string; text: string; unsubscribe_url: string; warnings: string[]
  windows: { id: string; start: string; end: string; own_free: boolean; month_match: boolean }[]
}
