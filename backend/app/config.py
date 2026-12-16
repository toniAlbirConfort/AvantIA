from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Desarrollo: se mantiene bloqueado en código, sin variable de entorno para desactivarlo.
READ_ONLY_MODE = True


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://avantia:avantia@db:5432/avantia"
    app_secret: str = ""
    cors_origin: str = "http://localhost:15173"
    public_base_url: str = "http://localhost:15173"
    # Public address of the campaign images and unsubscribe links, reachable by guests
    # (the VPS proxy). Empty: PUBLIC_BASE_URL, which may only work inside the office.
    campaign_public_url: str = ""
    availability_max_age_hours: int = 6
    availability_source: str = "csv"
    overdue_minutes: int = 15
    notification_imap_stale_minutes: int = 30
    notification_retention_days: int = 90
    # Email to the team when a critical notice stays open: off, shadow (only audited) or send.
    notification_email_mode: str = "off"
    # Comma-separated internal addresses (only INTERNAL_SENDER_DOMAINS are accepted).
    notification_email_to: str = ""
    notification_email_after_minutes: int = 120
    worker_poll_seconds: int = 5
    csv_watch_dir: str = "/data/imports"
    csv_column_map: str = ""
    ollama_url: str = ""
    ollama_model: str = ""
    ollama_timeout_seconds: int = 45
    gowa_url: str = "http://gowa:3000"
    gowa_basic_auth: str = ""
    gowa_webhook_secret: str = ""
    gowa_device_id: str = "avantia"
    gowa_internal_chat_id: str = ""
    github_deploy_webhook_secret: str = ""
    # Token Brevo sends with each campaign event (Authorization: Bearer). Empty: disabled.
    brevo_webhook_token: str = ""
    # Campaign emails leave AvantIA through Brevo's transactional API (app.brevo_mail):
    # Brevo only delivers and measures them. The key is only needed to send.
    brevo_api_key: str = ""
    brevo_api_url: str = "https://api.brevo.com/v3/smtp/email"
    brevo_timeout_seconds: float = 20
    # Sending a campaign to customers stays off until this is true; test sends to internal
    # addresses work without it.
    campaign_sending_enabled: bool = False
    # Emails per minute while a campaign is sent (the worker sends them in batches).
    campaign_send_per_minute: int = 60
    # Sender of the campaigns; empty: SMTP_FROM / SMTP_FROM_NAME. Replies go to
    # CAMPAIGN_REPLY_TO, or to the sender.
    campaign_from: str = ""
    campaign_from_name: str = ""
    campaign_reply_to: str = ""
    deploy_signal_path: str = "/run/avantia-deploy/request.json"
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_mailbox: str = "INBOX"
    imap_poll_seconds: int = 120
    imap_initial_backfill: int = 0
    mail_message_url_template: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    # Name the customer sees next to SMTP_FROM, e.g. "Albir Confort Holidays".
    smtp_from_name: str = ""
    smtp_starttls: bool = True
    booking_sender_domains: str = "booking.com"
    # Remitentes de la propia empresa: si escriben con datos de un cliente, son leads reenviados.
    internal_sender_domains: str = "albirconfort.es,albirconfort.com,albirconfort-holidays.com"
    # Address the campaign editor proposes for test sends (internal domains only).
    campaign_test_to: str = "toni@albirconfort.es"
    # Exact addresses outside those domains that may also get campaign tests (comma-separated),
    # such as a team member's personal mailbox. Never a whole domain.
    campaign_test_addresses: str = ""
    internal_phone_numbers: str = ""
    # Acuse automático a consultas nuevas fuera de horario: off, shadow (solo registra) o send.
    auto_reply_mode: str = "off"
    auto_reply_timezone: str = "Europe/Madrid"
    auto_reply_night_start: str = "20:00"
    auto_reply_night_end: str = "08:00"
    auto_reply_max_age_minutes: int = Field(default=60, ge=1, le=1440)
    auto_reply_signature: str = ""
    # Company banner (app/assets/auto_reply_banner.png) below the text, linking to this URL.
    auto_reply_banner: bool = True
    auto_reply_banner_url: str = "https://albirconfort-holidays.com/"
    # IMAP folder that keeps a copy of each acknowledgement sent (e.g. "Elementos enviados").
    auto_reply_sent_folder: str = ""
    # Booking platforms and channel managers: their mail is never a customer writing in person,
    # even when the classifier sees dates and guests in it. Subdomains are included.
    auto_reply_blocked_domains: str = (
        "airbnb.com,airbnb.es,airbnbmail.com,avantio.com,booking.com,expedia.com,vrbo.com,"
        "homeaway.com,holidu.com,hometogo.com,tripadvisor.com,muchosol.com,rentalia.com,"
        "e-domizil.de,interhome.com,novasol.com,belvilla.com,traum-ferienwohnungen.de"
    )
    # Second question to the model, only for the messages that pass every other filter: is it
    # a person asking for themselves, without asking for payments or to open links? If the
    # model fails or doubts, nothing is sent.
    auto_reply_human_check: bool = True
    admin_username: str = ""
    admin_password: str = ""
    avantio_export_url: str = ""
    avantio_username: str = ""
    avantio_password: str = ""
    avantio_sync_interval_hours: int = Field(default=6, ge=1, le=168)
    avantio_storage_state_path: str = "/run/avantio-auth/storage-state.json"
    avantio_import_dir: str = "/run/avantio-import"
    # Aviso de consulta por email sin registrar en Avantio: off o shadow (solo registra).
    registration_alert_mode: str = "off"
    # Horas de oficina que se dejan al equipo para registrar la consulta antes de avisar.
    registration_alert_delay_minutes: int = Field(default=60, ge=1, le=10080)
    # Antigüedad máxima de los correos que se revisan en cada comprobación.
    registration_alert_lookback_days: int = Field(default=14, ge=1, le=90)


@lru_cache
def get_settings() -> Settings:
    return Settings()
