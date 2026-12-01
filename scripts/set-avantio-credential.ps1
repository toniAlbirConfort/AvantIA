<#
.SYNOPSIS
    Guarda o elimina la credencial de Avantio que usa el inicio de sesión automático.

.DESCRIPTION
    Ejecútalo en el servidor, en la sesión interactiva de la cuenta que ejecuta la tarea
    'AvantIA Avantio Reservation Sync'. La credencial se guarda en el Administrador de
    credenciales de Windows de esa cuenta; la contraseña la pide cmdkey y no se muestra, ni
    se escribe en .env, en Git ni en el registro. Al guardarla se levanta también la pausa
    del inicio automático, por si se había detenido por una contraseña rechazada.

.EXAMPLE
    .\scripts\set-avantio-credential.ps1

.EXAMPLE
    .\scripts\set-avantio-credential.ps1 -Remove
#>
param([switch] $Remove)

$ErrorActionPreference = 'Stop'
$target = 'AvantIA/Avantio'
$pausePath = Join-Path $env:LOCALAPPDATA 'AvantIA\avantio-autologin.txt'

if ($Remove) {
    & cmdkey.exe "/delete:$target" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'No había ninguna credencial de Avantio guardada.' }
    Write-Host 'Credencial de Avantio eliminada. El inicio de sesión automático queda desactivado.'
    return
}

$userName = (Read-Host 'Usuario de Avantio').Trim()
if (-not $userName) { throw 'El usuario no puede estar vacío.' }
Write-Host 'cmdkey pedirá ahora la contraseña; no se mostrará al escribirla.'
& cmdkey.exe "/generic:$target" "/user:$userName" '/pass'
if ($LASTEXITCODE -ne 0) { throw 'No se pudo guardar la credencial de Avantio.' }
Remove-Item -LiteralPath $pausePath -Force -ErrorAction SilentlyContinue
Write-Host 'Credencial de Avantio guardada. La próxima vez que caduque la sesión se iniciará sola.'
