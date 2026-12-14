# DDV · Gestión EDF

Primera versión funcional para Streamlit + Neon PostgreSQL. Repositorio privado recomendado. No contiene datos reales de clientes, activos ni credenciales.

## Instalación
1. Crear un repositorio privado `gestion-edf-ddv` en GitHub y subir los archivos de esta carpeta (incluyendo `.streamlit/config.toml`).
2. Crear un proyecto Neon independiente y copiar su cadena de conexión PostgreSQL desde Connect. La app crea el esquema `edf` al iniciar, con las tablas e índices. No usar una base productiva ajena.
3. En https://share.streamlit.io elegir el repositorio y `app.py`, Python 3.11 o 3.12. En Advanced settings > Secrets pegar DATABASE_URL, ADMIN_USERNAME y ADMIN_PASSWORD según `.streamlit/secrets.example.toml`. Elegir una contraseña aleatoria fuerte (mínimo 12 caracteres). No subir secretos a GitHub. El administrador inicial se crea una sola vez.
4. Iniciar sesión y elegir Actualizar bases > Cargar Excel manualmente. Seleccionar `reporte de clientes.xlsx` y `HELADERAS.xlsx`, analizar, verificar estadísticas y confirmar sincronización. Crear supervisores y generar etiquetas.
5. Probar con un teléfono: permiso de cámara, capturar un QR, agregar, revisar carrito y descargar PDF. La primera versión utiliza captura de foto, no escaneo continuo. Entrada manual disponible para contingencias.

## Sincronización con Drive
En Google Cloud, habilitar Drive API y crear una cuenta de servicio con permiso lector sobre los dos archivos. En Streamlit Secrets, agregar `[gcp_service_account]` con los campos del JSON (type, project_id, private_key_id, private_key, client_email, client_id, auth_uri, token_uri, auth_provider_x509_cert_url, client_x509_cert_url, etc.). No compartir ese JSON ni subirlo al repo. Si la organización no permite cuentas de servicio, usar importación manual.

Los IDs actuales están en el ejemplo. Reemplazar el contenido manteniendo el ID de Drive; si se elimina y vuelve a subir, actualizar el ID del archivo en Secrets. La sincronización es manual por botón. No modifica Drive. Conserva histórico, marca registros ausentes como no vigentes y bloquea activos conflictivos; las variantes se pueden revisar desde el maestro. Los duplicados idénticos se consolidan. No se importan teléfonos, CUIT, domicilios ni otros datos innecesarios.

## Reglas
- QR permanente `EDF:<Numero de Activo>`; se consulta el maestro actual. La serie es alternativa manual si es única.
- Supervisor: comodato/contracomodato, carrito personal e historial propio. Admin: agrega baja, usuarios, maestros, QR, historial general y cierre de solicitudes.
- Contracomodato exige código de cliente y recupera nombre de fantasía. Cliente actual e informado se almacenan separados. No se presume la dirección del movimiento ni se obliga a un estado particular para comodato/contracomodato hasta confirmar la regla del ERP.
- De baja, inconsistentes, no vigentes, duplicados en carrito o pendientes: no se agregan. Se revalidan al confirmar. Una baja exige motivo.
- La solicitud no modifica el estado ERP. Admin puede marcarla procesada/cancelada una vez revisada; esto libera el activo de su solicitud pendiente. La base ERP se actualiza por sincronización.
- PDF con numeración, usuario, fecha, secciones separadas, datos del equipo, cliente actual/informado y motivo. Se vuelve a generar desde la instantánea histórica.
- Argon2 para contraseñas, bloqueo temporal tras intentos fallidos, revocación de sesiones al desactivar/restablecer contraseña, permisos verificados en servidor. Streamlit debe usar HTTPS. El usuario de conexión tiene privilegios de inicialización; para producción conviene separar migraciones y rol de ejecución con mínimo privilegio.

## Pruebas locales
`python -m pip install -r requirements.txt`
`python -m unittest discover -s tests -v`
`streamlit run app.py`

La prueba integral con Neon y cámara Android queda pendiente hasta que se configure el despliegue. No hay datos reales incluidos.
