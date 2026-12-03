"""
DataTrace - Registro y seguimiento de incidencias en tablas del data lake.
Aplicación Flask simple: todo el backend está en este archivo.
Al iniciar, crea la base de datos, las tablas y los datos de ejemplo si no existen.
"""
import os
import secrets
from datetime import datetime, date
from functools import wraps

import certifi
from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, jsonify, g)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import create_engine, text, func, case
from sqlalchemy.engine import make_url
from werkzeug.security import generate_password_hash, check_password_hash

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
# Sin DATABASE_URL se usa SQLite local (útil para probar en tu PC).
# En la nube: mysql+pymysql://usuario:clave@host:4000/datatrace
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///datatrace.db")
ES_MYSQL = DATABASE_URL.startswith("mysql")

# TLS obligatorio para TiDB Cloud (y recomendable para cualquier MySQL en la nube)
SSL_ARGS = {"ssl_ca": certifi.where(), "ssl_verify_cert": True,
            "ssl_verify_identity": True} if ES_MYSQL else {}

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "clave-solo-para-desarrollo")
app.config["SQLALCHEMY_DATABASE_URI"] = DATABASE_URL
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = (
    {"pool_size": 3, "max_overflow": 2, "pool_pre_ping": True,
     "pool_recycle": 280, "connect_args": SSL_ARGS} if ES_MYSQL else {})
if os.environ.get("RENDER"):          # Render define esta variable automáticamente
    app.config["SESSION_COOKIE_SECURE"] = True
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

db = SQLAlchemy(app)

ESTADOS = {"reportada": "Reportada", "en_revision": "En revisión", "arreglada": "Arreglada"}
SEVERIDADES = ["baja", "media", "alta", "critica"]
NIVELES = ["bajo", "medio", "alto"]
TRANSICIONES = {"reportada": ["en_revision"], "en_revision": ["arreglada"],
                "arreglada": ["en_revision"]}  # arreglada -> en_revision = reabrir


# ---------------------------------------------------------------------------
# Modelos (mismo modelo de datos del documento, con áreas normalizadas)
# ---------------------------------------------------------------------------
class Area(db.Model):
    __tablename__ = "areas"
    id_area = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(20), unique=True, nullable=False)
    nombre = db.Column(db.String(80), nullable=False)
    gerencia = db.Column(db.String(80))
    lider_area = db.Column(db.String(100))
    correo_contacto = db.Column(db.String(120))
    canal_comunicacion = db.Column(db.String(120))
    activa = db.Column(db.Boolean, default=True, nullable=False)


class Usuario(db.Model):
    __tablename__ = "usuarios"
    id_usuario = db.Column(db.Integer, primary_key=True)
    id_area = db.Column(db.Integer, db.ForeignKey("areas.id_area"))
    nombre = db.Column(db.String(100), nullable=False)
    correo = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    rol = db.Column(db.Enum("consumidor", "data", "admin", name="rol_enum"),
                    default="consumidor", nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)
    creado_en = db.Column(db.DateTime, default=datetime.now, nullable=False)
    area = db.relationship("Area")


class TablaDatalake(db.Model):
    __tablename__ = "tablas_datalake"
    id_tabla = db.Column(db.Integer, primary_key=True)
    id_area_propietaria = db.Column(db.Integer, db.ForeignKey("areas.id_area"), nullable=False)
    nombre_tabla = db.Column(db.String(120), unique=True, nullable=False)
    capa = db.Column(db.Enum("silver", "gold", name="capa_enum"), nullable=False)
    activa = db.Column(db.Boolean, default=True, nullable=False)
    area_propietaria = db.relationship("Area")


class TipoError(db.Model):
    __tablename__ = "tipos_error"
    id_tipo = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(60), unique=True, nullable=False)
    descripcion = db.Column(db.String(200))


class Incidencia(db.Model):
    __tablename__ = "incidencias"
    id_incidencia = db.Column(db.Integer, primary_key=True)
    id_tabla = db.Column(db.Integer, db.ForeignKey("tablas_datalake.id_tabla"), nullable=False)
    id_tipo = db.Column(db.Integer, db.ForeignKey("tipos_error.id_tipo"), nullable=False)
    id_reportante = db.Column(db.Integer, db.ForeignKey("usuarios.id_usuario"), nullable=False)
    id_responsable = db.Column(db.Integer, db.ForeignKey("usuarios.id_usuario"))
    titulo = db.Column(db.String(150), nullable=False)
    descripcion = db.Column(db.Text, nullable=False)
    severidad = db.Column(db.Enum(*SEVERIDADES, name="sev_enum"), nullable=False)
    estado = db.Column(db.Enum(*ESTADOS.keys(), name="estado_enum"),
                       default="reportada", nullable=False, index=True)
    fecha_deteccion = db.Column(db.Date, nullable=False)
    fecha_reporte = db.Column(db.DateTime, default=datetime.now, nullable=False, index=True)
    fecha_resolucion = db.Column(db.DateTime)
    solucion = db.Column(db.Text)
    impacto_general = db.Column(db.Text)

    tabla = db.relationship("TablaDatalake")
    tipo = db.relationship("TipoError")
    reportante = db.relationship("Usuario", foreign_keys=[id_reportante])
    responsable = db.relationship("Usuario", foreign_keys=[id_responsable])
    areas = db.relationship("IncidenciaArea", backref="incidencia", cascade="all, delete-orphan")
    historial = db.relationship("HistorialIncidencia", backref="incidencia",
                                order_by="HistorialIncidencia.fecha_cambio")

    @property
    def codigo(self):
        return f"INC-{self.id_incidencia:04d}"

    def to_dict(self):
        return {"id": self.codigo, "titulo": self.titulo, "tabla": self.tabla.nombre_tabla,
                "capa": self.tabla.capa, "tipo": self.tipo.nombre, "severidad": self.severidad,
                "estado": self.estado, "fecha_reporte": self.fecha_reporte.isoformat(),
                "areas": [{"area": a.area.nombre, "nivel": a.nivel_impacto} for a in self.areas]}


class IncidenciaArea(db.Model):
    __tablename__ = "incidencia_area"
    __table_args__ = (db.UniqueConstraint("id_incidencia", "id_area"),)
    id_incidencia_area = db.Column(db.Integer, primary_key=True)
    id_incidencia = db.Column(db.Integer, db.ForeignKey("incidencias.id_incidencia"), nullable=False)
    id_area = db.Column(db.Integer, db.ForeignKey("areas.id_area"), nullable=False, index=True)
    nivel_impacto = db.Column(db.Enum(*NIVELES, name="nivel_enum"), nullable=False)
    metricas_afectadas = db.Column(db.String(255))
    descripcion_impacto = db.Column(db.Text)
    fecha_registro = db.Column(db.DateTime, default=datetime.now, nullable=False)
    area = db.relationship("Area")


class HistorialIncidencia(db.Model):
    __tablename__ = "historial_incidencia"
    id_historial = db.Column(db.Integer, primary_key=True)
    id_incidencia = db.Column(db.Integer, db.ForeignKey("incidencias.id_incidencia"), nullable=False)
    id_usuario = db.Column(db.Integer, db.ForeignKey("usuarios.id_usuario"), nullable=False)
    estado_anterior = db.Column(db.String(20))
    estado_nuevo = db.Column(db.String(20), nullable=False)
    comentario = db.Column(db.Text)
    fecha_cambio = db.Column(db.DateTime, default=datetime.now, nullable=False)
    usuario = db.relationship("Usuario")


# ---------------------------------------------------------------------------
# Creación automática de la base de datos, tablas y datos de ejemplo
# ---------------------------------------------------------------------------
def crear_base_si_no_existe():
    """En MySQL/TiDB crea la base indicada en DATABASE_URL si aún no existe."""
    if not ES_MYSQL:
        return  # SQLite crea el archivo solo
    url = make_url(DATABASE_URL)
    nombre_bd = url.database
    motor = create_engine(url.set(database=None), connect_args=SSL_ARGS)
    with motor.connect() as con:
        con.execute(text(f"CREATE DATABASE IF NOT EXISTS `{nombre_bd}` "
                         "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
    motor.dispose()


def cargar_datos_iniciales():
    if Area.query.first():
        return  # ya hay datos
    areas = [Area(codigo=c, nombre=n, gerencia=g, correo_contacto=m, canal_comunicacion=ch)
             for c, n, g, m, ch in [
                 ("DE", "Data Engineering", "Data & Analytics", "data-eng@empresa.pe", "#data-eng"),
                 ("DG", "Data Governance", "Data & Analytics", "data-gov@empresa.pe", "#data-gov"),
                 ("ANA", "Analytics", "Data & Analytics", "analytics@empresa.pe", "#analytics"),
                 ("RSG", "Riesgos", "Riesgos", "riesgos@empresa.pe", "#riesgos"),
                 ("FIN", "Finanzas", "Finanzas", "finanzas@empresa.pe", "#finanzas"),
                 ("MKT", "Marketing", "Marketing", "marketing@empresa.pe", "#marketing")]]
    db.session.add_all(areas)
    db.session.flush()
    por_codigo = {a.codigo: a for a in areas}

    db.session.add_all([TipoError(nombre=n, descripcion=d) for n, d in [
        ("Valores nulos", "Campos obligatorios vacíos"),
        ("Duplicados", "Registros repetidos con la misma llave"),
        ("Registros faltantes", "Carga incompleta respecto a la fuente"),
        ("Monto inconsistente", "Importes que no cuadran con la fuente u otra tabla"),
        ("Fecha inválida", "Fechas fuera de rango o con formato incorrecto"),
        ("Otro", "Error no clasificado")]])
    db.session.add_all([TablaDatalake(nombre_tabla=n, capa=c, id_area_propietaria=por_codigo[a].id_area)
                        for n, c, a in [
                            ("silver.transacciones", "silver", "DE"),
                            ("silver.usuarios", "silver", "DE"),
                            ("silver.comercios", "silver", "DE"),
                            ("gold.fact_transacciones", "gold", "ANA"),
                            ("gold.kpi_saldo_diario", "gold", "FIN"),
                            ("gold.riesgo_score_clientes", "gold", "RSG")]])

    clave = os.environ.get("ADMIN_PASSWORD", "admin123")
    db.session.add_all([
        Usuario(nombre="Administrador", correo="admin@datatrace.pe", rol="admin",
                id_area=por_codigo["DG"].id_area, password_hash=generate_password_hash(clave)),
        Usuario(nombre="Equipo de Data (demo)", correo="data@datatrace.pe", rol="data",
                id_area=por_codigo["DE"].id_area, password_hash=generate_password_hash(clave)),
        Usuario(nombre="Analista (demo)", correo="analista@datatrace.pe", rol="consumidor",
                id_area=por_codigo["ANA"].id_area, password_hash=generate_password_hash(clave)),
    ])
    db.session.commit()


def inicializar():
    crear_base_si_no_existe()
    with app.app_context():
        db.create_all()          # crea solo las tablas que faltan
        cargar_datos_iniciales()
        db.engine.dispose()      # no compartir conexiones entre procesos de gunicorn


inicializar()


# ---------------------------------------------------------------------------
# Sesión, roles y protección CSRF (sin librerías extra)
# ---------------------------------------------------------------------------
@app.before_request
def antes_de_cada_peticion():
    g.user = db.session.get(Usuario, session["uid"]) if "uid" in session else None
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400, "Token CSRF inválido. Recarga la página.")


@app.context_processor
def variables_globales():
    return {"usuario": g.get("user"), "csrf": session.get("csrf"), "ESTADOS": ESTADOS}


def login_requerido(vista):
    @wraps(vista)
    def envoltura(*a, **kw):
        if g.user is None:
            return redirect(url_for("login", next=request.path))
        return vista(*a, **kw)
    return envoltura


def rol_requerido(*roles):
    def decorador(vista):
        @wraps(vista)
        @login_requerido
        def envoltura(*a, **kw):
            if g.user.rol not in roles:
                abort(403)
            return vista(*a, **kw)
        return envoltura
    return decorador


def registrar_historial(inc, anterior, nuevo, comentario):
    db.session.add(HistorialIncidencia(id_incidencia=inc.id_incidencia, id_usuario=g.user.id_usuario,
                                       estado_anterior=anterior, estado_nuevo=nuevo,
                                       comentario=comentario))


# ---------------------------------------------------------------------------
# Rutas
# ---------------------------------------------------------------------------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = Usuario.query.filter_by(correo=request.form["correo"].strip().lower()).first()
        if u and u.activo and check_password_hash(u.password_hash, request.form["password"]):
            session.clear()
            session["uid"] = u.id_usuario
            return redirect(request.args.get("next") or url_for("panel"))
        flash("Correo o contraseña incorrectos.", "danger")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_requerido
def panel():
    conteo = dict(db.session.query(Incidencia.estado, func.count()).group_by(Incidencia.estado).all())
    sev = dict(db.session.query(Incidencia.severidad, func.count())
               .filter(Incidencia.estado != "arreglada").group_by(Incidencia.severidad).all())
    ultimas = Incidencia.query.order_by(Incidencia.fecha_reporte.desc()).limit(5).all()
    return render_template("panel.html", conteo=conteo, sev=sev, ultimas=ultimas)


@app.route("/incidencias")
@login_requerido
def activas():
    q = Incidencia.query.filter(Incidencia.estado != "arreglada")
    if request.args.get("estado"):
        q = q.filter(Incidencia.estado == request.args["estado"])
    if request.args.get("severidad"):
        q = q.filter(Incidencia.severidad == request.args["severidad"])
    if request.args.get("tabla"):
        q = q.filter(Incidencia.id_tabla == int(request.args["tabla"]))
    orden = case({"critica": 0, "alta": 1, "media": 2, "baja": 3}, value=Incidencia.severidad)
    incidencias = q.order_by(orden, Incidencia.fecha_reporte.desc()).all()
    return render_template("activas.html", incidencias=incidencias, severidades=SEVERIDADES,
                           tablas=TablaDatalake.query.order_by(TablaDatalake.nombre_tabla).all())


@app.route("/incidencias/nueva", methods=["GET", "POST"])
@login_requerido
def nueva():
    tablas = TablaDatalake.query.filter_by(activa=True).order_by(TablaDatalake.nombre_tabla).all()
    tipos = TipoError.query.order_by(TipoError.nombre).all()
    areas = Area.query.filter_by(activa=True).order_by(Area.nombre).all()
    if request.method == "POST":
        f = request.form
        if not (f.get("id_tabla") and f.get("id_tipo") and f.get("titulo", "").strip()
                and f.get("descripcion", "").strip()):
            flash("Completa tabla, tipo de error, título y descripción.", "danger")
            return render_template("nueva.html", tablas=tablas, tipos=tipos, areas=areas,
                                   severidades=SEVERIDADES, niveles=NIVELES, f=f)
        inc = Incidencia(id_tabla=int(f["id_tabla"]), id_tipo=int(f["id_tipo"]),
                         id_reportante=g.user.id_usuario, titulo=f["titulo"].strip(),
                         descripcion=f["descripcion"].strip(), severidad=f["severidad"],
                         fecha_deteccion=date.fromisoformat(f.get("fecha_deteccion") or date.today().isoformat()),
                         impacto_general=f.get("impacto_general"))
        db.session.add(inc)
        db.session.flush()  # obtiene el id sin confirmar todavía
        for id_area in f.getlist("areas"):  # una fila por área marcada
            db.session.add(IncidenciaArea(
                id_incidencia=inc.id_incidencia, id_area=int(id_area),
                nivel_impacto=f.get(f"nivel_{id_area}", "medio"),
                metricas_afectadas=f.get(f"metricas_{id_area}") or None))
        registrar_historial(inc, None, "reportada", "Registro inicial")
        db.session.commit()
        flash(f"Incidencia {inc.codigo} registrada.", "success")
        return redirect(url_for("detalle", id=inc.id_incidencia))
    return render_template("nueva.html", tablas=tablas, tipos=tipos, areas=areas,
                           severidades=SEVERIDADES, niveles=NIVELES, f={})


@app.route("/incidencias/<int:id>")
@login_requerido
def detalle(id):
    inc = db.get_or_404(Incidencia, id)
    return render_template("detalle.html", inc=inc, siguientes=TRANSICIONES[inc.estado])


@app.route("/incidencias/<int:id>/estado", methods=["POST"])
@rol_requerido("data")
def cambiar_estado(id):
    inc = db.get_or_404(Incidencia, id)
    nuevo = request.form.get("estado")
    comentario = request.form.get("comentario", "").strip()
    if nuevo not in TRANSICIONES[inc.estado]:
        flash("Cambio de estado no permitido.", "danger")
    elif nuevo == "arreglada" and not comentario:
        flash("Para marcar como arreglada debes describir la solución.", "danger")
    else:
        anterior = inc.estado
        inc.estado = nuevo
        if nuevo == "en_revision":
            inc.id_responsable = inc.id_responsable or g.user.id_usuario
            inc.fecha_resolucion = None
        else:
            inc.solucion = comentario
            inc.fecha_resolucion = datetime.now()
        registrar_historial(inc, anterior, nuevo, comentario or None)
        db.session.commit()  # estado + historial en una sola transacción
        flash(f"{inc.codigo} ahora está {ESTADOS[nuevo]}.", "success")
    return redirect(url_for("detalle", id=id))


@app.route("/historial")
@login_requerido
def historial():
    q = Incidencia.query.filter(Incidencia.estado == "arreglada")
    if request.args.get("tabla"):
        q = q.filter(Incidencia.id_tabla == int(request.args["tabla"]))
    if request.args.get("desde"):
        q = q.filter(Incidencia.fecha_reporte >= request.args["desde"])
    if request.args.get("hasta"):
        q = q.filter(Incidencia.fecha_reporte <= request.args["hasta"] + " 23:59:59")
    return render_template("historial.html",
                           incidencias=q.order_by(Incidencia.fecha_resolucion.desc()).all(),
                           tablas=TablaDatalake.query.order_by(TablaDatalake.nombre_tabla).all())


@app.route("/admin", methods=["GET", "POST"])
@rol_requerido("admin")
def admin():
    if request.method == "POST":
        f = request.form
        try:
            if f["accion"] == "area":
                db.session.add(Area(codigo=f["codigo"].upper(), nombre=f["nombre"],
                                    gerencia=f.get("gerencia"), lider_area=f.get("lider_area"),
                                    correo_contacto=f.get("correo_contacto"),
                                    canal_comunicacion=f.get("canal_comunicacion")))
            elif f["accion"] == "tabla":
                db.session.add(TablaDatalake(nombre_tabla=f["nombre_tabla"], capa=f["capa"],
                                             id_area_propietaria=int(f["id_area"])))
            elif f["accion"] == "usuario":
                db.session.add(Usuario(nombre=f["nombre"], correo=f["correo"].strip().lower(),
                                       rol=f["rol"], id_area=int(f["id_area"]),
                                       password_hash=generate_password_hash(f["password"])))
            db.session.commit()
            flash("Registro guardado.", "success")
        except Exception:
            db.session.rollback()
            flash("No se pudo guardar (¿código, tabla o correo duplicado?).", "danger")
        return redirect(url_for("admin"))
    return render_template("admin.html", areas=Area.query.order_by(Area.nombre).all(),
                           tablas=TablaDatalake.query.order_by(TablaDatalake.nombre_tabla).all(),
                           usuarios=Usuario.query.order_by(Usuario.nombre).all())


# --- API JSON y health check ---------------------------------------------
@app.route("/api/incidencias")
@login_requerido
def api_incidencias():
    q = Incidencia.query
    for campo in ("estado", "severidad"):
        if request.args.get(campo):
            q = q.filter(getattr(Incidencia, campo) == request.args[campo])
    if request.args.get("tabla"):
        q = q.filter(Incidencia.id_tabla == int(request.args["tabla"]))
    return jsonify([i.to_dict() for i in q.order_by(Incidencia.fecha_reporte.desc()).limit(100)])


@app.route("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
        return {"status": "ok", "db": "ok"}
    except Exception:
        return {"status": "degradado", "db": "sin conexión"}, 503


@app.errorhandler(403)
def prohibido(e):
    return render_template("error.html", msg="No tienes permiso para esta acción."), 403


if __name__ == "__main__":
    app.run(debug=True)
