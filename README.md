# DataTrace

Aplicación web en Flask para registrar y dar seguimiento a errores en tablas del data lake.

Al iniciar, la app hace todo sola:
1. Crea la base de datos `datatrace` (si no existe).
2. Crea las 7 tablas (areas, usuarios, tablas_datalake, tipos_error, incidencias, incidencia_area, historial_incidencia).
3. Carga datos de ejemplo y 3 usuarios de prueba (solo la primera vez).

| Usuario | Rol | Contraseña |
|---|---|---|
| admin@datatrace.pe | admin | valor de `ADMIN_PASSWORD` (local: `admin123`) |
| data@datatrace.pe | data | la misma |
| analista@datatrace.pe | consumidor | la misma |

## Estructura

```
datatrace/
├── app.py            # todo el backend: configuración, modelos, rutas
├── templates/        # pantallas HTML (Jinja2 + Bootstrap)
├── static/style.css
├── requirements.txt
└── render.yaml       # configuración del despliegue en Render
```

## 1. Probar en tu PC (opcional)

Sin `DATABASE_URL` la app usa un archivo SQLite local, así que no necesitas instalar MySQL.

```bash
python -m venv venv
venv\Scripts\activate          # Windows  (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
python app.py
```

Abre http://127.0.0.1:5000 e ingresa con `admin@datatrace.pe` / `admin123`.

## 2. Crear la base de datos en TiDB Cloud (gratis, compatible con MySQL)

1. Regístrate en https://tidbcloud.com (no pide tarjeta).
2. Crea una instancia **Starter** (elige una región de AWS, por ejemplo N. Virginia).
3. Entra a la instancia y pulsa **Connect**. Genera la contraseña y anota: **host**, **puerto (4000)**, **usuario** (tiene la forma `xxxxxxx.root`) y la contraseña.
4. Arma tu cadena de conexión (no tienes que crear la base, la app lo hace):

```
mysql+pymysql://USUARIO:CLAVE@HOST:4000/datatrace
```

Ejemplo: `mysql+pymysql://4Ab3xYz.root:MiClave123@gateway01.us-east-1.prod.aws.tidbcloud.com:4000/datatrace`

> Si la contraseña tiene caracteres como `@ : / # ?`, cámbiala por una solo con letras y números, o codifícala (por ejemplo `@` → `%40`).

## 3. Subir el código a GitHub

```bash
git init
git add .
git commit -m "DataTrace"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/datatrace.git
git push -u origin main
```

## 4. Desplegar en Render (gratis)

1. Entra a https://render.com e inicia sesión con GitHub.
2. **New → Blueprint** y elige tu repositorio. Render lee `render.yaml`.
3. Te pedirá dos valores:
   - `DATABASE_URL`: la cadena del paso 2.
   - `ADMIN_PASSWORD`: la contraseña para los 3 usuarios de prueba.
4. Pulsa **Apply / Deploy** y espera a que diga **Live** (2–4 minutos).
5. Comprueba: `https://TU-SERVICIO.onrender.com/health` debe responder `{"db": "ok", "status": "ok"}`.
6. Ingresa a la URL con `admin@datatrace.pe` y tu `ADMIN_PASSWORD`.

Cada `git push` a `main` vuelve a desplegar automáticamente.

**Alternativa sin Blueprint:** New → Web Service → tu repo, con:
- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn app:app --workers 2 --preload --timeout 60`
- Variables de entorno: `SECRET_KEY` (cualquier texto largo), `DATABASE_URL`, `ADMIN_PASSWORD`, `PYTHON_VERSION=3.12.7`

## Problemas comunes

| Problema | Solución |
|---|---|
| La primera carga tarda ~1 minuto | Normal en el plan Free: Render apaga el servicio tras 15 min sin uso. |
| `/health` responde `sin conexión` o el deploy falla con `Access denied` | Revisa usuario/contraseña en `DATABASE_URL` (el usuario lleva el prefijo `xxxx.root`). |
| Error de conexión o timeout hacia TiDB | En TiDB Cloud, revisa la configuración de red del endpoint público y permite el acceso desde cualquier IP (0.0.0.0/0), porque Render Free no tiene IP fija. |
| Cambié `ADMIN_PASSWORD` y no funciona | Los usuarios se crean solo la primera vez. Crea otro desde Administración o borra las tablas para reiniciar. |
| Ver logs | En Render: tu servicio → **Logs**. |
