# ==============================================================================
# FREKANS X PRO - ÇEKİRDEK ANALİZ, VERİTABANI VE TEST MOTORU
# Dosya Adı: frekans_x_core.py
# ==============================================================================
from __future__ import annotations

import io
import math
import logging
import sqlite3
import tempfile
import os
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any

import pandas as pd
import requests

# ==============================================================================
# 0.1 TEMEL SABİTLER VE LOGLAMA
# ==============================================================================
logging.basicConfig(level=logging.INFO)
DB_NAME = "football_cache.db"
SUPPORTED_PROVIDERS = {"Bet365", "Pinnacle", "Ortalama (Avg)"}

LEAGUES: Dict[str, Dict[str, str]] = {
    "Türkiye Süper Lig": {"code": "T1", "country": "Turkey"},
    "İngiltere Premier League": {"code": "E0", "country": "England"},
    "İngiltere Championship": {"code": "E1", "country": "England"},
    "İngiltere League 1": {"code": "E2", "country": "England"},
    "İngiltere League 2": {"code": "E3", "country": "England"},
    "İspanya La Liga": {"code": "SP1", "country": "Spain"},
    "İspanya Segunda": {"code": "SP2", "country": "Spain"},
    "İtalya Serie A": {"code": "I1", "country": "Italy"},
    "İtalya Serie B": {"code": "I2", "country": "Italy"},
    "Almanya Bundesliga": {"code": "D1", "country": "Germany"},
    "Almanya 2. Bundesliga": {"code": "D2", "country": "Germany"},
    "Fransa Ligue 1": {"code": "F1", "country": "France"},
    "Fransa Ligue 2": {"code": "F2", "country": "France"},
    "Hollanda Eredivisie": {"code": "N1", "country": "Netherlands"},
    "Portekiz Primeira Liga": {"code": "P1", "country": "Portugal"},
    "Belçika Pro League": {"code": "B1", "country": "Belgium"},
    "İskoçya Premiership": {"code": "SC0", "country": "Scotland"},
    "Yunanistan Super League": {"code": "G1", "country": "Greece"},
}

SEASONS: List[str] = ["2122", "2223", "2324", "2425", "2526", "2627"]

_migration_hook_error: Optional[Exception] = None
LAST_MIGRATION_REPORT: Dict[str, Any] = {
    "executed": False,
    "migrated": 0,
    "duplicates_skipped": 0,
    "invalid_skipped": 0,
    "source_tables": [],
}

FORBIDDEN_CARD_FIELDS = {"hy", "ay", "hr", "ar", "HY", "AY", "HR", "AR"}
LEAKAGE_FIELDS = {
    "FTR", "FTHG", "FTAG", "HTR", "HTHG", "HTAG", "HC", "AC",
    "ftr", "fthg", "ftag", "htr", "hthg", "htag", "hc", "ac",
    "actual_outcome", "result", "final_score", "status",
}


# ==============================================================================
# 0.2 TARİH VE MAÇ DOĞRULAMA MOTORU (SIFIR SAHTE VERİ & SIFIR KART PRENSİBİ)
# ==============================================================================
def parse_and_normalize_date(date_val: Any) -> Optional[str]:
    """DD/MM/YYYY ve YYYY-MM-DD formatlarını dayfirst=True ile doğrular."""
    if date_val is None or pd.isna(date_val):
        return None
    s = str(date_val).strip()
    if not s or s.lower() in ["nan", "nat", "none"]:
        return None

    try:
        parsed = datetime.strptime(s[:10], "%Y-%m-%d")
        return parsed.strftime("%Y-%m-%d")
    except ValueError:
        pass

    parsed_pd = pd.to_datetime(s, dayfirst=True, errors="coerce")
    if pd.isnull(parsed_pd):
        return None
    return parsed_pd.strftime("%Y-%m-%d")


def _parse_optional_non_neg_int(val: Any) -> Optional[int]:
    """Korner gibi ikincil istatistikleri doğrular. Eksikse None döner, asla 0 uydurmaz."""
    if val is None or pd.isna(val):
        return None
    if isinstance(val, bool):
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f) or f < 0 or not f.is_integer():
            return None
        return int(f)
    except Exception:
        return None


def validate_and_normalize_match(
    league: Any,
    season: Any,
    date_val: Any,
    home: Any,
    away: Any,
    fthg: Any,
    ftag: Any,
    ftr: Any,
    hthg: Any,
    htag: Any,
    htr: Any,
    ms_1: Any,
    ms_x: Any,
    ms_2: Any,
    source_provider: Any,
    hc: Any = None,
    ac: Any = None,
    **extra_kwargs: Any,
) -> Optional[Dict[str, Any]]:
    """
    Katı Doğrulama Motoru:
    - Temel maç verisi (skorlar, 1X2 oranlar, İY/MS sonuçları) eksiksiz ve tutarlı olmalıdır.
    - Korner (HC, AC) verileri kaynakta varsa doğrulanır, yoksa None kalır.
    - Kart verileri (HY, AY, HR, AR) sistemden tamamen çıkarılmıştır; gönderilirse reddedilir.
    """
    if extra_kwargs:
        for k in extra_kwargs.keys():
            if k in FORBIDDEN_CARD_FIELDS:
                raise ValueError(f"Kart alanı ({k}) sistemden tamamen kaldırılmıştır ve kabul edilmez.")

    required_fields = [
        league, season, date_val, home, away,
        fthg, ftag, ftr, hthg, htag, htr,
        ms_1, ms_x, ms_2, source_provider,
    ]
    if any(x is None or pd.isna(x) for x in required_fields):
        return None

    if any(isinstance(x, bool) for x in [fthg, ftag, hthg, htag, ms_1, ms_x, ms_2]):
        return None

    lg = str(league).strip()
    seas = str(season).strip()
    hm = str(home).strip()
    aw = str(away).strip()
    sp = str(source_provider).strip()

    if not lg or not seas or not hm or not aw or not sp:
        return None
    if hm.lower() in ["nan", "nat", "none"] or aw.lower() in ["nan", "nat", "none"]:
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
        if f_res not in ["H", "D", "A"] or h_res not in ["H", "D", "A"]:
            return None

        actual_ftr = "H" if fth > fta else ("A" if fta > fth else "D")
        if f_res != actual_ftr:
            return None

        actual_htr = "H" if hth > hta else ("A" if hta > hth else "D")
        if h_res != actual_htr:
            return None

        return {
            "league": lg,
            "season": seas,
            "date": norm_date,
            "home": hm,
            "away": aw,
            "fthg": int(fth),
            "ftag": int(fta),
            "ftr": f_res,
            "hthg": int(hth),
            "htag": int(hta),
            "htr": h_res,
            "ms_1": m1,
            "ms_x": mx,
            "ms_2": m2,
            "source_provider": sp,
            "hc": _parse_optional_non_neg_int(hc),
            "ac": _parse_optional_non_neg_int(ac),
        }
    except Exception:
        return None


# ==============================================================================
# 0.3 GÜVENLİ SQLITE STAGING MIGRATION & VERİTABANI YÖNETİMİ
# ==============================================================================
def init_sqlite_db(target_db: str = DB_NAME) -> Dict[str, Any]:
    """
    Atomik ve Rollback Korumalı SQLite Şema Yöneticisi:
    - Mevcut football_cache.db veritabanındaki kayıtları silmeden korur.
    - Eski 15 sütunlu veya kart sütunlu eski 21 sütunlu tabloları veri kaybı olmadan
      17 sütunlu (temel 15 sütun + hc, ac) temiz şemaya geçirir.
    - Çakışan/tekrarlanan ve geçersiz kayıtları gizlemeden sayar ve raporlar.
    - Benzersiz geçici staging tablosu kullanarak eski staging tablolarıyla çakışmayı önler
      ve ROLLBACK durumunda mevcut tabloları korur.
    """
    global LAST_MIGRATION_REPORT
    report: Dict[str, Any] = {
        "executed": False,
        "migrated": 0,
        "duplicates_skipped": 0,
        "invalid_skipped": 0,
        "source_tables": [],
    }

    conn = None
    try:
        conn = sqlite3.connect(target_db)
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS predictions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                match_date TEXT NOT NULL,
                league TEXT NOT NULL,
                home TEXT NOT NULL,
                away TEXT NOT NULL,
                market TEXT NOT NULL,
                selection TEXT NOT NULL,
                odds REAL NOT NULL,
                estimated_prob REAL NOT NULL,
                status TEXT DEFAULT 'Bekliyor',
                actual_outcome INTEGER DEFAULT NULL
            )
        """)

        expected_columns = [
            "league", "season", "date", "home", "away",
            "fthg", "ftag", "ftr", "hthg", "htag", "htr",
            "ms_1", "ms_x", "ms_2", "source_provider",
            "hc", "ac",
        ]
        legacy_15_set = set(expected_columns[:15])
        expected_pk_list = ["league", "season", "date", "home", "away", "source_provider"]

        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='historical_matches'")
        table_exists = cursor.fetchone() is not None

        if not table_exists:
            cursor.execute("""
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
                    hc INTEGER,
                    ac INTEGER,
                    PRIMARY KEY (league, season, date, home, away, source_provider)
                )
            """)
            conn.commit()
            LAST_MIGRATION_REPORT = report
            return report

        cursor.execute("PRAGMA table_info(historical_matches)")
        columns_info = cursor.fetchall()
        existing_cols = [col[1] for col in columns_info]
        pk_columns = [col[1] for col in columns_info if col[5] > 0]

        missing_cols = [c for c in expected_columns if c not in existing_cols]
        extra_cols = [c for c in existing_cols if c not in expected_columns]
        is_pk_correct = pk_columns == expected_pk_list

        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('historical_matches_new', 'historical_matches_staging')"
        )
        partial_tables = [row[0] for row in cursor.fetchall()]

        has_corrupt_data = False
        if not missing_cols and not extra_cols and is_pk_correct and not partial_tables:
            cursor.execute("SELECT * FROM historical_matches")
            for row in cursor.fetchall():
                row_dict = {existing_cols[i]: row[i] for i in range(len(existing_cols))}
                if validate_and_normalize_match(
                    league=row_dict.get("league"),
                    season=row_dict.get("season"),
                    date_val=row_dict.get("date"),
                    home=row_dict.get("home"),
                    away=row_dict.get("away"),
                    fthg=row_dict.get("fthg"),
                    ftag=row_dict.get("ftag"),
                    ftr=row_dict.get("ftr"),
                    hthg=row_dict.get("hthg"),
                    htag=row_dict.get("htag"),
                    htr=row_dict.get("htr"),
                    ms_1=row_dict.get("ms_1"),
                    ms_x=row_dict.get("ms_x"),
                    ms_2=row_dict.get("ms_2"),
                    source_provider=row_dict.get("source_provider"),
                    hc=row_dict.get("hc"),
                    ac=row_dict.get("ac"),
                ) is None:
                    has_corrupt_data = True
                    break

        if missing_cols or extra_cols or not is_pk_correct or partial_tables or has_corrupt_data:
            logging.info("SQLite şema güncellemesi veya veri temizliği tespit edildi. Güvenli staging migration başlıyor...")
            tables_to_harvest = list(dict.fromkeys(["historical_matches"] + partial_tables))
            harvested_records: List[Dict[str, Any]] = []
            invalid_skipped_count = 0

            for t_name in tables_to_harvest:
                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                    (t_name,),
                )
                if not cursor.fetchone():
                    continue

                cursor.execute(f"PRAGMA table_info({t_name})")
                t_cols = [c[1] for c in cursor.fetchall()]

                if not legacy_15_set.issubset(set(t_cols)):
                    cursor.execute(f"SELECT COUNT(*) FROM {t_name}")
                    unharvested_rows = cursor.fetchone()[0]
                    invalid_skipped_count += unharvested_rows
                    continue

                cursor.execute(f"SELECT * FROM {t_name}")
                for r in cursor.fetchall():
                    if len(r) != len(t_cols):
                        invalid_skipped_count += 1
                        continue
                    r_dict = {t_cols[i]: r[i] for i in range(len(t_cols))}
                    norm = validate_and_normalize_match(
                        league=r_dict.get("league"),
                        season=r_dict.get("season"),
                        date_val=r_dict.get("date"),
                        home=r_dict.get("home"),
                        away=r_dict.get("away"),
                        fthg=r_dict.get("fthg"),
                        ftag=r_dict.get("ftag"),
                        ftr=r_dict.get("ftr"),
                        hthg=r_dict.get("hthg"),
                        htag=r_dict.get("htag"),
                        htr=r_dict.get("htr"),
                        ms_1=r_dict.get("ms_1"),
                        ms_x=r_dict.get("ms_x"),
                        ms_2=r_dict.get("ms_2"),
                        source_provider=r_dict.get("source_provider"),
                        hc=r_dict.get("hc"),
                        ac=r_dict.get("ac"),
                    )
                    if norm is None:
                        invalid_skipped_count += 1
                        continue
                    harvested_records.append(norm)

            unique_staging_table = f"historical_matches_staging_{uuid.uuid4().hex[:12]}"

            cursor.execute("BEGIN TRANSACTION;")
            try:
                cursor.execute(f"""
                    CREATE TABLE {unique_staging_table} (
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
                        hc INTEGER,
                        ac INTEGER,
                        PRIMARY KEY (league, season, date, home, away, source_provider)
                    )
                """)

                migrated_count = 0
                duplicates_skipped_count = 0
                seen_pks = set()

                for norm in harvested_records:
                    pk_tuple = (
                        norm["league"],
                        norm["season"],
                        norm["date"],
                        norm["home"],
                        norm["away"],
                        norm["source_provider"],
                    )
                    if pk_tuple in seen_pks:
                        duplicates_skipped_count += 1
                        continue

                    seen_pks.add(pk_tuple)
                    cursor.execute(
                        f"""
                        INSERT INTO {unique_staging_table}
                        (league, season, date, home, away, fthg, ftag, ftr, hthg, htag, htr,
                         ms_1, ms_x, ms_2, source_provider, hc, ac)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            norm["league"], norm["season"], norm["date"], norm["home"], norm["away"],
                            norm["fthg"], norm["ftag"], norm["ftr"], norm["hthg"], norm["htag"], norm["htr"],
                            norm["ms_1"], norm["ms_x"], norm["ms_2"], norm["source_provider"],
                            norm["hc"], norm["ac"],
                        ),
                    )
                    migrated_count += 1

                global _migration_hook_error
                if _migration_hook_error is not None:
                    raise _migration_hook_error

                cursor.execute(f"PRAGMA table_info({unique_staging_table})")
                st_info = cursor.fetchall()
                st_cols = [c[1] for c in st_info]
                st_pk = [c[1] for c in st_info if c[5] > 0]

                if len(st_cols) != 17 or st_pk != expected_pk_list:
                    raise RuntimeError("Staging şema veya Primary Key doğrulaması başarısız!")

                for t_name in tables_to_harvest:
                    cursor.execute(f"DROP TABLE IF EXISTS {t_name};")

                cursor.execute(f"ALTER TABLE {unique_staging_table} RENAME TO historical_matches;")
                conn.commit()

                report = {
                    "executed": True,
                    "migrated": migrated_count,
                    "duplicates_skipped": duplicates_skipped_count,
                    "invalid_skipped": invalid_skipped_count,
                    "source_tables": tables_to_harvest,
                }
                LAST_MIGRATION_REPORT = report
                logging.info(
                    "Migration başarılı | Taşınan: %d | Yinelenen Atlanan: %d | Geçersiz Atlanan: %d",
                    migrated_count,
                    duplicates_skipped_count,
                    invalid_skipped_count,
                )
            except Exception as inner_e:
                if conn.in_transaction:
                    cursor.execute("ROLLBACK;")
                logging.error(f"Migration hatası, transaction ROLLBACK uygulandı: {inner_e}")
                raise inner_e
        else:
            conn.commit()
            LAST_MIGRATION_REPORT = report

        return report
    except Exception as e:
        logging.critical(f"Kritik SQLite Migration Hatası: {e}")
        raise e
    finally:
        if conn:
            conn.close()


def get_last_migration_report() -> Dict[str, Any]:
    """Son veritabanı migration işlemine ait sayım ve veri kaybı raporunu döndürür."""
    return dict(LAST_MIGRATION_REPORT)


def get_db_summary_stats(target_db: str = DB_NAME) -> Dict[str, Any]:
    """Ana sayfa için gerçek veritabanı özet istatistiklerini döndürür."""
    conn = None
    try:
        conn = sqlite3.connect(target_db)
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM historical_matches")
        total_rows = cur.fetchone()[0]
        cur.execute("SELECT COUNT(DISTINCT league) FROM historical_matches")
        distinct_leagues = cur.fetchone()[0]
        cur.execute("SELECT COUNT(DISTINCT season) FROM historical_matches")
        distinct_seasons = cur.fetchone()[0]
        cur.execute("SELECT MAX(date) FROM historical_matches")
        latest_match_date = cur.fetchone()[0]
        return {
            "total_matches": total_rows,
            "db_leagues": distinct_leagues,
            "db_seasons": distinct_seasons,
            "latest_match_date": latest_match_date or "Henüz Veri İndirilmedi",
        }
    except Exception:
        return {"total_matches": 0, "db_leagues": 0, "db_seasons": 0, "latest_match_date": "Veri Yok"}
    finally:
        if conn:
            conn.close()


def load_from_sqlite(league_name: str, season_str: str, odds_provider: str, target_db: str = DB_NAME) -> pd.DataFrame:
    conn = None
    try:
        conn = sqlite3.connect(target_db)
        query = """
            SELECT league, season, date, home, away, fthg, ftag, ftr, hthg, htag, htr,
                   ms_1, ms_x, ms_2, source_provider, hc, ac
            FROM historical_matches
            WHERE league = ? AND season = ? AND source_provider = ?
        """
        df = pd.read_sql(query, conn, params=(league_name, season_str, odds_provider))
        if not df.empty:
            df = df.rename(columns={
                "league": "League", "season": "Season",
                "date": "Date", "home": "Home", "away": "Away",
                "fthg": "FTHG", "ftag": "FTAG", "ftr": "FTR",
                "hthg": "HTHG", "htag": "HTAG", "htr": "HTR",
                "ms_1": "MS_1", "ms_x": "MS_X", "ms_2": "MS_2",
                "source_provider": "Source",
                "hc": "HC", "ac": "AC",
            })
            return df
    except Exception as e:
        logging.error(f"SQLite okuma hatası ({league_name} - {season_str} - {odds_provider}): {e}")
    finally:
        if conn:
            conn.close()
    return pd.DataFrame()


def save_to_sqlite(
    df: pd.DataFrame, league_name: str, season_str: str, odds_provider: str, target_db: str = DB_NAME
) -> Dict[str, int]:
    if df is None or df.empty:
        return {"new_added": 0, "already_exists": 0, "invalid_skipped": 0}
    if odds_provider not in SUPPORTED_PROVIDERS:
        raise ValueError(f"Desteklenmeyen oran sağlayıcı: {odds_provider}")

    present_card_cols = [c for c in df.columns if c in FORBIDDEN_CARD_FIELDS]
    if present_card_cols:
        raise ValueError(f"Veri çerçevesinde yasaklı kart sütunları tespit edildi: {present_card_cols}")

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
                league=league_name,
                season=season_str,
                date_val=row.get("Date"),
                home=row.get("Home"),
                away=row.get("Away"),
                fthg=row.get("FTHG"),
                ftag=row.get("FTAG"),
                ftr=row.get("FTR"),
                hthg=row.get("HTHG"),
                htag=row.get("HTAG"),
                htr=row.get("HTR"),
                ms_1=row.get("MS_1"),
                ms_x=row.get("MS_X"),
                ms_2=row.get("MS_2"),
                source_provider=odds_provider,
                hc=row.get("HC"),
                ac=row.get("AC"),
            )
            if norm is None:
                invalid_skipped += 1
                continue

            cursor.execute("""
                SELECT 1 FROM historical_matches
                WHERE league = ? AND season = ? AND date = ? AND home = ? AND away = ? AND source_provider = ?
            """, (norm["league"], norm["season"], norm["date"], norm["home"], norm["away"], norm["source_provider"]))

            if cursor.fetchone():
                already_exists += 1
            else:
                cursor.execute("""
                    INSERT INTO historical_matches
                    (league, season, date, home, away, fthg, ftag, ftr, hthg, htag, htr,
                     ms_1, ms_x, ms_2, source_provider, hc, ac)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    norm["league"], norm["season"], norm["date"], norm["home"], norm["away"],
                    norm["fthg"], norm["ftag"], norm["ftr"], norm["hthg"], norm["htag"], norm["htr"],
                    norm["ms_1"], norm["ms_x"], norm["ms_2"], norm["source_provider"],
                    norm["hc"], norm["ac"],
                ))
                new_added += 1

        conn.commit()
        return {"new_added": new_added, "already_exists": already_exists, "invalid_skipped": invalid_skipped}
    except Exception as e:
        if conn and conn.in_transaction:
            conn.rollback()
        logging.error(f"SQLite kayıt işleminde hata, ROLLBACK yapıldı: {e}")
        raise e
    finally:
        if conn:
            conn.close()


# ==============================================================================
# 0.4 VERİ TEMİZLEME VE DIŞ KAYNAK İNDİRME MOTORU
# ==============================================================================
def get_clean_valid_matches(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()

    present_card_cols = [c for c in df.columns if c in FORBIDDEN_CARD_FIELDS]
    if present_card_cols:
        raise ValueError(f"Kart sütunları sistemden kaldırılmıştır ve kabul edilmez: {present_card_cols}")

    valid_rows = []
    for _, row in df.iterrows():
        norm = validate_and_normalize_match(
            league=row.get("League"),
            season=row.get("Season"),
            date_val=row.get("Date"),
            home=row.get("Home"),
            away=row.get("Away"),
            fthg=row.get("FTHG"),
            ftag=row.get("FTAG"),
            ftr=row.get("FTR"),
            hthg=row.get("HTHG"),
            htag=row.get("HTAG"),
            htr=row.get("HTR"),
            ms_1=row.get("MS_1"),
            ms_x=row.get("MS_X"),
            ms_2=row.get("MS_2"),
            source_provider=row.get("Source"),
            hc=row.get("HC"),
            ac=row.get("AC"),
        )
        if norm:
            valid_rows.append({
                "League": norm["league"],
                "Season": norm["season"],
                "Date": norm["date"],
                "Home": norm["home"],
                "Away": norm["away"],
                "FTHG": norm["fthg"],
                "FTAG": norm["ftag"],
                "FTR": norm["ftr"],
                "HTHG": norm["hthg"],
                "HTAG": norm["htag"],
                "HTR": norm["htr"],
                "MS_1": norm["ms_1"],
                "MS_X": norm["ms_x"],
                "MS_2": norm["ms_2"],
                "Source": norm["source_provider"],
                "HC": norm["hc"],
                "AC": norm["ac"],
            })

    return pd.DataFrame(valid_rows)


def download_and_cache_league_season(
    league_code: str, season_code: str, league_name: str, odds_pref: str = "Bet365", target_db: str = DB_NAME
) -> Tuple[pd.DataFrame, str]:
    """Önbellekten okur veya Football-Data.co.uk üzerinden gerçek veriyi çeker (korner dahil, kart hariç)."""
    if odds_pref not in SUPPORTED_PROVIDERS:
        return pd.DataFrame(), f"desteklenmeyen_saglayici_{odds_pref}"

    season_str = f"20{season_code[:2]}-20{season_code[2:]}"
    cached_df = load_from_sqlite(league_name, season_str, odds_pref, target_db=target_db)
    if not cached_df.empty:
        cleaned_cached = get_clean_valid_matches(cached_df)
        if not cleaned_cached.empty:
            return cleaned_cached, f"Doğrulandı (SQLite Önbellek - {len(cleaned_cached)} maç)"

    url = f"https://www.football-data.co.uk/mmz4281/{season_code}/{league_code}.csv"
    try:
        res = requests.get(url, timeout=8)
        if res.status_code == 404:
            return pd.DataFrame(), "Yayınlanmamış / Mevcut Değil (HTTP 404)"
        if res.status_code != 200:
            return pd.DataFrame(), f"Erişim Hatası (HTTP {res.status_code})"

        df = pd.read_csv(io.StringIO(res.text), on_bad_lines="skip", encoding_errors="replace")
        if df.empty:
            return pd.DataFrame(), "Boş CSV Dosyası"

        drop_cards = [c for c in df.columns if c.strip().upper() in {"HY", "AY", "HR", "AR"}]
        if drop_cards:
            df = df.drop(columns=drop_cards)

        if odds_pref == "Pinnacle":
            h_col, x_col, a_col = "PSH", "PSD", "PSA"
        elif odds_pref == "Ortalama (Avg)":
            h_col, x_col, a_col = "AvgH", "AvgD", "AvgA"
        else:
            h_col, x_col, a_col = "B365H", "B365D", "B365A"

        if h_col not in df.columns or x_col not in df.columns or a_col not in df.columns:
            return pd.DataFrame(), f"Sağlayıcı Sütunu Eksik ({odds_pref})"

        df["League"] = league_name
        df["Season"] = season_str
        df["Source"] = odds_pref

        col_map = {h_col: "MS_1", x_col: "MS_X", a_col: "MS_2"}
        for c in df.columns:
            cl = c.strip().lower()
            if cl == "date":
                col_map[c] = "Date"
            elif cl == "hometeam":
                col_map[c] = "Home"
            elif cl == "awayteam":
                col_map[c] = "Away"
            elif cl == "fthg":
                col_map[c] = "FTHG"
            elif cl == "ftag":
                col_map[c] = "FTAG"
            elif cl == "ftr":
                col_map[c] = "FTR"
            elif cl == "hthg":
                col_map[c] = "HTHG"
            elif cl == "htag":
                col_map[c] = "HTAG"
            elif cl == "htr":
                col_map[c] = "HTR"
            elif cl == "hc":
                col_map[c] = "HC"
            elif cl == "ac":
                col_map[c] = "AC"

        df = df.rename(columns=col_map)
        cleaned_df = get_clean_valid_matches(df)
        if cleaned_df.empty:
            return pd.DataFrame(), "Geçerli Maç Kaydı Bulunamadı"

        save_to_sqlite(cleaned_df, league_name, season_str, odds_pref, target_db=target_db)
        return cleaned_df, f"Doğrulandı (Veri Kaynağından İndirildi - {len(cleaned_df)} maç)"
    except Exception as e:
        logging.error(f"Veri çekme hatası ({league_name} - {season_code}): {e}")
        return pd.DataFrame(), f"Bağlantı Hatası: {str(e)}"


# ==============================================================================
# 0.5 İSTATİSTİKSEL ANALİZ MOTORLARI (GOL, İY/MS, KORNER, TAKIM, ORAN)
# ==============================================================================
def _validate_finite_positive_number(val: Any, name: str) -> float:
    if isinstance(val, bool) or val is None:
        raise ValueError(f"Geçersiz {name}: sayısal bir değer olmalıdır.")
    try:
        f = float(val)
    except (TypeError, ValueError):
        raise ValueError(f"Geçersiz {name}: sayıya dönüştürülemedi ({val}).")
    if math.isnan(f) or math.isinf(f) or f <= 0.0:
        raise ValueError(f"Geçersiz {name}: pozitif ve sonlu bir sayı olmalıdır ({val}).")
    return f


def _validate_finite_non_neg_number(val: Any, name: str) -> float:
    if isinstance(val, bool) or val is None:
        raise ValueError(f"Geçersiz {name}: sayısal bir değer olmalıdır.")
    try:
        f = float(val)
    except (TypeError, ValueError):
        raise ValueError(f"Geçersiz {name}: sayıya dönüştürülemedi ({val}).")
    if math.isnan(f) or math.isinf(f) or f < 0.0:
        raise ValueError(f"Geçersiz {name}: negatif olmayan ve sonlu bir sayı olmalıdır ({val}).")
    return f


def calculate_similarity_and_filter(
    df: pd.DataFrame, ms1: float, msx: float, ms2: float, tolerance_pct: float
) -> pd.DataFrame:
    """
    Hedef 1X2 oranları ve tolerans yüzdesini doğrular; geçmiş maçlar arasında
    tolerans aralığına giren maçları matematiksel benzerlik sırasıyla döndürür.
    """
    m1 = _validate_finite_positive_number(ms1, "MS 1 oranı")
    mx = _validate_finite_positive_number(msx, "MS X oranı")
    m2 = _validate_finite_positive_number(ms2, "MS 2 oranı")
    tol_pct = _validate_finite_non_neg_number(tolerance_pct, "tolerans yüzdesi")

    if df is None or df.empty:
        return pd.DataFrame()

    required_cols = {"MS_1", "MS_X", "MS_2"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Oran benzerliği analizi için eksik sütunlar: {sorted(missing)}")

    d = df.copy()
    for col in ["MS_1", "MS_X", "MS_2"]:
        d[col] = pd.to_numeric(d[col], errors="coerce")

    d = d.replace([float("inf"), float("-inf")], pd.NA).dropna(subset=["MS_1", "MS_X", "MS_2"])
    d = d[(d["MS_1"] > 0) & (d["MS_X"] > 0) & (d["MS_2"] > 0)].copy()
    if d.empty:
        return d

    tol = tol_pct / 100.0
    cond_1 = (d["MS_1"] >= m1 * (1 - tol)) & (d["MS_1"] <= m1 * (1 + tol))
    cond_x = (d["MS_X"] >= mx * (1 - tol)) & (d["MS_X"] <= mx * (1 + tol))
    cond_2 = (d["MS_2"] >= m2 * (1 - tol)) & (d["MS_2"] <= m2 * (1 + tol))

    filtered = d[cond_1 & cond_x & cond_2].copy()
    if filtered.empty:
        return filtered

    def calc_score(row: pd.Series) -> float:
        diff_1 = abs(row["MS_1"] - m1) / m1
        diff_x = abs(row["MS_X"] - mx) / mx
        diff_2 = abs(row["MS_2"] - m2) / m2
        avg_dev = (diff_1 + diff_x + diff_2) / 3.0
        return round(max(0.0, 100.0 - (avg_dev * 100.0 * 2.0)), 1)

    filtered["Geçmiş Oran Benzerliği %"] = filtered.apply(calc_score, axis=1)
    if "Date" in filtered.columns:
        filtered = filtered.sort_values(by=["Geçmiş Oran Benzerliği %", "Date"], ascending=[False, False])
    else:
        filtered = filtered.sort_values(by="Geçmiş Oran Benzerliği %", ascending=False)
    return filtered


def _sanitize_goal_dataframe(df: pd.DataFrame) -> Tuple[pd.DataFrame, int]:
    """Gol analizi öncesi eksik sütun, NaN, sonsuz değer ve tutarsız skorları ayıklar."""
    required_cols = {"FTHG", "FTAG", "HTHG", "HTAG"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Gol analizi için zorunlu sütunlar eksik: {sorted(missing)}")

    work = df.copy()
    total_input = len(work)
    for col in ["FTHG", "FTAG", "HTHG", "HTAG"]:
        work[col] = pd.to_numeric(work[col], errors="coerce")

    work = work.replace([float("inf"), float("-inf")], pd.NA).dropna(subset=["FTHG", "FTAG", "HTHG", "HTAG"])
    if work.empty:
        return work, total_input

    valid_mask = (
        (work["FTHG"] >= 0)
        & (work["FTAG"] >= 0)
        & (work["HTHG"] >= 0)
        & (work["HTAG"] >= 0)
        & ((work["FTHG"] % 1) == 0)
        & ((work["FTAG"] % 1) == 0)
        & ((work["HTHG"] % 1) == 0)
        & ((work["HTAG"] % 1) == 0)
        & (work["HTHG"] <= work["FTHG"])
        & (work["HTAG"] <= work["FTAG"])
    )
    clean_work = work[valid_mask].copy()
    dropped = total_input - len(clean_work)
    return clean_work, dropped


def compute_comprehensive_goal_analysis(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Tüm gol pazarlarını birbirinden bağımsız hesaplar; bozuk/eksik kayıtları
    geçerli örnek olarak saymaz ve anlaşılır hata/uyarı bilgisi döndürür.
    """
    if df is None or df.empty:
        return {"sample_size": 0, "invalid_rows_skipped": 0}

    clean_df, dropped_count = _sanitize_goal_dataframe(df)
    n = len(clean_df)
    if n == 0:
        return {
            "sample_size": 0,
            "invalid_rows_skipped": dropped_count,
            "error": "Geçerli gol verisi içeren maç kaydı bulunamadı (eksik, NaN veya tutarsız skorlar elendi).",
        }

    ft_goals = clean_df["FTHG"] + clean_df["FTAG"]
    ht_goals = clean_df["HTHG"] + clean_df["HTAG"]
    sh_home = clean_df["FTHG"] - clean_df["HTHG"]
    sh_away = clean_df["FTAG"] - clean_df["HTAG"]
    sh_goals = sh_home + sh_away

    def stat_pack(cond: pd.Series) -> Dict[str, Any]:
        c = int(cond.sum())
        return {
            "count": c,
            "pct": round((c / n) * 100, 1),
            "opp_count": n - c,
            "opp_pct": round(((n - c) / n) * 100, 1),
        }

    ft_ou = {line: stat_pack(ft_goals > line) for line in [0.5, 1.5, 2.5, 3.5, 4.5]}
    ht_ou = {line: stat_pack(ht_goals > line) for line in [0.5, 1.5, 2.5]}
    sh_ou = {line: stat_pack(sh_goals > line) for line in [0.5, 1.5, 2.5]}

    halves_15_combos = {
        "İY 1.5 Üst & 2Y 1.5 Üst": stat_pack((ht_goals > 1.5) & (sh_goals > 1.5)),
        "İY 1.5 Üst & 2Y 1.5 Alt": stat_pack((ht_goals > 1.5) & (sh_goals < 1.5)),
        "İY 1.5 Alt & 2Y 1.5 Üst": stat_pack((ht_goals < 1.5) & (sh_goals > 1.5)),
        "İY 1.5 Alt & 2Y 1.5 Alt": stat_pack((ht_goals < 1.5) & (sh_goals < 1.5)),
    }

    ht_goal_yes = stat_pack(ht_goals > 0)
    sh_goal_yes = stat_pack(sh_goals > 0)
    btts = stat_pack((clean_df["FTHG"] > 0) & (clean_df["FTAG"] > 0))

    home_ou = {line: stat_pack(clean_df["FTHG"] > line) for line in [0.5, 1.5, 2.5]}
    away_ou = {line: stat_pack(clean_df["FTAG"] > line) for line in [0.5, 1.5, 2.5]}

    goal_ranges = {
        "0-1 Gol": stat_pack(ft_goals <= 1),
        "2-3 Gol": stat_pack((ft_goals >= 2) & (ft_goals <= 3)),
        "4-5 Gol": stat_pack((ft_goals >= 4) & (ft_goals <= 5)),
        "6+ Gol": stat_pack(ft_goals >= 6),
    }

    return {
        "sample_size": n,
        "invalid_rows_skipped": dropped_count,
        "averages": {
            "ft_avg": round(float(ft_goals.mean()), 2),
            "ht_avg": round(float(ht_goals.mean()), 2),
            "sh_avg": round(float(sh_goals.mean()), 2),
            "home_avg": round(float(clean_df["FTHG"].mean()), 2),
            "away_avg": round(float(clean_df["FTAG"].mean()), 2),
        },
        "ft_ou": ft_ou,
        "ht_ou": ht_ou,
        "sh_ou": sh_ou,
        "halves_15_combos": halves_15_combos,
        "ht_goal_yes": ht_goal_yes,
        "sh_goal_yes": sh_goal_yes,
        "btts": btts,
        "home_ou": home_ou,
        "away_ou": away_ou,
        "goal_ranges": goal_ranges,
    }


def compute_ht_ft_matrix(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """9 İY/MS kombinasyonunun tamamını (1/1 .. 2/2) hesaplar."""
    valid_df = pd.DataFrame()
    if df is not None and not df.empty and {"HTR", "FTR"}.issubset(set(df.columns)):
        valid_df = df[df["HTR"].isin(["H", "D", "A"]) & df["FTR"].isin(["H", "D", "A"])].copy()

    n = len(valid_df)
    combos = [
        ("H", "H", "1/1"), ("H", "D", "1/X"), ("H", "A", "1/2"),
        ("D", "H", "X/1"), ("D", "D", "X/X"), ("D", "A", "X/2"),
        ("A", "H", "2/1"), ("A", "D", "2/X"), ("A", "A", "2/2"),
    ]
    results = []
    for h_code, f_code, label in combos:
        if n == 0:
            cnt, pct = 0, 0.0
        else:
            cnt = int(((valid_df["HTR"] == h_code) & (valid_df["FTR"] == f_code)).sum())
            pct = round((cnt / n) * 100, 1)

        if n < 15:
            reliability = "Düşük Örneklem (<15 Maç)"
        elif n < 50:
            reliability = "Orta Örneklem (15-49 Maç)"
        else:
            reliability = "Yüksek Örneklem (50+ Maç)"

        results.append({
            "Kombinasyon": label,
            "Gerçekleşme Sayısı": cnt,
            "İncelenen Maç": n,
            "Gerçekleşme %": pct,
            "Güvenilirlik": reliability,
        })
    return results


def compute_corner_analysis(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Yalnızca kaynakta geçerli HC ve AC korner verisi bulunan satırları analiz eder.
    Eksik, NaN, negatif, kesirli veya sonsuz değerleri geçerli örnek saymaz; asla 0 uydurmaz.
    Kart verileri sistemden tamamen kaldırılmıştır.
    """
    if df is None or df.empty:
        return {
            "available": False,
            "sample_size": 0,
            "invalid_rows_skipped": 0,
            "halves_note": "Seçilen lig/sezon verilerinde korner kaydı bulunmamaktadır.",
        }

    missing_cols = {"HC", "AC"} - set(df.columns)
    if missing_cols:
        raise ValueError(f"Korner analizi için zorunlu sütunlar eksik: {sorted(missing_cols)}")

    work = df.copy()
    total_input = len(work)
    work["HC"] = pd.to_numeric(work["HC"], errors="coerce")
    work["AC"] = pd.to_numeric(work["AC"], errors="coerce")
    work = work.replace([float("inf"), float("-inf")], pd.NA).dropna(subset=["HC", "AC"])

    if not work.empty:
        valid_mask = (
            (work["HC"] >= 0)
            & (work["AC"] >= 0)
            & ((work["HC"] % 1) == 0)
            & ((work["AC"] % 1) == 0)
        )
        corner_df = work[valid_mask].copy()
    else:
        corner_df = pd.DataFrame()

    c_n = len(corner_df)
    invalid_skipped = total_input - c_n

    if c_n == 0:
        return {
            "available": False,
            "sample_size": 0,
            "invalid_rows_skipped": invalid_skipped,
            "halves_note": "Seçilen lig/sezon verilerinde geçerli korner kaydı bulunmamaktadır.",
        }

    tot_c = corner_df["HC"] + corner_df["AC"]
    c_ou = {
        line: {
            "over_cnt": int((tot_c > line).sum()),
            "over_pct": round(float((tot_c > line).mean() * 100), 1),
            "under_cnt": int((tot_c <= line).sum()),
            "under_pct": round(float((tot_c <= line).mean() * 100), 1),
        }
        for line in [7.5, 8.5, 9.5, 10.5, 11.5]
    }
    return {
        "available": True,
        "sample_size": c_n,
        "invalid_rows_skipped": invalid_skipped,
        "total_avg": round(float(tot_c.mean()), 2),
        "home_avg": round(float(corner_df["HC"].mean()), 2),
        "away_avg": round(float(corner_df["AC"].mean()), 2),
        "ou_markets": c_ou,
        "halves_note": "Kaynak veri setinde (Football-Data.co.uk) yalnızca maç sonu korner (HC/AC) yer almaktadır; ilk yarı / ikinci yarı korner ayrımı kaynakta bulunmadığından üretilmemiştir.",
    }


def compute_team_performance(df: pd.DataFrame, team_name: str, last_n: int = 10, venue: str = "Tümü") -> Dict[str, Any]:
    """Takım performans analizi (Son 5/10/20 maç, İç Saha/Deplasman, İY/2Y gol, Korner). Kart analizleri kaldırılmıştır."""
    if df is None or df.empty or not team_name:
        return {"sample_size": 0}

    t_df = df[(df["Home"] == team_name) | (df["Away"] == team_name)].copy()
    if venue == "İç Saha":
        t_df = t_df[t_df["Home"] == team_name]
    elif venue == "Deplasman":
        t_df = t_df[t_df["Away"] == team_name]

    if t_df.empty:
        return {"sample_size": 0}

    t_df = t_df.sort_values(by="Date", ascending=False).head(last_n)
    n = len(t_df)

    gf_list, ga_list, ht_gf_list, sh_gf_list, pts_list = [], [], [], [], []
    corners_for = []

    for _, r in t_df.iterrows():
        is_home = r["Home"] == team_name
        gf = r["FTHG"] if is_home else r["FTAG"]
        ga = r["FTAG"] if is_home else r["FTHG"]
        ht_gf = r["HTHG"] if is_home else r["HTAG"]
        sh_gf = gf - ht_gf

        gf_list.append(gf)
        ga_list.append(ga)
        ht_gf_list.append(ht_gf)
        sh_gf_list.append(sh_gf)
        pts_list.append(3 if gf > ga else (1 if gf == ga else 0))

        c_val = _parse_optional_non_neg_int(r.get("HC") if is_home else r.get("AC"))
        if c_val is not None:
            corners_for.append(float(c_val))

    wins = sum(1 for p in pts_list if p == 3)
    draws = sum(1 for p in pts_list if p == 1)
    losses = sum(1 for p in pts_list if p == 0)

    return {
        "sample_size": n,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "win_pct": round((wins / n) * 100, 1),
        "gf_avg": round(sum(gf_list) / n, 2),
        "ga_avg": round(sum(ga_list) / n, 2),
        "ht_gf_avg": round(sum(ht_gf_list) / n, 2),
        "sh_gf_avg": round(sum(sh_gf_list) / n, 2),
        "corner_avg": round(sum(corners_for) / len(corners_for), 2) if corners_for else None,
        "corner_sample": len(corners_for),
        "matches_df": t_df,
    }


def compute_h2h_history(df: pd.DataFrame, home_team: str, away_team: str) -> pd.DataFrame:
    """İki takımın geçmiş karşılaşmalarını (H2H) tarih sırasıyla getirir."""
    if df is None or df.empty or not home_team or not away_team or home_team == away_team:
        return pd.DataFrame()
    h2h = df[
        ((df["Home"] == home_team) & (df["Away"] == away_team))
        | ((df["Home"] == away_team) & (df["Away"] == home_team))
    ].copy()
    if not h2h.empty:
        h2h = h2h.sort_values(by="Date", ascending=False)
    return h2h


# ==============================================================================
# 0.6 TAHMİN KAYIT VE İKİLİ (BINARY) BRİER SKORU HESAPLAMA MOTORU
# ==============================================================================
def _parse_strict_bool_outcome(is_won: Any) -> bool:
    """
    bool('False') -> True tuzağını önlemek için yalnızca gerçek bool
    veya açıkça tanımlı ikili değerleri kabul eder.
    """
    if isinstance(is_won, bool):
        return is_won
    if isinstance(is_won, int) and not isinstance(is_won, bool):
        if is_won == 1:
            return True
        if is_won == 0:
            return False
    if isinstance(is_won, str):
        cleaned = is_won.strip().lower()
        if cleaned in {"true", "1", "kazandı", "kazandi", "evet"}:
            return True
        if cleaned in {"false", "0", "kaybetti", "hayır", "hayir"}:
            return False
    raise ValueError(
        f"Geçersiz sonuç değeri: {is_won!r}. Yalnızca bool (True/False), 1/0 veya 'true'/'false' kabul edilir."
    )


def save_prediction_record(
    match_date: str,
    league: str,
    home: str,
    away: str,
    market: str,
    selection: str,
    odds: float,
    estimated_prob: float,
    target_db: str = DB_NAME,
    reference_now: Optional[datetime] = None,
    pre_match_payload: Optional[Dict[str, Any]] = None,
) -> int:
    """
    Maç öncesi tahmin kaydını doğrular ve kaydeder.
    Veri sızıntısını (data leakage) önlemek için maç sonrası sonuç alanlarını ve
    maç tarihinden sonra oluşturulan kayıtları reddeder.
    """
    if pre_match_payload:
        leaked_keys = [k for k in pre_match_payload.keys() if k in LEAKAGE_FIELDS]
        if leaked_keys:
            raise ValueError(
                f"Veri sızıntısı (Data Leakage) tespit edildi! Maç sonrası alanlar maç öncesi girdide kullanılamaz: {leaked_keys}"
            )

    norm_date = parse_and_normalize_date(match_date)
    if not norm_date:
        raise ValueError("Geçersiz maç tarihi formatı.")

    now_dt = reference_now if reference_now is not None else datetime.now()
    match_day_dt = datetime.strptime(norm_date, "%Y-%m-%d")
    if now_dt.date() > match_day_dt.date():
        raise ValueError(
            f"Veri sızıntısı koruması: Geçmişte oynanmış bir maç ({norm_date}) için "
            f"({now_dt.strftime('%Y-%m-%d')}) tarihinde yeni maç öncesi tahmin kaydedilemez."
        )

    if isinstance(odds, bool) or odds is None:
        raise ValueError("Oran sayısal bir değer olmalıdır.")
    if isinstance(estimated_prob, bool) or estimated_prob is None:
        raise ValueError("Tahmin olasılığı sayısal bir değer olmalıdır.")

    try:
        odds_f = float(odds)
    except (TypeError, ValueError):
        raise ValueError(f"Geçersiz oran değeri: {odds}")

    try:
        prob_f = float(estimated_prob)
    except (TypeError, ValueError):
        raise ValueError(f"Geçersiz olasılık değeri: {estimated_prob}")

    if math.isnan(odds_f) or math.isinf(odds_f) or odds_f <= 1.0:
        raise ValueError("Oran 1.00 değerinden büyük ve sonlu olmalıdır.")
    if math.isnan(prob_f) or math.isinf(prob_f) or not (0.0 <= prob_f <= 100.0):
        raise ValueError("Tahmin olasılığı 0 ile 100 arasında ve sonlu olmalıdır.")

    if not str(league).strip() or not str(home).strip() or not str(away).strip() or not str(market).strip() or not str(selection).strip():
        raise ValueError("Lig, takım adları, pazar ve seçim boş olamaz.")

    mkt_clean = str(market).strip()
    if "kart" in mkt_clean.lower():
        raise ValueError("Kart pazarı sistemden tamamen kaldırılmıştır.")

    conn = sqlite3.connect(target_db)
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO predictions (created_at, match_date, league, home, away, market, selection, odds, estimated_prob)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            now_dt.strftime("%Y-%m-%d %H:%M:%S"),
            norm_date,
            str(league).strip(),
            str(home).strip(),
            str(away).strip(),
            mkt_clean,
            str(selection).strip(),
            round(odds_f, 4),
            round(prob_f, 2),
        ))
        conn.commit()
        return int(cur.lastrowid)
    except Exception as e:
        if conn.in_transaction:
            conn.rollback()
        raise e
    finally:
        conn.close()


def settle_prediction_record(
    pred_id: int, is_won: Any, target_db: str = DB_NAME, allow_override: bool = False
) -> None:
    """
    Tahmin kaydını sonuçlandırır:
    - is_won için katı doğrulama uygular (bool("False") hatasını engeller).
    - Kayıt bulunamazsa veya daha önce sonuçlandırılmışsa ValueError fırlatır.
    """
    parsed_won = _parse_strict_bool_outcome(is_won)

    conn = sqlite3.connect(target_db)
    try:
        cur = conn.cursor()
        cur.execute("SELECT status FROM predictions WHERE id = ?", (int(pred_id),))
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"Tahmin kaydı bulunamadı (ID: {pred_id}).")

        current_status = row[0]
        if current_status in ["Kazandı", "Kaybetti"] and not allow_override:
            raise ValueError(f"Bu tahmin kaydı zaten '{current_status}' olarak sonuçlandırılmış (ID: {pred_id}).")

        status_str = "Kazandı" if parsed_won else "Kaybetti"
        outcome_val = 1 if parsed_won else 0
        cur.execute(
            "UPDATE predictions SET status = ?, actual_outcome = ? WHERE id = ?",
            (status_str, outcome_val, int(pred_id)),
        )
        conn.commit()
    except Exception as e:
        if conn.in_transaction:
            conn.rollback()
        raise e
    finally:
        conn.close()


def get_prediction_performance_report(target_db: str = DB_NAME) -> Dict[str, Any]:
    """
    İkili (Binary) Brier Score ve başarı raporu hesaplar:
    - Yalnızca sonlu, sayısal, [0, 1] aralığındaki olasılıklar ve {0, 1} ikili sonuçları
      geçerli örnek olarak kabul edilir; bozuk kayıtlar ayrıştırılıp raporlanır.
    """
    conn = None
    try:
        conn = sqlite3.connect(target_db)
        df = pd.read_sql("SELECT * FROM predictions ORDER BY id DESC", conn)
    except Exception:
        return {"total": 0, "settled": 0, "invalid_brier_rows": 0, "brier_type": "İkili (Binary) Brier Score", "df": pd.DataFrame()}
    finally:
        if conn:
            conn.close()

    if df.empty:
        return {"total": 0, "settled": 0, "invalid_brier_rows": 0, "brier_type": "İkili (Binary) Brier Score", "df": df}

    settled_raw = df[df["status"].isin(["Kazandı", "Kaybetti"])].copy()
    if settled_raw.empty:
        return {"total": len(df), "settled": 0, "invalid_brier_rows": 0, "brier_type": "İkili (Binary) Brier Score", "df": df}

    valid_rows = []
    invalid_brier_rows = 0

    for _, row in settled_raw.iterrows():
        raw_prob = row.get("estimated_prob")
        raw_out = row.get("actual_outcome")
        if isinstance(raw_prob, bool) or isinstance(raw_out, bool) or raw_prob is None or raw_out is None:
            invalid_brier_rows += 1
            continue
        try:
            p_pct = float(raw_prob)
            o_val = float(raw_out)
        except (TypeError, ValueError):
            invalid_brier_rows += 1
            continue

        if math.isnan(p_pct) or math.isinf(p_pct) or math.isnan(o_val) or math.isinf(o_val):
            invalid_brier_rows += 1
            continue

        p = p_pct / 100.0
        if not (0.0 <= p <= 1.0) or o_val not in (0.0, 1.0):
            invalid_brier_rows += 1
            continue

        r_copy = row.to_dict()
        r_copy["_prob_01"] = p
        r_copy["_outcome_01"] = int(o_val)
        r_copy["_brier_err"] = (p - o_val) ** 2
        valid_rows.append(r_copy)

    if not valid_rows:
        return {
            "total": len(df),
            "settled": 0,
            "invalid_brier_rows": invalid_brier_rows,
            "brier_type": "İkili (Binary) Brier Score",
            "df": df,
        }

    settled_df = pd.DataFrame(valid_rows)
    settled_n = len(settled_df)
    won_n = int((settled_df["_outcome_01"] == 1).sum())
    hit_rate = round((won_n / settled_n) * 100, 1)
    brier_score = round(float(settled_df["_brier_err"].mean()), 4)

    market_perf = (
        settled_df.groupby("market")
        .agg(
            Toplam=("id", "count"),
            Kazanan=("_outcome_01", "sum"),
            Başarı_Yüzdesi=("_outcome_01", lambda s: round(float(s.mean() * 100), 1)),
            İkili_Brier=("_brier_err", lambda s: round(float(s.mean()), 4)),
        )
        .reset_index()
    )

    league_perf = (
        settled_df.groupby("league")
        .agg(
            Toplam=("id", "count"),
            Kazanan=("_outcome_01", "sum"),
            Başarı_Yüzdesi=("_outcome_01", lambda s: round(float(s.mean() * 100), 1)),
            İkili_Brier=("_brier_err", lambda s: round(float(s.mean()), 4)),
        )
        .reset_index()
    )

    return {
        "total": len(df),
        "settled": settled_n,
        "invalid_brier_rows": invalid_brier_rows,
        "brier_type": "İkili (Binary) Brier Score",
        "won": won_n,
        "lost": settled_n - won_n,
        "hit_rate": hit_rate,
        "brier_score": brier_score,
        "market_perf": market_perf,
        "league_perf": league_perf,
        "df": df,
    }


# ==============================================================================
# 0.7 OTOMATİK TEST PAKETİ (TEST 1 – 22)
# ==============================================================================
def run_all_automated_tests() -> List[str]:
    """
    22 kapsamlı doğrulama testini izole tempfile.TemporaryDirectory() ortamında çalıştırır.
    """
    global _migration_hook_error
    logs: List[str] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        test_db = os.path.join(tmpdir, "test_frekans_x.db")
        expected_cols = [
            "league", "season", "date", "home", "away",
            "fthg", "ftag", "ftr", "hthg", "htag", "htr",
            "ms_1", "ms_x", "ms_2", "source_provider",
            "hc", "ac",
        ]
        expected_pk = ["league", "season", "date", "home", "away", "source_provider"]

        # TEST 1: Eksik Sütunlu Eski Tablo Migration
        conn = sqlite3.connect(test_db)
        conn.execute("CREATE TABLE historical_matches (league TEXT, season TEXT, date TEXT)")
        conn.execute("INSERT INTO historical_matches VALUES ('TestLig', '2324', '2023-08-15')")
        conn.commit()
        conn.close()

        rep1 = init_sqlite_db(target_db=test_db)
        conn = sqlite3.connect(test_db)
        info = conn.execute("PRAGMA table_info(historical_matches)").fetchall()
        conn.close()
        assert [c[1] for c in info] == expected_cols, "Test 1 Sütunlar hatalı"
        assert [c[1] for c in info if c[5] > 0] == expected_pk, "Test 1 PK hatalı"
        assert rep1["invalid_skipped"] == 1, "Test 1 Geçersiz kayıt sayımı hatalı"
        logs.append("✅ Test 1 (Eksik Sütunlu Eski Tablo Migration & Sayım): BAŞARILI")
        os.remove(test_db)

        # TEST 2: Eski Kart Sütunlu (21 Sütun -> 17 Sütun) Şema Geçişi & Maç/Korner Veri Koruma
        conn = sqlite3.connect(test_db)
        conn.execute("""
            CREATE TABLE historical_matches (
                league TEXT, season TEXT, date TEXT, home TEXT, away TEXT,
                fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT,
                ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT,
                hc INTEGER, ac INTEGER, hy INTEGER, ay INTEGER, hr INTEGER, ar INTEGER
            )
        """)
        conn.execute(
            "INSERT INTO historical_matches VALUES ('TestLig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365', 6, 4, 2, 3, 0, 1)"
        )
        conn.commit()
        conn.close()

        rep2 = init_sqlite_db(target_db=test_db)
        conn = sqlite3.connect(test_db)
        row_saved = conn.execute("SELECT league, home, away, hc, ac FROM historical_matches").fetchone()
        cols_after = [c[1] for c in conn.execute("PRAGMA table_info(historical_matches)").fetchall()]
        conn.close()
        assert row_saved == ("TestLig", "GS", "FB", 6, 4), "Test 2 Maç/Korner verisi korunamadı"
        assert all(c not in cols_after for c in ["hy", "ay", "hr", "ar"]), "Test 2 Eski kart sütunları temizlenmedi"
        assert rep2["migrated"] == 1, "Test 2 Taşınan kayıt raporu hatalı"
        logs.append("✅ Test 2 (Eski Kart Sütunlu 21->17 Şema Geçişi & Veri Koruma): BAŞARILI")
        os.remove(test_db)

        # TEST 3: Yanlış PK Düzeltme
        conn = sqlite3.connect(test_db)
        conn.execute("""
            CREATE TABLE historical_matches (
                league TEXT PRIMARY KEY, season TEXT, date TEXT, home TEXT, away TEXT,
                fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT,
                ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT
            )
        """)
        conn.execute(
            "INSERT INTO historical_matches VALUES ('TestLig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365')"
        )
        conn.commit()
        conn.close()

        init_sqlite_db(target_db=test_db)
        conn = sqlite3.connect(test_db)
        pk = [c[1] for c in conn.execute("PRAGMA table_info(historical_matches)").fetchall() if c[5] > 0]
        conn.close()
        assert pk == expected_pk, "Test 3 PK düzeltilemedi"
        logs.append("✅ Test 3 (Yanlış PK Düzeltme): BAŞARILI")
        os.remove(test_db)

        # TEST 4: Boş Tablo Migration
        conn = sqlite3.connect(test_db)
        conn.execute("CREATE TABLE historical_matches (league TEXT)")
        conn.commit()
        conn.close()
        init_sqlite_db(target_db=test_db)
        conn = sqlite3.connect(test_db)
        cnt = conn.execute("SELECT COUNT(*) FROM historical_matches").fetchone()[0]
        conn.close()
        assert cnt == 0, "Test 4 Boş tablo hatası"
        logs.append("✅ Test 4 (Boş Tablo Migration): BAŞARILI")
        os.remove(test_db)

        # TEST 5: Bozuk Kayıt Filtreleme ve Şeffaf Sayım
        conn = sqlite3.connect(test_db)
        conn.execute("""
            CREATE TABLE historical_matches (
                league TEXT, season TEXT, date TEXT, home TEXT, away TEXT,
                fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT,
                ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT,
                PRIMARY KEY (league, season, date, home, away, source_provider)
            )
        """)
        conn.execute(
            "INSERT INTO historical_matches VALUES ('Lig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365')"
        )
        conn.execute(
            "INSERT INTO historical_matches VALUES ('Lig', '2324', '2023-08-16', 'BJK', 'TS', -1, 1, 'A', 0, 1, 'A', 2.1, 3.2, 3.1, 'Bilinmeyen')"
        )
        conn.commit()
        conn.close()

        rep5 = init_sqlite_db(target_db=test_db)
        conn = sqlite3.connect(test_db)
        cnt = conn.execute("SELECT COUNT(*) FROM historical_matches").fetchone()[0]
        conn.close()
        assert cnt == 1 and rep5["migrated"] == 1 and rep5["invalid_skipped"] == 1, "Test 5 Sayım hatalı"
        logs.append("✅ Test 5 (Bozuk Kayıt Filtreleme & Şeffaf Raporlama): BAŞARILI")
        os.remove(test_db)

        # TEST 6: Yinelenen (Duplicate) Kayıt Kontrolü ve Sağlayıcı İzolasyonu
        init_sqlite_db(target_db=test_db)
        df_dup = pd.DataFrame([
            {"Date": "2023-08-15", "Home": "GS", "Away": "FB", "FTHG": 2, "FTAG": 1, "FTR": "H", "HTHG": 1, "HTAG": 0, "HTR": "H", "MS_1": 1.8, "MS_X": 3.4, "MS_2": 4.2, "HC": 5, "AC": 4},
            {"Date": "2023-08-15", "Home": "GS", "Away": "FB", "FTHG": 2, "FTAG": 1, "FTR": "H", "HTHG": 1, "HTAG": 0, "HTR": "H", "MS_1": 1.8, "MS_X": 3.4, "MS_2": 4.2, "HC": 5, "AC": 4},
        ])
        rep = save_to_sqlite(df_dup, "Lig", "2324", "Bet365", target_db=test_db)
        rep_pin = save_to_sqlite(df_dup, "Lig", "2324", "Pinnacle", target_db=test_db)
        assert rep["new_added"] == 1 and rep["already_exists"] == 1, "Test 6 Duplicate sayımı hatalı"
        assert rep_pin["new_added"] == 1, "Test 6 Sağlayıcı izolasyonu hatalı"
        logs.append("✅ Test 6 (Yinelenen Kayıt & Sağlayıcı İzolasyonu): BAŞARILI")
        os.remove(test_db)

        # TEST 7: Yarım Kalmış Staging Tablosu Kurtarma & Duplicate Raporlama
        conn = sqlite3.connect(test_db)
        conn.execute("CREATE TABLE historical_matches (league TEXT)")
        conn.execute("CREATE TABLE historical_matches_staging (league TEXT, season TEXT, date TEXT, home TEXT, away TEXT, fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT, ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT)")
        conn.execute("INSERT INTO historical_matches_staging VALUES ('Lig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365')")
        conn.execute("INSERT INTO historical_matches_staging VALUES ('Lig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365')")
        conn.commit()
        conn.close()

        rep7 = init_sqlite_db(target_db=test_db)
        conn = sqlite3.connect(test_db)
        cnt = conn.execute("SELECT COUNT(*) FROM historical_matches").fetchone()[0]
        conn.close()
        assert cnt == 1 and rep7["duplicates_skipped"] == 1, "Test 7 Staging verisi veya duplicate raporu hatalı"
        logs.append("✅ Test 7 (Yarım Kalmış Staging Kurtarma & Duplicate Raporlama): BAŞARILI")
        os.remove(test_db)

        # TEST 8: Uyumsuz Eski Staging Tablosu Varlığında Gerçek TEST_ROLLBACK ve Veri Koruması
        conn = sqlite3.connect(test_db)
        conn.execute("""
            CREATE TABLE historical_matches (
                league TEXT, season TEXT, date TEXT, home TEXT, away TEXT,
                fthg REAL, ftag REAL, ftr TEXT, hthg REAL, htag REAL, htr TEXT,
                ms_1 REAL, ms_x REAL, ms_2 REAL, source_provider TEXT, legacy_extra TEXT,
                PRIMARY KEY (league, season, date, home, away, source_provider)
            )
        """)
        conn.execute("INSERT INTO historical_matches VALUES ('OldLig', '2324', '2023-08-15', 'GS', 'FB', 2, 1, 'H', 1, 0, 'H', 1.8, 3.4, 4.2, 'Bet365', 'Extra')")
        # Önceden farklı/eksik sütun yapısında oluşturulmuş historical_matches_staging_new
        conn.execute("CREATE TABLE historical_matches_staging_new (incompatible_col TEXT)")
        conn.execute("INSERT INTO historical_matches_staging_new VALUES ('UyumsuzEskiVeri')")
        conn.commit()
        conn.close()

        _migration_hook_error = RuntimeError("TEST_ROLLBACK")
        rollback_ok = False
        caught_msg = ""
        try:
            init_sqlite_db(target_db=test_db)
        except RuntimeError as re:
            caught_msg = str(re)
            if "TEST_ROLLBACK" in caught_msg:
                rollback_ok = True
        finally:
            _migration_hook_error = None

        assert rollback_ok, f"Test 8 Beklenen TEST_ROLLBACK yakalanamadı: {caught_msg}"
        conn = sqlite3.connect(test_db)
        cols = [c[1] for c in conn.execute("PRAGMA table_info(historical_matches)").fetchall()]
        orig_row = conn.execute("SELECT league, home, away FROM historical_matches").fetchone()
        stg_row = conn.execute("SELECT incompatible_col FROM historical_matches_staging_new").fetchone()
        conn.close()
        assert "legacy_extra" in cols and orig_row == ("OldLig", "GS", "FB"), "Test 8 Rollback sonrası mevcut tablo bozuldu"
        assert stg_row == ("UyumsuzEskiVeri",), "Test 8 Eski staging tablosu sessizce silindi"
        logs.append("✅ Test 8 (Uyumsuz Staging Varlığında Gerçek TEST_ROLLBACK & Veri Koruması): BAŞARILI")
        os.remove(test_db)

        # TEST 9: Kart Alanlarının Reddedilmesi (Doğrulama, DataFrame ve Veritabanı Kaydı)
        card_rejected_1 = False
        try:
            validate_and_normalize_match(
                "T1", "2324", "2023-08-15", "GS", "FB", 2, 1, "H", 1, 0, "H", 1.8, 3.4, 4.2, "Bet365", hy=2
            )
        except ValueError:
            card_rejected_1 = True
        assert card_rejected_1, "Test 9 validate_and_normalize_match kart alanını reddetmedi"

        card_rejected_2 = False
        try:
            get_clean_valid_matches(pd.DataFrame([
                {"League": "T1", "Season": "2324", "Date": "2023-08-15", "Home": "GS", "Away": "FB",
                 "FTHG": 2, "FTAG": 1, "FTR": "H", "HTHG": 1, "HTAG": 0, "HTR": "H",
                 "MS_1": 1.8, "MS_X": 3.4, "MS_2": 4.2, "Source": "Bet365", "HY": 2}
            ]))
        except ValueError:
            card_rejected_2 = True
        assert card_rejected_2, "Test 9 get_clean_valid_matches kart sütununu reddetmedi"
        logs.append("✅ Test 9 (Kart Alanlarının Katı Reddi): BAŞARILI")

        # TEST 10: Bağımsız İY / 2Y Gol, 4 Kombinasyon ve 9 İY/MS Matris Doğrulaması
        sample_df = pd.DataFrame([
            {"League": "T1", "Season": "2023-2024", "Date": "2023-09-01", "Home": "A", "Away": "B",
             "FTHG": 2, "FTAG": 1, "FTR": "H", "HTHG": 2, "HTAG": 0, "HTR": "H", "MS_1": 1.8, "MS_X": 3.5, "MS_2": 4.0, "Source": "Bet365", "HC": 6, "AC": 4},
            {"League": "T1", "Season": "2023-2024", "Date": "2023-09-02", "Home": "C", "Away": "D",
             "FTHG": 1, "FTAG": 2, "FTR": "A", "HTHG": 0, "HTAG": 0, "HTR": "D", "MS_1": 2.2, "MS_X": 3.2, "MS_2": 3.1, "Source": "Bet365", "HC": 3, "AC": 5},
        ])
        goal_rep = compute_comprehensive_goal_analysis(sample_df)
        assert goal_rep["ht_ou"][1.5]["count"] == 1, "Test 10 İY 1.5 Üst bağımsız hesabı hatalı"
        assert goal_rep["sh_ou"][1.5]["count"] == 1, "Test 10 2Y 1.5 Üst bağımsız hesabı hatalı"
        assert goal_rep["halves_15_combos"]["İY 1.5 Üst & 2Y 1.5 Alt"]["count"] == 1, "Test 10 İY 1.5 Üst & 2Y 1.5 Alt hatalı"
        assert goal_rep["halves_15_combos"]["İY 1.5 Alt & 2Y 1.5 Üst"]["count"] == 1, "Test 10 İY 1.5 Alt & 2Y 1.5 Üst hatalı"
        ht_ft = {x["Kombinasyon"]: x["Gerçekleşme Sayısı"] for x in compute_ht_ft_matrix(sample_df)}
        assert ht_ft["1/1"] == 1 and ht_ft["X/2"] == 1 and sum(ht_ft.values()) == 2, "Test 10 İY/MS matrisi hatalı"
        logs.append("✅ Test 10 (Bağımsız İY/2Y Gol, 4 Kombinasyon & 9 İY/MS Matrisi): BAŞARILI")

        # TEST 11: Gol Analizinde Eksik Sütun, NaN ve Tutarsız Skor Koruması
        missing_col_err = False
        try:
            compute_comprehensive_goal_analysis(pd.DataFrame([{"FTHG": 2, "FTAG": 1}]))
        except ValueError:
            missing_col_err = True
        assert missing_col_err, "Test 11 Eksik sütunda ValueError fırlatılmadı"

        dirty_goal_df = pd.DataFrame([
            {"FTHG": 2, "FTAG": 1, "HTHG": 1, "HTAG": 0},          # Geçerli
            {"FTHG": float("nan"), "FTAG": 1, "HTHG": 0, "HTAG": 0}, # NaN -> Elenecek
            {"FTHG": 1, "FTAG": 1, "HTHG": 2, "HTAG": 0},          # İY > MS -> Elenecek
        ])
        dirty_goal_rep = compute_comprehensive_goal_analysis(dirty_goal_df)
        assert dirty_goal_rep["sample_size"] == 1 and dirty_goal_rep["invalid_rows_skipped"] == 2, "Test 11 Bozuk gol satırları elenemedi"
        logs.append("✅ Test 11 (Gol Analizi Eksik Sütun & NaN/Tutarsız Veri Koruması): BAŞARILI")

        # TEST 12: Korner Analizi Doğrulaması ve Bozuk/Eksik Korner Koruması
        corner_rep = compute_corner_analysis(sample_df)
        assert corner_rep["available"] is True and corner_rep["sample_size"] == 2, "Test 12 Korner analizi hatalı"
        assert corner_rep["total_avg"] == 9.0 and corner_rep["home_avg"] == 4.5 and corner_rep["away_avg"] == 4.5
        assert corner_rep["ou_markets"][8.5]["over_cnt"] == 1 and corner_rep["ou_markets"][9.5]["over_cnt"] == 1

        dirty_corner_df = pd.DataFrame([
            {"HC": 6, "AC": 4},
            {"HC": None, "AC": 5},
            {"HC": -2, "AC": 3},
            {"HC": float("nan"), "AC": 2},
        ])
        dirty_c_rep = compute_corner_analysis(dirty_corner_df)
        assert dirty_c_rep["sample_size"] == 1 and dirty_c_rep["invalid_rows_skipped"] == 3, "Test 12 Bozuk korner satırları elenemedi"
        logs.append("✅ Test 12 (Korner Analizi & Eksik/Bozuk Korner Koruması): BAŞARILI")

        # TEST 13: Takım Performansı (Kartsız, Kornerli) ve H2H Doğrulaması
        t_perf = compute_team_performance(sample_df, "A", last_n=5, venue="İç Saha")
        assert t_perf["sample_size"] == 1 and t_perf["gf_avg"] == 2.0 and t_perf["corner_avg"] == 6.0
        assert "card_avg" not in t_perf, "Test 13 Takım performansında kart alanı kalmış"
        logs.append("✅ Test 13 (Kartsız Takım Performansı & Korner Ortalaması): BAŞARILI")

        # TEST 14: Oran Benzerliği Giriş Doğrulaması (Negatif/Sıfır/NaN Oran ve Negatif Tolerans Reddi)
        for bad_args in [
            (0.0, 3.2, 3.5, 5.0),
            (-1.5, 3.2, 3.5, 5.0),
            (float("nan"), 3.2, 3.5, 5.0),
            (float("inf"), 3.2, 3.5, 5.0),
            (2.0, 3.2, 3.5, -1.0),
            (2.0, 3.2, 3.5, float("nan")),
        ]:
            raised = False
            try:
                calculate_similarity_and_filter(sample_df, *bad_args)
            except ValueError:
                raised = True
            assert raised, f"Test 14 Geçersiz oran/tolerans reddedilmedi: {bad_args}"

        sim_df = calculate_similarity_and_filter(sample_df, 1.82, 3.45, 4.05, 5.0)
        assert len(sim_df) == 1 and sim_df.iloc[0]["Home"] == "A", "Test 14 Geçerli oran benzerliği hatalı"
        logs.append("✅ Test 14 (Oran & Tolerans Giriş Doğrulaması): BAŞARILI")

        # TEST 15: settle_prediction_record Katı Bool Doğrulaması (bool('False') Tuzağı Testi)
        init_sqlite_db(target_db=test_db)
        ref_now = datetime(2025, 4, 30, 12, 0, 0)
        p1_id = save_prediction_record("2025-05-01", "Türkiye Süper Lig", "GS", "FB", "MS (1X2)", "MS 1", 1.85, 60.0, target_db=test_db, reference_now=ref_now)
        p2_id = save_prediction_record("2025-05-02", "Türkiye Süper Lig", "BJK", "TS", "2.5 Üst/Alt", "2.5 Üst", 1.90, 40.0, target_db=test_db, reference_now=ref_now)

        # String "False" artık True yapmamalı, False olarak işlenmeli
        settle_prediction_record(p2_id, "False", target_db=test_db)
        conn = sqlite3.connect(test_db)
        st_p2 = conn.execute("SELECT status, actual_outcome FROM predictions WHERE id = ?", (p2_id,)).fetchone()
        conn.close()
        assert st_p2 == ("Kaybetti", 0), f"Test 15 String 'False' yanlış işlendi: {st_p2}"

        invalid_bool_caught = False
        try:
            settle_prediction_record(p1_id, "belirsiz_deger", target_db=test_db)
        except ValueError:
            invalid_bool_caught = True
        assert invalid_bool_caught, "Test 15 Geçersiz is_won stringi reddedilmedi"

        settle_prediction_record(p1_id, True, target_db=test_db)
        logs.append("✅ Test 15 (settle_prediction_record Katı Bool Doğrulaması): BAŞARILI")

        # TEST 16: İkili (Binary) Brier Score Doğrulaması ve Bozuk Olasılık/Sonuç Ayrıştırması
        perf = get_prediction_performance_report(target_db=test_db)
        assert perf["settled"] == 2 and perf["hit_rate"] == 50.0 and perf["brier_score"] == 0.16
        assert perf["brier_type"] == "İkili (Binary) Brier Score"

        # Veritabanına sınır dışı olasılık (150.0) enjekte edip Brier hesabından dışlandığını doğrula
        conn = sqlite3.connect(test_db)
        conn.execute(
            "INSERT INTO predictions (created_at, match_date, league, home, away, market, selection, odds, estimated_prob, status, actual_outcome) "
            "VALUES ('2025-04-30', '2025-05-03', 'Lig', 'X', 'Y', 'MS', '1', 2.0, 150.0, 'Kazandı', 1)"
        )
        conn.commit()
        conn.close()
        perf_after_corrupt = get_prediction_performance_report(target_db=test_db)
        assert perf_after_corrupt["settled"] == 2 and perf_after_corrupt["invalid_brier_rows"] == 1
        assert perf_after_corrupt["brier_score"] == 0.16, "Test 16 Bozuk satır Brier skorunu bozdu"
        logs.append("✅ Test 16 (İkili Brier Score & Geçersiz Kayıt İzolasyonu): BAŞARILI")

        # TEST 17: save_prediction_record Sayısal Doğrulama (NaN, Inf, <=1.0 Oran, >100 Olasılık, Bool)
        for bad_odds, bad_prob in [
            (1.0, 50.0),
            (0.85, 50.0),
            (float("nan"), 50.0),
            (float("inf"), 50.0),
            (1.80, -5.0),
            (1.80, 105.0),
            (1.80, float("nan")),
            (True, 50.0),
            (1.80, False),
        ]:
            err_caught = False
            try:
                save_prediction_record(
                    "2025-05-10", "Lig", "A", "B", "MS", "1", bad_odds, bad_prob, target_db=test_db, reference_now=ref_now
                )
            except ValueError:
                err_caught = True
            assert err_caught, f"Test 17 Hatalı sayısal değer reddedilmedi: odds={bad_odds}, prob={bad_prob}"
        logs.append("✅ Test 17 (save_prediction_record Sayısal Girdi Doğrulaması): BAŞARILI")

        # TEST 18: Veri Sızıntısı (Data Leakage) Koruması (Maç Sonrası Alan & Geçmiş Tarih Reddi)
        leak_field_blocked = False
        try:
            save_prediction_record(
                "2025-05-10", "Lig", "A", "B", "MS", "1", 1.85, 55.0,
                target_db=test_db, reference_now=ref_now, pre_match_payload={"FTR": "H", "FTHG": 2}
            )
        except ValueError:
            leak_field_blocked = True
        assert leak_field_blocked, "Test 18 Maç sonrası alan sızıntısı engellenemedi"

        past_match_blocked = False
        try:
            save_prediction_record(
                "2025-04-01", "Lig", "A", "B", "MS", "1", 1.85, 55.0,
                target_db=test_db, reference_now=ref_now
            )
        except ValueError:
            past_match_blocked = True
        assert past_match_blocked, "Test 18 Geçmiş tarihli maça sonradan tahmin kaydı engellenemedi"
        logs.append("✅ Test 18 (Veri Sızıntısı / Data Leakage Koruması): BAŞARILI")

        # TEST 19: Tekrar Sonuçlandırma Engeli ve Olmayan ID Hatası
        dup_settle_blocked = False
        try:
            settle_prediction_record(p1_id, False, target_db=test_db, allow_override=False)
        except ValueError:
            dup_settle_blocked = True
        assert dup_settle_blocked, "Test 19 Tekrar sonuçlandırma engellenemedi"

        missing_id_blocked = False
        try:
            settle_prediction_record(999999, True, target_db=test_db)
        except ValueError:
            missing_id_blocked = True
        assert missing_id_blocked, "Test 19 Olmayan tahmin ID'si için hata fırlatılmadı"
        logs.append("✅ Test 19 (Tekrar Sonuçlandırma & Olmayan ID Koruması): BAŞARILI")

        # TEST 20: Skor / Sonuç Tutarsızlığı ve İY > MS Gol Reddi
        assert validate_and_normalize_match(
            "T1", "2324", "2023-08-15", "GS", "FB", 1, 2, "H", 0, 0, "D", 1.8, 3.4, 4.2, "Bet365"
        ) is None, "Test 20 Skor-FTR tutarsızlığı reddedilmedi"
        assert validate_and_normalize_match(
            "T1", "2324", "2023-08-15", "GS", "FB", 1, 1, "D", 2, 0, "H", 1.8, 3.4, 4.2, "Bet365"
        ) is None, "Test 20 İY > MS gol tutarsızlığı reddedilmedi"
        logs.append("✅ Test 20 (Skor/Sonuç Tutarsızlığı & İY > MS Gol Koruması): BAŞARILI")

        # TEST 21: Boş DataFrame Çökme Koruması
        empty_df = pd.DataFrame()
        assert compute_comprehensive_goal_analysis(empty_df)["sample_size"] == 0
        assert len(compute_ht_ft_matrix(empty_df)) == 9
        assert compute_corner_analysis(empty_df)["available"] is False
        assert compute_team_performance(empty_df, "GS")["sample_size"] == 0
        assert compute_h2h_history(empty_df, "GS", "FB").empty
        logs.append("✅ Test 21 (Boş Veri Çerçevesi Çökme Koruması): BAŞARILI")

        # TEST 22: 18 Lig ve 6 Sezon Kapsam Doğrulaması
        assert len(LEAGUES) == 18, f"Test 22 Lig sayısı 18 olmalı, mevcut: {len(LEAGUES)}"
        assert len(SEASONS) == 6, f"Test 22 Sezon sayısı 6 olmalı, mevcut: {len(SEASONS)}"
        logs.append("✅ Test 22 (18 Lig & 6 Sezon Yapı Doğrulaması): BAŞARILI")

    return logs


if __name__ == "__main__":
    for line in run_all_automated_tests():
        print(line)
