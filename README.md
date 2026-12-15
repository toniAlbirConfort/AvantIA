# AvantIA

Centro de atención supervisada para consultas de huéspedes. Reúne WhatsApp individual mediante GOWA, correo corporativo mediante IMAP y avisos de prerreserva de Booking. Analiza consultas con Ollama, consulta una instantánea CSV de disponibilidad y prepara borradores. **Nunca envía mensajes al cliente sin aprobación de un operador.**

## Servicios

| Servicio | Función |
| --- | --- |
| `frontend` | Panel React/TypeScript. En producción, Caddy sirve el panel y HTTPS. |
| `api` | FastAPI, autenticación, webhooks, bandeja y aprobación. |
| `worker` | IMAP, análisis, importación de carpeta, alertas y envíos aprobados. |
| `db` | PostgreSQL para conversaciones, cola, disponibilidad y auditoría. |
| `gowa` | Sesión WhatsApp **propia de AvantIA** en un volumen persistente. |
| `migrate`, `bootstrap` | Migraciones y creación inicial del administrador. |

Ollama no se levanta en este Compose. El worker llama a su API `/api/chat` y usa `dania:16k` por defecto; la API recibe la misma configuración para mostrar el estado de la integración.

## Arranque local

1. Copiar `.env.example` a `.env` y cambiar contraseñas, `APP_SECRET` y secreto de webhook. El archivo `.env` está excluido de Git.
2. Ejecutar `docker compose -f compose.yaml config` y `docker compose -f compose.yaml up --build -d`.
3. Abrir `http://localhost:15173` y entrar con `ADMIN_USERNAME` y `ADMIN_PASSWORD`.
4. Comprobar `http://localhost:18100/health` y `docker compose ps`.

El primer sondeo IMAP fija la posición actual del buzón y no importa correo histórico (`IMAP_INITIAL_BACKFILL=0`). Para una prueba controlada con mensajes anteriores, establecer un número positivo de mensajes **antes del primer arranque**. Las respuestas se mantienen en espera hasta que se configuren y prueben SMTP y GOWA.

### Ollama en desarrollo local

El worker local accede al Ollama de producción por un túnel SSH, sin publicar el puerto 11434 en la LAN. En una segunda ventana de PowerShell, desde la raíz del proyecto, ejecutar y mantener abierto:

```powershell
.\scripts\open-local-ollama-tunnel.ps1 -SshTarget informatica2@192.168.0.158
```

El túnel conecta `127.0.0.1:11435` del equipo local con `127.0.0.1:11434` del servidor. Docker Desktop expone el extremo local al contenedor mediante `host.docker.internal`; Compose usa esa URL y el modelo `dania:16k` por defecto. Si se cambia `.env`, recrear `api` y `worker` con `docker compose up -d --force-recreate api worker`.

## Producción

Configurar `APP_DOMAIN`, `PUBLIC_BASE_URL=https://<dominio>` y DNS hacia el VPS. Ejecutar `docker compose -f compose.yaml -f compose.prod.yaml up --build -d`. Caddy gestiona los certificados HTTPS. PostgreSQL no publica puertos. GOWA solo publica su interfaz en `127.0.0.1:3002`. Para vincular el teléfono de atención, abrir **Integraciones → WhatsApp → Conectar con QR** en AvantIA y escanearlo desde **Dispositivos vinculados** en WhatsApp. `GOWA_DEVICE_ID` es opcional y por defecto usa `avantia`; si ya está definido en el servidor, se conserva. La sesión persiste en el volumen `gowa_session`: no eliminarlo.

La tarjeta de WhatsApp, solo para administradores, muestra el número de la sesión GOWA. **Borrar datos y desvincular** elimina el dispositivo de GOWA (incluidos su sesión e historial de chats) y borra de AvantIA las conversaciones WhatsApp, mensajes, borradores, análisis, tareas, auditoría de chat y trabajos derivados. Exige escribir el número de la sesión activa; al terminar, se debe volver a vincular con QR. Se conserva únicamente una auditoría administrativa con el autor y los recuentos, sin el número ni el contenido. La acción no afecta al correo ni elimina el volumen Docker o archivos de copia de seguridad.

### Despliegue automático al fusionar un PR

La tarea de Windows `AvantIA Production Auto Deploy` conserva el checkout, actualiza `origin/main` con fast-forward y reconstruye los contenedores mediante Docker Compose. Además del sondeo de respaldo cada cinco minutos, la API recibe el evento de GitHub y despierta la tarea al fusionarse un pull request en `main`. La tarea debe estar instalada en la sesión interactiva que mantiene Docker Desktop abierto.

Después de incorporar por primera vez este cambio en producción:

1. En el `.env` del servidor, define `GITHUB_DEPLOY_WEBHOOK_SECRET` con un secreto aleatorio fuerte. No lo guardes en Git ni lo compartas por chat.
2. Reinicia la tarea para que lea la nueva versión de `scripts/deploy-prod-watch.ps1` con `Stop-ScheduledTask -TaskName 'AvantIA Production Auto Deploy'` y `Start-ScheduledTask -TaskName 'AvantIA Production Auto Deploy'`.
3. Recrea la API para cargar el secreto: `docker compose -f compose.yaml -f compose.prod.yaml up -d --force-recreate api`.
4. En GitHub, abre **Settings → Webhooks → Add webhook** para `toniAlbirConfort/AvantIA`. Usa `https://<APP_DOMAIN>/webhooks/github/deploy`, `application/json`, el mismo secreto y selecciona el evento **Pull requests**. Mantén activada la verificación TLS.

La API acepta únicamente entregas firmadas de este repositorio para un PR cerrado y fusionado cuya base sea `main`. El vigilante comprueba el checkout limpio y el avance fast-forward antes de ejecutar `docker compose -f compose.yaml -f compose.prod.yaml up --build -d`. Si el webhook no llega, el sondeo periódico sigue detectando `origin/main`.

En producción, Compose configura el worker y la API para usar `http://host.docker.internal:11434` con el modelo `dania:16k`, accesible desde el contenedor worker del servidor. Se puede sobrescribir con `OLLAMA_URL` y `OLLAMA_MODEL` en el `.env` del servidor. `GOWA_INTERNAL_CHAT_ID` indica el grupo o chat interno de avisos. Si está vacío, las tareas siguen visibles en el panel, pero no hay aviso WhatsApp. `MAIL_MESSAGE_URL_TEMPLATE` es opcional: puede contener `{message_id}` para abrir el correo en el webmail corporativo. El ID original siempre queda registrado.

**Autorespuesta fuera de horario.** `AUTO_REPLY_MODE` (`off`, `shadow` o `send`; por defecto `off`) controla el acuse automático a consultas nuevas recibidas de noche (`AUTO_REPLY_NIGHT_START`–`AUTO_REPLY_NIGHT_END`, zona `AUTO_REPLY_TIMEZONE`) o en fin de semana. Solo se considera el primer email de un hilo nuevo clasificado como `demand` con confianza alta, de un remitente externo y directo, sin cabeceras de hilo, asunto `RE:`/`RV:` ni historial citado, y como máximo uno por dirección cada 24 h. En `shadow` se registra lo que se habría enviado (visible en la conversación y en `GET /api/auto-replies?mode=shadow`) sin enviar nada; en `send` es el único envío permitido mientras el modo de solo lectura bloquea el resto, y sale marcado con `Auto-Submitted: auto-replied`. `AUTO_REPLY_SIGNATURE` añade una firma de texto opcional; el email sale en HTML con la banda de empresa `backend/app/assets/auto_reply_banner.png` enlazada a `AUTO_REPLY_BANNER_URL` (`AUTO_REPLY_BANNER=false` la quita) y con el nombre de remitente `SMTP_FROM_NAME`. Si `AUTO_REPLY_SENT_FOLDER` indica una carpeta IMAP (p. ej. `Elementos enviados`), se guarda allí una copia de cada autorespuesta enviada: es la única escritura de AvantIA en el buzón. Para ver qué se habría contestado con el histórico del inbox, sin escribir ni enviar nada: `docker compose -f compose.yaml -f compose.prod.yaml exec api python -m app.auto_reply 90` (últimos 90 días; añade `--any-hour` para ignorar el horario y validar solo los filtros de contenido, útil con emails importados en bloque cuya hora de llegada no es real) o, como administrador, `GET /api/auto-replies/simulation?days=90`. Tras cambiar el modo, recrea `worker`. Un administrador puede pausarla al instante desde Integraciones (botón «Desactivar ahora», con confirmación; `POST /api/auto-reply/pause`), sin tocar el `.env`: la pausa se guarda en la base de datos, afecta también a los correos ya en cola y se deshace con «Reactivar», que vuelve al modo del `.env`.

**Datos de pago en mensajes.** Al recibir un correo o un WhatsApp, AvantIA enmascara antes de guardarlo los números de tarjeta (validación Luhn, o cuatro grupos de cuatro cifras aunque tengan una errata), la caducidad que los acompaña, los códigos CVV/CVC y los IBAN con dígito de control válido. Se guardan como `[tarjeta ••••1234]`, `[caducidad]`, `CVV [oculto]` o `[IBAN ••••1332]`. El original sigue intacto en el buzón para quien necesite el número completo; en la bandeja y en el modelo de clasificación solo se ve la versión enmascarada. Para limpiar los mensajes guardados antes de este cambio, haz primero una copia de la base de datos y ejecuta `docker compose -f compose.yaml -f compose.prod.yaml exec api python -m app.redact_stored`: solo informa de cuántos mensajes cambiarían. Repite con `--apply` para aplicarlo; queda registrado en la auditoría con los identificadores afectados.

**Aviso de consulta sin registrar en Avantio.** `REGISTRATION_ALERT_MODE` (`off` o `shadow`; por defecto `off`) comprueba que cada consulta nueva por email acaba registrada en Avantio. Tras cada importación válida del listado de reservas (sincronización automática, importación desde Chrome o subida manual, también cuando el CSV no ha cambiado) se encola un trabajo `registration_check` que revisa los primeros correos de cada conversación de los últimos `REGISTRATION_ALERT_LOOKBACK_DAYS` días. Se descartan plataformas, remitentes internos (salvo leads reenviados por compañeros o el formulario web), mensajes clasificados como no-demanda o atención al huésped, respuestas `RE:`, invitaciones y textos sin vocabulario de alojamiento ni fechas, seguimientos del mismo cliente en 45 días y huéspedes con reserva en curso. La consulta cuenta como registrada si hay una reserva **en cualquier estado** creada entre 2 días antes y 14 después del correo cuyo apellido coincide (mayúsculas, segundos nombres, ø/oe, apellido delante, apellido en la dirección o la firma, y apellidos aprendidos de los localizadores citados en correos anteriores de esa dirección), o si el cliente responde a la oferta de Avantio («Petición información apartamento…»). Si pasados `REGISTRATION_ALERT_DELAY_MINUTES` minutos de horario de oficina (el complemento de la noche de la autorespuesta, de lunes a viernes) no hay reserva, la comprobación pasa a `alerted` y queda en la auditoría (`registration.alert`); si la reserva aparece después, se cierra sola como `registrada_tras_aviso`. Cada ejecución vuelve a pasar las comprobaciones abiertas por las reglas vigentes: si ahora se descartarían (por ejemplo, un intento de fraude o un proveedor detectados por una regla posterior), se cierran solas con ese motivo y quedan en la auditoría (`registration.reevaluated`). En `shadow` no se notifica a nadie. El retraso real depende de la frecuencia de sincronización (`AVANTIO_SYNC_INTERVAL_HOURS`). Si la última sincronización correcta tiene más de dos intervalos, se registra una vez `registration.sync_stale`. Revisión: `GET /api/registration-checks?status=alerted`. Simulación sin escribir nada: `docker compose -f compose.yaml -f compose.prod.yaml exec api python -m app.registration 30` o, como administrador, `GET /api/registration-checks/simulation?days=30`. Tras cambiar el modo, recrea `worker`.

**Conversaciones respondidas desde el buzón.** El equipo suele contestar desde Outlook, así que esas conversaciones se quedaban en «Pendiente». Cada 10 minutos el worker revisa hasta 150 consultas por email pendientes de los últimos 30 días, continuando donde lo dejó la pasada anterior (no las prerreservas ni las de compañeros o plataformas, que no gastan cupo), y busca en Enviados, en solo lectura, un correo del mismo hilo enviado después del último mensaje del cliente. Si lo encuentra, la conversación pasa a **«Respondida en el buzón»** (`answered`), deja de contar como pendiente de responder y la auditoría guarda la fecha, el asunto y el remitente (`conversation.answered_outside`). En la conversación se ve esa respuesta y el botón «Volver a pendiente»; esa misma respuesta no la vuelve a marcar, solo una posterior. Si el cliente escribe de nuevo, vuelve a «Pendiente», y se puede seguir respondiendo desde AvantIA.

**Avisos automáticos archivados.** En el mismo ciclo se archivan las conversaciones pendientes cuyos mensajes vienen todos de una plataforma o de un remitente automático (Hotelbeds, Expedia, Avantio, boletines, `noreply`…; nunca compañeros) y que el clasificador marcó como no demanda con confianza alta, o que una persona corrigió a no demanda. Pasan a **«Archivada: aviso automático»** (`filed`), dejan de contar como pendientes de responder y quedan en la auditoría (`conversation.filed_notice`). Se quedan en Pendiente los que aún no están clasificados, los dudosos y los que pueden pedir acción aunque no sean demanda: el asunto habla de un mensaje, una reserva o un cambio, un check-in, un error o una queja, o es una respuesta (`RE:`, `RV:`…). Si una archivada pasa a cumplir esa condición con las reglas vigentes, vuelve sola a Pendiente (`conversation.notice_reopened`). En la conversación se explica el motivo y el botón «Volver a pendiente» la reabre; ese mismo mensaje no la vuelve a archivar. Un mensaje nuevo la devuelve a Pendiente.

**Doble comprobación en Enviados.** Cada 10 minutos el worker busca en la carpeta de enviados del buzón (solo lectura, sin marcar nada) el último correo del equipo a cada cliente con una comprobación abierta. Cuenta la respuesta del mismo hilo aunque la consulta se guardara tarde y, fuera del hilo, solo los correos enviados después de la consulta. En la comprobación quedan la fecha, el asunto, el remitente y si es del mismo hilo; el texto no se guarda y se lee en el momento al abrirlo (`GET /api/registration-checks/{id}/staff-reply`). El aviso se divide en dos: «sin responder ni registrar» si nadie le ha escrito y «sin registrar» si el equipo respondió. Después, el modelo de Ollama lee la respuesta y sugiere qué pasó: sin disponibilidad u oferta enviada (hay que registrarla igualmente), huésped con reserva, proveedor o no es una consulta (preselecciona ese motivo en «No procede»). La sugerencia nunca cierra ni descarta la comprobación: siempre la confirma una persona. Si el modelo falla, se reintenta a las 6 horas.

Los correos guardados antes de que existiera la fecha del remitente (la carga inicial del 12 de noviembre de 2026) contaban el plazo desde el día de la carga. `python -m app.backfill_email_dates` lee del buzón, por Message-ID y en solo lectura, la cabecera `Date` de esos correos y muestra cuántos cambiarían; con `--apply` la guarda y mueve la fecha de recepción y el plazo de sus comprobaciones a la fecha real (queda en la auditoría como `messages.email_date_backfilled`).

En la bandeja, el filtro **Avantio** muestra las consultas sin registrar, pendientes o registradas, y cada hilo con aviso lleva la etiqueta «Sin registrar en Avantio». En la conversación, el bloque «Registro en Avantio» explica el estado y permite al operador **vincular** la reserva que la registra (basta el número del localizador; se valida contra la última importación) o marcarla como **no procede** con un motivo (no es consulta, huésped existente, proveedor, registrada con otro nombre u otro con nota). Lo que decide el operador no lo cambia ninguna comprobación automática posterior y queda en la auditoría (`registration.linked`, `registration.dismissed`). La tarjeta de Integraciones resume los últimos 7 días (registradas, sin registrar, registradas tras el aviso, vinculadas a mano y descartadas) y abre la bandeja con los avisos abiertos; esas cifras son la medición del modo sombra.

El desplegador debe permitir tráfico entrante 80/443 y restringir el acceso SSH y al túnel GOWA. Crear usuarios individuales desde la sección Usuarios. Los tokens de sesión duran ocho horas.

## CSV de disponibilidad

Cada fila describe un intervalo **[entrada, salida)**. Seis campos son obligatorios: `property_id`, `property_name`, `capacity`, `start_date`, `end_date`, `status`. Fechas ISO (`YYYY-MM-DD`) o `DD/MM/YYYY`; estado `available`/`occupied` o equivalentes admitidos por el importador. El panel permite mapear cabeceras diferentes; la carpeta automática usa `CSV_COLUMN_MAP` como JSON, por ejemplo `{"property_id":"Codigo","start_date":"Desde"}`.

Para declarar una vivienda disponible, el CSV debe cubrir **todo** el intervalo solicitado con filas `available` y no contener un bloqueo `occupied` que se solape. Una fila de ocupación siempre prevalece. La instantánea es completa: cada CSV válido sustituye al anterior como fuente de consulta. Un CSV inválido se registra y conserva la última versión válida. Pasadas seis horas de la última carga válida, AvantIA deja la disponibilidad para comprobación humana. Hay un ejemplo en [samples/availability.csv](samples/availability.csv).

Se puede subir desde Importaciones o copiar a `/data/imports` del volumen `csv_inbox`. El worker renombra los archivos procesados a `.imported` o `.invalid`; deja el resultado y los errores en el panel.

## Catálogo, reservas y planning

La sección Importaciones también acepta las exportaciones «Listado de propiedades» y «Listado de reservas». Un administrador selecciona el archivo, revisa la vista previa y confirma su activación. Propiedades se carga manualmente; reservas también se pueden sincronizar automáticamente desde Avantio. El vigilante de carpeta sigue reservado al CSV de disponibilidad. Propiedades es una instantánea completa. Reservas se consolidan por `Localizador`: cada archivo añade o actualiza sus filas y conserva las reservas ausentes de cargas anteriores. Un archivo inválido conserva la última versión válida; repetir el archivo vigente no crea otra versión. Conviene cargar primero los años antiguos y después los recientes; si un mismo localizador difiere, la última carga confirmada prevalece.

## Exportación automática de reservas desde Avantio

Avantio entrega el CSV desde un Chrome con sesión interactiva en Windows. Una tarea programada de la cuenta que mantiene Docker Desktop conecta Playwright al perfil Chrome dedicado mediante CDP local, sigue **☰ → Reservas → Listado de reservas → Más acciones → Descargar CSV** y abre de nuevo `AVANTIO_EXPORT_URL` para conservar el filtro de reservas creadas durante los últimos 14 días. El CSV pasa temporalmente por una carpeta compartida con el worker, que lo valida con el importador existente y lo elimina al terminar. La consolidación por localizador conserva las reservas ausentes de esta exportación parcial.

Configura el enlace directamente en `C:\PROYECTOS ANTIGRAVITY\AvantIA\.env` del servidor; no lo incluyas en Git:

```dotenv
AVANTIO_EXPORT_URL=
AVANTIO_SYNC_INTERVAL_HOURS=6
```

Para activar la tarea, inicia sesión en el servidor con la cuenta que ejecuta Docker Desktop y ejecuta una vez desde PowerShell:

```powershell
Set-Location "C:\PROYECTOS ANTIGRAVITY\AvantIA"
.\scripts\install-avantio-sync-task.ps1
```

El instalador crea un entorno Python local con Playwright `1.64.1`, configura la carpeta temporal `AVANTIO_IMPORT_DIR`, limita sus permisos a la cuenta, SYSTEM y administradores, compila y recrea API y worker, y registra `AvantIA Avantio Reservation Sync` al inicio de sesión interactivo. La tarea abre Chrome con el perfil `%LOCALAPPDATA%\AvantIA\AvantioChromeProfile` y ejecuta una primera exportación. Inicia sesión manualmente en ese Chrome y déjalo abierto; no hacen falta usuario ni contraseña de Avantio en `.env`. Si el primer intento ocurrió antes de iniciar sesión, vuelve a lanzar la tarea:

```powershell
Stop-ScheduledTask -TaskName 'AvantIA Avantio Reservation Sync'
Start-ScheduledTask -TaskName 'AvantIA Avantio Reservation Sync'
```

La sincronización se repite cada `AVANTIO_SYNC_INTERVAL_HOURS` horas (seis por defecto); el proceso vuelve a leer el valor del `.env` cada 30 segundos y publica el intervalo activo en Integraciones, así que cambiarlo no requiere reinstalar la tarea. Si falla Avantio, Chrome o la validación, el estado aparece en **Integraciones** y se reintenta en 15 minutos. La última instantánea válida se conserva. El historial identifica los lotes como `avantio_chrome`. El registro local, sin URL ni contenido del CSV, está en `%LOCALAPPDATA%\AvantIA\avantio-sync.log`.

**Estado de seguimiento de las peticiones de información.** El CSV no trae el «Estado seguimiento» de Avantio («Para revisar (acción pendiente)», «Desestimado - sin seguimiento»…). Tras cada sincronización correcta, el mismo Chrome dedicado lo lee de la ficha de cada petición (`app.avantio_followup_fetch`) y el worker lo guarda en `reservation_followups` (`app.followups`). Solo hace peticiones GET a fichas construidas con el número de registro (la primera parte del localizador): no navega, no pulsa nada y no cambia nada en Avantio. Sin el parámetro `avs` de Avantio, la ficha responde con una redirección a Inicio que ya incluye la página completa, así que el lector lee esa respuesta y nunca sigue la redirección. Cada pasada lee hacia delante (`AVANTIO_FOLLOWUP_LIMIT`, 150 por defecto): peticiones nuevas de los últimos 30 días o para fechas futuras, las abiertas otra vez cada día y las desestimadas cada semana. Entre la 1:00 y las 6:00 completa además el histórico de la más reciente a la más antigua (`AVANTIO_FOLLOWUP_BACKFILL_LIMIT`, 300 por defecto). Entre ficha y ficha espera unos 4,5 segundos. Con `0` se desactiva cada lectura. Se detiene ante un bloqueo, la pantalla de acceso o tres fichas seguidas sin el estado, y una ficha que falla tres veces descansa una semana. El resultado queda en el mismo registro (`Seguimiento (forward|backfill): …`). Tras actualizar `scripts/run-avantio-sync-task.ps1` en el servidor, reinicia una vez la tarea de sincronización para que cargue el script nuevo.

En **Clientes a recuperar**, quien pidió información para el año objetivo (llegada ese año) o pidió ese año para fechas posteriores ya habló con nosotros: sale de la lista y de sus campañas, sea cual sea el estado de la petición. El resumen indica cuántos se ocultan y por qué (en curso, desestimadas o con las fechas ya pasadas). La petición solo cuenta para el año de llegada: una estancia del 23 de diciembre de 2026 al 2 de enero de 2027 oculta al huésped en 2026, pero no en 2027. Con un rango de meses, las peticiones para otros meses del año objetivo no lo ocultan: aparecen junto al huésped con su estado y la nota de «Mis comentarios», igual que las reservas. Para el motivo, una petición aún no leída cuenta como desestimada si la nota lo dice («DESESTIMADA», «Desestimado por precio»…).

### Inicio de sesión automático

Si la sesión de Avantio caduca, el exportador puede volver a iniciarla en el mismo Chrome dedicado, el que Avantio ya acepta. Para activarlo, en la sesión interactiva de la cuenta que ejecuta la tarea:

```powershell
Set-Location "C:\PROYECTOS ANTIGRAVITY\AvantIA"
.\scripts\set-avantio-credential.ps1
```

El script pide el usuario y `cmdkey` pide la contraseña sin mostrarla. La credencial se guarda como `AvantIA/Avantio` en el Administrador de credenciales de Windows de esa cuenta; nunca en `.env`, Git, Docker ni el registro. Conviene que sea un usuario de Avantio propio de la integración, para distinguir sus accesos. `-Remove` la borra y desactiva el inicio automático.

Al encontrar el formulario de acceso, el exportador rellena usuario y contraseña, envía el formulario y comprueba que, al recargar, el formulario ya no aparece. El registro anota «Sesión de Avantio renovada automáticamente». Tras la descarga, activa «Mantener sesión iniciada» con la misma petición que envía ese interruptor del menú de usuario de Avantio: sin esa opción, Avantio cierra la sesión en menos de dos horas y cada sincronización tendría que volver a entrar. El registro anota si quedó activado o por qué no; un fallo ahí no detiene la importación. Si el intento falla, **se vuelve a intentar solo**, sin esperar a nadie: antes de enviar se crea `%LOCALAPPDATA%\AvantIA\avantio-autologin.txt` con el motivo y el número de intentos seguidos, y si Avantio rechaza la contraseña, pide un código de verificación o el intento se interrumpe, el siguiente espera 1 h, luego 2 h, 4 h y después cada 6 h. Así una contraseña errónea nunca se envía cada 15 minutos y un fallo pasajero no para la sincronización durante días. La espera se reinicia cuando una exportación termina bien o se vuelve a guardar la credencial. El código de verificación solo cuenta si se ve en pantalla (en un dispositivo conocido, el módulo de verificación de Avantio está en la página pero oculto) y nunca se intenta obtener. Mientras tanto, el aviso «Falló la descarga de reservas de Avantio» explica el motivo y cuándo será el próximo intento.

Para detener la automatización, ejecuta `Unregister-ScheduledTask -TaskName 'AvantIA Avantio Reservation Sync'`. Chrome y el perfil están ligados a la sesión interactiva de esa cuenta; si se cierra sesión en Windows, la sincronización se reanudará al volver a iniciar sesión.

El catálogo une `Código` con `id alojamiento`; las reservas usan `Localizador` como clave. La base de datos conserva campos operativos mínimos, hashes, lote y fila del CSV que aportó cada registro, incidencias y cambios entre versiones consolidadas. No guarda los CSV originales, contactos, documentos, fechas de nacimiento, nombres de propietarios ni comentarios libres. El planning integra automáticamente las exportaciones válidas por localizador y muestra estancias bloqueantes, peticiones y cancelaciones únicamente para apartamentos y villas activos. Al abrir una reserva se muestra su información operativa en un panel lateral; la trazabilidad de lote y fila permanece en base de datos y no se presenta en la interfaz. Las reservas confirmadas, pagadas, prerreservas, «No Disponible» y «De Propietario» bloquean `[entrada, salida)`. La ausencia de un localizador en una exportación parcial no se interpreta como cancelación: solo un estado explícito puede liberarlo. Los lotes y sus diferencias siguen disponibles en el historial de auditoría.

La consulta automática solo declara disponibilidad cuando el CSV de disponibilidad vigente cubre todo el periodo, no hay bloqueo en reservas y existe catálogo válido. La instantánea de reservas y la de disponibilidad deben cumplir `AVAILABILITY_MAX_AGE_HOURS` (seis horas por defecto); si falta o caduca alguna, se exige comprobación manual. Los bloqueos del CSV de disponibilidad también se respetan. Esta función no activa envíos: `READ_ONLY_MODE` permanece habilitado.

API de lectura: `GET /api/properties`, `GET /api/tariffs`, `GET /api/planning?start=YYYY-MM-DD&end=YYYY-MM-DD`, `GET /api/imports` y `GET /api/imports/{id}`. Tarifas devuelve los grupos y temporadas SA; el inicio y la última noche del intervalo están incluidos. Estos precios son informativos y no se incorporan a las respuestas. En planning, `start` es inclusivo, `end` exclusivo y el máximo son 92 días. La consulta normal integra todos los lotes válidos; `property_batch_id` y `reservation_batch_id` quedan disponibles para auditorías históricas por API. Importación de administrador: `POST /api/source-imports/{properties|reservations}/preview` con `file`, seguido de `POST /api/source-imports/{properties|reservations}` con `file` y `expected_checksum`.

## Laboratorio de tarifas

**Laboratorio de tarifas** deduce a qué grupo SA pertenece cada alojamiento, mantiene el calendario oficial de festivos, consulta la cobertura histórica y guarda estudios como borradores descargables. Su ámbito es único: España, Comunitat Valenciana, Alicante, l'Alfàs del Pi (Albir), definido en `backend/app/business_scope.py`; no se introducen ubicaciones por alojamiento.

**Vinculación con grupos SA.** No se asigna a mano. Los alojamientos activos con la misma categoría, edificio y capacidad forman una cohorte y comparten grupo. Cada cohorte toma el grupo cuyas tarifas SA (las de la vista Tarifas) se ajustan mejor al precio por noche de sus reservas confirmadas y pagadas, medido como desviación mediana con un mínimo de tres estancias. Si varios grupos quedan a menos de 5 puntos del mejor, decide la palabra distintiva que compartan el grupo y el edificio o el nombre del alojamiento (por ejemplo «Avenida» o «Estrella»). Sin reservas comparables solo se vincula si hay un único grupo SA o un único nombre coincidente. La vista la muestra al final, en un desplegable cerrado por defecto, con el grupo, la confianza (alta, media o baja) y el motivo; los alojamientos sin grupo deducible quedan fuera del estudio y se señalan.

**Festivos oficiales.** Se consultan al final de la vista, en un desplegable cerrado por defecto. El `worker` los sincroniza una vez al día, y un administrador puede pedirlo con «Sincronizar ahora». Los nacionales y los de la Comunitat Valenciana salen de la resolución anual de la Dirección General de Trabajo en el BOE, localizada mediante la API de datos abiertos del BOE (sumarios diarios) y leída de la columna «Comunitat Valenciana» de su anexo. Los locales salen del calendario oficial del Ayuntamiento de l'Alfàs del Pi para el año en curso y de la resolución anual de fiestas locales del DOGV para los demás años. El DOGV no ofrece búsqueda pública, así que cada resolución se registra en `DOGV_LOCAL_RESOLUTIONS` de `backend/app/holiday_sync.py` y se lee automáticamente. Se sincronizan los cuatro años anteriores, el actual y el siguiente. Cada festivo guarda su fuente, su referencia y el enlace al documento. Si una fuente falla o aún no ha publicado, se conservan los datos del año y se informa en la vista; si las fuentes discrepan, prevalece el calendario municipal para los locales del año en curso y el BOE para el resto. Cuando falten los festivos locales de un año del estudio, el estudio lo indica y queda parcial. Sin aviso en Avisos: la vista ya muestra el estado y un trabajo fallido reiterado usa el aviso genérico de trabajos. El estudio usa reservas confirmadas y pagadas, disponibilidad importada, neto por estancia, tarifas SA actuales y un proveedor de mercado autorizado. El ingreso neto por noche es una aproximación; no se calcula margen porque el catálogo no contiene costes.

La disponibilidad histórica se obtiene de los lotes válidos ya guardados. La ocupación y RevPAR solo se muestran con inventario diario completo para los alojamientos del grupo; si falta, el estudio conserva noches vendidas y ADR, omite el ajuste de demanda y marca la propuesta como parcial. La falta de referencia SA o comparables suficientes se refleja como incidencia por fecha. Las recomendaciones parten de la mediana entre SA actual, ADR histórico y mediana de mercado; se aplica un ajuste de demanda limitado a ±10 % cuando la ocupación es fiable, un límite final de ±20 % frente a la referencia SA y redondeo al euro. Las temporadas contiguas con el mismo precio se agrupan. Cada estudio congela la vinculación deducida, tarifas SA, festivos y lotes de origen al crearse; después conserva observaciones permitidas del proveedor, señales, cobertura y versión del cálculo. El CSV descargado contiene `tariff_name`, `rate_plan`, `start_date`, `end_date` y `nightly_rate`; el informe PDF conserva las fuentes y la explicación. El cálculo no modifica `/api/tariffs` ni escribe en Avantio.

API: `GET /api/tariff-lab/readiness`, `GET /api/tariff-lab/property-groups` (vinculación deducida), `GET /api/tariff-lab/holidays`, `GET|POST /api/tariff-lab/holidays/sync` (estado y sincronización bajo demanda), `GET|POST /api/tariff-lab/studies`, `GET /api/tariff-lab/studies/{id}` y sus descargas `/tariffs.csv` y `/report.pdf`. Los administradores piden la sincronización de festivos y crean estudios; los operadores consultan resultados y descargan archivos. Un estudio se encola en `worker` y guarda su versión del algoritmo, entradas, observaciones permitidas, resultado e informe.

El repositorio define el contrato `MarketDataProvider` en `backend/app/tariff_lab.py`, pero aún no incorpora una API concreta ni credenciales. La comprobación de preparación informa que falta esa fuente y el endpoint de creación responde `503` hasta instalar un adaptador autorizado. No se automatiza la extracción mediante bots de OTA.

### Proyección de año

La **Proyección de año** genera las tarifas SA de un año a partir de las del año base sin proveedor de mercado. Cada temporada del año base conserva sus fechas en el año de destino (el final de febrero sigue al año bisiesto) y su precio cambia por la suma de tres ajustes, cada uno visible en pantalla:

- **IPC y costes:** porcentaje fijo indicado al crear la proyección (3,5 % por defecto). El catálogo no tiene costes reales.
- **Demanda:** ocupación de la misma temporada en el último año en que ya terminó, contando alojamientos activos asignados al grupo y reservas confirmadas y pagadas. +2 puntos si llegó al 80 %; −2 si quedó por debajo del 60 % y cayó 5 puntos o más frente al año anterior. Se omite en grupos con menos alojamientos que el mínimo (3 por defecto).
- **Mercado:** mediana de los precios de la competencia cuya fecha de entrada cae en la temporada; los de años anteriores al base se actualizan con el IPC indicado. Con 2 o más competidores: si la mediana supera nuestra SA en un 10 % o más, se suma un tercio de la diferencia (máximo 5 puntos); si queda un 10 % o más por debajo, −2 puntos.

El total se limita entre la subida mínima y la máxima (0 % y 10 % por defecto) y se redondea al euro o a un precio acabado en 9. Si Semana Santa cambia de mes, la proyección propone llevar el precio de la temporada de Semana Santa al viernes anterior al Domingo de Ramos hasta el Lunes de Pascua del año de destino, y su antigua temporada toma el precio de la anterior; el administrador decide si lo aplica. También avisa de temporadas largas cuyos meses tienen ocupaciones muy distintas y muestra las noches ya reservadas para el año base frente a las del año anterior en la misma fecha.

**Fechas relevantes.** Como las temporadas conservan sus fechas, la proyección compara los festivos oficiales de los dos años (los del calendario sincronizado del BOE, el Ayuntamiento y el DOGV) y el Domingo de Pascua, calculado siempre. Lista los que cambian de día, aparecen o dejan de ser festivos, y avisa cuando una fecha cae en una temporada con otro precio. Si el calendario oficial del año de destino aún no está publicado, solo se comprueba Semana Santa y se indica. Las temporadas propuestas se muestran con el mismo formato que Tarifas: fecha de inicio, última noche (ambas incluidas) y precio por noche.

**Evolución de precios.** Cada proyección compara, por grupo SA y temporada, el precio propuesto con los mismos días de años anteriores. Hasta el año base solo hay precio real: la mediana de lo cobrado por noche en reservas confirmadas y pagadas de menos de 28 noches (con IVA). Se usa la mediana para que un importe erróneo no altere el año. Se marca «en curso» si la temporada aún no ha terminado y «pocas noches» con menos de 14 noches vendidas. Las tarifas SA guardadas en Tarifas aparecen donde existen (hoy, desde septiembre de 2026). La tabla muestra la variación frente a la SA del año base y frente al último precio real; un gráfico por grupo traza el precio real medio anual, la SA media del año base y la propuesta media, ponderadas por días. API: `GET /api/tariff-lab/projections/{id}/evolution`.

**Mínimo de alojamientos.** Con menos alojamientos en un grupo SA que este mínimo (3 por defecto), una sola reserva mueve mucho la ocupación, así que no se aplica el ajuste de demanda y la proyección lo indica.

Los precios de la competencia se registran a mano en el laboratorio, uno por competidor, fecha de entrada y grupo SA. La migración `0019` incorpora los del estudio de competencia en Albir del 13/11/2026.

Un administrador puede cambiar cualquier precio con su motivo, guardar notas y **aplicar** la proyección: entonces se crean en Tarifas las temporadas SA del año de destino y la proyección queda cerrada. No se aplica si el grupo ya tiene tarifas SA en ese año, ni escribe en Avantio. Cada creación, cambio y aplicación queda en el registro de auditoría.

API: `GET|POST /api/tariff-lab/market-observations`, `DELETE /api/tariff-lab/market-observations/{id}`, `GET|POST /api/tariff-lab/projections`, `GET|PATCH|DELETE /api/tariff-lab/projections/{id}`, `POST /api/tariff-lab/projections/{id}/apply` y `GET /api/tariff-lab/projections/{id}/tariffs.csv`. Crear, cambiar, aplicar y borrar requiere administrador; los operadores consultan y descargan.

### Ritmo de reservas y ofertas

Comparativa de solo lectura en el laboratorio, por grupo SA o para todos:

- **Ritmo de reservas:** noches del año siguiente ya reservadas hoy frente a las del año en curso que estaban reservadas en la misma fecha del año anterior, por mes. Un mes va «por detrás» si cae un 30 % o más (con al menos 30 noches de referencia) y «algo por detrás» entre un 10 % y un 30 %. Las cancelaciones posteriores al corte del año anterior no se ven, así que la caída real puede ser algo mayor.
- **Semanas con menos ocupación:** ocupación semanal del año en curso (noches vendidas sobre noches disponibles, sin bloqueos de propietario) frente a la media de los tres años anteriores. Se marcan las semanas que caen por debajo del umbral elegido (15 puntos por defecto) y se sugiere una oferta de partida: −5 % hasta 20 puntos de caída, −7 % de 20 a 30 y −10 % desde 30. Por grupo muestra el precio real del año, la tarifa SA del año siguiente con la oferta aplicada y la propuesta de la última proyección con ese año base.
- **Cómo se han fijado los precios:** crecimiento anual compuesto del precio real en cuatro años, variación anual (mediana de las temporadas), cuánto se fijó la SA del año siguiente sobre el precio real del año en curso y la media de la SA y de la propuesta, ponderadas por días.

Nada se aplica solo: es información para decidir ofertas. API: `GET /api/tariff-lab/booking-pace?threshold=0.15`.

## Incidencias de reservas

La vista **Reservas → Incidencias** (`/reservation-issues`) reúne lo que conviene revisar en los datos de Avantio, recalculado sobre la última importación de reservas con las mismas reglas que el importador. Cada tipo tiene su pestaña:

- **Posibles dobles reservas:** dos reservas que bloquean el mismo apartamento comparten noches. Cada caso muestra una línea de tiempo con la zona solapada resaltada, la comparación de las dos reservas y un enlace al Planning en esas fechas.
- **Importes descuadrados:** en estancias vendidas, el total no coincide con neto + impuestos. Cada fila muestra el canal, quién la atendió y los comentarios de Avantio.
  El pendiente de cada reserva se calcula al importar como total − pagado, igual que la ficha de Avantio. La columna «Pendiente» de la exportación sigue el plan de pagos y puede no coincidir, así que solo se guarda como referencia (`reservation_details.export_pending`) y no genera incidencias.
- **Apartamentos inactivos** y **Apartamentos sin catálogo:** reservas futuras en apartamentos dados de baja o desconocidos, agrupadas por apartamento con su línea de tiempo.

Por defecto se ven las vigentes y futuras; el histórico está en «Todo, incluido histórico». Una incidencia marcada como revisada (con nota opcional) se sigue viendo, pero deja de contar en los avisos. API: `GET /api/reservation-issues`, `POST /api/reservation-issues/review` (`key`, `note`) y `POST /api/reservation-issues/unreview` (`key`).

Además de las columnas del planning, cada importación de reservas guarda en `reservation_details` (una fila por reserva, la versión más reciente) los importes de alquiler y extras, la comisión calculada, la factura, el localizador del agente, «Atendido por», «Mis comentarios» (con los datos de pago enmascarados) y los emails del cliente y del ocupante. Los emails solo se usan para emparejar las consultas por correo con su reserva: la comprobación de consultas sin registrar empareja primero por email exacto y después por apellido, y el panel indica quién atendió la reserva. Los documentos de identidad, teléfonos y fechas de nacimiento de la exportación no se importan. Como la sincronización automática solo trae las reservas creadas en los últimos 14 días, para completar el histórico hay que importar una vez una exportación completa desde Importaciones.

En las importaciones, lo que el importador corrige con certeza (por ejemplo, un «;» en las observaciones de un cliente que desplaza las columnas) aparece como **reparación automática**: queda registrado en el detalle de la importación, pero no cuenta como incidencia ni genera avisos.

## Informes

La vista **Informes** reúne, del más reciente al más antiguo, los informes HTML preparados con Claude y los estudios completos o parciales del Laboratorio de tarifas. Los informes HTML se abren en modo lectura a pantalla completa (Esc o «Volver a Informes» para salir), dentro de un visor aislado, sin scripts ni acceso a la sesión; los estudios enlazan a su PDF y al laboratorio. Los administradores añaden informes subiendo el archivo HTML (máximo 5 MB, UTF-8) y pueden borrarlos; los operadores los consultan.

La migración `0013` crea la tabla `reports` e incorpora el estudio de precios de la competencia en Albir del 13/11/2026, guardado en `backend/alembic/seeds/`.

API: `GET|POST /api/reports`, `GET /api/reports/{id}/content` y `DELETE /api/reports/{id}`.

## Campañas de recuperación

En **Clientes › A recuperar**, el botón «Crear campaña» prepara un email para los huéspedes que muestran los filtros elegidos por el operador (años, meses, estancias mínimas, canal…). Las campañas ofrecen disponibilidad, no descuentos.

Un rango de meses que cruza el cambio de año (por ejemplo, diciembre–enero) cuenta como una sola temporada (`season_year` en `app/retention.py`): el año objetivo 2026 abarca de diciembre de 2026 a enero de 2027, y cada año de referencia es la temporada que empieza ese año. Así, una reserva para enero de 2027 cuenta como vuelta para el invierno 2026-27, y una estancia de enero de 2026 cuenta en la temporada 2025-26. La vista **Clientes › Campañas** (`/campaigns/<id>`) muestra la audiencia congelada, las fechas libres, los textos por idioma y la vista previa del email maquetado:

- **Audiencia.** Se incluye a quien tiene una única ficha de cliente y un email propio (no la dirección intermediaria de Booking, Airbnb o Expedia), tenga o no marcado «Newsletters» en Avantio (`email_opt_in`): por decisión de negocio, todo cliente con email cuenta como enviable. El valor de «Newsletters» se guarda en los datos de cada destinatario. Cada email lleva su enlace de baja. Las bajas (`mailing_suppressions`) se respetan siempre, aunque Avantio diga lo contrario. Cada exclusión indica su motivo. El operador puede excluir a cualquiera a mano, y esa decisión se conserva al recalcular la audiencia.
- **Fechas libres.** El operador elige hasta 12 ventanas de fechas, a mano o desde las sugerencias de los meses de la campaña que aún tienen apartamentos libres (`app/campaign_windows.py`). Hay dos tipos de sugerencia: **semanas**, que empiezan el día de llegada más habitual, y **escapadas** desde 3 noches. Las escapadas unen cada festivo nacional o de la Comunitat Valenciana con el fin de semana contiguo (un único día laborable entre ambos hace de puente). Se llega la víspera del primer día libre y se sale el último; si salen menos de 3 noches, la llegada se adelanta. Además, se proponen fines de semana largos de jueves a domingo que no se solapan con un puente. Los festivos locales no generan escapadas. Las sugeridas conservan su nombre («Natividad del Señor», «Fin de semana largo»), que solo se ve en AvantIA. Se sugieren las que van por detrás de lo vendido un año antes en la misma fecha y las que el año pasado se llenaron y aún tienen sitio. Cada email muestra hasta tres ventanas, como texto en una tabla: primero las de los meses en que el cliente suele venir y, entre ellas, las que tienen libre el apartamento de su última estancia. La disponibilidad sale de la última importación de reservas: un apartamento está libre si ninguna reserva bloqueante se solapa con la ventana. Los garajes no cuentan y las ventanas sin apartamentos libres no se ofrecen. Las fechas son opcionales: una campaña sin ventanas se envía como un anuncio, sin la tabla de fechas.
- **Mensaje.** Hay dos juegos de textos propuestos: **Recuperación** («¿Volvemos a verte?») y **Escapada**, que presenta las estancias desde 3 noches como una forma nueva de venir (puentes, fines de semana largos, sol en invierno) sin hablar de precio ni de rebajar el mínimo. Se elige al crear la campaña o en el editor; cambiarlo sustituye los textos de todos los idiomas y guarda la campaña en el acto, así que al volver a entrar sigue elegido. Si hay otros cambios sin guardar, el editor avisa antes de salir. Las confirmaciones de envío y de lote muestran los textos guardados que van a salir y su asunto. La oferta destacada de Escapada dice hasta cuándo dura la promoción de 3 noches (estancias hasta el 31 de enero). Ambos están en español, inglés, francés, alemán, neerlandés y noruego, con las variables `{nombre}`, `{ultima_estancia}`, `{estancias}`, `{mes_habitual}`, `{codigo}` y `{valida_hasta}`. Los textos no nombran el apartamento («Nos encantó recibirte en nuestros apartamentos…»): el de la última estancia solo decide la frase de dormitorios y si las fechas dicen que está libre. `{alojamiento}` ya no se ofrece en el editor, pero los textos guardados que la usan siguen funcionando. El código, la fecha límite y la oferta destacada son opcionales: sin ellos no aparece el recuadro de oferta. El saludo con el nombre se añade solo. El nombre se escribe como un nombre normal aunque Avantio lo guarde en mayúsculas (VLADIMIR → Vladimir, JEAN-PIERRE → Jean-Pierre); si ya está escrito a mano con mayúsculas y minúsculas, se respeta. Quien no tiene idioma reconocido, o lo tiene sin texto, recibe la versión en inglés, que es obligatoria.
- **Vista previa.** Se muestra el email de un cliente de ejemplo o el de cualquier destinatario, en escritorio, móvil o texto plano, con remitente, asunto y texto de vista previa. Los datos del cliente de ejemplo (nombre, alojamiento, última estancia, estancias, meses habituales y dormitorios) se pueden cambiar para ver cada versión del email, también sin nombre o sin alojamiento. El alojamiento se elige entre nuestros apartamentos, con sus dormitorios, y las fechas indican si ese apartamento está libre, como en el email de un cliente real. La prueba se envía con esos datos. Sigue los cambios sin guardar. «Abrir en otra pestaña» enseña el email maquetado a tamaño completo.
- **Prueba.** «Enviar prueba» (`POST /api/campaigns/{id}/test-send`) manda el email que se está viendo por Brevo, por el mismo camino que el envío real, con la etiqueta `avantia-test` (sin `BREVO_API_KEY`, por SMTP), con los cambios sin guardar y el asunto marcado con `[PRUEBA]`. Solo admite direcciones de `INTERNAL_SENDER_DOMAINS` y las direcciones exactas de `CAMPAIGN_TEST_ADDRESSES` (por ejemplo, el buzón personal de alguien del equipo; nunca un dominio entero), así que funciona aunque el envío de campañas esté desactivado. La dirección propuesta sale de `CAMPAIGN_TEST_TO`. El enlace de baja de la prueba no da de baja al destinatario cuya versión se envió. Los eventos de Brevo de una prueba se guardan aparte: no cuentan en los resultados ni dan de baja a nadie. Cada prueba queda en la auditoría (`campaign.test_sent`). Sin aviso: el resultado se ve en el acto en el editor.
- **Baja.** Cada email lleva un enlace propio a `GET|POST /api/public/campaigns/unsubscribe/{token}` (`CAMPAIGN_PUBLIC_URL`, o `PUBLIC_BASE_URL` si está vacía), que añade la dirección a la lista de supresión. Admite la baja en un clic (RFC 8058).
- **Envío.** AvantIA envía la campaña; Brevo solo la entrega y mide los resultados (`app/campaign_send.py`, `app/brevo_mail.py`). Cada cliente recibe su propia versión por la API transaccional de Brevo (`BREVO_API_URL`, `BREVO_API_KEY`), con las etiquetas `avantia` y `avantia-<id>`, el remitente `CAMPAIGN_FROM`/`CAMPAIGN_FROM_NAME` (o `SMTP_FROM`/`SMTP_FROM_NAME`), las respuestas a `CAMPAIGN_REPLY_TO` y la cabecera de baja en un clic (`List-Unsubscribe`). Las imágenes se enlazan desde `GET /api/public/campaigns/assets/{header.jpg|signature.png}` en `CAMPAIGN_PUBLIC_URL`, porque el correo masivo no admite imágenes incrustadas. Salvaguardas:
  - Nada sale a clientes mientras `CAMPAIGN_SENDING_ENABLED` no sea `true`; las pruebas a direcciones internas funcionan sin ello.
  - Solo un administrador puede enviar (`POST /api/campaigns/{id}/send`). Al pulsar «Enviar» o «Programar lote» el panel muestra antes qué va a pasar (cuántos clientes, cuándo y desde qué remitente) y nada sale hasta pulsar el botón de confirmar. El envío lleva el número de destinatarios confirmado; si ha cambiado, se rechaza.
  - El worker envía por lotes de `CAMPAIGN_SEND_PER_MINUTE` por minuto (trabajos `campaign_send`). Cada destinatario se marca como `sending` antes de llamar a Brevo, así que un corte nunca provoca un reenvío: los que quedan «sin confirmar» no se reintentan.
  - Justo antes de cada email se vuelve a mirar la lista de supresión: quien se dio de baja durante el envío queda `skipped`.
  - Si Brevo rechaza una dirección, solo ese destinatario queda `failed`. Si el fallo afectaría a todos (clave, límites del plan, Brevo caído), la campaña se pausa y se abre el aviso «Envío de campaña pausado». Cualquiera puede pausar (`POST /api/campaigns/{id}/pause`); reanudar es como enviar.
  - Desde que empieza el envío no se pueden cambiar los textos, las fechas ni la audiencia, y la campaña no se puede borrar, para que sus enlaces de baja sigan funcionando.
  - **Lotes programados.** En vez de enviar a todos de una vez, un administrador puede programar lotes desde «Envío por lotes» (`POST /api/campaigns/{id}/lots`, con `size` y `at`, la hora con su zona): cada lote se lleva los siguientes N destinatarios por enviar que aún no tienen lote, en el orden de la lista, y sale solo a su hora (trabajo `campaign_send` con `lot_id`), al ritmo de `CAMPAIGN_SEND_PER_MINUTE`. Por ejemplo, 10 hoy a las 17:00 y 10 mañana a las 10:00. El panel muestra quién irá en cada lote y, una vez enviado, quién fue y cuántos salieron; cada destinatario guarda su lote. Para programar, el envío tiene que estar activado. Mientras haya lotes programados la campaña no se puede editar ni enviar a todos; cualquiera puede cancelar un lote que no ha empezado (`DELETE /api/campaigns/{id}/lots/{lot}`), y al cancelar todos vuelve a ser editable si aún no salió nada. Si un lote llega mientras el anterior sigue saliendo, espera a que termine. Al pausar, o si el envío se detiene por un error o porque se desactivó `CAMPAIGN_SENDING_ENABLED`, el lote en curso queda interrumpido y los programados se cancelan, para que nada salga después sin una nueva decisión. Al acabar un lote sin más lotes pendientes, la campaña queda en pausa con el resto por enviar. Sin aviso propio: el estado se ve en el panel.

  La campaña pasa por `draft`, `scheduled` (lotes esperando), `sending`, `paused` y `sent`, y cada destinatario guarda su estado de envío, el identificador de mensaje de Brevo, la hora y su lote. Inicio, reanudación y pausa quedan en la auditoría (`campaign.send_*`), igual que programar y cancelar lotes (`campaign.lot_scheduled`, `campaign.lot_cancelled`).

- **Resultados de Brevo.** El webhook **transaccional** de Brevo avisa de cada entrega, apertura, clic, rebote, bloqueo, dirección no válida, baja y queja de spam a `POST /webhooks/brevo` (`app/brevo_events.py`), con el token de `BREVO_WEBHOOK_TOKEN` en `Authorization: Bearer` (o en la cabecera `X-Webhook-Token`). Sin token configurado responde 503. Los webhooks son de toda la cuenta de Brevo, que comparte Dania, así que solo se procesan los eventos de emails con la etiqueta `avantia-<id>`; el resto se aceptan y se descartan. Cada evento se asocia al destinatario por el identificador de mensaje de Brevo (o, si no lo trae, por el email) y se guarda una sola vez (`mailing_events`), aunque Brevo lo repita. Una baja, una queja de spam, un rebote definitivo, un bloqueo o una dirección no válida añaden la dirección a `mailing_suppressions`, y no recibirá más campañas. La campaña muestra entregados, clics, aperturas (orientativas: algunos clientes de correo las abren solos), bajas y rebotes, y cada destinatario su resultado más relevante. La página de baja es de AvantIA, así que Brevo no se entera de esas bajas: los resultados las cuentan a partir de la supresión que dejan, ligada a la campaña. Debajo de los totales, un desplegable cerrado por defecto lista cliente a cliente a quién se envió, con su resultado (clic, apertura, entrega, rebote, baja o sin noticias de Brevo), el enlace pulsado o el motivo del rebote y la hora del último evento, con filtros por resultado. Brevo llega a AvantIA por `holidays.albirconfort.com`: el VPS solo publica esta ruta, las imágenes y la baja, y las reenvía por un túnel SSH propio hasta el servidor.

Una queja de spam abre el aviso «Queja de spam en una campaña».

La migración `0025` crea `mailing_campaigns`, `mailing_recipients` y `mailing_suppressions`; la `0032` añade las fechas libres, la `0033` el juego de textos (`template`) la `0034` los eventos de Brevo (`mailing_events`) y la `0035` el estado de envío de campañas y destinatarios. Las acciones quedan en la auditoría (`campaign.*`).

API: `GET|POST /api/campaigns`, `GET|PATCH|DELETE /api/campaigns/{id}`, `POST /api/campaigns/{id}/audience`, `GET /api/campaigns/{id}/recipients`, `PATCH /api/campaigns/{id}/recipients/{recipient_id}`, `GET|POST /api/campaigns/{id}/preview`, `GET /api/campaigns/{id}/windows/suggestions?kind=weeks|escapes`, `POST /api/campaigns/{id}/test-send`, `POST /api/campaigns/{id}/send` (administradores) y `POST /api/campaigns/{id}/pause`. Público, con token: `POST /webhooks/brevo`.

## Avisos

La vista **Avisos** (`/notifications`) reúne lo que está pasando en AvantIA y lo que necesita atención. El contador de la barra lateral y la campana del móvil muestran los avisos sin leer de cada usuario, y se resaltan si hay alguno crítico. Cada aviso tiene una gravedad (crítico, requiere acción o informativo), un enlace a la vista donde se resuelve y las acciones «Marcar leído» y «Descartar». Los avisos de sistema solo los ven los administradores, y los personales («Para ti») solo la persona a la que van dirigidos. En «Preferencias», cada usuario puede silenciar tipos de aviso: siguen en la lista con la etiqueta «Silenciado», pero no suman al contador. Los críticos no se pueden silenciar.

El worker reevalúa las condiciones cada 30 segundos. Los avisos se resuelven solos cuando desaparece la causa, y uno descartado no vuelve hasta que la causa se resuelve. Los avisos cerrados se borran pasados `NOTIFICATION_RETENTION_DAYS` días (90 por defecto). Los avisos críticos de la lista `EMAILED_KINDS` (por ahora, «Falló la descarga de reservas de Avantio») se envían además por correo a `NOTIFICATION_EMAIL_TO` cuando siguen abiertos más de `NOTIFICATION_EMAIL_AFTER_MINUTES` minutos (120 por defecto), una sola vez por incidencia. `NOTIFICATION_EMAIL_MODE` es `off` por defecto; en `shadow` solo se anota en la auditoría (`notification.email_shadow`) y en `send` se envía (`notification.emailed`, o `notification.email_failed` si falla, sin reintentos). Solo admite direcciones de `INTERNAL_SENDER_DOMAINS`: es, junto con el acuse fuera de horario, el único envío que permite el modo de solo lectura, porque nunca llega a clientes. Un reintento de la sincronización en curso no cierra el aviso de fallo, así que conserva la fecha de inicio y quién lo leyó. Tras cambiar el modo, recrea `worker`.

| Aviso | Gravedad | Para | Se resuelve cuando |
| --- | --- | --- | --- |
| No se puede leer el buzón (error IMAP o sin lectura correcta desde hace `NOTIFICATION_IMAP_STALE_MINUTES`, 30 por defecto) | Crítico | Admin | La lectura vuelve a funcionar |
| Falló la descarga de reservas de Avantio | Crítico | Admin | Una sincronización termina bien |
| Reservas de Avantio sin actualizar durante más del doble del intervalo | Requiere acción | Admin | Llega una sincronización correcta |
| CSV de disponibilidad más antiguo que `AVAILABILITY_MAX_AGE_HOURS` | Requiere acción | Admin | Se importa un CSV válido |
| Trabajo en segundo plano fallido (uno por tipo, suma ocurrencias) | Crítico | Admin | Se descarta a mano |
| Envío incierto en una conversación | Crítico | Admin | Se registra «enviado» o «no enviado» |
| Conversaciones pendientes de responder tras `OVERDUE_MINUTES` (recibidas desde las 0:00 de hace dos días; cita las que más esperan y «Abrir» filtra la bandeja por Pendiente y esa fecha) | Requiere acción | Todos | No queda ninguna pendiente |
| Prerreservas abiertas de los últimos 7 días (un solo aviso con el recuento; vuelve a salir si llega una nueva) | Requiere acción | Todos | Se cierran todas |
| Consulta sin registrar en Avantio (el equipo ya respondió, con la fecha de la respuesta, o aún no se ha mirado Enviados) | Requiere acción | Todos | Se registra, se vincula o se marca «no procede» |
| Consulta sin responder ni registrar (no hay ningún correo al cliente en Enviados desde que escribió) | Requiere acción | Todos | Se registra, se vincula o se marca «no procede»; si aparece una respuesta del equipo, pasa a «sin registrar» |
| Importación rechazada (últimas 24 h) | Requiere acción | Admin | Se descarta a mano |
| WhatsApp (GOWA) sin respuesta, sin sesión o desconectado (se comprueba cada 5 min) | Crítico | Admin | El dispositivo vuelve a estar conectado |
| Análisis con IA fallando (3 o más clasificaciones fallidas en 30 min sin ningún éxito después) | Requiere acción | Admin | Vuelve a clasificar un mensaje |
| Conversación asignada por un compañero (pendiente, últimos 7 días) | Informativo | La persona asignada | Se reasigna o deja de estar pendiente |
| Autorespuesta fallida o copia en Enviados fallida (suma ocurrencias) | Requiere acción | Admin | Se descarta a mano |
| Conversaciones con la clasificación por revisar (últimos 7 días, un solo aviso con el recuento; cita las más recientes y «Abrir» filtra la bandeja por «Revisión pendiente» y esa fecha) | Informativo | Todos | No queda ninguna por revisar |
| Estudio de tarifas completado o parcial / fallido (últimas 24 h) | Informativo / Crítico | Admin | Se descarta a mano |
| Última importación válida de alojamientos o clientes con advertencias (uno por conjunto; las reparaciones automáticas no cuentan) | Informativo | Admin | Una importación posterior llega sin advertencias |
| Queja de spam en una campaña de Brevo (una por campaña, suma ocurrencias; «Abrir» lleva a la campaña) | Requiere acción | Todos | Se descarta a mano |
| Envío de campaña pausado porque Brevo no acepta los envíos (clave, límites o caída; uno por campaña, «Abrir» lleva a la campaña) | Requiere acción | Todos | Al reanudar el envío |
| Posible doble reserva vigente o futura (una por solapamiento; «Abrir» lleva a su tarjeta en Incidencias) | Requiere acción | Todos | Se corrige en Avantio o se marca como revisada |
| Reservas vigentes o futuras con importes descuadrados (un aviso con el recuento) | Informativo | Admin | Se corrigen en Avantio o se marcan como revisadas |
| Reservas futuras en apartamentos inactivos o sin catálogo (un aviso por tipo) | Informativo / Requiere acción | Admin | Se corrigen en Avantio o se marcan como revisadas |
| Trabajo interrumpido y recuperado por el worker (uno por tipo, suma ocurrencias) | Requiere acción | Admin | Se descarta a mano |
| Mantenimiento: purga de WhatsApp o enmascarado de datos de pago (últimas 24 h) | Informativo | Admin | Se descarta a mano |

API: `GET /api/notifications?status=open|dismissed|resolved|all`, `POST /api/notifications/read` (con `ids` o sin cuerpo para marcar todos), `POST /api/notifications/{id}/dismiss` y `GET|PUT /api/notifications/preferences` (`{"muted": [tipos]}`). `GET /api/summary` incluye el recuento de no leídos. Antes de añadir un aviso nuevo, sigue `.agents/skills/avantia-avisos/SKILL.md`.

## Operación diaria

- El webhook firmado de GOWA guarda consultas 1 a 1, ignora grupos y mensajes propios y deduplica por ID del proveedor.
- Un administrador puede borrar de forma irreversible el historial y los datos derivados de la única sesión compartida de WhatsApp; la operación comprueba que el número escrito coincide con el número que GOWA reporta antes de borrar.
- IMAP usa `EXAMINE` y `BODY.PEEK[]`, sin marcar mensajes como leídos. Los emails de los dominios configurados en `BOOKING_SENDER_DOMAINS` crean tareas prioritarias. La clasificación del remitente no confirma la autenticidad de una reserva; un operador debe comprobarla en Avantio.
- Ollama extrae alojamiento, fechas, huéspedes e idioma. El backend valida la disponibilidad y muestra alternativas que cubren las fechas y capacidad. Si faltan datos, falla la IA o el CSV está anticuado, el borrador pide comprobación; no incluye precios.
- El equipo edita y aprueba. El worker envía por el mismo canal. El correo conserva `In-Reply-To` y `References`. Una entrega incierta se detiene hasta que un administrador comprueba el canal y registra «enviado» o «no enviado»; así se evita un reenvío automático duplicado.
- Una consulta que sigue pendiente tras 15 minutos genera **un** aviso adicional al chat interno. Los umbrales se configuran con `OVERDUE_MINUTES` y `AVAILABILITY_MAX_AGE_HOURS`.

## Desarrollo de correo en solo lectura

El modo actual está bloqueado en el código (`READ_ONLY_MODE = True`), sin opción para desactivarlo desde `.env`. IMAP abre el buzón con `EXAMINE` (`select(..., readonly=True)`) y descarga mensajes con `BODY.PEEK[]`; al cerrar la conexión solo hace `LOGOUT`. No marca correos como leídos, no los mueve, borra ni responde. La aplicación guarda copias de los mensajes en su propia base de datos para mostrarlos y clasificarlos.

En este modo, el endpoint de aprobación devuelve `423`, los botones de envío quedan desactivados y los adaptadores SMTP/GOWA rechazan cualquier llamada. El worker puede importar y clasificar emails, pero las alertas WhatsApp y los envíos por correo no se ejecutan, aunque haya credenciales configuradas. GOWA puede mantenerse apagado.

Para conectar el buzón, completar localmente `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_MAILBOX` y `IMAP_PORT` en `.env`; no compartir la contraseña por chat. `IMAP_INITIAL_BACKFILL=0` procesa mensajes nuevos desde el primer sondeo. Para importar mensajes recientes que ya existan, elegir un límite explícito, por ejemplo `50`; también se leerán en modo IMAP de solo lectura. Después, con API y base de datos activos, arrancar solo el lector: `docker compose up -d worker`. Ollama, si se configura, recibe el contenido para generar la clasificación y los borradores.

## API principal

`POST /api/login` entrega un token Bearer; el resto del panel requiere autenticación. `GET /api/conversations` filtra por estado, canal, prioridad y tipo. `GET /api/inbox` devuelve una página de hilos o grupos de remitentes (`group_by=thread|sender`), filtrable por `from`/`to` (instantes ISO 8601 con zona horaria), `q`, estado, canal, prioridad y tipo; usa `offset` y `limit` y responde con `items`, `total`, `offset` y `limit`. Para expandir un grupo se usa `group_by=thread&sender=<dirección normalizada>`. `GET /api/conversations/{id}` devuelve mensajes, análisis, borrador y auditoría. `PUT /api/conversations/{id}/draft` edita; `POST /api/conversations/{id}/approve` encola un único envío. `POST /api/imports` requiere administrador y recibe `multipart/form-data` con `file` y `mapping` JSON. `GET /api/integrations` muestra configuración y últimos estados. La gestión de GOWA requiere administrador: `GET /api/integrations/gowa`, `POST /api/integrations/gowa/connect`, `POST /api/integrations/gowa/reconnect` y `POST /api/integrations/gowa/purge` (requiere `phone_number` y `confirmation: "BORRAR <número E.164>"`; elimina la sesión y todos los datos WhatsApp de AvantIA). `POST /webhooks/gowa` verifica `X-Hub-Signature-256` antes de registrar el evento.

## Copias y recuperación

Programar una copia diaria de PostgreSQL y guardar el archivo fuera del VPS junto con una política de retención. En producción, usando siempre `docker compose -f compose.yaml -f compose.prod.yaml`:

```sh
docker compose -f compose.yaml -f compose.prod.yaml exec db pg_dump -U avantia -Fc -f /tmp/avantia.dump avantia
docker compose -f compose.yaml -f compose.prod.yaml cp db:/tmp/avantia.dump ./avantia.dump
```

Probar periódicamente la restauración en un **entorno aislado**, con secretos y volúmenes propios. Tras levantar solo `db`, copiar el archivo y restaurar:

```sh
docker compose -f compose.yaml -f compose.prod.yaml cp ./avantia.dump db:/tmp/avantia.dump
docker compose -f compose.yaml -f compose.prod.yaml exec db pg_restore --clean --if-exists --no-owner -U avantia -d avantia /tmp/avantia.dump
```

Después, ejecutar las migraciones y arrancar API, worker y frontend. Guardar por separado los secretos y el volumen GOWA: la base de datos no incluye la sesión WhatsApp. No usar `docker compose down -v` en producción.

## Integración futura con Avantio

`app/avantio.py` define el contrato de consulta y sincronización. El proveedor activo es `csv`. La implementación de `AvantioProvider` queda expresamente pendiente del contrato y credenciales reales; no se activa con `AVAILABILITY_SOURCE=avantio` hasta completarla y probarla. El resto de conversaciones, tareas y aprobaciones no depende del origen de disponibilidad.

## Flujo de trabajo

`main` es la única rama permanente y siempre debe quedar limpia, integrada y desplegable. No se trabaja sobre ella: cada tarea tiene su propia rama `codex/<tipo>/<slug>`, creada desde `origin/main` y desarrollada en un worktree aparte, de modo que el checkout principal se mantiene en `main`.

```powershell
.\scripts\new-task-worktree.ps1 -Type feat -Slug resumen-reservas    # abre rama + worktree
# ... commits en ..\AvantIA-worktrees\resumen-reservas ...
.\scripts\finish-task-worktree.ps1 -Slug resumen-reservas            # rebase, verifica, fusiona, limpia
.\scripts\clean-merged-branches.ps1                                  # revisa ramas vivas
```

Las reglas completas están en `AGENTS.md`.

## Verificación

Backend: `cd backend && pip install -e '.[dev]' && pytest`. Frontend: `cd frontend && npm install && npm run build`. Infraestructura: `docker compose -f compose.yaml -f compose.prod.yaml config`, levantar un entorno de prueba, comprobar `/health`, recibir un webhook firmado, importar un CSV y completar una aprobación con destinatarios de prueba.
