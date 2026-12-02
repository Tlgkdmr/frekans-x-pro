# ==============================================================================
# 0. PYTHON IMPORT SIRALAMASI VE STREAMLIT YAPILANDIRMASI
# ==============================================================================
from __future__ import annotations

import streamlit as st

st.set_page_config(
    page_title="FREKANS X – Profesyonel Futbol Analiz Platformu",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="expanded",
)

import io
import math
import logging
import sqlite3
import tempfile
import os
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any

import pandas as pd
import requests

# ==============================================================================
# 0.1 TEMEL LOGLAMA, SABİTLER VE KATİ VERİ DOĞRULAMA MOTORU
# ==============================================================================
logging.basicConfig(level=logging.INFO)
DB_NAME = "football_cache.db"
SUPPORTED_PROVIDERS = {"Bet365", "Pinnacle", "Ortalama (Avg)"}

EXPECTED_COLUMNS = [
    'league', 'season', 'date', 'home', 'away',
    'fthg', 'ftag', 'ftr', 'hthg', 'htag', 'htr',
    'ms_1', 'ms_x', 'ms_2', 'source_provider',
    'hc', 'ac', 'hy', 'ay', 'hr', 'ar'
]
EXPECTED_PK_LIST = ['league', 'season', 'date', 'home', 'away', 'source_provider']


def parse_and_normalize_date(date_val) -> Optional[str]:
    """
    DD/MM/YYYY ve YYYY-MM-DD formatlarını dayfirst=True ile destekler.
    Geçersiz veya boş tarihleri None olarak döner.
    """
    if date_val is None or pd.isna(date_val):
        return None
    s = str(date_val).strip()
    if not s or s.lower() in ['nan', 'nat', 'none']:
        return None

    try:
        parsed = datetime.strptime(s[:10], '%Y-%m-%d')
        return parsed.strftime('%Y-%m-%d')
    except ValueError:
        pass

    parsed_pd = pd.to_datetime(s, dayfirst=True, errors='coerce')
    if pd.isnull(parsed_pd):
        return None
    return parsed_pd.strftime('%Y-%m-%d')


def _parse_optional_non_neg_int(val) -> Optional[int]:
    """
    Korner ve kart gibi ikincil istatistikleri doğrular.
    Eksikse None döner (ASLA 0 atamaz). Negatif, kesirli veya NaN/Inf ise None döner.
    """
    if val is None or pd.isna(val):
        return None
    s = str(val).strip()
    if not s or s.lower() in ['nan', 'nat', 'none', 'null', '']:
        return None
    try:
        num = float(s)
        if math.isnan(num) or math.isinf(num) or num < 0 or not num.is_integer():
            return None
        return int(num)
    except Exception:
        return None


def validate_and_normalize_match(
    league, season, date_val, home, away,
    fthg, ftag, ftr, hthg, htag, htr,
    ms_1, ms_x, ms_2, source_provider,
    hc=None, ac=None, hy=None, ay=None, hr=None, ar=None
) -> Optional[Dict]:
    """
    Katı ve Güvenli Ortak Doğrulama Motoru:
    - Zorunlu temel maç alanlarında varsayılan/sahte değer atamaz.
    - Desteklenmeyen veri sağlayıcılarını reddeder.
    - Negatif, kesirli, sonsuz skor/oranları reddeder.
    - Devre skorunun maç sonu skorunu aşmasını engeller.
    - FTR ve HTR sonuçlarının gerçek skorlarla uyumunu doğrular.
    - Korner (hc, ac) ve Kart (hy, ay, hr, ar) alanları opsiyoneldir; kaynakta yoksa None kalır.
    """
    if (league is None or season is None or date_val is None or home is None or away is None or
        fthg is None or ftag is None or ftr is None or hthg is None or htag is None or htr is None or
        ms_1 is None or ms_x is None or ms_2 is None or source_provider is None):
        return None

    if (pd.isna(league) or pd.isna(season) or pd.isna(date_val) or pd.isna(home) or pd.isna(away) or
        pd.isna(fthg) or pd.isna(ftag) or pd.isna(ftr) or pd.isna(hthg) or pd.isna(htag) or pd.isna(htr) or
        pd.isna(ms_1) or pd.isna(ms_x) or pd.isna(ms_2) or pd.isna(source_provider)):
        return None

    lg = str(league).strip()
    seas = str(season).strip()
    hm = str(home).strip()
    aw = str(away).strip()
    sp = str(source_provider).strip()

    if not lg or not seas or not hm or not aw or not sp:
        return None
    if hm.lower() in ['nan', 'nat', 'none'] or aw.lower() in ['nan', 'nat', 'none']:
        return None
    if sp not in SUPPORTED_PROVIDERS:
        return None

    norm_date = parse_and_normalize_date(date_val)
    if not norm_date:
        return None

    try:
        fth = float(fthg)
        fta = float(ftag)
        hth = float(hthg)
        hta = float(htag)
        m1 = float(ms_1)
        mx = float(ms_x)
        m2 = float(ms_2)

        for v in [fth, fta, hth, hta, m1, mx, m2]:
            if math.isnan(v) or math.isinf(v):
                return None

        if fth < 0 or fta < 0 or hth < 0 or hta < 0:
            return None
        if not (fth.is_integer() and fta.is_integer() and hth.is_integer() and hta.is_integer()):
            return None

        if hth > fth or hta > fta:
            return None

        if m1 <= 0 or mx <= 0 or m2 <= 0:
            return None

        f_res = str(ftr).strip().upper()
        h_res = str(htr).strip().upper()

        if f_res not in ['H', 'D', 'A'] or h_res not in ['H', 'D', 'A']:
            return None

        actual_ftr = 'H' if fth > fta else ('A' if fta > fth else 'D')
        if f_res != actual_ftr:
            return None

        actual_htr = 'H' if hth > hta else ('A' if hta > hth else 'D')
        if h_res != actual_htr:
            return None

        return {
            'league': lg,
            'season': seas,
            'date': norm_date,
            'home': hm,
            'away': aw,
            'fthg': int(fth),
            'ftag': int(fta),
            'ftr': f_res,
            'hthg': int(hth),
            'htag': int(hta),
            'htr': h_res,
            'ms_1': m1,
            'ms_x': mx,
            'ms_2': m2,
            'source_provider': sp,
            'hc': _parse_optional_non_neg_int(hc),
            'ac': _parse_optional_non_neg_int(ac),
            'hy': _parse_optional_non_neg_int(hy),
            'ay': _parse_optional_non_neg_int(ay),
            'hr': _parse_optional_non_neg_int(hr),
            'ar': _parse_optional_non_neg_int(ar),
        }
    except Exception:
        return None


# Rollback testleri için geliştirici hook'u
_migration_hook_error: Optional[Exception] = None


def init_sqlite_db(target_db: str = DB_NAME):
    """
    Güvenli Staging SQLite Migration Sistemi:
    - Eski 15 sütunlu şemadan yeni 21 sütunlu şemaya (korner & kart dahil) veri kaybı olmadan geçiş yapar.
    - Eksik sütun, fazladan sütun ve yanlış primary key yapısını tespit eder.
    - Bozuk kayıtları eler, geçerli kayıtları korur.
    - ROLLBACK sonrasında önceden var olan historical_matches_staging_new tablosunu kesinlikle korur.
    - Tahmin performansı ve meta veri tablolarını güvenli şekilde oluşturur.
    """
    conn = None
    try:
        conn = sqlite3.connect(target_db)
        cursor = conn.cursor()

        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='historical_matches'")
        table_exists = cursor.fetchone() is not None

        if not table_exists:
            cursor.execute('''
                CREATE TABLE historical_matches (
                    league TEXT,
                    season TEXT,
                    date TEXT,
                    home TEXT,
                    away TEXT,
                    fthg REAL,
                    ftag REAL,
                    ftr TEXT,
                    hthg REAL,
                    htag REAL,
                    htr TEXT,
                    ms_1 REAL,
                    ms_x REAL,
                    ms_2 REAL,
                    source_provider TEXT,
                    hc REAL,
                    ac REAL,
                    hy REAL,
                    ay REAL,
                    hr REAL,
                    ar REAL,
                    PRIMARY KEY (league, season, date, home, away, source_provider)
                )
            ''')
            conn.commit()
        else:
            cursor.execute("PRAGMA table_info(historical_matches)")
            columns_info = cursor.fetchall()
            existing_cols = [col[1] for col in columns_info]
            pk_columns = [col[1] for col in columns_info if col[5] > 0]

            missing_cols = [c for c in EXPECTED_COLUMNS if c not in existing_cols]
            extra_cols = [c for c in existing_cols if c not in EXPECTED_COLUMNS]
            is_pk_correct = pk_columns == EXPECTED_PK_LIST

            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('historical_matches_new', 'historical_matches_staging')")
            partial_tables = [row[0] for row in cursor.fetchall()]

            has_corrupt_data = False
            if not missing_cols and not extra_cols and is_pk_correct and not partial_tables:
                cursor.execute("SELECT * FROM historical_matches")
                all_old_rows = cursor.fetchall()
                for row in all_old_rows:
                    row_dict = {existing_cols[i]: row[i] for i in range(len(existing_cols))}
                    if validate_and_normalize_match(
                        row_dict.get('league'), row_dict.get('season'), row_dict.get('date'),
                        row_dict.get('home'), row_dict.get('away'), row_dict.get('fthg'),
                        row_dict.get('ftag'), row_dict.get('ftr'), row_dict.get('hthg'),
                        row_dict.get('htag'), row_dict.get('htr'), row_dict.get('ms_1'),
                        row_dict.get('ms_x'), row_dict.get('ms_2'), row_dict.get('source_provider'),
                        row_dict.get('hc'), row_dict.get('ac'), row_dict.get('hy'),
                        row_dict.get('ay'), row_dict.get('hr'), row_dict.get('ar')
                    ) is None:
                        has_corrupt_data = True
                        break

            if missing_cols or extra_cols or not is_pk_correct or partial_tables or has_corrupt_data:
                logging.info("SQLite şema güncellemesi veya bozuk kayıt temizliği başlatılıyor...")

                tables_to_harvest = ['historical_matches'] + partial_tables
                seen = set()
                tables_to_harvest = [x for x in tables_to_harvest if not (x in seen or seen.add(x))]

                harvested_records = []
                invalid_skipped_count = 0
                base_15_cols = set(EXPECTED_COLUMNS[:15])

                for t_name in tables_to_harvest:
                    cursor.execute(f"SELECT name FROM sqlite_master WHERE type='table' AND name='{t_name}'")
                    if not cursor.fetchone():
                        continue

                    cursor.execute(f"PRAGMA table_info({t_name})")
                    t_cols = [c[1] for c in cursor.fetchall()]

                    # Temel 15 sütunu barındıran tüm geçerli kaynak tabloları (eski 15 sütunlu veya yeni 21 sütunlu) kurtar
                    if not base_15_cols.issubset(set(t_cols)):
                        continue

                    cursor.execute(f"SELECT * FROM {t_name}")
                    rows = cursor.fetchall()

                    for r in rows:
                        if len(r) != len(t_cols):
                            continue
                        r_dict = {t_cols[i]: r[i] for i in range(len(t_cols))}
                        norm = validate_and_normalize_match(
                            r_dict.get('league'), r_dict.get('season'), r_dict.get('date'),
                            r_dict.get('home'), r_dict.get('away'), r_dict.get('fthg'),
                            r_dict.get('ftag'), r_dict.get('ftr'), r_dict.get('hthg'),
                            r_dict.get('htag'), r_dict.get('htr'), r_dict.get('ms_1'),
                            r_dict.get('ms_x'), r_dict.get('ms_2'), r_dict.get('source_provider'),
                            r_dict.get('hc'), r_dict.get('ac'), r_dict.get('hy'),
                            r_dict.get('ay'), r_dict.get('hr'), r_dict.get('ar')
                        )
                        if norm is None:
                            invalid_skipped_count += 1
                            continue
                        harvested_records.append(norm)

                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='historical_matches_staging_new'")
                staging_new_existed_before = cursor.fetchone() is not None

                cursor.execute("BEGIN TRANSACTION;")
                try:
                    if not staging_new_existed_before:
                        cursor.execute("DROP TABLE IF EXISTS historical_matches_staging_new;")

                    cursor.execute('''
                        CREATE TABLE IF NOT EXISTS historical_matches_staging_new (
                            league TEXT,
                            season TEXT,
                            date TEXT,
                            home TEXT,
                            away TEXT,
                            fthg REAL,
                            ftag REAL,
                            ftr TEXT,
                            hthg REAL,
                            htag REAL,
                            htr TEXT,
                            ms_1 REAL,
                            ms_x REAL,
                            ms_2 REAL,
                            source_provider TEXT,
                            hc REAL,
                            ac REAL,
                            hy REAL,
                            ay REAL,
                            hr REAL,
                            ar REAL,
                            PRIMARY KEY (league, season, date, home, away, source_provider)
                        )
                    ''')

                    migrated_count = 0
                    for norm in harvested_records:
                        cursor.execute('''
                            INSERT OR IGNORE INTO historical_matches_staging_new
                            (league, season, date, home, away, fthg, ftag, ftr, hthg, htag, htr, ms_1, ms_x, ms_2, source_provider, hc, ac, hy, ay, hr, ar)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ''', (
                            norm['league'], norm['season'], norm['date'], norm['home'], norm['away'],
                            norm['fthg'], norm['ftag'], norm['ftr'], norm['hthg'], norm['htag'], norm['htr'],
                            norm['ms_1'], norm['ms_x'], norm['ms_2'], norm['source_provider'],
                            norm['hc'], norm['ac'], norm['hy'], norm['ay'], norm['hr'], norm['ar']
                        ))
                        if cursor.rowcount > 0:
                            migrated_count += 1

                    global _migration_hook_error
                    if _migration_hook_error is not None:
                        raise _migration_hook_error

                    cursor.execute("PRAGMA table_info(historical_matches_staging_new)")
                    st_info = cursor.fetchall()
                    st_cols = [c[1] for c in st_info]
                    st_pk = [c[1] for c in st_info if c[5] > 0]

                    if st_cols != EXPECTED_COLUMNS or st_pk != EXPECTED_PK_LIST:
                        raise Exception("Staging şema veya Primary Key doğrulaması başarısız!")

                    for t_name in tables_to_harvest:
                        cursor.execute(f"DROP TABLE IF EXISTS {t_name};")

                    cursor.execute("ALTER TABLE historical_matches_staging_new RENAME TO historical_matches;")
                    conn.commit()
                    logging.info(f"Migration başarılı. Taşınan: {migrated_count}, Geçersiz Atlanan: {invalid_skipped_count}")
                except Exception as inner_e:
                    cursor.execute("ROLLBACK;")
                    if not staging_new_existed_before:
                        cursor.execute("DROP TABLE IF EXISTS historical_matches_staging_new;")
                    logging.error(f"Migration hatası, ROLLBACK uygulandı: {inner_e}")
                    raise inner_e

        # Tahmin kayıt ve performans değerlendirme tablosu
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS prediction_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                match_date TEXT NOT NULL,
                league TEXT NOT NULL,
                home TEXT NOT NULL,
                away TEXT NOT NULL,
                market TEXT NOT NULL,
                selection TEXT NOT NULL,
                odds REAL NOT NULL,
                est_prob REAL NOT NULL,
                actual_outcome INTEGER DEFAULT NULL,
                status TEXT DEFAULT 'Bekliyor'
            )
        ''')

        # Son veri güncelleme meta tablosu
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS sync_metadata (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')
        conn.commit()
    except Exception as e:
        logging.critical(f"Kritik SQLite Migration Hatası: {e}")
        if target_db == DB_NAME:
            st.error(f"Veritabanı şema güncellemesi sırasında hata oluştu: {e}")
            st.stop()
        else:
            raise e
    finally:
        if conn:
            conn.close()


init_sqlite_db()

# ==============================================================================
# 1. KURUMSAL KOYU TEMA & STİL YAPILANDIRMASI (LACİVERT/ANTRASİT + TURKUAZ/ALTIN)
# ==============================================================================
st.markdown("""
    <style>
    :root {
        --bg-primary: #090d16;
        --bg-secondary: #111827;
        --card-bg: rgba(17, 24, 39, 0.78);
        --border-subtle: rgba(255, 255, 255, 0.08);
        --accent-cyan: #06b6d4;
        --accent-emerald: #10b981;
        --accent-gold: #f59e0b;
        --accent-red: #ef4444;
        --text-main: #f1f5f9;
        --text-muted: #94a3b8;
    }

    .stApp {
        background: radial-gradient(circle at 15% 15%, #0f172a 0%, #090d16 60%, #05080f 100%);
        color: var(--text-main);
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }

    [data-testid="stSidebar"] {
        background-color: #0b101b !important;
        border-right: 1px solid rgba(6, 182, 212, 0.15);
    }

    .brand-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 14px 20px;
        background: linear-gradient(90deg, rgba(15,23,42,0.9) 0%, rgba(6,182,212,0.12) 100%);
        border: 1px solid rgba(6, 182, 212, 0.25);
        border-radius: 14px;
        margin-bottom: 18px;
    }

    .gradient-title {
        background: linear-gradient(135deg, #22d3ee 0%, #10b981 55%, #f59e0b 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        font-weight: 900;
        font-size: 2.0rem;
        letter-spacing: -0.02em;
        margin: 0;
    }

    .badge-prematch {
        background: rgba(16, 185, 129, 0.15);
        color: #34d399;
        border: 1px solid rgba(16, 185, 129, 0.35);
        padding: 5px 12px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
        letter-spacing: 0.04em;
    }

    .glass-card {
        background: var(--card-bg);
        backdrop-filter: blur(14px);
        -webkit-backdrop-filter: blur(14px);
        border: 1px solid var(--border-subtle);
        border-radius: 14px;
        padding: 18px;
        margin-bottom: 14px;
        box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
    }

    .kpi-card {
        background: linear-gradient(145deg, rgba(30, 41, 59, 0.65), rgba(15, 23, 42, 0.85));
        border: 1px solid rgba(6, 182, 212, 0.22);
        border-radius: 12px;
        padding: 14px 12px;
        text-align: center;
        transition: transform 0.2s ease, border-color 0.2s ease;
    }
    .kpi-card:hover {
        border-color: rgba(6, 182, 212, 0.6);
        transform: translateY(-2px);
    }

    .kpi-val-cyan { font-size: 1.55rem; font-weight: 800; color: #22d3ee; }
    .kpi-val-emerald { font-size: 1.55rem; font-weight: 800; color: #10b981; }
    .kpi-val-gold { font-size: 1.55rem; font-weight: 800; color: #f59e0b; }
    .kpi-val-red { font-size: 1.55rem; font-weight: 800; color: #ef4444; }

    .kpi-label {
        font-size: 0.74rem;
        color: #94a3b8;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        margin-top: 4px;
    }

    .stat-row {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 8px 10px;
        border-bottom: 1px solid rgba(255,255,255,0.05);
        font-size: 0.9rem;
    }
    .stat-row:last-child { border-bottom: none; }
    .stat-highlight { color: #f59e0b; font-weight: 700; }
    .stat-cyan { color: #22d3ee; font-weight: 700; }
    .stat-green { color: #10b981; font-weight: 700; }

    .rel-badge-high {
        background: rgba(16, 185, 129, 0.16); color: #34d399;
        padding: 2px 8px; border-radius: 6px; font-size: 0.75rem; font-weight: 600;
    }
    .rel-badge-med {
        background: rgba(245, 158, 11, 0.16); color: #fbbf24;
        padding: 2px 8px; border-radius: 6px; font-size: 0.75rem; font-weight: 600;
    }
    .rel-badge-low {
        background: rgba(239, 68, 68, 0.16); color: #f87171;
        padding: 2px 8px; border-radius: 6px; font-size: 0.75rem; font-weight: 600;
    }
    </style>
""", unsafe_allow_html=True)

# ==============================================================================
# 2. 18 LİG KAPSAMI VE VERİTABANI İŞLEMLERİ
# ==============================================================================
LEAGUES = {
    "Türkiye Süper Lig": {"code": "T1", "country": "Türkiye"},
    "İngiltere Premier League": {"code": "E0", "country": "İngiltere"},
    "İngiltere Championship": {"code": "E1", "country": "İngiltere"},
    "İngiltere League One": {"code": "E2", "country": "İngiltere"},
    "İngiltere League Two": {"code": "E3", "country": "İngiltere"},
    "İspanya La Liga": {"code": "SP1", "country": "İspanya"},
    "İspanya Segunda": {"code": "SP2", "country": "İspanya"},
    "İtalya Serie A": {"code": "I1", "country": "İtalya"},
    "İtalya Serie B": {"code": "I2", "country": "İtalya"},
    "Almanya Bundesliga": {"code": "D1", "country": "Almanya"},
    "Almanya 2. Bundesliga": {"code": "D2", "country": "Almanya"},
    "Fransa Ligue 1": {"code": "F1", "country": "Fransa"},
    "Fransa Ligue 2": {"code": "F2", "country": "Fransa"},
    "Hollanda Eredivisie": {"code": "N1", "country": "Hollanda"},
    "Portekiz Primeira Liga": {"code": "P1", "country": "Portekiz"},
    "Belçika Pro League": {"code": "B1", "country": "Belçika"},
    "İskoçya Premiership": {"code": "SC0", "country": "İskoçya"},
    "Yunanistan Super League": {"code": "G1", "country": "Yunanistan"},
}

SEASONS = ["2122", "2223", "2324", "2425", "2526", "2627"]


def get_db_overview_stats(target_db: str = DB_NAME) -> Dict[str, Any]:
    """Ana sayfa için gerçek kayıtlı maç sayısı, lig/sezon kapsamı ve son güncelleme zamanını döner."""
    conn = None
    try:
        conn = sqlite3.connect(target_db)
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM historical_matches")
        total_matches = cur.fetchone()[0]

        cur.execute("SELECT COUNT(DISTINCT league) FROM historical_matches")
        cached_leagues = cur.fetchone()[0]

        cur.execute("SELECT COUNT(DISTINCT season) FROM historical_matches")
        cached_seasons = cur.fetchone()[0]

        cur.execute("SELECT value FROM sync_metadata WHERE key = 'last_sync'")
        row = cur.fetchone()
        last_sync = row[0] if row else "Henüz Senkronize Edilmedi"

        return {
            "total_matches": total_matches,
            "cached_leagues": cached_leagues,
            "cached_seasons": cached_seasons,
            "last_sync": last_sync,
        }
    except Exception:
        return {"total_matches": 0, "cached_leagues": 0, "cached_seasons": 0, "last_sync": "Bilinmiyor"}
    finally:
        if conn:
            conn.close()


def load_from_sqlite(league_name: str, season_str: str, odds_provider: str, target_db: str = DB_NAME) -> pd.DataFrame:
    conn = None
    try:
        conn = sqlite3.connect(target_db)
        query = """
            SELECT league, season, date, home, away, fthg, ftag, ftr, hthg, htag, htr,
                   ms_1, ms_x, ms_2, source_provider, hc, ac, hy, ay, hr, ar
            FROM historical_matches
            WHERE league = ? AND season = ? AND source_provider = ?
        """
        df = pd.read_sql(query, conn, params=(league_name, season_str, odds_provider))
        if not df.empty:
            df = df.rename(columns={
                'league': 'League', 'season': 'Season',
                'date': 'Date', 'home': 'Home', 'away': 'Away',
                'fthg': 'FTHG', 'ftag': 'FTAG', 'ftr': 'FTR',
                'hthg': 'HTHG', 'htag': 'HTAG', 'htr': 'HTR',
                'ms_1': 'MS_1', 'ms_x': 'MS_X', 'ms_2': 'MS_2',
                'source_provider': 'Source',
                'hc': 'HC', 'ac': 'AC', 'hy': 'HY', 'ay': 'AY', 'hr': 'HR', 'ar': 'AR'
            })
            return df
    except Exception as e:
        logging.error(f"SQLite okuma hatası ({league_name} - {season_str} - {odds_provider}): {e}")
    finally:
        if conn:
            conn.close()
    return pd.DataFrame()


def save_to_sqlite(df: pd.DataFrame, league_name: str, season_str: str, odds_provider: str, target_db: str = DB_NAME) -> Dict[str, int]:
    """
    Atomik Kayıt Motoru:
    - Desteklenmeyen sağlayıcıları reddeder.
    - Hata durumunda rollback yapar ve hatayı tekrar yükseltir.
    - Yinelenen kayıtları ve korner/kart verilerini güvenle işler.
    """
    if df.empty:
        return {'new_added': 0, 'already_exists': 0, 'invalid_skipped': 0}

    if odds_provider not in SUPPORTED_PROVIDERS:
        raise ValueError(f"Desteklenmeyen oran sağlayıcı: {odds_provider}")

    conn = None
    new_added = 0
    already_exists = 0
    invalid_skipped = 0

    try:
        conn = sqlite3.connect(target_db)
        cursor = conn.cursor()
        cursor.execute("BEGIN TRANSACTION;")

        for _, row in df.iterrows():
            norm = validate_and_normalize_match(
                league_name, season_str,
                row.get('Date'), row.get('Home'), row.get('Away'),
                row.get('FTHG'), row.get('FTAG'), row.get('FTR'),
                row.get('HTHG'), row.get('HTAG'), row.get('HTR'),
                row.get('MS_1'), row.get('MS_X'), row.get('MS_2'),
                odds_provider,
                row.get('HC'), row.get('AC'),
                row.get('HY'), row.get('AY'),
                row.get('HR'), row.get('AR')
            )

            if norm is None:
                invalid_skipped += 1
                continue

            cursor.execute('''
                SELECT 1 FROM historical_matches
                WHERE league = ? AND season = ? AND date = ? AND home = ? AND away = ? AND source_provider = ?
            ''', (
                norm['league'], norm['season'], norm['date'],
                norm['home'], norm['away'], norm['source_provider']
            ))
            exists = cursor.fetchone()

            if exists:
                already_exists += 1
            else:
                cursor.execute('''
                    INSERT OR IGNORE INTO historical_matches
                    (league, season, date, home, away, fthg, ftag, ftr, hthg, htag, htr, ms_1, ms_x, ms_2, source_provider, hc, ac, hy, ay, hr, ar)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    norm['league'], norm['season'], norm['date'], norm['home'], norm['away'],
                    norm['fthg'], norm['ftag'], norm['ftr'], norm['hthg'], norm['htag'], norm['htr'],
                    norm['ms_1'], norm['ms_x'], norm['ms_2'], norm['source_provider'],
                    norm['hc'], norm['ac'], norm['hy'], norm['ay'], norm['hr'], norm['ar']
                ))
                if cursor.rowcount > 0:
                    new_added += 1
                else:
                    already_exists += 1

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("INSERT OR REPLACE INTO sync_metadata (key, value) VALUES ('last_sync', ?)", (now_str,))
        conn.commit()
        return {'new_added': new_added, 'already_exists': already_exists, 'invalid_skipped': invalid_skipped}
    except Exception as e:
        if conn:
            conn.rollback()
        logging.error(f"SQLite kayıt işleminde hata, ROLLBACK yapıldı: {e}")
        raise e
    finally:
        if conn:
            conn.close()


# ==============================================================================
# 3. VERİ TEMİZLİĞİ VE FOOTBALL-DATA.CO.UK İNDİRME MOTORU
# ==============================================================================
def get_clean_valid_matches(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df.copy()

    valid_rows = []
    for _, row in df.iterrows():
        norm = validate_and_normalize_match(
            row.get('League'), row.get('Season'),
            row.get('Date'), row.get('Home'), row.get('Away'),
            row.get('FTHG'), row.get('FTAG'), row.get('FTR'),
            row.get('HTHG'), row.get('HTAG'), row.get('HTR'),
            row.get('MS_1'), row.get('MS_X'), row.get('MS_2'),
            row.get('Source'),
            row.get('HC'), row.get('AC'),
            row.get('HY'), row.get('AY'),
            row.get('HR'), row.get('AR')
        )
        if norm:
            valid_rows.append({
                'League': norm['league'],
                'Season': norm['season'],
                'Date': norm['date'],
                'Home': norm['home'],
                'Away': norm['away'],
                'FTHG': norm['fthg'],
                'FTAG': norm['ftag'],
                'FTR': norm['ftr'],
                'HTHG': norm['hthg'],
                'HTAG': norm['htag'],
                'HTR': norm['htr'],
                'MS_1': norm['ms_1'],
                'MS_X': norm['ms_x'],
                'MS_2': norm['ms_2'],
                'Source': norm['source_provider'],
                'HC': norm['hc'],
                'AC': norm['ac'],
                'HY': norm['hy'],
                'AY': norm['ay'],
                'HR': norm['hr'],
                'AR': norm['ar'],
            })

    return pd.DataFrame(valid_rows)


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_single_league_season(league_code: str, season_code: str, league_name: str, odds_pref: str = "Bet365") -> Tuple[pd.DataFrame, str]:
    if odds_pref not in SUPPORTED_PROVIDERS:
        return pd.DataFrame(), f"Desteklenmeyen Sağlayıcı ({odds_pref})"

    season_str = f"20{season_code[:2]}-20{season_code[2:]}"

    cached_df = load_from_sqlite(league_name, season_str, odds_pref)
    if not cached_df.empty:
        cleaned_cached = get_clean_valid_matches(cached_df)
        if not cleaned_cached.empty:
            return cleaned_cached, "Önbellekten Yüklendi (Aktif)"

    url = f"https://www.football-data.co.uk/mmz4281/{season_code}/{league_code}.csv"
    try:
        res = requests.get(url, timeout=8)
        if res.status_code == 404:
            return pd.DataFrame(), "Sezon Dosyası Yayınlanmadı (HTTP 404)"
        if res.status_code != 200:
            return pd.DataFrame(), f"Erişim Hatası (HTTP {res.status_code})"

        df = pd.read_csv(io.StringIO(res.text), on_bad_lines='skip', encoding_errors='replace')
        if df.empty:
            return pd.DataFrame(), "Boş CSV Dosyası"

        if odds_pref == "Pinnacle":
            h_col, x_col, a_col = 'PSH', 'PSD', 'PSA'
        elif odds_pref == "Ortalama (Avg)":
            h_col, x_col, a_col = 'AvgH', 'AvgD', 'AvgA'
        elif odds_pref == "Bet365":
            h_col, x_col, a_col = 'B365H', 'B365D', 'B365A'
        else:
            return pd.DataFrame(), f"Geçersiz Sağlayıcı ({odds_pref})"

        if h_col not in df.columns or x_col not in df.columns or a_col not in df.columns:
            return pd.DataFrame(), f"Kaynakta {odds_pref} Sütunu Yok"

        df['League'] = league_name
        df['Season'] = season_str
        df['Source'] = odds_pref

        col_map = {h_col: 'MS_1', x_col: 'MS_X', a_col: 'MS_2'}
        for c in df.columns:
            clean_l = c.strip().lower()
            if clean_l == 'date': col_map[c] = 'Date'
            elif clean_l == 'hometeam': col_map[c] = 'Home'
            elif clean_l == 'awayteam': col_map[c] = 'Away'
            elif clean_l == 'fthg': col_map[c] = 'FTHG'
            elif clean_l == 'ftag': col_map[c] = 'FTAG'
            elif clean_l == 'ftr': col_map[c] = 'FTR'
            elif clean_l == 'hthg': col_map[c] = 'HTHG'
            elif clean_l == 'htag': col_map[c] = 'HTAG'
            elif clean_l == 'htr': col_map[c] = 'HTR'
            elif clean_l == 'hc': col_map[c] = 'HC'
            elif clean_l == 'ac': col_map[c] = 'AC'
            elif clean_l == 'hy': col_map[c] = 'HY'
            elif clean_l == 'ay': col_map[c] = 'AY'
            elif clean_l == 'hr': col_map[c] = 'HR'
            elif clean_l == 'ar': col_map[c] = 'AR'

        df = df.rename(columns=col_map)
        cleaned_df = get_clean_valid_matches(df)
        if cleaned_df.empty:
            return pd.DataFrame(), "Geçerli Maç Kaydı Bulunamadı"

        save_to_sqlite(cleaned_df, league_name, season_str, odds_pref)
        return cleaned_df, "Canlı Arşivden İndirildi (Başarılı)"
    except Exception as e:
        logging.error(f"Veri çekme hatası ({league_name} - {season_code}): {e}")
        return pd.DataFrame(), f"Bağlantı Hatası: {str(e)[:45]}"


def fetch_selected_dataset(selected_leagues: List[str], selected_seasons: List[str], odds_pref: str = "Bet365") -> Tuple[pd.DataFrame, Dict[str, str]]:
    frames = []
    status_report = {}
    for lg in selected_leagues:
        code = LEAGUES[lg]["code"]
        for s in selected_seasons:
            sub_df, status = fetch_single_league_season(code, s, lg, odds_pref)
            status_report[f"{lg} ({s})"] = status
            if not sub_df.empty:
                frames.append(sub_df)
    if not frames:
        return pd.DataFrame(), status_report
    return pd.concat(frames, ignore_index=True), status_report


# ==============================================================================
# 4. KAPSAMLI MAÇ ÖNCESİ ANALİZ MOTORLARI (GOL, İY/MS, KORNER, KART, TAKIM, ORAN)
# ==============================================================================
def get_reliability_badge(n: int) -> Tuple[str, str]:
    """Örneklem sayısına göre güvenilirlik derecesi ve CSS sınıfı döner."""
    if n >= 50:
        return f"Yüksek Güvenilirlik (n={n})", "rel-badge-high"
    elif n >= 15:
        return f"Orta Güvenilirlik (n={n})", "rel-badge-med"
    else:
        return f"Düşük Örneklem Uyarısı (n={n})", "rel-badge-low"


def calculate_similarity_and_filter(df: pd.DataFrame, ms1: float, msx: float, ms2: float, tolerance_pct: float) -> pd.DataFrame:
    if df.empty or ms1 <= 0 or msx <= 0 or ms2 <= 0:
        return pd.DataFrame()

    d = df.copy()
    required_odds = ['MS_1', 'MS_X', 'MS_2']
    for col in required_odds:
        if col not in d.columns:
            return pd.DataFrame()
        d[col] = pd.to_numeric(d[col], errors='coerce')

    d = d.dropna(subset=required_odds)
    d = d[(d['MS_1'] > 0) & (d['MS_X'] > 0) & (d['MS_2'] > 0)].copy()
    if d.empty:
        return d

    tol = tolerance_pct / 100.0
    cond_1 = (d['MS_1'] >= ms1 * (1 - tol)) & (d['MS_1'] <= ms1 * (1 + tol))
    cond_x = (d['MS_X'] >= msx * (1 - tol)) & (d['MS_X'] <= msx * (1 + tol))
    cond_2 = (d['MS_2'] >= ms2 * (1 - tol)) & (d['MS_2'] <= ms2 * (1 + tol))

    filtered = d[cond_1 & cond_x & cond_2].copy()
    if filtered.empty:
        return filtered

    def calc_percentage_distance_score(row):
        diff_1 = abs(row['MS_1'] - ms1) / ms1
        diff_x = abs(row['MS_X'] - msx) / msx
        diff_2 = abs(row['MS_2'] - ms2) / ms2
        avg_deviation = (diff_1 + diff_x + diff_2) / 3.0
        score = max(0.0, 100.0 - (avg_deviation * 100.0 * 2.0))
        return round(score, 1)

    filtered['Oran Benzerliği %'] = filtered.apply(calc_percentage_distance_score, axis=1)
    if 'Date' in filtered.columns:
        filtered = filtered.sort_values(by=['Oran Benzerliği %', 'Date'], ascending=[False, False])
    else:
        filtered = filtered.sort_values(by='Oran Benzerliği %', ascending=False)

    return filtered


def compute_comprehensive_goal_markets(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Talimat 3: Tüm Gol Pazarları Analizi
    - İlk yarı ve ikinci yarı 1.5 gol pazarları tamamen bağımsız hesaplanır.
    """
    n = len(df)
    if n == 0:
        return {"n": 0}

    ft_goals = df['FTHG'] + df['FTAG']
    ht_goals = df['HTHG'] + df['HTAG']
    sh_home = df['FTHG'] - df['HTHG']
    sh_away = df['FTAG'] - df['HTAG']
    sh_goals = sh_home + sh_away

    def over_under(series: pd.Series, line: float) -> Dict[str, Any]:
        over_c = int((series > line).sum())
        under_c = n - over_c
        return {
            "over_c": over_c,
            "over_p": round((over_c / n) * 100, 1),
            "under_c": under_c,
            "under_p": round((under_c / n) * 100, 1),
        }

    # Her iki yarıda ayrı ayrı 1.5 üst-alt (bağımsız değerlendirme)
    both_halves_o15_c = int(((ht_goals > 1.5) & (sh_goals > 1.5)).sum())
    both_halves_u15_c = int(((ht_goals <= 1.5) & (sh_goals <= 1.5)).sum())

    # Gol var-yok pazarları
    ht_gg_c = int((ht_goals > 0).sum())
    sh_gg_c = int((sh_goals > 0).sum())
    btts_c = int(((df['FTHG'] > 0) & (df['FTAG'] > 0)).sum())

    # Toplam gol aralıkları
    g_0_1 = int((ft_goals <= 1).sum())
    g_2_3 = int(((ft_goals >= 2) & (ft_goals <= 3)).sum())
    g_4_5 = int(((ft_goals >= 4) & (ft_goals <= 5)).sum())
    g_6_p = int((ft_goals >= 6).sum())

    return {
        "n": n,
        "ft_avg": round(float(ft_goals.mean()), 2),
        "ht_avg": round(float(ht_goals.mean()), 2),
        "sh_avg": round(float(sh_goals.mean()), 2),
        "home_avg": round(float(df['FTHG'].mean()), 2),
        "away_avg": round(float(df['FTAG'].mean()), 2),
        "ft_ou": {
            "0.5": over_under(ft_goals, 0.5),
            "1.5": over_under(ft_goals, 1.5),
            "2.5": over_under(ft_goals, 2.5),
            "3.5": over_under(ft_goals, 3.5),
            "4.5": over_under(ft_goals, 4.5),
        },
        "ht_ou": {
            "0.5": over_under(ht_goals, 0.5),
            "1.5": over_under(ht_goals, 1.5),
            "2.5": over_under(ht_goals, 2.5),
        },
        "sh_ou": {
            "0.5": over_under(sh_goals, 0.5),
            "1.5": over_under(sh_goals, 1.5),
            "2.5": over_under(sh_goals, 2.5),
        },
        "both_halves_o15": {"c": both_halves_o15_c, "p": round((both_halves_o15_c / n) * 100, 1)},
        "both_halves_u15": {"c": both_halves_u15_c, "p": round((both_halves_u15_c / n) * 100, 1)},
        "ht_goal": {"yes_c": ht_gg_c, "yes_p": round((ht_gg_c / n) * 100, 1), "no_c": n - ht_gg_c, "no_p": round(((n - ht_gg_c) / n) * 100, 1)},
        "sh_goal": {"yes_c": sh_gg_c, "yes_p": round((sh_gg_c / n) * 100, 1), "no_c": n - sh_gg_c, "no_p": round(((n - sh_gg_c) / n) * 100, 1)},
        "btts": {"yes_c": btts_c, "yes_p": round((btts_c / n) * 100, 1), "no_c": n - btts_c, "no_p": round(((n - btts_c) / n) * 100, 1)},
        "home_ou": {
            "0.5": over_under(df['FTHG'], 0.5),
            "1.5": over_under(df['FTHG'], 1.5),
            "2.5": over_under(df['FTHG'], 2.5),
        },
        "away_ou": {
            "0.5": over_under(df['FTAG'], 0.5),
            "1.5": over_under(df['FTAG'], 1.5),
            "2.5": over_under(df['FTAG'], 2.5),
        },
        "ranges": {
            "0-1 Gol": {"c": g_0_1, "p": round((g_0_1 / n) * 100, 1)},
            "2-3 Gol": {"c": g_2_3, "p": round((g_2_3 / n) * 100, 1)},
            "4-5 Gol": {"c": g_4_5, "p": round((g_4_5 / n) * 100, 1)},
            "6+ Gol": {"c": g_6_p, "p": round((g_6_p / n) * 100, 1)},
        }
    }


def compute_ht_ft_matrix(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """
    Talimat 4: 9'lu İY/MS Kombinasyon Analizi (1/1, 1/X, 1/2, X/1, X/X, X/2, 2/1, 2/X, 2/2)
    """
    n = len(df)
    combos_order = ["1/1", "1/X", "1/2", "X/1", "X/X", "X/2", "2/1", "2/X", "2/2"]
    if n == 0:
        return [{"Kombinasyon": c, "Maç Sayısı": 0, "Gerçekleşme %": 0.0, "Güvenilirlik": "Veri Yok"} for c in combos_order]

    map_code = {"H": "1", "D": "X", "A": "2"}
    ht_mapped = df['HTR'].map(map_code)
    ft_mapped = df['FTR'].map(map_code)
    combined = ht_mapped + "/" + ft_mapped
    counts = combined.value_counts()

    results = []
    for c in combos_order:
        cnt = int(counts.get(c, 0))
        pct = round((cnt / n) * 100, 1)
        rel_text = "Yüksek (n≥50)" if n >= 50 else ("Orta (15≤n<50)" if n >= 15 else "Düşük Örneklem (n<15)")
        results.append({
            "Kombinasyon": c,
            "Maç Sayısı": cnt,
            "Gerçekleşme %": pct,
            "İncelenen Örneklem": n,
            "Güvenilirlik": rel_text
        })
    return results


def compute_corner_and_card_stats(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Talimat 5 & 6: Gerçek Korner (HC, AC) ve Kart (HY, AY, HR, AR) Analizi.
    Eksik veri varsa uydurulmaz; yalnızca korner/kart sütunu dolu olan maçlar üzerinden hesaplanır.
    """
    if df.empty:
        return {"has_corners": False, "has_cards": False}

    d = df.copy()
    for col in ['HC', 'AC', 'HY', 'AY', 'HR', 'AR']:
        if col in d.columns:
            d[col] = pd.to_numeric(d[col], errors='coerce')
        else:
            d[col] = float('nan')

    valid_corners = d.dropna(subset=['HC', 'AC']).copy()
    valid_cards = d.dropna(subset=['HY', 'AY']).copy()

    corner_res: Dict[str, Any] = {"has_corners": False, "n": 0}
    if not valid_corners.empty:
        nc = len(valid_corners)
        tot_c = valid_corners['HC'] + valid_corners['AC']
        corner_res = {
            "has_corners": True,
            "n": nc,
            "total_avg": round(float(tot_c.mean()), 2),
            "home_avg": round(float(valid_corners['HC'].mean()), 2),
            "away_avg": round(float(valid_corners['AC'].mean()), 2),
            "ht_available": False,  # Football-Data.co.uk kaynaklarında ilk yarı korner yoktur
            "ou": {
                "7.5 Üst": {"c": int((tot_c > 7.5).sum()), "p": round(((tot_c > 7.5).sum() / nc) * 100, 1)},
                "8.5 Üst": {"c": int((tot_c > 8.5).sum()), "p": round(((tot_c > 8.5).sum() / nc) * 100, 1)},
                "9.5 Üst": {"c": int((tot_c > 9.5).sum()), "p": round(((tot_c > 9.5).sum() / nc) * 100, 1)},
                "10.5 Üst": {"c": int((tot_c > 10.5).sum()), "p": round(((tot_c > 10.5).sum() / nc) * 100, 1)},
                "11.5 Üst": {"c": int((tot_c > 11.5).sum()), "p": round(((tot_c > 11.5).sum() / nc) * 100, 1)},
            }
        }

    card_res: Dict[str, Any] = {"has_cards": False, "n": 0}
    if not valid_cards.empty:
        nk = len(valid_cards)
        hr_clean = valid_cards['HR'].fillna(0)
        ar_clean = valid_cards['AR'].fillna(0)
        home_cards = valid_cards['HY'] + hr_clean
        away_cards = valid_cards['AY'] + ar_clean
        tot_cards = home_cards + away_cards
        tot_yellow = valid_cards['HY'] + valid_cards['AY']
        tot_red = hr_clean + ar_clean

        card_res = {
            "has_cards": True,
            "n": nk,
            "total_avg": round(float(tot_cards.mean()), 2),
            "yellow_avg": round(float(tot_yellow.mean()), 2),
            "red_avg": round(float(tot_red.mean()), 2),
            "home_avg": round(float(home_cards.mean()), 2),
            "away_avg": round(float(away_cards.mean()), 2),
            "ht_available": False,  # Football-Data.co.uk kaynaklarında ilk yarı kart yoktur
            "ou": {
                "2.5 Üst": {"c": int((tot_cards > 2.5).sum()), "p": round(((tot_cards > 2.5).sum() / nk) * 100, 1)},
                "3.5 Üst": {"c": int((tot_cards > 3.5).sum()), "p": round(((tot_cards > 3.5).sum() / nk) * 100, 1)},
                "4.5 Üst": {"c": int((tot_cards > 4.5).sum()), "p": round(((tot_cards > 4.5).sum() / nk) * 100, 1)},
                "5.5 Üst": {"c": int((tot_cards > 5.5).sum()), "p": round(((tot_cards > 5.5).sum() / nk) * 100, 1)},
            }
        }

    return {"corners": corner_res, "cards": card_res}


def compute_team_profile(df: pd.DataFrame, team_name: str, venue: str = "Tümü", last_n: int = 10) -> Dict[str, Any]:
    """
    Talimat 7: Takım Performans Profili (Son 5/10/20 maç, İç saha/Deplasman, 1Y/2Y gol, Korner/Kart)
    """
    if df.empty or not team_name:
        return {"n": 0}

    d = df.sort_values(by="Date", ascending=False).copy()
    if venue == "İç Saha":
        team_df = d[d['Home'] == team_name].head(last_n)
    elif venue == "Deplasman":
        team_df = d[d['Away'] == team_name].head(last_n)
    else:
        team_df = d[(d['Home'] == team_name) | (d['Away'] == team_name)].head(last_n)

    n = len(team_df)
    if n == 0:
        return {"n": 0}

    gf_list, ga_list, ht_gf_list, sh_gf_list = [], [], [], []
    team_corners, team_cards = [], []
    wins, draws, losses = 0, 0, 0

    for _, r in team_df.iterrows():
        is_home = (r['Home'] == team_name)
        gf = r['FTHG'] if is_home else r['FTAG']
        ga = r['FTAG'] if is_home else r['FTHG']
        ht_gf = r['HTHG'] if is_home else r['HTAG']
        sh_gf = gf - ht_gf

        gf_list.append(gf)
        ga_list.append(ga)
        ht_gf_list.append(ht_gf)
        sh_gf_list.append(sh_gf)

        if gf > ga:
            wins += 1
        elif gf == ga:
            draws += 1
        else:
            losses += 1

        c_val = r.get('HC') if is_home else r.get('AC')
        if c_val is not None and not pd.isna(c_val):
            team_corners.append(float(c_val))

        y_val = r.get('HY') if is_home else r.get('AY')
        r_val = r.get('HR') if is_home else r.get('AR')
        if y_val is not None and not pd.isna(y_val):
            tot_k = float(y_val) + (float(r_val) if (r_val is not None and not pd.isna(r_val)) else 0.0)
            team_cards.append(tot_k)

    return {
        "n": n,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "win_pct": round((wins / n) * 100, 1),
        "gf_avg": round(sum(gf_list) / n, 2),
        "ga_avg": round(sum(ga_list) / n, 2),
        "ht_gf_avg": round(sum(ht_gf_list) / n, 2),
        "sh_gf_avg": round(sum(sh_gf_list) / n, 2),
        "corner_avg": round(sum(team_corners) / len(team_corners), 2) if team_corners else None,
        "corner_n": len(team_corners),
        "card_avg": round(sum(team_cards) / len(team_cards), 2) if team_cards else None,
        "card_n": len(team_cards),
        "matches": team_df
    }


def compute_brier_score_stats(target_db: str = DB_NAME) -> Dict[str, Any]:
    """
    Talimat 12: Gerçek Tahmin Performansı ve Brier Skoru Motoru
    """
    conn = None
    try:
        conn = sqlite3.connect(target_db)
        df = pd.read_sql("SELECT * FROM prediction_logs ORDER BY created_at DESC", conn)
        if df.empty:
            return {"total": 0, "settled": 0}

        settled_df = df[df['actual_outcome'].isin([0, 1])].copy()
        if settled_df.empty:
            return {"total": len(df), "settled": 0, "all_df": df}

        # Brier Score = mean((p_i - o_i)^2)
        settled_df['brier'] = (settled_df['est_prob'] - settled_df['actual_outcome']) ** 2
        brier_score = round(float(settled_df['brier'].mean()), 4)
        wins = int((settled_df['actual_outcome'] == 1).sum())
        win_rate = round((wins / len(settled_df)) * 100, 1)

        market_perf = settled_df.groupby('market').agg(
            Toplam=('id', 'count'),
            Basarili=('actual_outcome', 'sum'),
            Brier=('brier', 'mean')
        ).reset_index()
        market_perf['Basari %'] = ((market_perf['Basarili'] / market_perf['Toplam']) * 100).round(1)
        market_perf['Brier'] = market_perf['Brier'].round(4)

        league_perf = settled_df.groupby('league').agg(
            Toplam=('id', 'count'),
            Basarili=('actual_outcome', 'sum'),
            Brier=('brier', 'mean')
        ).reset_index()
        league_perf['Basari %'] = ((league_perf['Basarili'] / league_perf['Toplam']) * 100).round(1)
        league_perf['Brier'] = league_perf['Brier'].round(4)

        return {
            "total": len(df),
            "settled": len(settled_df),
            "wins": wins,
            "win_rate": win_rate,
            "brier_score": brier_score,
            "market_perf": market_perf,
            "league_perf": league_perf,
            "all_df": df
        }
    except Exception as e:
        logging.error(f"Tahmin performans okuma hatası: {e}")
        return {"total": 0, "settled": 0}
    finally:
        if conn:
            conn.close()


# ==============================================================================
# 5. YARDIMCI GÖRSELLEŞTİRME BİLEŞENLERİ
# ==============================================================================
def render_goal_markets_ui(g_stats: Dict[str, Any]):
    """Tüm Gol Pazarlarını Profesyonel Kartlarla Gösterir."""
    n = g_stats.get("n", 0)
    if n == 0:
        st.warning("Gol analizi için yeterli maç verisi bulunamadı.")
        return

    rel_text, rel_cls = get_reliability_badge(n)
    st.markdown(f"<span class='{rel_cls}'>📊 {rel_text} | Veri Kaynağı: Football-Data.co.uk</span>", unsafe_allow_html=True)
    st.markdown("")

    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-gold'>{g_stats['ft_avg']:.2f}</div><div class='kpi-label'>Maç Gol Ort.</div></div>", unsafe_allow_html=True)
    with k2:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-cyan'>{g_stats['ht_avg']:.2f}</div><div class='kpi-label'>İlk Yarı Gol Ort.</div></div>", unsafe_allow_html=True)
    with k3:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-emerald'>{g_stats['sh_avg']:.2f}</div><div class='kpi-label'>2. Yarı Gol Ort.</div></div>", unsafe_allow_html=True)
    with k4:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-cyan'>{g_stats['home_avg']:.2f}</div><div class='kpi-label'>Ev Sahibi Ort.</div></div>", unsafe_allow_html=True)
    with k5:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-cyan'>{g_stats['away_avg']:.2f}</div><div class='kpi-label'>Deplasman Ort.</div></div>", unsafe_allow_html=True)

    st.markdown("")
    c1, c2, c3 = st.columns(3)

    with c1:
        st.markdown("<div class='glass-card'><b>⚽ Maç Sonu Toplam Gol (Üst / Alt)</b><hr style='margin:8px 0; border-color:rgba(255,255,255,0.08);'>", unsafe_allow_html=True)
        for line in ["0.5", "1.5", "2.5", "3.5", "4.5"]:
            item = g_stats["ft_ou"][line]
            st.markdown(f"<div class='stat-row'><span>{line} Üst / Alt</span><span><span class='stat-green'>%{item['over_p']} ({item['over_c']})</span> | <span class='stat-cyan'>%{item['under_p']} ({item['under_c']})</span></span></div>", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown("<div class='glass-card'><b>🎯 Karşılıklı Gol & Yarı Gol Var/Yok</b><hr style='margin:8px 0; border-color:rgba(255,255,255,0.08);'>", unsafe_allow_html=True)
        b = g_stats["btts"]
        htg = g_stats["ht_goal"]
        shg = g_stats["sh_goal"]
        st.markdown(f"<div class='stat-row'><span>KG Var / Yok</span><span><span class='stat-highlight'>%{b['yes_p']} ({b['yes_c']})</span> / %{b['no_p']} ({b['no_c']})</span></div>", unsafe_allow_html=True)
        st.markdown(f"<div class='stat-row'><span>İlk Yarı Gol Var / Yok</span><span><span class='stat-green'>%{htg['yes_p']} ({htg['yes_c']})</span> / %{htg['no_p']} ({htg['no_c']})</span></div>", unsafe_allow_html=True)
        st.markdown(f"<div class='stat-row'><span>2. Yarı Gol Var / Yok</span><span><span class='stat-green'>%{shg['yes_p']} ({shg['yes_c']})</span> / %{shg['no_p']} ({shg['no_c']})</span></div>", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)

    with c2:
        st.markdown("<div class='glass-card'><b>⏱️ İlk Yarı (1Y) & 2. Yarı (2Y) Bağımsız Analiz</b><hr style='margin:8px 0; border-color:rgba(255,255,255,0.08);'>", unsafe_allow_html=True)
        for line in ["0.5", "1.5", "2.5"]:
            hi = g_stats["ht_ou"][line]
            st.markdown(f"<div class='stat-row'><span>1Y {line} Üst / Alt</span><span><span class='stat-cyan'>%{hi['over_p']} ({hi['over_c']})</span> | %{hi['under_p']} ({hi['under_c']})</span></div>", unsafe_allow_html=True)
        st.markdown("<div style='height:6px;'></div>", unsafe_allow_html=True)
        for line in ["0.5", "1.5", "2.5"]:
            si = g_stats["sh_ou"][line]
            st.markdown(f"<div class='stat-row'><span>2Y {line} Üst / Alt</span><span><span class='stat-green'>%{si['over_p']} ({si['over_c']})</span> | %{si['under_p']} ({si['under_c']})</span></div>", unsafe_allow_html=True)
        bho = g_stats["both_halves_o15"]
        bhu = g_stats["both_halves_u15"]
        st.markdown(f"<div class='stat-row'><span>Her İki Yarı Ayrı 1.5 Üst</span><span class='stat-highlight'>%{bho['p']} ({bho['c']} maç)</span></div>", unsafe_allow_html=True)
        st.markdown(f"<div class='stat-row'><span>Her İki Yarı Ayrı 1.5 Alt</span><span class='stat-cyan'>%{bhu['p']} ({bhu['c']} maç)</span></div>", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)

    with c3:
        st.markdown("<div class='glass-card'><b>🏠 Ev Sahibi & ✈️ Deplasman Gol Pazarları</b><hr style='margin:8px 0; border-color:rgba(255,255,255,0.08);'>", unsafe_allow_html=True)
        for line in ["0.5", "1.5", "2.5"]:
            ho = g_stats["home_ou"][line]
            st.markdown(f"<div class='stat-row'><span>Ev {line} Üst / Alt</span><span><span class='stat-green'>%{ho['over_p']} ({ho['over_c']})</span> | %{ho['under_p']}</span></div>", unsafe_allow_html=True)
        for line in ["0.5", "1.5", "2.5"]:
            ao = g_stats["away_ou"][line]
            st.markdown(f"<div class='stat-row'><span>Dep {line} Üst / Alt</span><span><span class='stat-cyan'>%{ao['over_p']} ({ao['over_c']})</span> | %{ao['under_p']}</span></div>", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown("<div class='glass-card'><b>📊 Toplam Gol Aralıkları</b><hr style='margin:8px 0; border-color:rgba(255,255,255,0.08);'>", unsafe_allow_html=True)
        for rng_name, rng_val in g_stats["ranges"].items():
            st.markdown(f"<div class='stat-row'><span>{rng_name}</span><span class='stat-highlight'>%{rng_val['p']} ({rng_val['c']} maç)</span></div>", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)


def render_corners_cards_ui(cc_stats: Dict[str, Any]):
    """Korner ve Kart Pazarlarını Veri Dürüstlüğü İlkeleriyle Gösterir."""
    c_data = cc_stats.get("corners", {})
    k_data = cc_stats.get("cards", {})

    col1, col2 = st.columns(2)

    with col1:
        st.markdown("<div class='glass-card'><h4>🚩 Korner Analizi (Maç Öncesi Arşiv)</h4>", unsafe_allow_html=True)
        if not c_data.get("has_corners"):
            st.warning("⚠️ Seçilen lig/sezon veri setinde doğrulanmış korner verisi (HC/AC) bulunmamaktadır. Tahmini veri üretilmemiştir.")
        else:
            rel_t, rel_c = get_reliability_badge(c_data["n"])
            st.markdown(f"<span class='{rel_c}'>{rel_t}</span>", unsafe_allow_html=True)
            st.info("ℹ️ **Veri Kaynağı Notu:** Football-Data.co.uk arşivinde yalnızca **Maç Sonu** korner sayıları yer almaktadır. İlk yarı / 2. yarı korner ayrımı kaynakta bulunmadığından gösterilmemektedir.")
            m1, m2, m3 = st.columns(3)
            m1.metric("Toplam Korner Ort.", f"{c_data['total_avg']}")
            m2.metric("Ev Sahibi Ort.", f"{c_data['home_avg']}")
            m3.metric("Deplasman Ort.", f"{c_data['away_avg']}")
            for m_label, m_val in c_data["ou"].items():
                st.markdown(f"<div class='stat-row'><span>Korner {m_label}</span><span class='stat-highlight'>%{m_val['p']} ({m_val['c']} / {c_data['n']} maç)</span></div>", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)

    with col2:
        st.markdown("<div class='glass-card'><h4>🟨🟥 Kart Analizi (Sarı + Kırmızı Kart)</h4>", unsafe_allow_html=True)
        if not k_data.get("has_cards"):
            st.warning("⚠️ Seçilen lig/sezon veri setinde doğrulanmış kart verisi (HY/AY/HR/AR) bulunmamaktadır. Tahmini veri üretilmemiştir.")
        else:
            rel_t, rel_c = get_reliability_badge(k_data["n"])
            st.markdown(f"<span class='{rel_c}'>{rel_t}</span>", unsafe_allow_html=True)
            st.info("ℹ️ **Veri Kaynağı Notu:** Football-Data.co.uk arşivinde yalnızca **Maç Sonu** sarı ve kırmızı kart sayıları yer almaktadır. İlk yarı / 2. yarı kart ayrımı kaynakta bulunmadığından gösterilmemektedir.")
            m1, m2, m3 = st.columns(3)
            m1.metric("Toplam Kart Ort.", f"{k_data['total_avg']}")
            m2.metric("Sarı Kart Ort.", f"{k_data['yellow_avg']}")
            m3.metric("Kırmızı Kart Ort.", f"{k_data['red_avg']}")
            st.caption(f"Ev Sahibi Kart Ort: **{k_data['home_avg']}** | Deplasman Kart Ort: **{k_data['away_avg']}**")
            for m_label, m_val in k_data["ou"].items():
                st.markdown(f"<div class='stat-row'><span>Toplam Kart {m_label}</span><span class='stat-cyan'>%{m_val['p']} ({m_val['c']} / {k_data['n']} maç)</span></div>", unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)


# ==============================================================================
# 6. ÜST BAŞLIK VE KENAR ÇUBUĞU NAVİGASYONU (YALNIZCA MAÇ ÖNCESİ ANALİZ)
# ==============================================================================
st.markdown("""
    <div class='brand-header'>
        <div>
            <h1 class='gradient-title'>FREKANS X</h1>
            <div style='color:#94a3b8; font-size:0.88rem;'>Kurumsal Maç Öncesi Futbol Veri, Oran & İstatistik Analiz Platformu</div>
        </div>
        <div class='badge-prematch'>🛡️ YALNIZCA MAÇ ÖNCESİ ANALİZ</div>
    </div>
""", unsafe_allow_html=True)

st.sidebar.markdown("### 🧭 ANALİZ MODÜLLERİ")
menu_choice = st.sidebar.radio(
    "Modül Seçin:",
    [
        "Ana Sayfa & Veri Özeti",
        "Maç Öncesi Oran Analizi",
        "Takım Performans & H2H Analizi",
        "Kapsamlı Lig & Gol İstatistikleri",
        "Geçmiş Sezonlar Arşivi",
        "Tahmin Performansı & Brier Skoru",
        "Veri Kaynakları ve Lig Durumu",
        "Test Paneli (Geliştirici Modülü)"
    ]
)

st.sidebar.markdown("---")
st.sidebar.markdown("### ⚙️ GLOBAL VERİ FİLTRELERİ")
odds_provider = st.sidebar.selectbox("Oran Sağlayıcı Kaynağı:", ["Bet365", "Pinnacle", "Ortalama (Avg)"])
sel_leagues = st.sidebar.multiselect(
    f"Aktif Ligler ({len(LEAGUES)} Lig Destekli):",
    options=list(LEAGUES.keys()),
    default=["Türkiye Süper Lig", "İngiltere Premier League", "İspanya La Liga", "Almanya Bundesliga"]
)
sel_seasons = st.sidebar.multiselect(
    "Aktif Sezonlar:",
    options=SEASONS,
    default=["2324", "2425", "2526"]
)
global_tolerance = st.sidebar.select_slider(
    "Oran Benzerlik Toleransı (%)",
    options=[3.0, 5.0, 8.0, 10.0, 15.0, 20.0],
    value=5.0
)

# ==============================================================================
# MODÜL 1: ANA SAYFA & VERİ ÖZETİ
# ==============================================================================
if menu_choice == "Ana Sayfa & Veri Özeti":
    db_overview = get_db_overview_stats()

    st.markdown("### 📊 Platform ve Veritabanı Durum Özeti")
    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-cyan'>{len(LEAGUES)}</div><div class='kpi-label'>Desteklenen Lig</div></div>", unsafe_allow_html=True)
    with c2:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-emerald'>{len(SEASONS)}</div><div class='kpi-label'>Kapsanan Sezon</div></div>", unsafe_allow_html=True)
    with c3:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-gold'>{db_overview['total_matches']:,}</div><div class='kpi-label'>SQLite Kayıtlı Maç</div></div>", unsafe_allow_html=True)
    with c4:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-cyan'>{odds_provider}</div><div class='kpi-label'>Aktif Oran Sağlayıcı</div></div>", unsafe_allow_html=True)
    with c5:
        st.markdown(f"<div class='kpi-card'><div class='kpi-val-emerald' style='font-size:1.0rem; padding-top:8px;'>{db_overview['last_sync']}</div><div class='kpi-label'>Son Veri Güncelleme</div></div>", unsafe_allow_html=True)

    st.markdown("")
    col_l, col_r = st.columns([2, 1])
    with col_l:
        st.markdown("""
        <div class='glass-card'>
            <h4>🎯 FREKANS X Çalışma Prensipleri ve Kapsam</h4>
            <ul style='color:#cbd5e1; line-height:1.7;'>
                <li><b>Salt Maç Öncesi Analiz:</b> Canlı skor, canlı oran akışı, dakika bazlı gol aralığı veya uydurma sinyal sistemi kesinlikle içermez.</li>
                <li><b>Doğrulanmış Gerçek Veri:</b> Tüm maç sonuçları, 1X2 oranları, maç sonu korner ve kart verileri <code>Football-Data.co.uk</code> resmi CSV arşivlerinden doğrulama motoruyla çekilir.</li>
                <li><b>Bağımsız Pazar Hesaplaması:</b> İlk yarı ve ikinci yarı gol pazarları birbirinden tamamen bağımsız hesaplanır.</li>
                <li><b>Sağlayıcı İzolasyonu:</b> <code>Bet365</code>, <code>Pinnacle</code> ve <code>Ortalama (Avg)</code> verileri SQLite veritabanında birincil anahtar düzeyinde izole saklanır.</li>
            </ul>
        </div>
        """, unsafe_allow_html=True)

    with col_r:
        st.markdown("""
        <div class='glass-card'>
            <h4>🛡️ Veri Güvenliği ve Uyarılar</h4>
            <p style='font-size:0.86rem; color:#94a3b8;'>
                Bu platform istatistiksel geçmiş veri analizi sunar; kesin kazanç garantisi vermez.
            </p>
            <p style='font-size:0.84rem; color:#fbbf24;'>
                ⚠️ <b>Bulut Depolama Notu:</b> Geçici sunucu ortamlarında yerel <code>football_cache.db</code> dosyası yeniden başlatmalarda sıfırlanabilir.
            </p>
        </div>
        """, unsafe_allow_html=True)

    if st.button("🔄 Seçili Lig ve Sezonları Şimdi Senkronize Et"):
        if not sel_leagues or not sel_seasons:
            st.error("Lütfen sol menüden en az bir lig ve sezon seçiniz.")
        else:
            with st.spinner("Seçili lig ve sezonlar Football-Data.co.uk üzerinden doğrulanıyor..."):
                df_sync, rep_sync = fetch_selected_dataset(sel_leagues, sel_seasons, odds_provider)
                st.success(f"Senkronizasyon tamamlandı. Aktif filtrede toplam {len(df_sync):,} doğrulanmış maç hazır.")

# ==============================================================================
# MODÜL 2: MAÇ ÖNCESİ ORAN ANALİZİ (1X2 BENZERLİK + GOL + İY/MS + KORNER + KART)
# ==============================================================================
elif menu_choice == "Maç Öncesi Oran Analizi":
    st.markdown("### 🔍 Maç Öncesi Oran Toleransı ve Geçmiş Emsal Analizi")
    st.caption("Analiz etmek istediğiniz maç öncesi 1X2 oranlarını girin. Sistem, seçili lig ve sezonlarda belirlediğiniz tolerans aralığındaki geçmiş karşılaşmaları tarar.")

    with st.container():
        c1, c2, c3, c4 = st.columns([1, 1, 1, 1])
        with c1:
            in_ms1 = st.number_input("Maç Öncesi MS 1 Oranı", min_value=1.01, value=2.10, step=0.05, format="%.2f")
        with c2:
            in_msx = st.number_input("Maç Öncesi MS X Oranı", min_value=1.01, value=3.30, step=0.05, format="%.2f")
        with c3:
            in_ms2 = st.number_input("Maç Öncesi MS 2 Oranı", min_value=1.01, value=3.40, step=0.05, format="%.2f")
        with c4:
            top_n = st.selectbox("Tabloda Gösterilecek Maç:", [25, 50, 100, 250], index=1)

    if st.button("🚀 Geçmiş Emsal Maçları ve Tüm Pazarları Analiz Et"):
        if not sel_leagues or not sel_seasons:
            st.error("Lütfen sol menüden en az bir lig ve sezon seçiniz.")
        else:
            with st.spinner(f"[{odds_provider}] veri tabanında benzer oranlı maçlar taranıyor..."):
                db_df, _ = fetch_selected_dataset(sel_leagues, sel_seasons, odds_provider)
                clean_db = get_clean_valid_matches(db_df)
                res = calculate_similarity_and_filter(clean_db, in_ms1, in_msx, in_ms2, global_tolerance)

                if res.empty:
                    st.warning("Belirtilen oran ve tolerans aralığında geçmiş maç bulunamadı. Sol menüden tolerans yüzdesini artırmayı veya daha fazla lig/sezon seçmeyi deneyin.")
                else:
                    n_match = len(res)
                    rel_text, rel_cls = get_reliability_badge(n_match)
                    st.markdown(f"<span class='{rel_cls}'>📌 Eşleşen Örneklem: {n_match} Maç — {rel_text}</span>", unsafe_allow_html=True)
                    st.caption("ℹ️ Benzerlik yüzdesi kazanma olasılığı değildir; girilen 1X2 oranlarının geçmiş maç oranlarına matematiksel yakınlığını ifade eder.")

                    # 1X2 Gerçekleşme Özeti Kartları
                    ftr_c = res['FTR'].value_counts()
                    p_1 = round((ftr_c.get('H', 0) / n_match) * 100, 1)
                    p_x = round((ftr_c.get('D', 0) / n_match) * 100, 1)
                    p_2 = round((ftr_c.get('A', 0) / n_match) * 100, 1)

                    k1, k2, k3, k4 = st.columns(4)
                    with k1:
                        st.markdown(f"<div class='kpi-card'><div class='kpi-val-emerald'>%{p_1}</div><div class='kpi-label'>MS 1 Gerçekleşme ({ftr_c.get('H', 0)} maç)</div></div>", unsafe_allow_html=True)
                    with k2:
                        st.markdown(f"<div class='kpi-card'><div class='kpi-val-gold'>%{p_x}</div><div class='kpi-label'>MS X Gerçekleşme ({ftr_c.get('D', 0)} maç)</div></div>", unsafe_allow_html=True)
                    with k3:
                        st.markdown(f"<div class='kpi-card'><div class='kpi-val-cyan'>%{p_2}</div><div class='kpi-label'>MS 2 Gerçekleşme ({ftr_c.get('A', 0)} maç)</div></div>", unsafe_allow_html=True)
                    with k4:
                        st.markdown(f"<div class='kpi-card'><div class='kpi-val-gold'>{n_match}</div><div class='kpi-label'>Toplam Örneklem</div></div>", unsafe_allow_html=True)

                    st.markdown("")
                    tab1, tab2, tab3, tab4 = st.tabs([
                        "⚽ Detaylı Gol Pazarları",
                        "🔀 9'lu İY/MS Matrisi",
                        "🚩 Korner & Kart Analizi",
                        "📋 Emsal Maç Listesi"
                    ])

                    with tab1:
                        g_stats = compute_comprehensive_goal_markets(res)
                        render_goal_markets_ui(g_stats)

                    with tab2:
                        st.markdown("#### 🔀 İlk Yarı / Maç Sonu (9 Kombinasyon) Dağılımı")
                        ht_ft_rows = compute_ht_ft_matrix(res)
                        st.dataframe(pd.DataFrame(ht_ft_rows), use_container_width=True, hide_index=True)

                    with tab3:
                        cc_stats = compute_corner_and_card_stats(res)
                        render_corners_cards_ui(cc_stats)

                    with tab4:
                        disp_cols = ['Date', 'Season', 'League', 'Home', 'Away', 'MS_1', 'MS_X', 'MS_2', 'HTHG', 'HTAG', 'FTHG', 'FTAG', 'FTR', 'HC', 'AC', 'HY', 'AY', 'Oran Benzerliği %']
                        disp = res.head(top_n)[disp_cols].copy()
                        disp.columns = ['Tarih', 'Sezon', 'Lig', 'Ev Sahibi', 'Deplasman', 'MS1', 'MSX', 'MS2', 'İY Ev', 'İY Dep', 'MS Ev', 'MS Dep', 'Sonuç', 'Ev Korner', 'Dep Korner', 'Ev Sarı', 'Dep Sarı', 'Benzerlik %']
                        st.dataframe(disp, use_container_width=True, hide_index=True)

# ==============================================================================
# MODÜL 3: TAKIM PERFORMANS & H2H ANALİZİ
# ==============================================================================
elif menu_choice == "Takım Performans & H2H Analizi":
    st.markdown("### 🏟️ Takım Performans, Form ve Karşılıklı Maç (H2H) Analizi")

    if not sel_leagues or not sel_seasons:
        st.error("Lütfen sol menüden lig ve sezon seçiniz.")
    else:
        with st.spinner("Takım verileri hazırlanıyor..."):
            db_df, _ = fetch_selected_dataset(sel_leagues, sel_seasons, odds_provider)
            clean_db = get_clean_valid_matches(db_df)

        if clean_db.empty:
            st.warning("Seçili kriterlerde veri bulunamadı.")
        else:
            all_teams = sorted(list(set(clean_db['Home'].unique()).union(set(clean_db['Away'].unique()))))
            c1, c2, c3 = st.columns([2, 2, 1])
            with c1:
                home_team = st.selectbox("Ev Sahibi / 1. Takım:", all_teams, index=0)
            with c2:
                away_idx = 1 if len(all_teams) > 1 else 0
                away_team = st.selectbox("Deplasman / 2. Takım:", all_teams, index=away_idx)
            with c3:
                form_window = st.selectbox("Form Penceresi (Son N Maç):", [5, 10, 20], index=1)

            # Genel Lig Ortalaması (Kıyaslama için)
            lig_ft_avg = round(float((clean_db['FTHG'] + clean_db['FTAG']).mean()), 2)
            st.caption(f"📊 Seçili Havuz ({len(clean_db):,} maç) Genel Maç Başı Gol Ortalaması: **{lig_ft_avg}**")

            col_h, col_a = st.columns(2)

            with col_h:
                st.markdown(f"<div class='glass-card'><h4>🏠 {home_team} (İç Saha Son {form_window} Maç)</h4>", unsafe_allow_html=True)
                hp = compute_team_profile(clean_db, home_team, venue="İç Saha", last_n=form_window)
                if hp["n"] == 0:
                    st.warning("İç saha maç verisi bulunamadı.")
                else:
                    rel_t, rel_c = get_reliability_badge(hp["n"])
                    st.markdown(f"<span class='{rel_c}'>{rel_t}</span>", unsafe_allow_html=True)
                    st.markdown(f"<div class='stat-row'><span>G / B / M (Galibiyet %)</span><span class='stat-green'>{hp['wins']}G - {hp['draws']}B - {hp['losses']}M (%{hp['win_pct']})</span></div>", unsafe_allow_html=True)
                    st.markdown(f"<div class='stat-row'><span>Atılan / Yenilen Gol Ort.</span><span class='stat-highlight'>{hp['gf_avg']} / {hp['ga_avg']}</span></div>", unsafe_allow_html=True)
                    st.markdown(f"<div class='stat-row'><span>1. Yarı / 2. Yarı Attığı Gol Ort.</span><span class='stat-cyan'>{hp['ht_gf_avg']} / {hp['sh_gf_avg']}</span></div>", unsafe_allow_html=True)
                    c_str = f"{hp['corner_avg']} (n={hp['corner_n']})" if hp['corner_avg'] is not None else "Veri Yok"
                    k_str = f"{hp['card_avg']} (n={hp['card_n']})" if hp['card_avg'] is not None else "Veri Yok"
                    st.markdown(f"<div class='stat-row'><span>Takım Korner Ort.</span><span>{c_str}</span></div>", unsafe_allow_html=True)
                    st.markdown(f"<div class='stat-row'><span>Takım Kart Ort.</span><span>{k_str}</span></div>", unsafe_allow_html=True)
                st.markdown("</div>", unsafe_allow_html=True)

            with col_a:
                st.markdown(f"<div class='glass-card'><h4>✈️ {away_team} (Deplasman Son {form_window} Maç)</h4>", unsafe_allow_html=True)
                ap = compute_team_profile(clean_db, away_team, venue="Deplasman", last_n=form_window)
                if ap["n"] == 0:
                    st.warning("Deplasman maç verisi bulunamadı.")
                else:
                    rel_t, rel_c = get_reliability_badge(ap["n"])
                    st.markdown(f"<span class='{rel_c}'>{rel_t}</span>", unsafe_allow_html=True)
                    st.markdown(f"<div class='stat-row'><span>G / B / M (Galibiyet %)</span><span class='stat-green'>{ap['wins']}G - {ap['draws']}B - {ap['losses']}M (%{ap['win_pct']})</span></div>", unsafe_allow_html=True)
                    st.markdown(f"<div class='stat-row'><span>Atılan / Yenilen Gol Ort.</span><span class='stat-highlight'>{ap['gf_avg']} / {ap['ga_avg']}</span></div>", unsafe_allow_html=True)
                    st.markdown(f"<div class='stat-row'><span>1. Yarı / 2. Yarı Attığı Gol Ort.</span><span class='stat-cyan'>{ap['ht_gf_avg']} / {ap['sh_gf_avg']}</span></div>", unsafe_allow_html=True)
                    c_str = f"{ap['corner_avg']} (n={ap['corner_n']})" if ap['corner_avg'] is not None else "Veri Yok"
                    k_str = f"{ap['card_avg']} (n={ap['card_n']})" if ap['card_avg'] is not None else "Veri Yok"
                    st.markdown(f"<div class='stat-row'><span>Takım Korner Ort.</span><span>{c_str}</span></div>", unsafe_allow_html=True)
                    st.markdown(f"<div class='stat-row'><span>Takım Kart Ort.</span><span>{k_str}</span></div>", unsafe_allow_html=True)
                st.markdown("</div>", unsafe_allow_html=True)

            # H2H (İki Takımın Geçmiş Karşılaşmaları)
            st.markdown("#### 🤝 İki Takımın Geçmiş Karşılaşmaları (H2H)")
            h2h_df = clean_db[
                ((clean_db['Home'] == home_team) & (clean_db['Away'] == away_team)) |
                ((clean_db['Home'] == away_team) & (clean_db['Away'] == home_team))
            ].sort_values(by="Date", ascending=False)

            if h2h_df.empty:
                st.info(f"Seçili sezon aralığında **{home_team}** ve **{away_team}** arasında oynanmış kayıtlı maç bulunamadı.")
            else:
                st.success(f"Toplam **{len(h2h_df)}** geçmiş H2H karşılaşması bulundu.")
                st.dataframe(
                    h2h_df[['Date', 'Season', 'Home', 'Away', 'HTHG', 'HTAG', 'FTHG', 'FTAG', 'MS_1', 'MS_X', 'MS_2', 'HC', 'AC']],
                    use_container_width=True,
                    hide_index=True
                )

# ==============================================================================
# MODÜL 4: KAPSAMLI LİG & GOL İSTATİSTİKLERİ
# ==============================================================================
elif menu_choice == "Kapsamlı Lig & Gol İstatistikleri":
    st.markdown("### 📈 Seçili Lig ve Sezonlar Genel İstatistik Raporu")
    if not sel_leagues or not sel_seasons:
        st.error("Lütfen sol menüden lig ve sezon seçiniz.")
    else:
        with st.spinner("İstatistikler hesaplanıyor..."):
            db_df, _ = fetch_selected_dataset(sel_leagues, sel_seasons, odds_provider)
            valid_stats = get_clean_valid_matches(db_df)

        if valid_stats.empty:
            st.warning("İstatistik oluşturmak için geçerli veri bulunamadı.")
        else:
            t1, t2, t3 = st.tabs(["⚽ Tüm Gol Pazarları", "🔀 9'lu İY/MS Dağılımı", "🚩 Korner & Kart İstatistikleri"])
            with t1:
                g_all = compute_comprehensive_goal_markets(valid_stats)
                render_goal_markets_ui(g_all)
            with t2:
                ht_ft_all = compute_ht_ft_matrix(valid_stats)
                st.dataframe(pd.DataFrame(ht_ft_all), use_container_width=True, hide_index=True)
            with t3:
                cc_all = compute_corner_and_card_stats(valid_stats)
                render_corners_cards_ui(cc_all)

# ==============================================================================
# MODÜL 5: GEÇMİŞ SEZONLAR ARŞİVİ
# ==============================================================================
elif menu_choice == "Geçmiş Sezonlar Arşivi":
    st.markdown("### 📚 Doğrulanmış Geçmiş Maç Veritabanı Arşivi")
    if not sel_leagues or not sel_seasons:
        st.error("Lütfen sol panelden lig ve sezon seçimi yapınız.")
    else:
        with st.spinner("Arşiv yükleniyor..."):
            db_df, _ = fetch_selected_dataset(sel_leagues, sel_seasons, odds_provider)
            filtered_db = get_clean_valid_matches(db_df)

        if filtered_db.empty:
            st.warning("Seçilen kriterlere uygun temiz veri bulunamadı.")
        else:
            st.success(f"Filtrelere Uyan Toplam **{len(filtered_db):,}** Doğrulanmış Maç Listeleniyor.")
            st.dataframe(
                filtered_db[['Season', 'League', 'Date', 'Home', 'Away', 'MS_1', 'MS_X', 'MS_2', 'HTHG', 'HTAG', 'FTHG', 'FTAG', 'FTR', 'HC', 'AC', 'HY', 'AY', 'HR', 'AR', 'Source']],
                use_container_width=True,
                hide_index=True
            )

# ==============================================================================
# MODÜL 6: TAHMİN PERFORMANSI & BRIER SKORU
# ==============================================================================
elif menu_choice == "Tahmin Performansı & Brier Skoru":
    st.markdown("### 🎯 Maç Öncesi Analiz / Tahmin Kayıt ve Brier Skoru Sistemi")
    st.caption("Yalnızca gerçek maç sonuçlarıyla doğrulanmış kayıtlar üzerinden başarı oranı ve Brier skoru hesaplanır. Uydurma veri gösterilmez.")

    perf = compute_brier_score_stats()

    if perf["settled"] == 0:
        st.warning("⚠️ Henüz sonuçlanmış (gerçek maç sonucu girilmiş) tahmin kaydı bulunmamaktadır. Başarı oranı ve Brier skoru uydurulmaz.")
    else:
        k1, k2, k3, k4 = st.columns(4)
        with k1:
            st.markdown(f"<div class='kpi-card'><div class='kpi-val-cyan'>{perf['settled']}</div><div class='kpi-label'>Sonuçlanan Tahmin</div></div>", unsafe_allow_html=True)
        with k2:
            st.markdown(f"<div class='kpi-card'><div class='kpi-val-emerald'>%{perf['win_rate']}</div><div class='kpi-label'>Gerçek Başarı Oranı</div></div>", unsafe_allow_html=True)
        with k3:
            st.markdown(f"<div class='kpi-card'><div class='kpi-val-gold'>{perf['brier_score']}</div><div class='kpi-label'>Brier Skoru (Düşük=İyi)</div></div>", unsafe_allow_html=True)
        with k4:
            st.markdown(f"<div class='kpi-card'><div class='kpi-val-cyan'>{perf['wins']} / {perf['settled']}</div><div class='kpi-label'>Başarılı Tahmin</div></div>", unsafe_allow_html=True)

        st.markdown("")
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("#### 📊 Pazar Bazında Performans")
            st.dataframe(perf["market_perf"], use_container_width=True, hide_index=True)
        with c2:
            st.markdown("#### 🏆 Lig Bazında Performans")
            st.dataframe(perf["league_perf"], use_container_width=True, hide_index=True)

    with st.expander("➕ Yeni Maç Öncesi Analiz Kaydı Ekle / Sonuç Güncelle"):
        with st.form("add_pred_form"):
            fc1, fc2, fc3 = st.columns(3)
            with fc1:
                p_date = st.date_input("Maç Tarihi")
                p_league = st.selectbox("Lig", list(LEAGUES.keys()))
            with fc2:
                p_home = st.text_input("Ev Sahibi Takım")
                p_away = st.text_input("Deplasman Takım")
            with fc3:
                p_market = st.selectbox("Pazar", ["MS 1X2", "2.5 Üst/Alt", "KG Var/Yok", "İY/MS", "Korner Üst/Alt"])
                p_sel = st.text_input("Seçim (Örn: MS 1, 2.5 Üst)")
            fc4, fc5, fc6 = st.columns(3)
            with fc4:
                p_odds = st.number_input("Oran", min_value=1.01, value=1.85, step=0.05)
            with fc5:
                p_prob = st.slider("Model Tahmini Olasılık (0.01 - 0.99)", 0.01, 0.99, 0.55, 0.01)
            with fc6:
                p_outcome = st.selectbox("Gerçek Sonuç Durumu", ["Bekliyor", "Başarılı (1)", "Başarısız (0)"])

            submitted = st.form_submit_button("Kaydı Veritabanına İşle")
            if submitted:
                if not p_home.strip() or not p_away.strip() or not p_sel.strip():
                    st.error("Takım adları ve seçim alanı boş bırakılamaz.")
                else:
                    out_val = None if p_outcome == "Bekliyor" else (1 if "1" in p_outcome else 0)
                    st_val = "Bekliyor" if out_val is None else ("Başarılı" if out_val == 1 else "Başarısız")
                    conn = sqlite3.connect(DB_NAME)
                    cur = conn.cursor()
                    cur.execute('''
                        INSERT INTO prediction_logs (created_at, match_date, league, home, away, market, selection, odds, est_prob, actual_outcome, status)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        p_date.strftime("%Y-%m-%d"),
                        p_league, p_home.strip(), p_away.strip(),
                        p_market, p_sel.strip(), p_odds, p_prob, out_val, st_val
                    ))
                    conn.commit()
                    conn.close()
                    st.success("Tahmin kaydı SQLite veritabanına eklendi. Sayfayı yenileyerek güncel Brier skorunu görebilirsiniz.")

    if perf.get("total", 0) > 0:
        st.markdown("#### 📜 Tüm Tahmin Kayıt Geçmişi")
        st.dataframe(perf["all_df"], use_container_width=True, hide_index=True)

# ==============================================================================
# MODÜL 7: VERİ KAYNAKLARI VE LİG DURUMU
# ==============================================================================
elif menu_choice == "Veri Kaynakları ve Lig Durumu":
    st.markdown("### 🌐 Veri Kaynakları, Kapsam ve Erişim Raporu")
    st.markdown(f"""
    * **Birincil Arşiv Kaynağı:** `Football-Data.co.uk` (18 Lig CSV Arşivi)
    * **Seçili Aktif Oran Sağlayıcı:** `{odds_provider}` (İzole Depolama)
    * **Desteklenen Gerçek Veri Alanları:** Maç Sonu & İlk Yarı Skorları, 1X2 Oranları, Maç Sonu Korner (`HC`, `AC`), Maç Sonu Sarı/Kırmızı Kart (`HY`, `AY`, `HR`, `AR`).
    * **Kaynakta Bulunmayan (Uydurulmayan) Alanlar:** İlk Yarı Korner, İlk Yarı Kart, Canlı Skor/Oran, Gol Dakikası Aralıkları.
    """)

    st.markdown("#### 📋 18 Lig ve Seçili Sezon Gerçek Erişim Durumu")
    if sel_leagues and sel_seasons:
        _, report = fetch_selected_dataset(sel_leagues, sel_seasons, odds_provider)
        rep_data = [{"Lig / Sezon Kombinasyonu": k, "Gerçek Kaynak Durumu": v} for k, v in report.items()]
        st.dataframe(pd.DataFrame(rep_data), use_container_width=True, hide_index=True)
    else:
        st.info("Erişim durumunu kontrol etmek için sol menüden lig ve sezon seçiniz.")

# ==============================================================================
# MODÜL 8: TEST PANELİ (İZOLASYONLU OTOMATİK DOĞRULAMA SÜİTİ)
# ==============================================================================
elif menu_choice == "Test Paneli (Geliştirici Modülü)":
    st.markdown("### 🧪 İzole Veritabanı, Migration ve Analiz Motoru Test Süiti")
    st.info("Tüm testler canlı veritabanına dokunmadan `tempfile.TemporaryDirectory()` içinde tam izolasyonla çalıştırılır.")

    if st.button("▶️ Tüm Otomatik Test Senaryolarını Çalıştır (Test 1 – Test 12)"):
        test_results_log = []
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                test_db_path = os.path.join(tmpdir, "test_football_cache.db")

                # --- TEST 1: Eksik Sütunlu Eski Tablo Migration ---
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("CREATE TABLE historical_matches (league TEXT, season TEXT, date TEXT)")
                cur.execute("INSERT INTO historical_matches VALUES ('TestLig', '2324', '2023-08-15')")
                conn.commit()
                conn.close()

                init_sqlite_db(target_db=test_db_path)

                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("PRAGMA table_info(historical_matches)")
                info = cur.fetchall()
                cols = [c[1] for c in info]
                pk = [c[1] for c in info if c[5] > 0]
                conn.close()

                assert cols == EXPECTED_COLUMNS, f"Test 1 Sütunlar hatalı: {cols}"
                assert pk == EXPECTED_PK_LIST, f"Test 1 PK hatalı: {pk}"
                test_results_log.append("✅ Test 1 (Eksik Sütunlu Eski Tablo -> 21 Sütunlu Yeni Şema Migration): BAŞARILI")
                os.remove(test_db_path)

                # --- TEST 2: Eski 15 Sütunlu Geçerli Tablodan Yeni 21 Sütunlu Şemaya Veri Kurtarma ---
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("""
                    CREATE TABLE historical_matches (
                        league TEXT, season TEXT, date TEXT, home TEXT, away TEXT,
                        fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT,
                        ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT,
                        PRIMARY KEY (league, season, date, home, away, source_provider)
                    )
                """)
                cur.execute("INSERT INTO historical_matches VALUES ('TestLig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365')")
                conn.commit()
                conn.close()

                init_sqlite_db(target_db=test_db_path)

                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*), hc, hy FROM historical_matches")
                rc, hc_val, hy_val = cur.fetchone()
                conn.close()

                assert rc == 1, f"Test 2 Kayıt sayısı hatalı: {rc}"
                assert hc_val is None and hy_val is None, "Test 2 Eksik korner/kart alanı None olarak korunmalı (0 atanmamalı)"
                test_results_log.append("✅ Test 2 (15 Sütunlu Eski Arşivden Veri Kurtarma & Korner/Kart NULL Koruması): BAŞARILI")
                os.remove(test_db_path)

                # --- TEST 3: Yanlış PK Düzeltme ---
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("""
                    CREATE TABLE historical_matches (
                        league TEXT PRIMARY KEY, season TEXT, date TEXT, home TEXT, away TEXT,
                        fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT,
                        ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT
                    )
                """)
                cur.execute("INSERT INTO historical_matches VALUES ('TestLig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365')")
                conn.commit()
                conn.close()

                init_sqlite_db(target_db=test_db_path)

                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("PRAGMA table_info(historical_matches)")
                pk = [c[1] for c in cur.fetchall() if c[5] > 0]
                conn.close()

                assert pk == EXPECTED_PK_LIST, f"Test 3 PK hatalı: {pk}"
                test_results_log.append("✅ Test 3 (Yanlış Primary Key Onarımı): BAŞARILI")
                os.remove(test_db_path)

                # --- TEST 4: Boş Tablo Migration ---
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("CREATE TABLE historical_matches (league TEXT)")
                conn.commit()
                conn.close()

                init_sqlite_db(target_db=test_db_path)

                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM historical_matches")
                cnt = cur.fetchone()[0]
                conn.close()

                assert cnt == 0, "Test 4 Boş tablo hatası"
                test_results_log.append("✅ Test 4 (Boş Tablo Migration): BAŞARILI")
                os.remove(test_db_path)

                # --- TEST 5: Bozuk Kayıt Filtreleme ---
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("""
                    CREATE TABLE historical_matches (
                        league TEXT, season TEXT, date TEXT, home TEXT, away TEXT,
                        fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT,
                        ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT,
                        PRIMARY KEY (league, season, date, home, away, source_provider)
                    )
                """)
                cur.execute("INSERT INTO historical_matches VALUES ('Lig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365')")
                cur.execute("INSERT INTO historical_matches VALUES ('Lig', '2324', '2023-08-16', 'BJK', 'TS', -1, 1, 'A', 0, 1, 'A', 2.1, 3.2, 3.1, 'Bilinmeyen')")
                conn.commit()
                conn.close()

                init_sqlite_db(target_db=test_db_path)

                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM historical_matches")
                cnt = cur.fetchone()[0]
                conn.close()

                assert cnt == 1, f"Test 5 Bozuk kayıt filtrelenemedi: {cnt}"
                test_results_log.append("✅ Test 5 (Bozuk Kayıt Temizliği): BAŞARILI")
                os.remove(test_db_path)

                # --- TEST 6: Yinelenen Kayıt ve Korner/Kart Kayıt Bütünlüğü ---
                init_sqlite_db(target_db=test_db_path)
                df_dup = pd.DataFrame([
                    {"Date": "2023-08-15", "Home": "GS", "Away": "FB", "FTHG": 2, "FTAG": 1, "FTR": "H", "HTHG": 1, "HTAG": 0, "HTR": "H", "MS_1": 1.8, "MS_X": 3.4, "MS_2": 4.2, "HC": 6, "AC": 4, "HY": 2, "AY": 3, "HR": 0, "AR": 1},
                    {"Date": "2023-08-15", "Home": "GS", "Away": "FB", "FTHG": 2, "FTAG": 1, "FTR": "H", "HTHG": 1, "HTAG": 0, "HTR": "H", "MS_1": 1.8, "MS_X": 3.4, "MS_2": 4.2, "HC": 6, "AC": 4, "HY": 2, "AY": 3, "HR": 0, "AR": 1}
                ])
                rep = save_to_sqlite(df_dup, "Lig", "2324", "Bet365", target_db=test_db_path)
                assert rep['new_added'] == 1 and rep['already_exists'] == 1, f"Test 6 Duplicate sayımı hatalı: {rep}"
                test_results_log.append("✅ Test 6 (Duplicate Kontrolü & Korner/Kart Kayıt Bütünlüğü): BAŞARILI")
                os.remove(test_db_path)

                # --- TEST 7: Yarım Kalmış Staging Tablosu Kurtarma ---
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("CREATE TABLE historical_matches (league TEXT)")
                cur.execute("CREATE TABLE historical_matches_staging (league TEXT, season TEXT, date TEXT, home TEXT, away TEXT, fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT, ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT)")
                cur.execute("INSERT INTO historical_matches_staging VALUES ('Lig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365')")
                conn.commit()
                conn.close()

                init_sqlite_db(target_db=test_db_path)

                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM historical_matches")
                cnt = cur.fetchone()[0]
                conn.close()

                assert cnt == 1, "Test 7 Yarım kalmış staging verisi kurtarılamadı"
                test_results_log.append("✅ Test 7 (Yarım Kalmış Staging Tablosu Kurtarma): BAŞARILI")
                os.remove(test_db_path)

                # --- TEST 8: Gerçek Transaction Rollback ve Staging_New Koruması ---
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("""
                    CREATE TABLE historical_matches (
                        league TEXT, season TEXT, date TEXT, home TEXT, away TEXT,
                        fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT,
                        ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT,
                        legacy_extra TEXT,
                        PRIMARY KEY (league, season, date, home, away, source_provider)
                    )
                """)
                cur.execute("INSERT INTO historical_matches VALUES ('OldLig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365', 'ExtraVal')")
                cur.execute("CREATE TABLE historical_matches_staging_new (league TEXT)")
                cur.execute("INSERT INTO historical_matches_staging_new VALUES ('ProtectMe')")
                conn.commit()
                conn.close()

                global _migration_hook_error
                _migration_hook_error = RuntimeError("TEST: Rollback tetiklendi")
                rollback_ok = False
                try:
                    init_sqlite_db(target_db=test_db_path)
                except RuntimeError:
                    rollback_ok = True
                finally:
                    _migration_hook_error = None

                assert rollback_ok, "Test 8 Rollback tetiklenmedi"
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute("SELECT legacy_extra FROM historical_matches")
                assert cur.fetchone()[0] == 'ExtraVal', "Test 8 Eski tablo korunamadı"
                cur.execute("SELECT league FROM historical_matches_staging_new")
                assert cur.fetchone()[0] == 'ProtectMe', "Test 8 Önceden var olan staging_new korunamadı"
                conn.close()
                test_results_log.append("✅ Test 8 (Gerçek Transaction Rollback & Staging_New Koruması): BAŞARILI")
                os.remove(test_db_path)

                # --- TEST 9: Bağımsız 1. Yarı ve 2. Yarı 1.5 Gol Pazarları Doğrulaması ---
                sample_df = pd.DataFrame([
                    # Maç 1: İY 2-0 (2 gol > 1.5), MS 2-0 -> 2Y 0-0 (0 gol <= 1.5)
                    {"League": "T1", "Season": "2023-2024", "Date": "2023-09-01", "Home": "A", "Away": "B", "FTHG": 2, "FTAG": 0, "FTR": "H", "HTHG": 2, "HTAG": 0, "HTR": "H", "MS_1": 1.5, "MS_X": 3.5, "MS_2": 5.0, "Source": "Bet365"},
                    # Maç 2: İY 0-0 (0 gol <= 1.5), MS 1-2 -> 2Y 1-2 (3 gol > 1.5)
                    {"League": "T1", "Season": "2023-2024", "Date": "2023-09-02", "Home": "C", "Away": "D", "FTHG": 1, "FTAG": 2, "FTR": "A", "HTHG": 0, "HTAG": 0, "HTR": "D", "MS_1": 2.2, "MS_X": 3.2, "MS_2": 3.1, "Source": "Bet365"},
                ])
                g_test = compute_comprehensive_goal_markets(sample_df)
                assert g_test["ht_ou"]["1.5"]["over_c"] == 1 and g_test["sh_ou"]["1.5"]["over_c"] == 1, "Test 9 1Y/2Y bağımsız gol sayımı hatalı"
                assert g_test["both_halves_o15"]["c"] == 0, "Test 9 Her iki yarı ayrı 1.5 üst kesişimi 0 olmalı"
                test_results_log.append("✅ Test 9 (Bağımsız 1. Yarı & 2. Yarı 1.5 Gol Pazarları Doğrulaması): BAŞARILI")

                # --- TEST 10: 9'lu İY/MS Matrisi Doğrulaması ---
                ht_ft_test = compute_ht_ft_matrix(sample_df)
                assert len(ht_ft_test) == 9, "Test 10 9 kombinasyonun tamamı dönmeli"
                dict_htft = {r["Kombinasyon"]: r["Maç Sayısı"] for r in ht_ft_test}
                assert dict_htft["1/1"] == 1 and dict_htft["X/2"] == 1, f"Test 10 İY/MS eşleşmesi hatalı: {dict_htft}"
                test_results_log.append("✅ Test 10 (9'lu İY/MS Kombinasyon Matrisi): BAŞARILI")

                # --- TEST 11: Eksik Korner/Kart Senaryosunda Sahte Veri Üretilmemesi ---
                cc_missing = compute_corner_and_card_stats(sample_df)
                assert cc_missing["corners"]["has_corners"] is False and cc_missing["cards"]["has_cards"] is False, "Test 11 Eksik korner/kartta sahte veri üretilmemeli"
                test_results_log.append("✅ Test 11 (Eksik Korner/Kart Veri Dürüstlüğü Kontrolü): BAŞARILI")

                # --- TEST 12: Brier Skoru Hesaplama Doğrulaması ---
                init_sqlite_db(target_db=test_db_path)
                conn = sqlite3.connect(test_db_path)
                cur = conn.cursor()
                cur.execute('''
                    INSERT INTO prediction_logs (created_at, match_date, league, home, away, market, selection, odds, est_prob, actual_outcome, status)
                    VALUES ('2025-01-01 12:00:00', '2025-01-01', 'T1', 'GS', 'FB', 'MS 1X2', 'MS 1', 1.80, 0.80, 1, 'Başarılı')
                ''')
                conn.commit()
                conn.close()
                brier_res = compute_brier_score_stats(target_db=test_db_path)
                assert brier_res["settled"] == 1 and abs(brier_res["brier_score"] - 0.04) < 1e-6, f"Test 12 Brier skoru hatalı: {brier_res}"
                test_results_log.append("✅ Test 12 (Brier Skoru ve Tahmin Performans Ölçümü): BAŞARILI")

            st.success("🎉 Tüm Test Senaryoları (Test 1 – Test 12) İzole Ortamda Başarıyla Tamamlandı!")
            for log in test_results_log:
                st.write(log)
        except AssertionError as ae:
            st.error(f"❌ Test Doğrulama Hatası (Assert): {ae}")
        except Exception as e:
            st.error(f"❌ Beklenmeyen Test Hatası: {e}")
