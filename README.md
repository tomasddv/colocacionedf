# DDV · Gestión EDF

Primera versión funcional para Streamlit + Neon PostgreSQL. Repositorio privado recomendado. No contiene datos reales de clientes, activos ni credenciales.

## Instalación
1. Crear un repositorio privado `gestion-edf-ddv` en GitHub y subir los archivos de esta carpeta (incluyendo `.streamlit/config.toml`).
2. Crear un proyecto Neon independiente y copiar su cadena de conexión PostgreSQL desde Connect. La app crea el esquema `edf` al iniciar, con las tablas e índices. No usar una base productiva ajena.
3. En https://share.streamlit.io elegir el repositorio y `app.py`, Python 3.11 o 3.12. En Advanced settings > Secrets pegar DATABASE_URL, ADMIN_USERNAME y ADMIN_PASSWORD según `.streamlit/secrets.example.toml`. Elegir una contraseña aleatoria fuerte (mínimo 12 caracteres). No subir secretos a GitHub. El administrador inicial se crea una sola vez.
4. Iniciar sesión. La app consulta automáticamente `reporte de clientes.xlsx`, `heladeras total.xlsx` y los listados de stock Trelew/Madryn; el administrador puede usar **Revisar Drive ahora** o la carga manual. Crear supervisores y generar etiquetas.
5. Probar con un teléfono: permiso de cámara, capturar un QR, agregar, revisar carrito y descargar PDF. La primera versión utiliza captura de foto, no escaneo continuo. Entrada manual disponible para contingencias.

## Sincronización con Drive
Los cuatro archivos actuales admiten descarga de lectura mediante su enlace. Para archivos privados, configurar `[gcp_service_account]` en Streamlit Secrets y dar permiso lector a la cuenta de servicio. No compartir ese JSON ni subirlo al repo.

La app revisa los archivos de Drive cada 15 minutos mientras está en uso y sincroniza sólo cuando cambia su contenido. **Revisar Drive ahora** fuerza una revisión inmediata. Conserva el historial, marca registros ausentes como no vigentes y bloquea activos conflictivos. No modifica Drive. Si un archivo se reemplaza y cambia de ID, actualizar el ID correspondiente en Secrets.

## Reglas
- QR permanente `EDF:<Numero de Activo>`; se consulta el maestro actual. La serie es alternativa manual si es única.
- Supervisor: comodato/contracomodato, carrito personal e historial propio. Admin: agrega baja, usuarios, maestros, QR, historial general y cierre de solicitudes.
- Comodato permite buscar o informar el cliente al que se asignará el equipo. Contracomodato toma automáticamente el cliente que figura asignado al activo en el maestro ERP; si el activo no tiene código de cliente, no se agrega al carrito. El servidor vuelve a validar esta información al confirmar.
- De baja, inconsistentes, no vigentes, duplicados en carrito o pendientes: no se agregan. Se revalidan al confirmar. Una baja exige motivo.
- La solicitud no modifica el estado ERP. Admin puede marcarla procesada/cancelada una vez revisada; esto libera el activo de su solicitud pendiente. La base ERP se actualiza por sincronización.
- PDF con numeración, usuario, fecha, secciones separadas, datos del equipo, cliente actual/informado y motivo. Se vuelve a generar desde la instantánea histórica.
- Argon2 para contraseñas, bloqueo temporal tras intentos fallidos, revocación de sesiones al desactivar/restablecer contraseña, permisos verificados en servidor. Streamlit debe usar HTTPS. El usuario de conexión tiene privilegios de inicialización; para producción conviene separar migraciones y rol de ejecución con mínimo privilegio.
- La sesión se recuerda en el navegador durante 365 días y se renueva al volver a usar la app. Cerrar sesión, desactivar el usuario o restablecer su contraseña la invalida. Borrar las cookies del navegador también exige iniciar sesión de nuevo.

## Pruebas locales
`python -m pip install -r requirements.txt`
`python -m unittest discover -s tests -v`
`streamlit run app.py`

La prueba integral con Neon y cámara Android queda pendiente hasta que se configure el despliegue. No hay datos reales incluidos.
