"""
DECIDE Web - Simulator Keputusan Mahasiswa (versi web / Streamlit)

Konversi dari aplikasi desktop Tkinter `decide.py` menjadi aplikasi web
yang dapat dibuka lewat tautan (link) di browser.

Menjalankan lokal:
    python -m streamlit run decide_web.py

Deploy link publik (gratis): Streamlit Community Cloud
(lihat README_decide_web.md).
"""

import calendar
import csv
import hashlib
import html
import io
import os
import sqlite3
import threading
from datetime import date, datetime

import altair as alt
import pandas as pd
import streamlit as st


# ==================================================
# KONFIGURASI (sama dengan decide.py)
# ==================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "decide.db")

C = {
    "bg": "#FFF8E8",
    "white": "#FFFFFF",
    "ink": "#121212",
    "muted": "#5C5C66",
    "lavender": "#B9A8FF",
    "yellow": "#FFD84A",
    "mint": "#7EE0B2",
    "pink": "#FF8FA9",
    "blue": "#6EC3FF",
    "blue2": "#DCEBFF",
    "orange": "#FFA94D",
    "red": "#FF5E5E",
    "green": "#2FB67C",
    "light": "#EFE7D2",
}

FONT = "Arial"
INK = C["ink"]

MONTHS = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
          "Juli", "Agustus", "September", "Oktober", "November", "Desember"]
WEEKDAYS = ["Sn", "Sl", "Rb", "Km", "Jm", "Sb", "Mg"]

CAT_REC = "Sangat direkomendasikan"
CAT_MID = "Perlu pertimbangan"
CAT_LOW = "Perlu persiapan"
CAT_COLOR = {CAT_REC: C["mint"], CAT_MID: C["yellow"], CAT_LOW: C["pink"]}
CAT_ORDER = [CAT_REC, CAT_MID, CAT_LOW]

MENUS = [
    ("overview", "Dashboard"),
    ("simulation", "Simulasi"),
    ("students", "Data Mahasiswa"),
    ("history", "Riwayat"),
    ("reports", "Laporan"),
    ("settings", "Pengaturan"),
]
NAV_KEYS = [key for key, _ in MENUS]
NAV_LABELS = [label for _, label in MENUS]
LABEL_BY_KEY = dict(MENUS)


# ==================================================
# FUNGSI BANTU
# ==================================================

def hash_password(password):
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def categorize(score):
    if score >= 75:
        return CAT_REC
    if score >= 55:
        return CAT_MID
    return CAT_LOW


# Bobot penilaian kesiapan halaman Simulasi.
# Isian "WAKTU LUANG PER MINGGU (JAM)" (dulu maks. 30 poin) dan "JAM KEGIATAN
# ORGANISASI PER MINGGU" (dulu maks. 25 poin) sudah dihapus dari formulir, jadi
# poin keduanya dilebur ke bobot beban akademik agar rentang skor tetap 0-100
# dan ambang 75/55 tetap bermakna:
#   Ringan 85 + 15 = 100  -> Sangat direkomendasikan
#   Sedang 50 + 15 =  65  -> Perlu pertimbangan
#   Berat  20 + 15 =  35  -> Perlu persiapan
BEBAN_POIN = {"Ringan": 85, "Sedang": 50, "Berat": 20}
NILAI_DASAR = 15


def fmt_dt(value):
    if isinstance(value, datetime):
        return value.strftime("%d-%m-%Y %H:%M")
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).strftime("%d-%m-%Y %H:%M")
        except ValueError:
            return value
    return str(value)


def to_int(value, name):
    try:
        number = int(str(value).strip())
    except (ValueError, TypeError):
        raise ValueError(name + " harus berupa angka bulat.")
    if number < 0:
        raise ValueError(name + " tidak boleh negatif.")
    return number


# ==================================================
# LAYER DATABASE (SQLite - pengganti MySQL agar bisa lewat link)
# ==================================================

class SQLiteDatabase:
    """Akses data ke SQLite. Antarmuka menyerupai MySQLDatabase di decide.py."""

    mode = "SQLite"

    def __init__(self, path=DB_PATH):
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        # `note` diisi make_database() bila Postgres gagal dipakai, dan
        # `label`/`location` ditampilkan di halaman Pengaturan.
        self.note = ""
        self.label = os.path.basename(path)
        self.location = os.path.dirname(os.path.abspath(path))
        self._create_tables()
        self._seed()

    def _create_tables(self):
        cur = self.conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nama TEXT NOT NULL,
                nim TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nama TEXT NOT NULL,
                nim TEXT NOT NULL UNIQUE,
                prodi TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS simulations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nama TEXT NOT NULL,
                nim TEXT NOT NULL,
                minat TEXT,
                organisasi TEXT NOT NULL,
                waktu INTEGER NOT NULL,
                beban TEXT NOT NULL,
                jam INTEGER NOT NULL,
                score INTEGER NOT NULL,
                result TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        self.conn.commit()

    def _seed(self):
        cur = self.conn.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM users")
        if cur.fetchone()["n"] == 0:
            cur.execute(
                "INSERT INTO users (nama, nim, email, password) VALUES (?, ?, ?, ?)",
                ("Demo", "000000", "demo@decide.com", hash_password("demo123")),
            )
            self.conn.commit()

    # ---- users ----
    def register_user(self, nama, nim, email, password):
        try:
            self.conn.execute(
                "INSERT INTO users (nama, nim, email, password) VALUES (?, ?, ?, ?)",
                (nama, nim, email, hash_password(password)),
            )
            self.conn.commit()
            return True, "Registrasi berhasil."
        except sqlite3.IntegrityError:
            return False, "Email sudah terdaftar."

    def login(self, email, password):
        cur = self.conn.execute(
            "SELECT id, nama, nim, email FROM users WHERE email = ? AND password = ?",
            (email, hash_password(password)),
        )
        row = cur.fetchone()
        return dict(row) if row else None

    # ---- students (CRUD) ----
    def list_students(self):
        rows = self.conn.execute(
            "SELECT id, nama, nim, prodi FROM students ORDER BY nama COLLATE NOCASE"
        ).fetchall()
        return [dict(r) for r in rows]

    def add_student(self, nama, nim, prodi):
        try:
            self.conn.execute(
                "INSERT INTO students (nama, nim, prodi) VALUES (?, ?, ?)",
                (nama, nim, prodi),
            )
            self.conn.commit()
            return True, "Data mahasiswa ditambahkan."
        except sqlite3.IntegrityError:
            return False, "NIM sudah terdaftar."

    def update_student(self, sid, nama, nim, prodi):
        try:
            self.conn.execute(
                "UPDATE students SET nama = ?, nim = ?, prodi = ? WHERE id = ?",
                (nama, nim, prodi, sid),
            )
            self.conn.commit()
            return True, "Data mahasiswa diperbarui."
        except sqlite3.IntegrityError:
            return False, "NIM sudah dipakai mahasiswa lain."

    def delete_student(self, sid):
        self.conn.execute("DELETE FROM students WHERE id = ?", (sid,))
        self.conn.commit()

    # ---- simulations ----
    def list_simulations(self):
        rows = self.conn.execute(
            "SELECT * FROM simulations ORDER BY id"
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            if isinstance(item["created_at"], str):
                try:
                    item["created_at"] = datetime.fromisoformat(item["created_at"])
                except ValueError:
                    pass
            result.append(item)
        return result

    def add_simulation(self, record):
        created = record["created_at"]
        created = created.isoformat() if isinstance(created, datetime) else str(created)
        cur = self.conn.execute(
            "INSERT INTO simulations (nama, nim, minat, organisasi, waktu, beban, "
            "jam, score, result, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (record["nama"], record["nim"], record["minat"], record["organisasi"],
             record["waktu"], record["beban"], record["jam"], record["score"],
             record["result"], created),
        )
        self.conn.commit()
        return cur.lastrowid

    def delete_simulation(self, sid):
        self.conn.execute("DELETE FROM simulations WHERE id = ?", (sid,))
        self.conn.commit()

    def count_low(self):
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM simulations WHERE score < 55"
        ).fetchone()
        return row["n"]

    def ping(self):
        """Uji koneksi (tombol TES / SAMBUNG ULANG DATABASE di Pengaturan)."""
        try:
            self.conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False


# ==================================================
# PILIHAN BASIS DATA (SQLite lokal / Postgres daring)
# ==================================================
# Di Streamlit Cloud berkas SQLite bersifat sementara: saat aplikasi
# tidur/reboot/redeploy, akun yang sudah didaftarkan ikut terhapus sehingga
# pengguna merasa "harus daftar ulang". Bila URL Postgres disediakan (Streamlit
# secrets / variabel lingkungan), aplikasi otomatis memakainya agar akun dan
# hasil simulasi menetap. Tanpa URL itu, aplikasi tetap memakai SQLite seperti
# sebelumnya sehingga pemakaian lokal tidak berubah.

def _secret_value(*keys, default=""):
    """Baca nilai dari st.secrets tanpa meledak bila berkasnya tidak ada."""
    try:
        node = st.secrets
    except Exception:            # StreamlitSecretNotFoundError/FileNotFoundError
        return default
    for key in keys:
        try:
            if key not in node:
                return default
            node = node[key]
        except Exception:
            return default
    return default if node is None else str(node).strip()


def database_url():
    """URL Postgres dari secrets Streamlit ATAU variabel lingkungan.

    Contoh isi `.streamlit/secrets.toml` (atau kotak **Secrets** di Streamlit
    Cloud):

        DATABASE_URL = "postgresql://user:sandi@host:5432/nama_db?sslmode=require"

    Kosong = tetap memakai SQLite (perilaku sebelumnya).
    """
    url = _secret_value("DATABASE_URL")
    if not url:
        url = _secret_value("postgres", "url")
    if not url:
        url = os.environ.get("DECIDE_DATABASE_URL", "")
    if not url:
        url = os.environ.get("DATABASE_URL", "")
    return url.strip()


def _load_pg_driver():
    """Impor driver Postgres (psycopg2 atau psycopg 3) secara malas."""
    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor

        def connect(url):
            return psycopg2.connect(url, cursor_factory=RealDictCursor)

        return {"name": "psycopg2", "connect": connect,
                "integrity": (psycopg2.IntegrityError,),
                "offline": (psycopg2.OperationalError,
                            psycopg2.InterfaceError)}
    except ImportError:
        pass
    try:
        import psycopg
        from psycopg.rows import dict_row

        def connect(url):
            return psycopg.connect(url, row_factory=dict_row, autocommit=True)

        return {"name": "psycopg3", "connect": connect,
                "integrity": (psycopg.IntegrityError,),
                "offline": (psycopg.OperationalError,
                            psycopg.InterfaceError)}
    except ImportError:
        raise RuntimeError(
            "driver Postgres belum terpasang — jalankan "
            "'pip install psycopg2-binary' dan tambahkan baris itu ke "
            "requirements.txt")


def _target_split(url):
    """Ambil (host, nama basis data) dari URL tanpa menampilkan sandi."""
    try:
        from urllib.parse import urlsplit

        parts = urlsplit(url)
        host = parts.hostname or "server"
        if parts.port:
            host = host + ":" + str(parts.port)
        return host, ((parts.path or "").lstrip("/") or "-")
    except Exception:
        return "server", "-"


class PostgresDatabase:
    """Postgres (mis. Supabase/Neon) — antarmuka sama dengan SQLiteDatabase.

    Satu koneksi dipakai ulang dan dilindungi lock karena Streamlit melayani
    beberapa sesi pada beberapa utas. Koneksi yang ditutup server (Supabase dan
    Neon menutup koneksi yang lama menganggur) disambung ulang otomatis sekali.
    """

    mode = "PostgreSQL"

    def __init__(self, url):
        driver = _load_pg_driver()
        self.driver = driver["name"]
        self.note = ""
        self.url = url
        self.host, self.label = _target_split(url)
        self.location = self.host
        self._connect_fn = driver["connect"]
        self._integrity_errors = driver["integrity"]
        self._offline_errors = driver["offline"]
        self._lock = threading.Lock()
        self._open()
        self._create_tables()
        self._seed()

    def _open(self):
        self.conn = self._connect_fn(self.url)
        try:
            self.conn.autocommit = True     # tiap pernyataan langsung tersimpan
        except Exception:
            pass

    def _run(self, sql, params=(), fetch=False):
        """Jalankan satu pernyataan; koneksi mati otomatis dicoba ulang."""
        with self._lock:
            for attempt in (1, 2):
                try:
                    with self.conn.cursor() as cur:
                        cur.execute(sql, params)
                        rows = cur.fetchall() if fetch else []
                    return [dict(row) for row in rows]
                except self._offline_errors:
                    if attempt == 2:
                        raise
                    self._open()

    def _create_tables(self):
        self._run(
            "CREATE TABLE IF NOT EXISTS users ("
            "id SERIAL PRIMARY KEY, nama TEXT NOT NULL, nim TEXT NOT NULL, "
            "email TEXT NOT NULL UNIQUE, password TEXT NOT NULL, "
            "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
        self._run(
            "CREATE TABLE IF NOT EXISTS students ("
            "id SERIAL PRIMARY KEY, nama TEXT NOT NULL, "
            "nim TEXT NOT NULL UNIQUE, prodi TEXT NOT NULL)")
        self._run(
            "CREATE TABLE IF NOT EXISTS simulations ("
            "id SERIAL PRIMARY KEY, nama TEXT NOT NULL, nim TEXT NOT NULL, "
            "minat TEXT, organisasi TEXT NOT NULL, waktu INTEGER NOT NULL, "
            "beban TEXT NOT NULL, jam INTEGER NOT NULL, score INTEGER NOT NULL, "
            "result TEXT NOT NULL, created_at TEXT NOT NULL)")

    def _seed(self):
        if self._run("SELECT COUNT(*) AS n FROM users")[0]["n"] == 0:
            self._run(
                "INSERT INTO users (nama, nim, email, password) "
                "VALUES (%s, %s, %s, %s)",
                ("Demo", "000000", "demo@decide.com", hash_password("demo123")))

    # ---- users ----
    def register_user(self, nama, nim, email, password):
        try:
            self._run("INSERT INTO users (nama, nim, email, password) "
                      "VALUES (%s, %s, %s, %s)",
                      (nama, nim, email, hash_password(password)))
            return True, "Registrasi berhasil."
        except self._integrity_errors:
            return False, "Email sudah terdaftar."

    def login(self, email, password):
        rows = self._run(
            "SELECT id, nama, nim, email FROM users "
            "WHERE email = %s AND password = %s",
            (email, hash_password(password)))
        return rows[0] if rows else None

    # ---- students (CRUD) ----
    def list_students(self):
        return self._run("SELECT id, nama, nim, prodi FROM students "
                         "ORDER BY lower(nama)")

    def add_student(self, nama, nim, prodi):
        try:
            self._run("INSERT INTO students (nama, nim, prodi) "
                      "VALUES (%s, %s, %s)", (nama, nim, prodi))
            return True, "Data mahasiswa ditambahkan."
        except self._integrity_errors:
            return False, "NIM sudah terdaftar."

    def update_student(self, sid, nama, nim, prodi):
        try:
            self._run("UPDATE students SET nama = %s, nim = %s, prodi = %s "
                      "WHERE id = %s", (nama, nim, prodi, sid))
            return True, "Data mahasiswa diperbarui."
        except self._integrity_errors:
            return False, "NIM sudah dipakai mahasiswa lain."

    def delete_student(self, sid):
        self._run("DELETE FROM students WHERE id = %s", (sid,))

    # ---- simulations ----
    def list_simulations(self):
        result = []
        for row in self._run("SELECT * FROM simulations ORDER BY id"):
            item = dict(row)
            if isinstance(item["created_at"], str):
                try:
                    item["created_at"] = datetime.fromisoformat(
                        item["created_at"])
                except ValueError:
                    pass
            result.append(item)
        return result

    def add_simulation(self, record):
        created = record["created_at"]
        created = (created.isoformat() if isinstance(created, datetime)
                   else str(created))
        rows = self._run(
            "INSERT INTO simulations (nama, nim, minat, organisasi, waktu, "
            "beban, jam, score, result, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (record["nama"], record["nim"], record["minat"],
             record["organisasi"], record["waktu"], record["beban"],
             record["jam"], record["score"], record["result"], created),
            fetch=True)
        return rows[0]["id"] if rows else None

    def delete_simulation(self, sid):
        self._run("DELETE FROM simulations WHERE id = %s", (sid,))

    def count_low(self):
        return self._run(
            "SELECT COUNT(*) AS n FROM simulations WHERE score < 55")[0]["n"]

    def ping(self):
        """Uji koneksi (tombol TES / SAMBUNG ULANG DATABASE di Pengaturan)."""
        try:
            self._run("SELECT 1 AS ok")
            return True
        except Exception:
            return False


def make_database():
    """Pilih backend: Postgres bila URL tersedia, kalau gagal -> SQLite.

    Kegagalan Postgres (driver belum dipasang, URL salah, server tidur) tidak
    mematikan aplikasi: pengguna tetap bisa memakai aplikasi dengan SQLite,
    lengkap dengan catatan bahwa data bisa hilang saat aplikasi restart.
    """
    url = database_url()
    if url:
        try:
            return PostgresDatabase(url)
        except Exception as error:
            db = SQLiteDatabase()
            db.note = ("Gagal menyambung ke Postgres (" + str(error)[:150] +
                       "). Untuk sementara data disimpan di SQLite sehingga "
                       "akun dan hasil simulasi bisa hilang saat aplikasi "
                       "restart.")
            return db
    return SQLiteDatabase()


@st.cache_resource
def get_db():
    return make_database()


def reconnect_db():
    """Bangun ulang backend (tombol TES / SAMBUNG ULANG DATABASE)."""
    try:
        get_db.clear()
    except Exception:
        pass
    try:
        return get_db()
    except Exception:
        return None


# ==================================================
# GAYA (CSS neo-brutalism)
# ==================================================

NB_CSS = """
.stApp { background: var(--bg); }
html, body, [class*="css"] { font-family: Arial, Helvetica, sans-serif; }

section[data-testid="stSidebar"] {
    background: var(--light);
    border-right: 3px solid var(--ink);
}
section[data-testid="stSidebar"] * { color: var(--ink); }

h1, h2, h3, h4 { color: var(--ink); font-weight: 800; }

/* Tombol */
.stButton > button,
[data-testid="stFormSubmitButton"] > button,
.stDownloadButton > button {
    background: var(--yellow);
    color: var(--ink);
    border: 2px solid var(--ink);
    border-radius: 0;
    box-shadow: 4px 4px 0 var(--ink);
    font-weight: 700;
    padding: 0.5rem 1rem;
    transition: transform .04s ease, box-shadow .04s ease;
}
.stButton > button:hover,
[data-testid="stFormSubmitButton"] > button:hover,
.stDownloadButton > button:hover {
    background: #FFE07A; color: var(--ink); border-color: var(--ink);
    transform: translate(1px, 1px);
    box-shadow: 3px 3px 0 var(--ink);
}
.stButton > button:active,
[data-testid="stFormSubmitButton"] > button:active,
.stDownloadButton > button:active {
    box-shadow: 0 0 0 var(--ink);
    transform: translate(4px, 4px);
}

/* Input */
.stTextInput input, .stNumberInput input, .stTextArea textarea {
    border: 2px solid var(--ink) !important;
    border-radius: 0 !important;
    background: var(--white) !important;
    color: var(--ink) !important;
}
/* Kolom angka tanpa tombol − / + : di decide.py kolom angka hanyalah entry
   biasa (tanpa stepper), jadi tombol bawaan Streamlit disembunyikan dan ruang
   kanannya dikembalikan ke kotak input supaya sama tinggi/lebar dengan input
   teks lainnya. Bingkai tipis kontainer (1px) juga dibuang karena tidak ada di
   input teks — kalau tidak, tampak garis/tepi tambahan di sekitar kolom angka. */
[data-testid="stNumberInputStepUp"],
[data-testid="stNumberInputStepDown"] { display: none !important; }
div[data-testid="stNumberInputContainer"] {
    border: 0 !important;
    background: transparent !important;
    padding: 0 !important;
    gap: 0 !important;
}
div[data-testid="stNumberInputContainer"] > div:has(
    > button[data-testid="stNumberInputStepUp"]) {
    display: none !important;
}
div[data-testid="stNumberInputContainer"] div[data-baseweb="input"] {
    width: 100% !important;
}
[data-testid="stNumberInput"] input {
    width: 100% !important;
    height: 38px !important;
}

div[data-baseweb="select"] > div {
    border: 2px solid var(--ink) !important;
    border-radius: 0 !important;
    background: var(--white) !important;
}
div[data-baseweb="select"] * { color: var(--ink) !important; }

/* Kartu untuk st.container(border=True) */
div[data-testid="stVerticalBlockBorderWrapper"] {
    border: 2px solid var(--ink) !important;
    box-shadow: 5px 5px 0 var(--ink) !important;
    border-radius: 0 !important;
    background: var(--white);
}

/* Tabel */
[data-testid="stDataFrame"], [data-testid="stTable"] { border: 2px solid var(--ink); }

/* Widget neo-brutalism */
.nb-logo { display: flex; align-items: center; gap: 10px; }
.nb-logo .word { font-weight: 800; font-size: 1.35rem; letter-spacing: .18em; color: var(--ink); }

.nb-stat { border: 2px solid var(--ink); box-shadow: 5px 5px 0 var(--ink);
    padding: 14px 16px; margin: 0 7px 16px 2px; min-height: 120px; }
.nb-stat .icon { display:flex; align-items:center; justify-content:center;
    width:34px; height:34px; line-height:1; background: var(--white);
    border:2px solid var(--ink); font-weight:800; font-size:1.05rem;
    margin-bottom:8px; }
.nb-stat .title { font-weight:700; font-size:.82rem; }
.nb-stat .value { font-weight:800; font-size:1.7rem; }
.nb-stat .detail { font-size:.78rem; opacity:.82; }

.nb-card { background: var(--white); border:2px solid var(--ink);
    box-shadow:5px 5px 0 var(--ink); padding:16px 18px; margin-bottom:14px; }

.nb-badge { display:inline-block; padding:2px 8px; border:1px solid var(--ink);
    font-weight:700; font-size:.76rem; margin:2px 4px 2px 0; }

.nb-eyebrow { font-weight:700; font-size:.74rem; letter-spacing:.14em;
    text-transform:uppercase; color: var(--muted); }
.nb-h1 { font-weight:800; font-size:1.7rem; color: var(--ink); margin:2px 0; }
.nb-sub { color: var(--muted); font-size:.9rem; }

.nb-hbar-wrap { margin:8px 0; }
.nb-hbar-top { display:flex; justify-content:space-between; font-weight:700; font-size:.82rem; }
.nb-hbar { height:20px; border:2px solid var(--ink); background: var(--white); margin-top:4px; }
.nb-hbar > span { display:block; height:100%; }

.nb-cal table { border-collapse:separate; border-spacing:3px 3px;
    table-layout:fixed; width:100%; }
.nb-cal th { font-weight:700; color: var(--muted); padding:0 0 2px; font-size:.68rem;
    letter-spacing:.08em; text-transform:uppercase; }
/* Sel hari biasa tanpa bingkai: di decide.py bingkai sel kosong = warna latar,
   jadi kisi hanya terlihat pada hari ini / hari bertanda. */
.nb-cal td { box-sizing:border-box; text-align:center; vertical-align:middle;
    padding:0; height:30px; font-size:.82rem; font-variant-numeric:tabular-nums;
    border:2px solid transparent; }
.nb-cal td.blank { border-color: transparent; }
.nb-cal td.today { background: var(--yellow); border:2px solid var(--ink); font-weight:800; }
.nb-cal td.marked { background: var(--pink); border:2px solid var(--ink); font-weight:800; }

/* Tombol navigasi bulan: kotak 34x34 dengan panah tepat di tengah */
.st-key-cal_prev button, .st-key-cal_next button {
    width:34px !important; height:34px; min-height:34px; padding:0 !important;
    margin:0 auto; display:flex; align-items:center; justify-content:center;
    box-shadow:3px 3px 0 var(--ink);
}
.st-key-cal_prev button p, .st-key-cal_next button p {
    margin:0; width:100%; text-align:center; line-height:1; font-size:1.05rem;
}

/* ============ TEMA-PROOF: teks selalu terbaca di Light maupun Dark ============ */
[data-testid="stAppViewContainer"] { color-scheme: light; }

header[data-testid="stHeader"] { background: var(--bg); }
header[data-testid="stHeader"] *,
header[data-testid="stHeader"] svg { color: var(--ink) !important; fill: var(--ink) !important; }
[data-testid="stToolbar"] { color: var(--ink) !important; }
/* Tombol Deploy/menu Streamlit di bilah atas disembunyikan: aplikasi desktop
   decide.py tidak punya bilah atas sama sekali. */
[data-testid="stToolbar"] { display: none !important; }

/* Label widget bawaan (EMAIL, PASSWORD, NAMA LENGKAP, dst) */
[data-testid="stWidgetLabel"] p,
[data-testid="stWidgetLabel"] label,
label[data-testid="stWidgetLabel"] { color: var(--ink) !important; font-weight: 700; }

/* Teks isi halaman (termasuk judul di dalam markdown) */
[data-testid="stMarkdownContainer"] { color: var(--ink) !important; }
[data-testid="stMarkdownContainer"] p,
[data-testid="stMarkdownContainer"] li,
[data-testid="stMarkdownContainer"] a,
[data-testid="stMarkdownContainer"] h1,
[data-testid="stMarkdownContainer"] h2,
[data-testid="stMarkdownContainer"] h3,
[data-testid="stMarkdownContainer"] h4,
[data-testid="stMarkdownContainer"] h5,
[data-testid="stMarkdownContainer"] h6,
[data-testid="stMarkdownContainer"] th,
[data-testid="stMarkdownContainer"] td,
[data-testid="stMarkdownContainer"] label { color: var(--ink) !important; }

/* Teks kecil / caption bawaan Streamlit */
[data-testid="stCaptionContainer"] { color: var(--muted) !important; }
[data-testid="stCaptionContainer"] p,
[data-testid="stCaptionContainer"] span { color: var(--muted) !important; }

/* Popover sidebar (Notifikasi) & panelnya */
[data-testid="stPopoverButton"] {
    background: var(--white) !important;
    border: 2px solid var(--ink) !important;
    border-radius: 0 !important;
    box-shadow: 3px 3px 0 var(--ink) !important;
    font-weight: 700;
}
[data-testid="stPopoverButton"] * { color: var(--ink) !important; fill: var(--ink) !important; }
[data-testid="stPopoverBody"] {
    background: var(--white) !important;
    border: 2px solid var(--ink) !important;
    border-radius: 0 !important;
}
[data-testid="stPopoverBody"] * { color: var(--ink) !important; }

/* Sidebar selalu gelap di atas latar terang */
section[data-testid="stSidebar"] * { color: var(--ink) !important; }

/* Komponen neo-brutalism kita */
.nb-h1, .nb-logo .word, .nb-stat *, .nb-card *,
.nb-badge, .nb-hbar-wrap *, .nb-cal td { color: var(--ink) !important; }
.nb-stat .detail { opacity: 1; }
.nb-eyebrow, .nb-sub, .nb-cal th,
.nb-card .nb-eyebrow, .nb-card .nb-sub { color: var(--muted) !important; }

/* Kartu stat: bayangan tebal tidak terpotong kolom */
[data-testid="stColumn"], [data-testid="column"] { overflow: visible !important; }

/* Progress bar terlihat jelas di latar krem (lapis dasar putih, isian ink) */
[data-testid="stProgress"] [data-baseweb="progress-bar"] > div,
[data-testid="stProgress"] div[role="progressbar"] > div {
    background: var(--white) !important;
    border: 2px solid var(--ink) !important;
}
[data-testid="stProgress"] [data-baseweb="progress-bar"] > div > div,
[data-testid="stProgress"] div[role="progressbar"] > div > div {
    background: var(--white) !important;
    overflow: hidden !important;
}
[data-testid="stProgress"] [data-baseweb="progress-bar"] > div > div > div,
[data-testid="stProgress"] div[role="progressbar"] > div > div > div,
[data-testid="stProgress"] [data-baseweb="progress-bar"] > div > div > * {
    background: var(--green) !important;
}
[data-testid="stProgress"] [data-baseweb="progress-bar"] > div,
[data-testid="stProgress"] div[role="progressbar"] > div { height: 24px !important; }
/* DOM Streamlit 1.68+: isian bar adalah anak [data-testid="stProgressBarTrack"]
   dan digeser dengan transform, jadi warnanya harus dipaksa hijau dengan
   pemilih yang lebih spesifik daripada aturan track putih di atas. */
[data-testid="stProgress"] div[role="progressbar"] div[data-testid="stProgressBarTrack"] > div {
    background: var(--green) !important;
}

/* ==========================================================================
   Semua aturan di bawah bersifat TAMBAHAN; aturan di atas dipertahankan apa
   adanya karena dikunci oleh berkas uji (_verify_tmp/test_decide_web.py).
   Padanan istilah:
     self.card(parent, warna)  -> st.container(key="card_...")
     NeoButton(bg=warna)       -> st.container(key="btn_<warna>_...") + button
     ShadowBox(offset 4..10px)-> box-shadow: Npx Npx 0 var(--ink)
   ========================================================================== */

/* -- Kartu: padanan self.card() (border 2px ink + hard shadow 5px) -------- */
[class*="st-key-card_"] {
    background: var(--white);
    border: 2px solid var(--ink);
    box-shadow: 5px 5px 0 var(--ink);
    padding: 14px 18px;
    margin: 0 6px 16px 2px;
    overflow: visible;
}
[class*="st-key-card_yellow_"] { background: var(--yellow) !important; }
[class*="st-key-card_lavender_"] { background: var(--lavender) !important; }
[class*="st-key-card_flat_"] { padding: 10px 12px; }
[class*="st-key-card_deep_"] { box-shadow: 10px 10px 0 var(--ink) !important; }
[class*="st-key-card_none_"] { background: none !important; border: none !important;
    box-shadow: none !important; padding: 0 !important; margin: 0 !important; }

/* -- Tombol berwarna: padanan NeoButton(bg=...) -------------------------- */
[class*="st-key-btn_"] [data-testid="stWidgetLabel"] { display: none; }
[class*="st-key-btn_"] button { font-weight: 700; }
[class*="st-key-btn_lav_"] button { background: var(--lavender) !important; }
[class*="st-key-btn_yellow_"] button { background: var(--yellow) !important; }
[class*="st-key-btn_white_"] button { background: var(--white) !important; }
[class*="st-key-btn_mint_"] button { background: var(--mint) !important; }
[class*="st-key-btn_pink_"] button { background: var(--pink) !important; }
[class*="st-key-btn_blue_"] button { background: var(--blue) !important; }
[class*="st-key-btn_green_"] button { background: var(--green) !important; }
[class*="st-key-btn_wide_"] button { width: 100%; }
/* Tombol gaya tautan teks (desktop: "Belum punya akun? Daftar sekarang") */
[class*="st-key-btn_link_"] button {
    background: transparent !important;
    border-color: transparent !important;
    box-shadow: none !important;
    justify-content: flex-start;
    padding-left: 2px;
}
[class*="st-key-btn_link_"] button:hover {
    transform: none; box-shadow: none !important; background: transparent !important;
}
[class*="st-key-btn_link_"] button p { text-decoration: underline; }

/* -- Panel lavender & balok dekoratif (welcome / login / register) ------- */
.nb-panel { background: var(--lavender); border: 2px solid var(--ink);
    padding: 30px 34px 34px; height: 100%; }
.nb-panel .head { font-weight: 800; font-size: 2.1rem; line-height: 1.12;
    margin: 54px 0 26px; color: var(--ink); }
.nb-sticker { display: flex; align-items: center; gap: 12px; border: 2px solid var(--ink);
    padding: 10px 16px; margin-bottom: 12px; font-weight: 700; font-size: .95rem;
    box-shadow: 5px 5px 0 var(--ink); max-width: 400px; color: var(--ink); }
.nb-blobs { position: fixed; inset: 0; pointer-events: none; z-index: 0; }
.nb-blobs span { position: absolute; border: 3px solid var(--ink); display: block; }

/* -- Sidebar: kartu lavender mengambang (padanan ShadowBox lavender) ---- */
section[data-testid="stSidebar"] { background: var(--bg); border-right: none; }
div[data-testid="stSidebarContent"] {
    background: var(--lavender);
    border: 2px solid var(--ink);
    box-shadow: 7px 7px 0 var(--ink);
    margin: 16px 12px 18px 14px;
    padding: 12px 12px 16px;
    overflow: visible;
    /* Kartu sidebar setinggi jendela (decide.py: frame sidebar fill="both",
       expand=True) dan tidak ikut menggulir (padanan grid_propagate(False)). */
    min-height: calc(100vh - 34px);
}

/* -- Sidebar TIDAK BOLEH lenyap -----------------------------------------
   Perbaikan keluhan "sidebar diciutkan lalu mau dibesarkan malah hilang":
   Streamlit menyimpan status lipatnya sendiri dan menyembunyikan sidebar
   dengan `transform: translateX(-300px)` + lebar 0 — aktif otomatis saat
   jendela menyempit atau saat tombol lipat bawaan diklik, dan status itu ikut
   terpakai ulang pada setiap run sehingga sidebar bisa lenyap walau tombol
   « Ciutkan / » milik aplikasi belum pernah ditekan.
   Dua lapis penangkal:
     1) kapan pun Streamlit menganggap sidebar terbuka (aria-expanded="true"),
        geser-sembunyi itu dinetralkan;
     2) di lebar desktop (>= 790px — ambang tempat Streamlit memakai tata letak
        desktop, diukur dari bundelnya) lebar minimum dikunci 300px dan tombol
        lipat bawaan disembunyikan, sehingga status lipat sepenuhnya milik
        tombol « Ciutkan / » aplikasi (padanan toggle_sidebar() decide.py).
   Pada jendela sempit (< 790px) aturan (2) tidak dipakai supaya sidebar tetap
   bisa dibuka-tutup sebagai panel geser bawaan Streamlit. */
section[data-testid="stSidebar"][aria-expanded="true"] {
    transform: none !important;
    margin-left: 0 !important;
    visibility: visible !important;
}
@media (min-width: 790px) {
    section[data-testid="stSidebar"] {
        transform: none !important;
        margin-left: 0 !important;
        visibility: visible !important;
        min-width: 300px !important;
    }
    [data-testid="stSidebarCollapseButton"],
    [data-testid="stSidebarCollapsedControl"],
    [data-testid="collapsedControl"] { display: none !important; }
}

/* -- Menu navigasi: radio jadi blok (aktif kuning + border ink) --------- */
.st-key-nav [data-testid="stWidgetLabel"] { display: none; }
.st-key-nav [role="radiogroup"] { display: flex; flex-direction: column; gap: 6px; }
.st-key-nav label[data-baseweb="radio"] {
    display: flex; align-items: center; gap: 10px; width: 100%;
    border: 2px solid transparent; border-radius: 0;
    padding: 8px 12px; margin: 0; background: transparent;
    font-weight: 700; cursor: pointer;
}
.st-key-nav label[data-baseweb="radio"] > div:first-child { display: none; }
.st-key-nav label[data-baseweb="radio"]:hover { background: #D1C6FF; border-color: #D1C6FF; }
.st-key-nav label[data-baseweb="radio"]:has(input:checked) {
    background: var(--yellow); border-color: var(--ink);
}
.st-key-nav label[data-baseweb="radio"] p { font-weight: 700; }

/* -- DOM Streamlit 1.68+ : radio tanpa data-baseweb. Label memakai
      data-testid="stRadioOption" dan penanda aktif ada di data-selected,
      sehingga pemilih versi lama tidak cocok dan perlu aturan setara. --- */
.st-key-nav [role="radiogroup"] label[data-testid="stRadioOption"] {
    display: flex; align-items: center; gap: 10px; width: 100%;
    border: 2px solid transparent; border-radius: 0;
    padding: 8px 12px; margin: 0; background: transparent;
    font-weight: 700; cursor: pointer;
}
.st-key-nav [role="radiogroup"] label[data-testid="stRadioOption"] > div > div:first-child {
    display: none;                     /* bulatan radio bawaan */
}
.st-key-nav [role="radiogroup"] label[data-testid="stRadioOption"]:hover {
    background: #D1C6FF; border-color: #D1C6FF;
}
.st-key-nav [role="radiogroup"] label[data-testid="stRadioOption"][data-selected="true"] {
    background: var(--yellow); border-color: var(--ink);
}
.st-key-nav [role="radiogroup"] label[data-testid="stRadioOption"] p {
    font-weight: 700;
}
[data-testid="stSidebar"] hr { border: none; border-top: 2px solid var(--ink); margin: 12px 0; }
.st-key-notif [data-testid="stPopoverButton"] { background: var(--pink) !important; }

/* -- Filter kategori: radio horizontal bergaya tab --------------------- */
.st-key-filter [data-testid="stWidgetLabel"] { display: none; }
.st-key-filter [role="radiogroup"] { display: flex; flex-wrap: wrap; gap: 8px; }
.st-key-filter label[data-baseweb="radio"] {
    display: flex; align-items: center; gap: 8px;
    border: 2px solid transparent; background: var(--white);
    padding: 4px 12px; margin: 0; font-weight: 700; font-size: .82rem;
    box-shadow: none; cursor: pointer;
}
.st-key-filter label[data-baseweb="radio"] > div:first-child { display: none; }
.st-key-filter label[data-baseweb="radio"]:hover {
    background: var(--light); border-color: #D1C6FF;
}
/* Tab aktif kuning + border ink; tab lain polos seperti label di decide.py. */
.st-key-filter label[data-baseweb="radio"]:has(input:checked) {
    background: var(--yellow); border-color: var(--ink);
}
.st-key-filter label[data-baseweb="radio"] p { font-weight: 700; }

/* -- DOM Streamlit 1.68+ : tab filter (data-testid="stRadioOption"). --- */
.st-key-filter [role="radiogroup"] label[data-testid="stRadioOption"] {
    display: flex; align-items: center; gap: 8px;
    border: 2px solid transparent; background: var(--white);
    padding: 4px 12px; margin: 0; font-weight: 700; font-size: .82rem;
    box-shadow: none; cursor: pointer;
}
.st-key-filter [role="radiogroup"] label[data-testid="stRadioOption"] > div > div:first-child {
    display: none;
}
.st-key-filter [role="radiogroup"] label[data-testid="stRadioOption"]:hover {
    background: var(--light); border-color: #D1C6FF;
}
.st-key-filter [role="radiogroup"] label[data-testid="stRadioOption"][data-selected="true"] {
    background: var(--yellow); border-color: var(--ink);
}
.st-key-filter [role="radiogroup"] label[data-testid="stRadioOption"] p {
    font-weight: 700;
}

/* -- Tabel gaya Treeview (decide.py): header kuning + border ink -------- */
.nb-table-scroll { overflow: auto; max-height: 420px; border: 2px solid var(--ink);
    background: var(--white); }
.nb-table { width: 100%; border-collapse: collapse; }
.nb-table th { position: sticky; top: 0; background: var(--yellow);
    border: 1px solid var(--ink); border-top: none; text-align: left;
    padding: 8px 10px; font-weight: 800; font-size: .82rem;
    color: var(--ink) !important; }
.nb-table td { border: 1px solid #E3DCC8; padding: 7px 10px; font-size: .85rem;
    font-variant-numeric: tabular-nums; color: var(--ink) !important; }
.nb-table tbody tr:nth-child(even) td { background: var(--light); }
.nb-table tbody tr:hover td { background: var(--blue2); }
.nb-empty { padding: 18px; font-weight: 700; color: var(--muted) !important; }

/* -- Chip legenda donat (padanan legenda kanvas decide.py) ------------- */
.nb-legend { display: flex; flex-wrap: wrap; gap: 6px 18px; margin: 8px 0 0; }
.nb-legend .item { display: flex; align-items: center; gap: 7px;
    font-size: .82rem; font-weight: 700; }
.nb-legend .chip { width: 12px; height: 12px; border: 2px solid var(--ink);
    display: inline-block; flex: none; }
/* Legenda tegak (dipakai di samping donat, seperti draw_donut decide.py yang
   menggambar chip legenda di kanan donat). */
.nb-legend--col { flex-direction: column; gap: 6px; margin: 0; }
/* Angka total di tengah lubang donat (padanan create_text di draw_donut).
   Ditumpuk di atas grafik dengan margin negatif agar tidak menggeser tata
   letak. Jarak antar-elemen kolom donat dinolkan lebih dulu supaya offset
   -145px (tinggi grafik 230px, titik tengah donat = 10px di atas titik tengah
   elemen, lalu angka total ditempatkan 6px di atas titik tengah donat seperti
   create_text(cx, cy - 6) decide.py) tepat, dan tidak bergantung pada nilai
   `gap` bawaan Streamlit yang bisa berbeda antar versi. */
.st-key-card_chart_donut [data-testid="stColumn"] [data-testid="stVerticalBlock"],
.st-key-card_chart_donut [data-testid="column"] [data-testid="stVerticalBlock"] {
    gap: 0;
}
.nb-donut-center { text-align: center; position: relative; z-index: 2;
    pointer-events: none; margin-top: -145px; line-height: 1.15; }
.nb-donut-center b { font-size: 1.5rem; }
.nb-donut-center span { display: block; font-size: .68rem; color: var(--muted);
    font-weight: 700; }

/* -- Kartu statistik ala decide.py: ikon kiri (kotak putih), teks kanan -- */
.nb-stat { min-height: 100px; padding: 15px 16px; }
.nb-stat .top { display: flex; align-items: center; gap: 14px; }
.nb-stat .info { flex: 1; min-width: 0; }
.nb-stat .icon { width: 40px; height: 40px; font-size: 1.05rem;
    margin-bottom: 0; flex: none; }
.nb-stat .value { font-size: 1.5rem; line-height: 1.15; margin: 2px 0 0; }
.nb-stat .title { font-size: .82rem; }
.nb-stat .detail { font-size: .78rem; opacity: .82; }

/* -- Judul kartu (menggantikan **tebal** bawaan markdown) -------------- */
/* Judul kartu: judul di kiri, keterangan kecil rata kanan (decide.py:
   lbl(...).pack(side="left") + lbl(...).pack(side="right")). */
.nb-card-title { font-weight: 800; font-size: .98rem; color: var(--ink);
    display: flex; justify-content: space-between; align-items: baseline;
    gap: 10px; }
.nb-card-title .count { font-weight: 700; font-size: .84rem; color: var(--muted);
    text-align: right; }

/* -- Bayangan 8px (kartu login/register di decide.py) ------------------ */
[class*="st-key-card_box_"] { box-shadow: 8px 8px 0 var(--ink) !important; }

/* -- Tombol submit form berwarna (padanan NeoButton di dalam form) ----- */
/* Dua lapis selektor: (1) kartu formulir — stabil karena memakai key milik
   aplikasi sendiri; (2) pola bawaan Streamlit "FormSubmitter:<form>-<label>"
   sebagai cadangan. Jadi warna tombol tidak hilang walau Streamlit mengubah
   penamaan internalnya di versi lain. */
[class*="st-key-card_sim_form"] [data-testid="stFormSubmitButton"] button,
[class*="st-key-card_box_register"] [data-testid="stFormSubmitButton"] button,
[class*="st-key-FormSubmitter-register_form"] button,
[class*="st-key-FormSubmitter-sim_form"] button { background: var(--lavender) !important; }
/* Tombol "+ TAMBAH" di halaman Data Mahasiswa kini tombol biasa (bukan submit
   form: formnya dihapus agar tombolnya kecil dan sebaris dengan EDIT/HAPUS/
   BERSIHKAN seperti decide.py). */

/* -- Bilah atas: padanan build_topbar() decide.py ---------------------- */
/* Kotak pencarian (ikon ⌕ + hint "Enter untuk cari" rata kanan), tombol
   notifikasi pink, lalu kartu profil. Tombol "Keluar" duduk di dalam kartu
   profil karena versi web harus punya jalan keluar — aplikasi desktop cukup
   ditutup jendelanya. */
.st-key-search [data-testid="stTextInputRootElement"],
.st-key-search div[data-baseweb="input"] {
    display: flex; align-items: center;
    background: var(--white) !important;
    border: 2px solid var(--ink) !important;
    border-radius: 0 !important;
    box-shadow: 5px 5px 0 var(--ink) !important;
    min-height: 54px; padding: 0 12px !important;
}
.st-key-search [data-testid="stTextInputRootElement"]::before,
.st-key-search div[data-baseweb="input"]::before {
    content: "⌕"; flex: none; margin-right: 8px;
    font-size: 1.2rem; font-weight: 800;
}
.st-key-search [data-testid="stTextInputRootElement"]::after,
.st-key-search div[data-baseweb="input"]::after {
    content: "Enter untuk cari"; flex: none; margin-left: 10px;
    font-size: .7rem; font-weight: 700; color: var(--muted);
}
.st-key-search [data-baseweb="base-input"] { flex: 1; min-width: 0; }
.st-key-search input {
    flex: 1; width: 100%; min-width: 0;
    border: 0 !important; background: transparent !important;
    height: 44px !important; padding: 0 !important;
}
/* Susunan bilah atas: kotak cari melar, tombol notifikasi dan kartu profil
   selebar isinya (grid, bukan kolom proporsional). Dengan begitu kartu profil
   tidak pernah terpotong/terdorong keluar layar saat jendela menyempit. */
.st-key-topbar [data-testid="stHorizontalBlock"],
.st-key-topbar [data-testid="horizontalBlock"] {
    display: grid !important;
    grid-template-columns: minmax(0, 1fr) auto auto;
    gap: 10px; align-items: start;
}
.st-key-topbar [data-testid="stColumn"],
.st-key-topbar [data-testid="column"] {
    width: auto !important; flex: none !important; min-width: 0 !important;
    justify-self: stretch;
}
.st-key-search div[data-baseweb="input"] { min-width: 0 !important; }
/* Hint "Enter untuk cari" dilepas saat jendela sempit supaya isian cari tetap
   punya ruang (padanan label yang hanya tampil saat bilah cukup lebar). */
@media (max-width: 1050px) {
    .st-key-search [data-testid="stTextInputRootElement"]::after,
    .st-key-search div[data-baseweb="input"]::after { content: none; }
    .nb-profile-name { max-width: 120px; }
}
.st-key-notif [data-testid="stPopoverButton"] {
    min-height: 54px; justify-content: center; font-weight: 800;
}
.st-key-notif [data-testid="stPopoverButton"] p { white-space: nowrap; }
/* Panah buka-tutup bawaan popover tidak ada di tombol notifikasi decide.py. */
.st-key-notif [data-testid="stPopoverButton"] [aria-hidden="true"] {
    display: none !important;
}
/* Kartu profil bilah atas. Dahulu isinya memakai white-space:nowrap sehingga
   saat jendela menyempit kartu memanjang keluar kolom dan namanya terpotong
   (hanya sebagian huruf yang terlihat). Sekarang kolom kartu selebar isinya
   dan nama dipotong rapi dengan elipsis. */
.st-key-card_flat_profile {
    padding: 8px 12px;
    margin-right: 10px !important;    /* ruang untuk bayangan 5px */
    margin-bottom: 4px !important;
    min-width: 0;
}
/* Streamlit memasang margin-bottom: -16px pada wadah markdown (ganti rugi
   jarak antar-elemen). Di kartu pendek seperti kartu profil margin itu membuat
   baris "Mahasiswa" terpotong oleh tepi kartu, jadi di sini dinolkan. */
.st-key-card_flat_profile [data-testid="stMarkdownContainer"],
.st-key-card_flat_profile .stMarkdown,
.st-key-card_flat_profile > div { margin-bottom: 0 !important; overflow: visible; }
.nb-profile-row { display: flex; align-items: center; gap: 10px; min-width: 0; }
.nb-profile-avatar {
    width: 34px; height: 34px; border-radius: 50%; flex: none;
    background: var(--lavender); border: 2px solid var(--ink);
    display: flex; align-items: center; justify-content: center;
    font-weight: 800; line-height: 1;
}
.nb-profile-text { min-width: 0; }
.nb-profile-name {
    font-weight: 800; font-size: .9rem; line-height: 1.25;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    max-width: 190px;
}
.nb-profile-role {
    font-size: .74rem; line-height: 1.25; color: var(--muted) !important;
    white-space: nowrap;
}
/* Tautan "Keluar" sejajar kotak kartu profil (margin kanan sama 10px) supaya
   teksnya benar-benar berada di tengah bawah kartu, bukan tergeser. */
.st-key-btn_link_topbar_keluar { margin-right: 10px !important; }
.st-key-btn_link_topbar_keluar button {
    padding: 0 !important; margin: 0 !important; min-height: 0 !important;
    justify-content: center !important; padding-left: 0 !important;
}
.st-key-btn_link_topbar_keluar button p { font-size: .82rem; }

/* -- Tinggi kartu/tabel mengikuti tinggi jendela (padanan Treeview yang
      dipasang fill="both", expand=True di decide.py) ------------------- */
.st-key-card_list_students .nb-table-scroll {
    min-height: calc(100vh - 430px); max-height: calc(100vh - 430px);
}
.st-key-card_history_table .nb-table-scroll {
    min-height: calc(100vh - 320px); max-height: calc(100vh - 320px);
}
.st-key-card_sim_form, .st-key-card_yellow_guide {
    min-height: calc(100vh - 330px);
}

/* -- Tombol « Ciutkan / » polos (di decide.py ini label biasa) --------- */
.st-key-nav_collapse button, .st-key-nav_expand button {
    background: transparent !important; border: 0 !important;
    box-shadow: none !important; font-weight: 800 !important;
    color: var(--ink) !important;
}
.st-key-nav_collapse button:hover, .st-key-nav_expand button:hover {
    background: transparent !important; box-shadow: none !important;
    transform: none !important;
}
"""

# Gaya tambahan saat sidebar diciutkan (padanan toggle_sidebar() di decide.py:
# lebar kartu 236 -> 84, logo tanpa kata DECIDE, label menu rata tengah,
# kartu Tips Keputusan disembunyikan).
NB_CSS_COLLAPSED = """
section[data-testid="stSidebar"],
section[data-testid="stSidebar"][aria-expanded] {
    min-width: 118px !important; width: 118px !important;
}
div[data-testid="stSidebarContent"] {
    margin: 16px 6px 18px 8px !important; padding: 10px 6px 12px !important;
}
.st-key-nav label[data-baseweb="radio"],
.st-key-nav [role="radiogroup"] label[data-testid="stRadioOption"] {
    justify-content: center; padding: 8px 2px;
}
/* Hanya ikon yang tampil (decide.py memotong label pada lebar 84px). */
.st-key-nav [role="radiogroup"] label[data-baseweb="radio"] > div {
    display: none !important;
}
.st-key-nav [role="radiogroup"] label[data-testid="stRadioOption"] > div > div {
    display: none !important;
}
.st-key-nav [role="radiogroup"] label::before {
    font-size: 1.1rem; line-height: 1.2; font-weight: 800;
}
.st-key-nav [role="radiogroup"] > label:nth-child(1)::before,
.st-key-nav [role="radiogroup"] > div:nth-child(1) label::before { content: "▤"; }
.st-key-nav [role="radiogroup"] > label:nth-child(2)::before,
.st-key-nav [role="radiogroup"] > div:nth-child(2) label::before { content: "✎"; }
.st-key-nav [role="radiogroup"] > label:nth-child(3)::before,
.st-key-nav [role="radiogroup"] > div:nth-child(3) label::before { content: "☰"; }
.st-key-nav [role="radiogroup"] > label:nth-child(4)::before,
.st-key-nav [role="radiogroup"] > div:nth-child(4) label::before { content: "◷"; }
.st-key-nav [role="radiogroup"] > label:nth-child(5)::before,
.st-key-nav [role="radiogroup"] > div:nth-child(5) label::before { content: "◔"; }
.st-key-nav [role="radiogroup"] > label:nth-child(6)::before,
.st-key-nav [role="radiogroup"] > div:nth-child(6) label::before { content: "⚙"; }
/* Hanya kartu Tips Keputusan yang disembunyikan saat sidebar diciutkan
   (padanan `if not self.collapsed` di decide.py). Kotak pencarian, notifikasi,
   dan profil kini tinggal di bilah atas, jadi tidak ikut disembunyikan. */
.st-key-card_yellow_tips { display: none; }
"""



def inject_css():
    # Seluruh palet C diekspor sebagai variabel CSS supaya warna seperti
    # --green/--blue2 tersedia (sebelumnya hanya sebagian yang didaftarkan).
    colors = "".join(f"--{name}:{value};" for name, value in C.items())
    root = ":root{" + colors + "}"
    st.markdown("<style>" + root + NB_CSS + "</style>", unsafe_allow_html=True)
    if st.session_state.get("collapsed"):
        # Sidebar menyempit saat diciutkan (lihat toggle_sidebar di decide.py).
        st.markdown("<style>" + NB_CSS_COLLAPSED + "</style>",
                    unsafe_allow_html=True)


# ==================================================
# HELPER TAMPILAN (HTML neo-brutalism)
# ==================================================

def logo_html(size=34, icon_only=False, center=False):
    """Logo DECIDE (padanan Logo.draw() di decide.py).

    Kotak kuning bertepi ink dengan bayangan hitam tergeser, dan tiga garis
    keputusan dari titik bawah ke tengah lalu bercabang dua (berujung panah,
    sama dengan create_line(arrow=tk.LAST) di decide.py).
    """
    word = "" if icon_only else '<span class="word">DECIDE</span>'
    justify = "justify-content:center;" if center else ""
    marker = (
        f'<defs><marker id="nb-arrow" viewBox="0 0 8 8" refX="8" refY="4" '
        f'markerWidth="7" markerHeight="7" markerUnits="userSpaceOnUse" '
        f'orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="{INK}"/></marker></defs>'
    )
    return (
        f'<div class="nb-logo" style="{justify}">'
        f'<svg width="{size}" height="{size}" viewBox="0 0 38 38">'
        f"{marker}"
        f'<rect x="5.5" y="5.5" width="30" height="30" fill="{INK}"/>'
        f'<rect x="2" y="2" width="30" height="30" fill="{C["yellow"]}" '
        f'stroke="{INK}" stroke-width="3"/>'
        f'<line x1="17" y1="29" x2="17" y2="17" stroke="{INK}" stroke-width="3"/>'
        f'<line x1="17" y1="17" x2="7" y2="7" stroke="{INK}" stroke-width="3" '
        f'marker-end="url(#nb-arrow)"/>'
        f'<line x1="17" y1="17" x2="27" y2="7" stroke="{INK}" stroke-width="3" '
        f'marker-end="url(#nb-arrow)"/>'
        f'</svg>{word}</div>'
    )


def stat_card(color, icon, title, value, detail):
    """Kartu statistik (padanan kartu 2 kolom di decide.py).

    Ikon di kotak putih bertepi ink di kiri, judul/nilai/rincian di kanan.
    """
    icon_html = f'<div class="icon">{icon}</div>' if icon else ""
    detail_html = f'<div class="detail">{detail}</div>' if detail else ""
    return (
        f'<div class="nb-stat" style="background:{color};">'
        f'<div class="top">{icon_html}'
        f'<div class="info"><div class="title">{title}</div>'
        f'<div class="value">{value}</div>{detail_html}</div></div>'
        f'</div>'
    )


def card(key):
    """Kartu neo-brutalism: padanan self.card() di decide.py.

    Nama kunci menentukan gaya (lihat CSS `[class*="st-key-card_"]`):
    `card("x")` = putih, `card("yellow_x")` = kuning, `card("flat_x")` = padat,
    `card("deep_x")` = bayangan 10px, `card("none_x")` = tanpa bingkai.
    """
    return st.container(key="card_" + key)


def btn_zone(name, color="yellow"):
    """Zona tombol berwarna: padanan NeoButton(bg=warna) di decide.py."""
    return st.container(key="btn_{}_{}".format(color, name))


def card_title(title, note=""):
    """Judul kartu + keterangan kecil di kanan (padanan lbl(..., True))."""
    tail = f'<span class="count">{note}</span>' if note else ""
    return f'<div class="nb-card-title">{title} {tail}</div>'


def blobs(blocks):
    """Balok dekoratif latar (padanan tk.Frame(...).place(relx=...) di
    show_welcome/show_register decide.py)."""
    spans = "".join(
        f'<span style="left:{relx * 100:.1f}%;top:{rely * 100:.1f}%;'
        f'width:{size}px;height:{size}px;background:{color};"></span>'
        for relx, rely, color, size in blocks
    )
    st.markdown(f'<div class="nb-blobs">{spans}</div>', unsafe_allow_html=True)


def nb_table(headers, rows, note=""):
    """Tabel gaya Treeview decide.py: header kuning, baris berpola.

    Dipakai sebagai pengganti st.dataframe agar tampilannya sama dengan
    aplikasi desktop (kanvas data Streamlit tidak bisa ditata CSS).
    """
    if not rows:
        body = f'<div class="nb-empty">{note or "Belum ada data."}</div>'
        return f'<div class="nb-table-scroll">{body}</div>'
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return (
        f'<div class="nb-table-scroll"><table class="nb-table">'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def donut_legend(counts, column=False):
    """Legenda chip di samping donat (padanan legend di decide.py).

    `column=True` menyusun chip tegak (dipakai saat legenda diletakkan di
    sebelah kanan donat, sama seperti tata letak draw_donut desktop).
    """
    items = "".join(
        f'<div class="item"><span class="chip" style="background:{color};">'
        f"</span>{name} ({n})</div>"
        for color, n, name in counts
    )
    cls = "nb-legend nb-legend--col" if column else "nb-legend"
    return f'<div class="{cls}">{items}</div>'


def riwayat_csv(rows):
    """CSV riwayat ulangan ekspor decide.py (UTF-8 BOM agar rapi di Excel)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Mahasiswa", "NIM", "Organisasi", "Skor", "Rekomendasi",
                     "Tanggal"])
    for s in rows:
        writer.writerow([s["nama"], s["nim"], s["organisasi"], s["score"],
                         s["result"], fmt_dt(s["created_at"])])
    return buffer.getvalue().encode("utf-8-sig")



def badge(text, color):
    return f'<span class="nb-badge" style="background:{color};">{text}</span>'


def page_header(eyebrow, title, subtitle):
    st.markdown(
        f'<div class="nb-eyebrow">{eyebrow}</div>'
        f'<div class="nb-h1">{title}</div>'
        f'<div class="nb-sub">{subtitle}</div>',
        unsafe_allow_html=True,
    )


def hbar(label, percent, color):
    percent = max(0, min(100, int(round(percent))))
    st.markdown(
        f'<div class="nb-hbar-wrap">'
        f'<div class="nb-hbar-top"><span>{label}</span><span>{percent}%</span></div>'
        f'<div class="nb-hbar"><span style="width:{percent}%;background:{color};"></span></div>'
        f'</div>',
        unsafe_allow_html=True,
    )


def profile_html(user):
    """Kartu profil bilah atas (padanan bagian profil build_topbar decide.py).

    Memakai kelas .nb-profile-* agar tata letaknya rapi: avatar bulat, nama
    tebal, dan peran "Mahasiswa" di bawahnya. Nama dipotong dengan elipsis bila
    ruang sempit (dulu kartu ini memanjang keluar kolom dan namanya cuma
    terlihat sebagian), dan di-escape supaya nama bertanda `<` tidak merusak
    HTML kartu.
    """
    nama = (user or {}).get("nama") or "Mahasiswa"
    nama_esc = html.escape(nama)
    return (
        '<div class="nb-profile-row">'
        f'<div class="nb-profile-avatar">{html.escape(nama[:1].upper())}</div>'
        '<div class="nb-profile-text">'
        f'<div class="nb-profile-name" title="{nama_esc}">{nama_esc}</div>'
        '<div class="nb-profile-role">Mahasiswa</div>'
        "</div></div>"
    )


def tips_html():
    """Isi kartu Tips Keputusan (khusus aplikasi desktop decide.py)."""
    return (
        '<div style="text-align:center;">'
        '<div style="font-size:1.7rem;font-weight:800;line-height:1;">★</div>'
        '<div style="font-weight:800;margin-top:4px;">Tips Keputusan</div>'
        '<div style="font-size:.76rem;margin-top:4px;">Skor hanyalah alat bantu'
        "<br>pertimbangan, bukan<br>keputusan mutlak.</div>"
        "</div>"
    )


# ==================================================
# STATE & NAVIGASI
# ==================================================

def toggle_sidebar():
    """Ciutkan/perluas kartu sidebar (padanan toggle_sidebar di decide.py)."""
    st.session_state.collapsed = not st.session_state.collapsed
    st.rerun()


def init_state():
    ss = st.session_state
    ss.setdefault("user", None)
    ss.setdefault("auth_page", "welcome")
    ss.setdefault("menu", "overview")
    ss.setdefault("nav", NAV_LABELS[0])
    # Titipan navigasi dari tombol: dipasang ke `nav` di show_app SEBELUM
    # radio sidebar dibuat (lihat komentar di go()).
    ss.setdefault("pending_nav", None)
    ss.setdefault("result", None)
    # Sidebar diciutkan (padanan self.collapsed di decide.py).
    ss.setdefault("collapsed", False)
    # Penanda BERSIHKAN: kunci widget formulir digeser agar kolom terisi ulang.
    ss.setdefault("form_reset", 0)
    # Baris tabel yang dipilih (padanan klik baris Treeview di decide.py).
    # Streamlit tidak bisa mengklik baris tabel HTML, jadi pilihan baris
    # disimpan lewat pemilih baris yang hanya tampil bila ada data.
    ss.setdefault("picked_student", None)
    ss.setdefault("picked_sim", None)
    ss.setdefault("student_index", {})
    ss.setdefault("sim_index", {})
    # Perintah "buang pilihan baris": dipasang di awal halaman sebelum widget
    # pemilih diciptakan (lihat page_students/page_history).
    ss.setdefault("clear_pick", False)
    today = date.today()
    ss.setdefault("cal_year", today.year)
    ss.setdefault("cal_month", today.month)


def go(page_key):
    """Pindah halaman dashboard (dipakai tombol & radio sidebar).

    JANGAN menulis `st.session_state.nav` di sini: widget sidebar
    (`st.radio(..., key="nav")`) sudah dibuat lebih dulu pada run ini, dan
    Streamlit menolak penulisan session_state milik widget setelah widgetnya
    dibuat (`StreamlitWidgetAlreadyInstantiatedError` pada Streamlit baru,
    pesan lama "... cannot be modified after the widget ... is instantiated"
    pada versi lama) sehingga halaman jadi eror.
    Nilainya dititipkan ke `pending_nav`, lalu dipasang di `show_app`
    SEBELUM radio dibuat.
    """
    st.session_state.menu = page_key
    st.session_state.pending_nav = LABEL_BY_KEY[page_key]
    st.rerun()


# ==================================================
# GRAFIK & KALENDER
# ==================================================

def line_chart(values):
    if not values:
        st.markdown(
            f"<div style='text-align:center;color:{C['muted']};"
            f"padding:48px 0;font-weight:700;'>Belum ada data simulasi</div>",
            unsafe_allow_html=True,
        )
        return
    df = pd.DataFrame({"ke": list(range(1, len(values) + 1)), "skor": values})
    # Sumbu: garis ink, kisi mendatar putus-putus pada 0/25/50/75/100 tanpa
    # kisi tegak (padanan draw_line_chart di decide.py).
    base = alt.Chart(df).encode(
        x=alt.X("ke:O", axis=alt.Axis(title="#", labelColor=INK,
                                      titleColor=INK, grid=False,
                                      domainColor=INK)),
        y=alt.Y("skor:Q", scale=alt.Scale(domain=[0, 100]),
                axis=alt.Axis(title="skor", values=[0, 25, 50, 75, 100],
                              labelColor=INK, titleColor=INK,
                              domainColor=INK, gridDash=[3, 3])),
    )
    # Area biru muda di bawah garis + titik kotak kuning bertepi ink, sama
    # dengan canvas desktop yang menggambar polygon biru2, garis ink 3px, dan
    # penanda kotak kuning 12x12.
    area = base.mark_area(color=C["blue2"])
    line = base.mark_line(color=INK, strokeWidth=3)
    pts = base.mark_point(filled=True, color=C["yellow"], size=90,
                          stroke=INK, strokeWidth=2, shape="square")
    chart = (
        (area + line + pts)
        .properties(height=220, background=C["white"])
        .configure(background=C["white"])
        .configure_view(fill=C["white"], strokeWidth=0)
        .configure_axis(grid=True, gridColor="#CFC8B8", domainColor=INK)
    )
    st.altair_chart(chart, use_container_width=True, theme=None)


def donut_chart(rec, mid, low, total):
    if total == 0:
        st.markdown(
            f"<div style='text-align:center;color:{C['muted']};"
            f"padding:48px 0;font-weight:700;'>Belum ada data simulasi</div>",
            unsafe_allow_html=True,
        )
        return
    df = pd.DataFrame({
        "Urut": [0, 1, 2],
        "Kategori": ["Rekomendasi", "Pertimbangan", "Persiapan"],
        "Jumlah": [rec, mid, low],
    })
    # Ukuran donat dipilih agar seluruh lingkaran muat di kolom kartu (sehingga
    # Altair memusatkannya) dengan perbandingan sama dengan draw_donut
    # decide.py: jari-jari lubang = 0.52 x jari-jari luar.
    arc = alt.Chart(df).mark_arc(
        innerRadius=29, outerRadius=55, stroke=INK, strokeWidth=2
    ).encode(
        # Urutan tumpukan dipaksa sesuai urutan data (Rekomendasi, Pertimbangan,
        # Persiapan) supaya potongan pertama mulai pukul 12 dan berjalan searah
        # jarum jam, sama seperti draw_donut decide.py (mulai 90 derajat).
        order=alt.Order("Urut:Q", sort="ascending"),
        theta=alt.Theta("Jumlah:Q", stack=True),
        color=alt.Color(
            "Kategori:N",
            scale=alt.Scale(
                domain=["Rekomendasi", "Pertimbangan", "Persiapan"],
                range=[C["mint"], C["yellow"], C["pink"]],
            ),
            legend=None,
        ),
        tooltip=["Kategori", "Jumlah"],
    )
    # Lubang donat putih bertepi ink (padanan create_oval(fill=C["white"],
    # outline=INK, width=2) di draw_donut decide.py).
    hole = alt.Chart(pd.DataFrame({"Jumlah": [1]})).mark_arc(
        innerRadius=0, outerRadius=29, color=C["white"], stroke=INK,
        strokeWidth=2,
    ).encode(theta=alt.Theta("Jumlah:Q", stack=True))
    chart = (
        alt.layer(arc, hole)
        .properties(height=230, background=C["white"])
        .configure(background=C["white"])
    )
    # Donat di kiri, legenda chip tegak di kanan, dan angka total di tengah
    # lubang donat (padanan draw_donut + legenda kanvas di decide.py).
    c_donut, c_legend = st.columns([1.4, 1], vertical_alignment="center")
    with c_donut:
        st.altair_chart(chart, use_container_width=True, theme=None)
        st.markdown(
            f'<div class="nb-donut-center"><b>{total}</b>'
            f"<span>simulasi</span></div>",
            unsafe_allow_html=True,
        )
    with c_legend:
        st.markdown(
            donut_legend([(C["mint"], rec, "Rekomendasi"),
                          (C["yellow"], mid, "Pertimbangan"),
                          (C["pink"], low, "Persiapan")], column=True),
            unsafe_allow_html=True,
        )


def render_calendar(sims):
    marked = {}
    for s in sims:
        d = s["created_at"]
        if isinstance(d, datetime):
            marked[(d.year, d.month, d.day)] = True

    head, nav = st.columns([3, 1], vertical_alignment="center")
    with head:
        st.markdown(
            f"<div style='font-weight:800;margin-top:4px;'>"
            f"{MONTHS[st.session_state.cal_month]} {st.session_state.cal_year}</div>",
            unsafe_allow_html=True,
        )
    with nav:
        nb1, nb2 = st.columns(2)
        if nb1.button("<", key="cal_prev", use_container_width=True):
            m, y = st.session_state.cal_month - 1, st.session_state.cal_year
            if m < 1:
                m, y = 12, y - 1
            st.session_state.cal_month, st.session_state.cal_year = m, y
            st.rerun()
        if nb2.button(">", key="cal_next", use_container_width=True):
            m, y = st.session_state.cal_month + 1, st.session_state.cal_year
            if m > 12:
                m, y = 1, y + 1
            st.session_state.cal_month, st.session_state.cal_year = m, y
            st.rerun()

    weeks = calendar.monthcalendar(st.session_state.cal_year,
                                   st.session_state.cal_month)
    today = date.today()
    html = ['<div class="nb-cal"><table><tr>']
    html += [f"<th>{w}</th>" for w in WEEKDAYS]
    html.append("</tr>")
    for week in weeks:
        html.append("<tr>")
        for day in week:
            if day == 0:
                html.append('<td class="blank"></td>')
                continue
            is_today = (day, st.session_state.cal_month,
                        st.session_state.cal_year) == (today.day, today.month,
                                                       today.year)
            has_sim = (st.session_state.cal_year, st.session_state.cal_month,
                       day) in marked
            cls = "today" if is_today else "marked" if has_sim else "cell"
            html.append(f'<td class="{cls}">{day}</td>')
        html.append("</tr>")
    html.append("</table></div>")
    st.markdown("".join(html), unsafe_allow_html=True)


# ==================================================
# AUTENTIKASI (Welcome / Login / Register)
# ==================================================

def show_welcome():
    """Beranda (padanan show_welcome di decide.py)."""
    blobs([
        (.07, .13, C["yellow"], 120), (.86, .16, C["pink"], 90),
        (.11, .70, C["mint"], 100), (.80, .66, C["lavender"], 140),
        (.45, .90, C["blue"], 70),
    ])
    st.markdown("<div style='height:24px'></div>", unsafe_allow_html=True)
    _, mid, _ = st.columns([1, 1.1, 1])
    with mid:
        with card("deep_welcome"):
            st.markdown(
                f"{logo_html(60, center=True)}"
                f'<div class="nb-eyebrow" style="text-align:center;'
                f'margin-top:10px;">Simulator Keputusan Mahasiswa</div>'
                f'<div style="text-align:center;font-weight:800;'
                f'font-size:1.7rem;line-height:1.2;margin:22px 0 26px;">'
                f"Every choice creates<br>a different path.</div>",
                unsafe_allow_html=True,
            )
            with btn_zone("start", "lav"):
                if st.button("MULAI SIMULASI   →", use_container_width=True):
                    st.session_state.auth_page = "login"
                    st.rerun()
    st.markdown(
        f"<div style='text-align:center;color:{C['muted']};font-weight:700;"
        f"font-size:.78rem;letter-spacing:.1em;margin-top:24px;'>"
        f"DECIDE  |  STUDENT DECISION SIMULATOR</div>",
        unsafe_allow_html=True,
    )


def login_panel_html():
    """Panel lavender kiri halaman login (padanan show_login di decide.py)."""
    stickers = ""
    for number, text, color in [("01", "Kenali kemampuanmu.", C["white"]),
                                ("02", "Pertimbangkan pilihanmu.", C["yellow"]),
                                ("03", "Tentukan langkah terbaik.", C["mint"])]:
        stickers += (
            f'<div class="nb-sticker" style="background:{color};">'
            f"<span>{number}</span><span>{text}</span></div>"
        )
    return (
        f'<div class="nb-panel">{logo_html(44)}'
        f'<div class="head">MAKE YOUR<br>NEXT MOVE.</div>'
        f"{stickers}</div>"
    )


def show_login(db):
    left, right = st.columns([1.05, 1])
    with left:
        st.markdown(login_panel_html(), unsafe_allow_html=True)
    with right:
        with card("box_login"):
            st.markdown(
                '<div class="nb-eyebrow">Welcome back</div>'
                '<div class="nb-h1" style="font-size:1.5rem;">Masuk ke DECIDE</div>'
                '<div class="nb-sub">Silakan masuk untuk melanjutkan.</div>',
                unsafe_allow_html=True,
            )
            with st.form("login_form"):
                email = st.text_input("EMAIL")
                password = st.text_input("PASSWORD", type="password")
                submitted = st.form_submit_button("LOGIN   →",
                                                  use_container_width=True)
        if submitted:
            if not email.strip() or not password:
                st.error("Email dan password wajib diisi.")
            else:
                user = db.login(email.strip().lower(), password)
                if not user:
                    st.error("Email atau password salah.")
                else:
                    st.session_state.user = user
                    st.session_state.menu = "overview"
                    # Titip ke pending_nav (jangan tulis `nav` langsung): nilai
                    # widget `key="nav"` baru boleh dipasang di show_app
                    # sebelum radio sidebar dibuat.
                    st.session_state.pending_nav = NAV_LABELS[0]
                    st.rerun()
        with btn_zone("daftar", "link"):
            if st.button("Belum punya akun? Daftar sekarang",
                         use_container_width=True):
                st.session_state.auth_page = "register"
                st.rerun()
        st.caption("Akun demo: demo@decide.com / demo123")
        if db.mode == "SQLite":
            # Terangkan kemungkinan akun "hilang" tanpa membingungkan pengguna.
            st.caption(
                "Catatan: penyimpanan saat ini SQLite. Bila aplikasi di-restart/"
                "redeploy, akun yang sudah didaftarkan bisa terhapus sehingga "
                "email Anda ditolak. Gunakan Postgres (lihat README) agar akun "
                "permanen."
            )


def show_register(db):
    blobs([(.08, .12, C["pink"], 100), (.84, .70, C["mint"], 120)])
    _, mid, _ = st.columns([1, 1, 1])
    with mid:
        with card("box_register"):
            st.markdown(
                f'{logo_html(34)}'
                f'<div class="nb-h1" style="font-size:1.35rem;margin-top:6px;">'
                f"Buat akun baru</div>",
                unsafe_allow_html=True,
            )
            with st.form("register_form"):
                nama = st.text_input("NAMA LENGKAP")
                nim = st.text_input("NIM")
                email = st.text_input("EMAIL")
                password = st.text_input("PASSWORD", type="password")
                submitted = st.form_submit_button("BUAT AKUN",
                                                  use_container_width=True)
        if submitted:
            if not all([nama.strip(), nim.strip(), email.strip(), password]):
                st.warning("Lengkapi semua data.")
            elif "@" not in email:
                st.warning("Format email tidak valid.")
            elif len(password) < 6:
                st.warning("Password minimal 6 karakter.")
            else:
                ok, msg = db.register_user(nama.strip(), nim.strip(),
                                           email.strip().lower(), password)
                # Wajib ditulis sebagai if/else (bukan ternary "A if ok else B"),
                # karena magic Streamlit membungkus setiap expression-statement
                # non-pemanggilan dengan __streamlitmagic__.transparent_write():
                # nilai balik st.success()/st.warning() adalah objek
                # DeltaGenerator, dan st.write(DeltaGenerator) otomatis memanggil
                # st.help() (elements/write.py) sehingga panel dokumentasi
                # "Creator of Delta protobuf messages" ikut tampil di aplikasi.
                if ok:
                    st.success(msg + " Silakan login.")
                else:
                    st.warning(msg)
        with btn_zone("kembali", "link"):
            if st.button("← Kembali ke login", use_container_width=True):
                st.session_state.auth_page = "login"
                st.rerun()


# ==================================================
# DASHBOARD (shell + sidebar)
# ==================================================

def _submit_search():
    """Enter di kolom pencarian (padanan on_search di decide.py).

    Dipakai sebagai callback `on_change`: Streamlit mengirim isi kolom teks
    saat pengguna menekan Enter, jadi tabel langsung tersaring. Bila sedang di
    halaman Data Mahasiswa, halaman itu yang disegarkan; selain itu pindah ke
    Riwayat — persis perilaku on_search decide.py.
    """
    go("students" if st.session_state.get("menu") == "students" else "history")


def topbar(db):
    """Bilah atas halaman (padanan build_topbar() decide.py).

    Kiri: kotak pencarian berikon ⌕ dengan hint "Enter untuk cari" rata kanan
    (padanan lbl(sin, "Enter untuk cari", ...).pack(side="right")).
    Lalu tombol notifikasi pink berisi jumlah skor di bawah 55, dan kartu
    profil (avatar + nama + "Mahasiswa"). Di bawah kartu profil ada tautan kecil
    "Keluar" karena versi web tetap harus punya jalan keluar — aplikasi desktop
    cukup ditutup jendelanya.
    """
    user = st.session_state.user or {}

    # Dibungkus container berkey "topbar": CSS memasangnya sebagai grid
    # (cari melar · notifikasi & profil selebar isinya) supaya kartu profil
    # tidak terpotong saat jendela menyempit.
    with st.container(key="topbar"):
        col_search, col_notif, col_profile = st.columns([8, 1, 2])

        with col_search:
            st.text_input("cari", key="search", label_visibility="collapsed",
                          placeholder="", on_change=_submit_search)

        with col_notif:
            with st.popover(f"⚑  {db.count_low()}", use_container_width=True,
                            key="notif"):
                low_sims = [s for s in db.list_simulations() if s["score"] < 55]
                if not low_sims:
                    st.write("Tidak ada simulasi yang perlu persiapan.")
                else:
                    st.write("Skor di bawah 55:")
                    for s in low_sims[-8:]:
                        st.write(f"{s['nama']} — {s['organisasi']} ({s['score']})")

        with col_profile:
            with card("flat_profile"):
                st.markdown(profile_html(user), unsafe_allow_html=True)
            # Tautan kecil di bawah kartu profil (versi web harus punya jalan
            # keluar; aplikasi desktop cukup ditutup jendelanya).
            with btn_zone("topbar_keluar", "link"):
                if st.button("Keluar", key="keluar", use_container_width=True):
                    st.session_state.user = None
                    st.session_state.auth_page = "welcome"
                    st.rerun()


def show_app(db):
    # Sinkronkan pilihan radio sidebar dengan navigasi lewat tombol.
    # WAJIB dipasang SEBELUM widget `key="nav"` dibuat (lihat go()): menulis
    # nilai widget setelah widgetnya instan akan memunculkan
    # StreamlitWidgetAlreadyInstantiatedError di Streamlit versi baru.
    pending = st.session_state.pending_nav
    if pending is not None:
        st.session_state.nav = pending
        st.session_state.pending_nav = None
    # Buang pilihan baris tabel bila diminta (halaman menandai `clear_pick`
    # setelah tombol HAPUS/BERSIHKAN diklik). WAJIB di sini — sebelum widget
    # pemilih baris dibuat oleh dispatch() — karena Streamlit menolak penulisan
    # state widget setelah widgetnya instan pada run yang sama
    # (StreamlitWidgetAlreadyInstantiatedError).
    if st.session_state.clear_pick:
        st.session_state.clear_pick = False
        st.session_state.picked_student = None
        st.session_state.pick_student = None
        st.session_state.picked_sim = None
        st.session_state.pick_sim = None
    with st.sidebar:
        collapsed = st.session_state.collapsed
        st.markdown(logo_html(34, icon_only=collapsed), unsafe_allow_html=True)
        choice = st.radio("NAVIGASI", NAV_LABELS, key="nav")
        st.session_state.menu = NAV_KEYS[NAV_LABELS.index(choice)]

        # Kartu Tips Keputusan (khusus aplikasi desktop decide.py) hanya tampil
        # saat sidebar terbuka, sama seperti `if not self.collapsed` decide.py.
        if not collapsed:
            with card("yellow_tips"):
                st.markdown(tips_html(), unsafe_allow_html=True)
                with btn_zone("tips", "white"):
                    if st.button("Mulai Simulasi", use_container_width=True):
                        go("simulation")
        if collapsed:
            # Dua widget terpisah (bukan satu tombol berganti label) agar
            # klik berurutan pada AppTest tidak tertelan elemen basi dari run
            # sebelum st.rerun().
            if st.button("»", key="nav_expand", use_container_width=True):
                toggle_sidebar()
        else:
            if st.button("«   Ciutkan", key="nav_collapse",
                         use_container_width=True):
                toggle_sidebar()

    # Bilah atas (cari · notifikasi · profil) lalu isi halaman.
    topbar(db)
    dispatch(db)


def dispatch(db):
    pages = {
        "overview": page_overview,
        "simulation": page_simulation,
        "students": page_students,
        "history": page_history,
        "reports": page_reports,
        "settings": page_settings,
    }
    pages.get(st.session_state.menu, page_overview)(db)


# ==================================================
# HALAMAN: OVERVIEW (Dashboard)
# ==================================================

def page_overview(db):
    sims = db.list_simulations()
    total = len(sims)
    avg = round(sum(s["score"] for s in sims) / total) if total else 0
    rec = sum(1 for s in sims if s["score"] >= 75)
    mid = sum(1 for s in sims if 55 <= s["score"] < 75)
    low = sum(1 for s in sims if s["score"] < 55)
    n_students = len(db.list_students())
    first = (st.session_state.user.get("nama") or "Mahasiswa").split()[0]

    left, right = st.columns([2, 1])
    with left:
        head, action = st.columns([3, 1])
        with head:
            st.markdown(
                f'<div class="nb-h1">Selamat datang, {first}!</div>'
                f'<div class="nb-sub">Berikut ringkasan keputusan dan '
                f"kesiapanmu hari ini.</div>",
                unsafe_allow_html=True,
            )
        with action:
            with btn_zone("new_sim", "lav"):
                if st.button("+   Simulasi Baru", use_container_width=True):
                    go("simulation")

        # Statistik 2 kartu per baris (padanan grid 2x2 di decide.py).
        stats = [
            ("Total Simulasi", str(total), "semua aktivitas", C["lavender"], "▤"),
            ("Rata-rata Skor", f"{avg}%", "skor kesiapan", C["mint"], "◎"),
            ("Direkomendasikan", str(rec), "skor minimal 75", C["yellow"], "✓"),
            ("Perlu Persiapan", str(low), "skor di bawah 55", C["pink"], "⚑"),
        ]
        for pair in (stats[:2], stats[2:]):
            cols = st.columns(2)
            for col, (title, value, detail, color, icon) in zip(cols, pair):
                with col:
                    st.markdown(stat_card(color, icon, title, value, detail),
                                unsafe_allow_html=True)
    with left:
        with card("recent"):
            st.markdown(
                card_title("Simulasi Terbaru",
                           f"{n_students} mahasiswa terdaftar"),
                unsafe_allow_html=True,
            )
            filt = st.radio(
                "Filter", ["Semua", "Direkomendasikan", "Pertimbangan", "Persiapan"],
                horizontal=True, label_visibility="collapsed", key="filter",
            )
            rules = {
                "Semua": lambda s: True,
                "Direkomendasikan": lambda s: s["score"] >= 75,
                "Pertimbangan": lambda s: 55 <= s["score"] < 75,
                "Persiapan": lambda s: s["score"] < 55,
            }
            rows = [s for s in reversed(sims) if rules[filt](s)][:4]
            if not rows:
                st.write("Belum ada simulasi. Klik 'Simulasi Baru' untuk mulai.")
            for s in rows:
                color = CAT_COLOR[categorize(s["score"])]
                st.markdown(
                    f'<div style="display:flex;align-items:center;gap:10px;'
                    f'border-top:1px solid #E3DCC8;padding:8px 0;">'
                    f'<span style="width:14px;height:14px;background:{color};'
                    f'border:2px solid {INK};display:inline-block;"></span>'
                    f'<b style="flex:1;">{s["nama"]}</b>'
                    f'{badge(s["organisasi"], C["blue2"])}'
                    f'<span style="color:{C["muted"]};font-size:.82rem;">'
                    f'{fmt_dt(s["created_at"])}</span>'
                    f'{badge(str(s["score"]) + "  |  " + categorize(s["score"]), color)}'
                    f"</div>",
                    unsafe_allow_html=True,
                )

        c1, c2 = st.columns([3, 2])
        with c1:
            with card("chart_line"):
                st.markdown(card_title("Aktivitas Skor", "7 simulasi terakhir"),
                            unsafe_allow_html=True)
                line_chart([s["score"] for s in sims[-7:]])
        with c2:
            with card("chart_donut"):
                st.markdown(card_title("Distribusi Hasil"),
                            unsafe_allow_html=True)
                donut_chart(rec, mid, low, total)

    with right:
        with card("calendar"):
            render_calendar(sims)
        with card("progress"):
            st.markdown(
                f'<div class="nb-card-title">Kesiapan Rata-rata '
                f'<span class="count">{avg}%</span></div>',
                unsafe_allow_html=True,
            )
            st.progress(min(100, max(0, avg)) / 100)
            st.caption(f"{rec} dari {total} simulasi direkomendasikan")
        with card("yellow_quick"):
            st.markdown(card_title("Aksi Cepat"), unsafe_allow_html=True)
            for label, page_key in [("Mulai simulasi keputusan", "simulation"),
                                    ("Kelola data mahasiswa", "students"),
                                    ("Lihat riwayat simulasi", "history")]:
                with btn_zone("qa_" + page_key, "white"):
                    if st.button(label, use_container_width=True):
                        go(page_key)


# ==================================================
# HALAMAN: SIMULASI
# ==================================================

def page_simulation(db):
    page_header("Decision Lab", "Simulator Keputusan",
                "Analisis kesiapanmu sebelum bergabung dalam organisasi kampus.")

    # Formulir isian + panel panduan: kolom isian lebar, panel panduan sempit
    # di kanan (padanan grid columnconfigure(1, minsize=320) di decide.py).
    left, right = st.columns([3, 1])
    with left:
        with card("sim_form"):
            st.markdown('<div class="nb-eyebrow">01  |  Informasi Mahasiswa</div>',
                        unsafe_allow_html=True)
            with st.form("sim_form"):
                # Dua kolom isian sebaris: NAMA MAHASISWA | NIM, lalu
                # MINAT ORGANISASI | NAMA ORGANISASI (padanan grid 2x2
                # page_simulation decide.py — isian NAMA ORGANISASI kembali
                # seperti aplikasi desktop dan dipakai untuk kolom `organisasi`).
                i1, i2 = st.columns(2)
                nama = i1.text_input("NAMA MAHASISWA")
                nim = i2.text_input("NIM")
                i3, i4 = st.columns(2)
                minat = i3.text_input("MINAT ORGANISASI")
                organisasi = i4.text_input("NAMA ORGANISASI")
                st.markdown(
                    '<div class="nb-eyebrow" style="margin-top:12px;">'
                    "02  |  Penilaian Kesiapan</div>",
                    unsafe_allow_html=True,
                )
                # Isian "WAKTU LUANG PER MINGGU (JAM)" dan "JAM KEGIATAN
                # ORGANISASI PER MINGGU" dihapus, jadi beban akademik adalah
                # satu-satunya penilaian: dropdown ditampilkan selebar kartu
                # supaya tidak ada separuh baris yang kosong.
                beban = st.selectbox("BEBAN AKADEMIK",
                                     ["Ringan", "Sedang", "Berat"])
                # Tombol rata kanan (padanan grid(sticky="e") di decide.py).
                _gap, sub = st.columns([2, 1])
                submitted = sub.form_submit_button("ANALISIS KEPUTUSAN   →",
                                                   use_container_width=True)
            if submitted:
                try:
                    nama = nama.strip()
                    nim = nim.strip()
                    minat = minat.strip()
                    organisasi = organisasi.strip()
                    if not all([nama, nim, minat, organisasi]):
                        raise ValueError(
                            "Semua informasi mahasiswa harus diisi."
                        )
                    # Skor = bobot beban akademik + nilai dasar (BEBAN_POIN /
                    # NILAI_DASAR di atas): Ringan 100, Sedang 65, Berat 35.
                    # Rentang 0-100 dan ambang kategori 75/55 tidak berubah.
                    score = min(100, max(0, BEBAN_POIN[beban] + NILAI_DASAR))
                    record = {
                        "nama": nama, "nim": nim, "minat": minat,
                        "organisasi": organisasi,
                        # Kolom `waktu`/`jam` tetap ada di skema DB (riwayat lama
                        # tetap terbaca); isian jam-per-minggu sudah dihapus jadi
                        # baris baru ditulis 0.
                        "waktu": 0, "beban": beban, "jam": 0, "score": score,
                        "result": categorize(score),
                        "created_at": datetime.now().replace(microsecond=0),
                    }
                    db.add_simulation(record)
                    st.session_state.result = record
                    st.rerun()
                except ValueError as error:
                    st.warning(str(error))

    with right:
        with card("yellow_guide"):
            st.markdown(
                '<div class="nb-eyebrow">Cara membaca skor</div>'
                '<div class="nb-card-title" style="font-size:1.15rem;'
                'margin:2px 0 8px;">Komponen penilaian</div>',
                unsafe_allow_html=True,
            )
            for text in (["• Beban akademik {} ({} poin)".format(k, v)
                          for k, v in BEBAN_POIN.items()]
                         + ["• Nilai dasar {} poin".format(NILAI_DASAR)]):
                st.write(text)
            st.markdown(
                f'<div style="border-top:2px solid {INK};margin:12px 0 10px;">'
                f"</div>",
                unsafe_allow_html=True,
            )
            for label, color in [
                ("75 - 100   Sangat direkomendasikan", C["mint"]),
                ("55 - 74   Perlu pertimbangan", C["white"]),
                ("0 - 54   Perlu persiapan", C["pink"]),
            ]:
                st.markdown(badge(label, color) + "<br>", unsafe_allow_html=True)
            st.markdown(
                f'<div style="font-size:.8rem;color:{C["muted"]};'
                f'margin-top:12px;">Hasil simulasi adalah alat bantu,'
                f"<br>bukan penilaian mutlak kemampuan.</div>",
                unsafe_allow_html=True,
            )

    if st.session_state.result:
        show_result(st.session_state.result)


def show_result(record):
    score = record["score"]
    cat = categorize(score)
    color = CAT_COLOR[cat]
    advice = {
        CAT_REC: "Beban akademikmu mendukung. Kamu siap bergabung, tetap jaga "
                 "keseimbangan waktu.",
        CAT_MID: "Kamu bisa bergabung, tetapi atur jadwal dengan hati-hati dan "
                 "pertimbangkan peran yang lebih ringan.",
        CAT_LOW: "Beban akademik saat ini cukup berat. Pertimbangkan menunda "
                 "dulu atau memilih keterlibatan yang sangat ringan.",
    }[cat]

    st.markdown("---")
    _, mid, _ = st.columns([1, 1.4, 1])
    with mid:
        st.markdown(logo_html(32, center=True), unsafe_allow_html=True)
        with card("box_result"):
            st.markdown(
                f'<div style="text-align:center;">'
                f'<div class="nb-eyebrow">Your decision result</div>'
                f'<div class="nb-h1">{record["nama"]}</div>'
                f'<div class="nb-sub">{record["organisasi"]}</div>'
                f'<div style="font-weight:800;font-size:2.4rem;color:{INK};'
                f'margin:10px 0 4px;">{score}/100</div>'
                f'<div class="nb-hbar"><span style="width:{score}%;'
                f'background:{color};"></span></div>'
                f'<div style="margin-top:12px;">{badge(cat.upper(), color)}</div>'
                f'<div style="margin-top:10px;">{advice}</div>'
                f'<div class="nb-sub" style="margin-top:10px;">Hasil ini '
                f"merupakan alat bantu pertimbangan, bukan keputusan mutlak "
                f"mengenai kemampuan mahasiswa.</div></div>",
                unsafe_allow_html=True,
            )
            b1, b2 = st.columns(2)
            with b1:
                with btn_zone("riwayat", "lav"):
                    if st.button("LIHAT RIWAYAT", use_container_width=True):
                        st.session_state.result = None
                        go("history")
            with b2:
                if st.button("SELESAI", use_container_width=True):
                    st.session_state.result = None
                    st.rerun()


# ==================================================
# HALAMAN: DATA MAHASISWA (CRUD)
# ==================================================

def _pick_student():
    """Baris mahasiswa yang dipilih -> isian form (padanan load_selected)."""
    row = st.session_state.get("student_index", {}).get(
        st.session_state.get("pick_student"))
    st.session_state.picked_student = dict(row) if row else None
    # Kunci isian digeser supaya nilainya diganti dengan data baris terpilih.
    st.session_state.form_reset += 1


def page_students(db):
    page_header("Database Management", "Data Mahasiswa",
                f"Tambah, lihat, edit, dan hapus data mahasiswa "
                f"(tersimpan di {db.mode}).")

    # Perintah membuang pilihan baris dipasang di show_app SEBELUM widget
    # pemilih baris dibuat (lihat komentar di show_app).

    students = db.list_students()
    # Peta id -> baris untuk label pemilih baris (dipakai juga oleh callback).
    st.session_state.student_index = {s["id"]: s for s in students}
    rows_by_id = {s["id"]: s for s in students}
    picked = st.session_state.picked_student or {}
    reset = st.session_state.form_reset

    def student_label(row_id):
        """Label opsi pemilih baris (`— pilih baris —` = tidak memilih).

        Ditulis sebagai closure atas `rows_by_id` (bukan membaca session_state)
        supaya labelnya tetap bisa dihitung di luar run skrip, mis. oleh AppTest
        yang memakai `format_func` untuk menghitung indeks pilihan.
        """
        if row_id is None:
            return "— pilih baris —"
        row = rows_by_id.get(row_id)
        if not row:
            return str(row_id)
        return "{} — {}".format(row["nama"], row["nim"])

    with card("add_student"):
        # Isian sebaris lalu deretan tombol kecil (padanan page_students
        # decide.py: tiga kolom isian di atas, tombol + TAMBAH / EDIT / HAPUS /
        # BERSIHKAN kecil dan rata kiri di bawahnya).
        c1, c2, c3 = st.columns(3)
        nama = c1.text_input("NAMA", value=picked.get("nama", ""),
                             key=f"nama_{reset}")
        nim = c2.text_input("NIM", value=picked.get("nim", ""),
                            key=f"nim_{reset}")
        prodi = c3.text_input("PROGRAM STUDI", value=picked.get("prodi", ""),
                              key=f"prodi_{reset}")
        b1, b2, b3, b4, _spare = st.columns([1, 0.65, 0.75, 1.1, 2.5])
        with b1:
            with btn_zone("add", "mint"):
                add_ok = st.button("+ TAMBAH")
        with b2:
            with btn_zone("edit", "yellow"):
                edit_ok = st.button("EDIT")
        with b3:
            with btn_zone("del", "pink"):
                del_ok = st.button("HAPUS")
        with b4:
            with btn_zone("bersihkan", "blue"):
                clear_ok = st.button("BERSIHKAN")

    if add_ok:
        if not all([nama.strip(), nim.strip(), prodi.strip()]):
            st.warning("Lengkapi semua kolom.")
        else:
            good, msg = db.add_student(nama.strip(), nim.strip(),
                                       prodi.strip())
            if good:
                # Isian dikosongkan lagi (padanan clear_form() decide.py).
                st.session_state.clear_pick = True
                st.session_state.form_reset += 1
                st.success(msg)
                st.rerun()
            else:
                st.warning(msg)
    if edit_ok:
        if not picked:
            st.warning("Pilih data mahasiswa yang akan diedit dahulu.")
        elif not all([nama.strip(), nim.strip(), prodi.strip()]):
            st.warning("Lengkapi semua kolom.")
        else:
            good, msg = db.update_student(picked["id"], nama.strip(),
                                          nim.strip(), prodi.strip())
            if good:
                st.session_state.form_reset += 1
                st.session_state.picked_student = {
                    "id": picked["id"], "nama": nama.strip(),
                    "nim": nim.strip(), "prodi": prodi.strip()}
                st.success(msg)
                st.rerun()
            else:
                st.warning(msg)
    if del_ok:
        if not picked:
            st.warning("Pilih data mahasiswa yang akan dihapus dahulu.")
        else:
            db.delete_student(picked["id"])
            st.session_state.clear_pick = True
            st.session_state.form_reset += 1
            st.success("Data mahasiswa dihapus.")
            st.rerun()
    if clear_ok:
        st.session_state.clear_pick = True
        st.session_state.form_reset += 1
        st.rerun()

    students = db.list_students()
    q = st.session_state.get("search", "").strip().lower()
    shown = [s for s in students
             if not q or q in (s["nama"] + s["nim"] + s["prodi"]).lower()]
    with card("list_students"):
        # Streamlit tidak bisa mengklik baris tabel HTML seperti Treeview
        # decide.py, jadi baris dipilih lewat pemilih kecil yang hanya muncul
        # bila sudah ada data (halaman tanpa data tampil seperti tabel kosong
        # decide.py: hanya bingkai + keterangan).
        if students:
            p1, _spare = st.columns([1, 2])
            with p1:
                st.selectbox("Pilih baris",
                             [None] + [s["id"] for s in students],
                             format_func=student_label, key="pick_student",
                             label_visibility="collapsed",
                             on_change=_pick_student)
        st.markdown(
            nb_table(["Nama Mahasiswa", "NIM", "Program Studi"],
                     [[s["nama"], s["nim"], s["prodi"]] for s in shown],
                     "Belum ada data mahasiswa."),
            unsafe_allow_html=True,
        )


# ==================================================
# HALAMAN: RIWAYAT
# ==================================================

def _pick_sim():
    """Baris riwayat yang dipilih -> disimpan untuk tombol HAPUS TERPILIH."""
    row = st.session_state.get("sim_index", {}).get(
        st.session_state.get("pick_sim"))
    st.session_state.picked_sim = dict(row) if row else None


def page_history(db):
    sims = list(reversed(db.list_simulations()))
    q = st.session_state.get("search", "").strip().lower()
    rows = [s for s in sims
            if not q or q in (s["nama"] + s["nim"] + s["organisasi"]).lower()]
    rows_by_id = {s["id"]: s for s in sims}
    st.session_state.sim_index = rows_by_id

    def sim_label(row_id):
        """Label opsi pemilih baris (`— pilih baris —` = tidak memilih).

        Closure atas `rows_by_id` (bukan session_state) supaya AppTest tetap
        bisa menghitung indeks pilihan lewat format_func.
        """
        if row_id is None:
            return "— pilih baris —"
        row = rows_by_id.get(row_id)
        if not row:
            return str(row_id)
        return "#{} · {} · {} ({})".format(row["id"], row["nama"],
                                           row["organisasi"], row["score"])

    # Judul halaman di kiri, tombol EKSPOR CSV + HAPUS TERPILIH kecil di kanan
    # (padanan page_history decide.py).
    head, tools = st.columns([2.2, 1.3])
    with head:
        page_header("Simulation Records", "Riwayat Simulasi",
                    "Semua hasil simulasi yang dilakukan.")
    with tools:
        st.markdown('<div style="height:26px;"></div>', unsafe_allow_html=True)
        t1, t2 = st.columns([0.85, 1.15])
        with t1:
            # Ekspor seluruh riwayat (padanan export() decide.py); tombol tetap
            # tampil walau riwayat kosong, sama seperti aplikasi desktop.
            with btn_zone("ekspor", "mint"):
                st.download_button("EKSPOR CSV", riwayat_csv(sims),
                                   "riwayat_decide.csv", "text/csv")
        with t2:
            with btn_zone("hapus_terpilih", "pink"):
                hapus_ok = st.button("HAPUS TERPILIH")

    if hapus_ok:
        if not st.session_state.picked_sim:
            st.warning("Pilih data yang dihapus.")
        else:
            db.delete_simulation(st.session_state.picked_sim["id"])
            st.session_state.clear_pick = True
            st.success("Riwayat simulasi dihapus.")
            st.rerun()

    with card("history_table"):
        # Pemilih baris hanya muncul bila ada data (pengganti klik baris
        # Treeview decide.py yang tidak ada padanannya di tabel HTML).
        if sims:
            p1, _spare = st.columns([1, 2])
            with p1:
                st.selectbox("Pilih baris", [None] + [s["id"] for s in sims],
                             format_func=sim_label, key="pick_sim",
                             label_visibility="collapsed", on_change=_pick_sim)
        st.markdown(
            nb_table(["Mahasiswa", "NIM", "Organisasi", "Skor",
                      "Rekomendasi", "Tanggal"],
                     [[s["nama"], s["nim"], s["organisasi"], s["score"],
                       s["result"], fmt_dt(s["created_at"])] for s in rows],
                     "Belum ada data simulasi."),
            unsafe_allow_html=True,
        )


# ==================================================
# HALAMAN: LAPORAN
# ==================================================

def page_reports(db):
    sims = db.list_simulations()
    total = len(sims)
    avg = round(sum(s["score"] for s in sims) / total) if total else 0
    best = max((s["score"] for s in sims), default=0)
    rec = sum(1 for s in sims if s["score"] >= 75)

    page_header("Analytics", "Laporan Simulasi",
                "Ringkasan hasil analisis keputusan mahasiswa.")

    cols = st.columns(4)
    cards = [
        ("TOTAL SIMULASI", str(total), "", C["lavender"], ""),
        ("RATA-RATA SKOR", f"{avg}%", "", C["yellow"], ""),
        ("SKOR TERTINGGI", str(best), "", C["pink"], ""),
        ("DIREKOMENDASIKAN", str(rec), "", C["mint"], ""),
    ]
    for col, (title, value, detail, color, icon) in zip(cols, cards):
        with col:
            st.markdown(stat_card(color, icon, title, value, detail),
                        unsafe_allow_html=True)

    c1, c2 = st.columns(2)
    with c1:
        with card("report_dist"):
            st.markdown(card_title("Distribusi Rekomendasi"),
                        unsafe_allow_html=True)
            for cat in CAT_ORDER:
                n = sum(1 for s in sims if categorize(s["score"]) == cat)
                pct = round(n * 100 / total) if total else 0
                hbar(f"{cat} ({n})", pct, CAT_COLOR[cat])
    with c2:
        with card("report_org"):
            st.markdown(card_title("Rata-rata Skor per Organisasi"),
                        unsafe_allow_html=True)
            groups = {}
            for s in sims:
                groups.setdefault(s["organisasi"], []).append(s["score"])
            if not groups:
                st.write("Belum ada data simulasi.")
            ranked = sorted(groups.items(),
                            key=lambda kv: -sum(kv[1]) / len(kv[1]))[:6]
            for name, scores in ranked:
                mean = round(sum(scores) / len(scores))
                hbar(f"{name} ({len(scores)} sim.)", mean, C["lavender"])


# ==================================================
# HALAMAN: PENGATURAN
# ==================================================

def page_settings(db):
    page_header("Preferences", "Pengaturan",
                "Informasi aplikasi dan penyimpanan data DECIDE.")

    c1, c2 = st.columns(2)
    with c1:
        with card("storage"):
            st.markdown(card_title("Penyimpanan Data"), unsafe_allow_html=True)
            st.markdown(f"Mode: **{db.mode}**")
            if db.mode == "SQLite":
                st.write(f"Berkas: `{db.label}` (SQLite, folder aplikasi)")
                st.caption(
                    "Data tersimpan pada berkas SQLite. Saat dideploy ke "
                    "Streamlit Community Cloud berkas ini bersifat sementara "
                    "(ephemeral) — data bisa ter-reset saat redeploy/restart, "
                    "termasuk akun yang sudah didaftarkan. Agar akun menetap, "
                    "pakai Postgres (lihat README_decide_web.md, bagian "
                    "\"Akun permanen: Postgres\")."
                )
            else:
                st.write(f"Server: `{db.location}` (Postgres, basis data "
                         f"`{db.label}`)")
                st.caption(
                    "Akun dan hasil simulasi tersimpan permanen di server "
                    "Postgres, jadi pengguna yang sudah mendaftar tetap bisa "
                    "login walau aplikasi Cloud tidur atau di-redeploy."
                )

    with c2:
        # Kartu kuning koneksi database (padanan page_settings di decide.py).
        with card("yellow_db"):
            st.markdown(
                '<div class="nb-eyebrow">Koneksi Database</div>'
                f'<div class="nb-card-title" style="font-size:1.35rem;'
                f'margin:2px 0 10px;">Mode: {db.mode}</div>'
                f'<div style="font-size:.85rem;line-height:1.7;">'
                f"mode&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;: {db.mode}<br>"
                f"database&nbsp;&nbsp;: {db.label}<br>"
                f"lokasi&nbsp;&nbsp;&nbsp;&nbsp;: {db.location}</div>",
                unsafe_allow_html=True,
            )
            if st.session_state.get("db_error"):
                st.markdown(
                    f'<div style="font-size:.8rem;margin-top:12px;">'
                    f"{st.session_state.db_error}</div>",
                    unsafe_allow_html=True,
                )
            with btn_zone("db_test", "white"):
                if st.button("TES / SAMBUNG ULANG DATABASE",
                             use_container_width=True):
                    if db.ping():
                        st.success(f"Terhubung ke basis data {db.mode}.")
                    else:
                        # Koneksi Postgres bisa mati setelah lama menganggur:
                        # bangun ulang backend sebelum menyatakan gagal.
                        fresh = reconnect_db()
                        if fresh is not None and fresh.ping():
                            st.success("Terhubung ulang ke basis data "
                                       f"{fresh.mode}.")
                        else:
                            st.warning("Koneksi basis data gagal.")


# ==================================================
# ENTRY POINT
# ==================================================

def main():
    st.set_page_config(
        page_title="DECIDE | Simulator Keputusan Mahasiswa",
        page_icon="🟨",
        layout="wide",
    )
    init_state()
    inject_css()
    db = get_db()
    if getattr(db, "note", ""):
        # Mis. Postgres gagal disambung -> aplikasi tetap jalan dengan SQLite
        # beserta peringatan bahwa data bisa hilang saat restart.
        st.warning(db.note)

    if st.session_state.user is None:
        page = st.session_state.auth_page
        if page == "login":
            show_login(db)
        elif page == "register":
            show_register(db)
        else:
            show_welcome()
    else:
        show_app(db)


if __name__ == "__main__":
    main()









