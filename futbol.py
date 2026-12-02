import sqlite3
from datetime import datetime
import numpy as np
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="FREKANS X PRO [DEMO]",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
        .stApp {
            background-color: #0B1324;
            color: #E6EEF8;
        }
        [data-testid="stSidebar"] {
            background-color: #0F1B33;
            border-right: 1px solid #1E3256;
        }
        .stMarkdown, .stText, p, span, label, h1, h2, h3, h4 {
            color: #E6EEF8 !important;
        }
        div[data-testid="stMetric"] {
            background-color: #11203B;
            border: 1px solid #1E3A63;
            border-radius: 10px;
            padding: 12px 14px;
        }
        div[data-testid="stMetric"] label {
            color: #6CE5E8 !important;
        }
        div[data-testid="stMetric"] div[data-testid="stMetricValue"] {
            color: #F4F9FF !important;
        }
        .stButton > button {
            background-color: #133B5C;
            color: #7CF4F7;
            border: 1px solid #22B8CF;
            border-radius: 8px;
            font-weight: 600;
        }
        .stButton > button:hover {
            background-color: #1A5276;
            color: #FFFFFF;
            border-color: #66E3E8;
        }
        .demo-banner {
            background-color: #112240;
            border: 1px solid #22B8CF;
            border-left: 5px solid #22B8CF;
            border-radius: 8px;
            padding: 10px 14px;
            margin-bottom: 14px;
            color: #A5F3FC;
            font-size: 0.92rem;
        }
        .accent-box {
            background-color: #102342;
            border: 1px solid #1F4068;
            border-radius: 10px;
            padding: 14px;
            margin-bottom: 12px;
        }
    </style>
    """,
    unsafe_allow_html=True,
)

LEAGUES = [
    "Türkiye Süper Lig",
    "Premier League",
    "La Liga",
    "Serie A",
    "Ligue 1",
    "Bundesliga",
]

SEASONS = [
    "2016/17", "2017/18", "2018/19", "2019/20", "2020/21",
    "2021/22", "2022/23", "2023/24", "2024/25", "2025/26",
]

IYMS_CODES = ["1/1", "1/X", "1/2", "X/1", "X/X", "X/2", "2/1", "2/X", "2/2"]


@st.cache_resource
def init_demo_database() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE matches_demo (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_date TEXT,
            league TEXT,
            season TEXT,
            home_team TEXT,
            away_team TEXT,
            ht_home INTEGER,
            ht_away INTEGER,
            ft_home INTEGER,
            ft_away INTEGER,
            sh_home INTEGER,
            sh_away INTEGER,
            iyms_code TEXT,
            ft_result TEXT,
            odds_opening_1 REAL,
            odds_first_seen_1 REAL,
            odds_mid_1 REAL,
            odds_closing_1 REAL,
            odds_x REAL,
            odds_2 REAL,
            over_25 REAL,
            under_25 REAL,
            btts_yes REAL,
            btts_no REAL,
            data_tag TEXT
        )
        """
    )

    rng = np.random.default_rng(42)
    fixtures_by_league = {
        "Türkiye Süper Lig": [("Galatasaray", "Fenerbahçe"), ("Beşiktaş", "Trabzonspor"), ("Başakşehir", "Konyaspor")],
        "Premier League": [("Arsenal", "Chelsea"), ("Liverpool", "Manchester City"), ("Aston Villa", "Newcastle")],
        "La Liga": [("Real Madrid", "Barcelona"), ("Atletico Madrid", "Sevilla"), ("Real Sociedad", "Betis")],
        "Serie A": [("Inter", "Milan"), ("Juventus", "Napoli"), ("Atalanta", "Roma")],
        "Ligue 1": [("PSG", "Marseille"), ("Lyon", "Monaco"), ("Lille", "Nice")],
        "Bundesliga": [("Bayern Munich", "Leipzig"), ("Dortmund", "Leverkusen"), ("Stuttgart", "Frankfurt")],
    }

    rows = []
    for s_idx, season in enumerate(SEASONS):
        year_start = 2016 + s_idx
        for league in LEAGUES:
            pairs = fixtures_by_league[league]
            for m_num in range(12):
                home, away = pairs[m_num % len(pairs)]
                if m_num >= len(pairs):
                    home, away = away, home
                ht_h = int(rng.choice([0, 0, 1, 1, 2]))
                ht_a = int(rng.choice([0, 0, 1, 1, 2]))
                sh_h = int(rng.choice([0, 0, 1, 1, 2, 3]))
                sh_a = int(rng.choice([0, 0, 1, 1, 2]))
                ft_h = ht_h + sh_h
                ft_a = ht_a + sh_a

                ht_out = "1" if ht_h > ht_a else ("X" if ht_h == ht_a else "2")
                ft_out = "1" if ft_h > ft_a else ("X" if ft_h == ft_a else "2")
                iyms = f"{ht_out}/{ft_out}"

                base_1 = round(float(rng.uniform(1.45, 3.60)), 2)
                first_seen_1 = round(base_1 + float(rng.choice([-0.08, -0.04, 0.0, 0.05])), 2)
                mid_1 = round(first_seen_1 + float(rng.choice([-0.06, 0.0, 0.06])), 2)
                closing_1 = round(mid_1 + float(rng.choice([-0.07, -0.02, 0.03, 0.07])), 2)
                odds_x = round(float(rng.uniform(2.90, 4.40)), 2)
                odds_2 = round(float(max(1.50, rng.uniform(1.85, 6.20))), 2)
                over_25 = round(float(rng.uniform(1.55, 2.35)), 2)
                under_25 = round(float(rng.uniform(1.62, 2.50)), 2)
                btts_yes = round(float(rng.uniform(1.58, 2.25)), 2)
                btts_no = round(float(rng.uniform(1.65, 2.40)), 2)

                month = 8 + (m_num % 5) if m_num % 2 == 0 else 1 + (m_num % 4)
                day = 5 + ((m_num * 2 + s_idx) % 22)
                cal_year = year_start if month >= 8 else year_start + 1
                m_date = f"{cal_year:04d}-{month:02d}-{day:02d}"

                rows.append(
                    (
                        m_date,
                        league,
                        season,
                        f"{home} [DEMO]",
                        f"{away} [DEMO]",
                        ht_h,
                        ht_a,
                        ft_h,
                        ft_a,
                        sh_h,
                        sh_a,
                        iyms,
                        ft_out,
                        base_1,
                        first_seen_1,
                        mid_1,
                        closing_1,
                        odds_x,
                        odds_2,
                        over_25,
                        under_25,
                        btts_yes,
                        btts_no,
                        "DEMO",
                    )
                )

    cur.executemany(
        """
        INSERT INTO matches_demo (
            match_date, league, season, home_team, away_team,
            ht_home, ht_away, ft_home, ft_away, sh_home, sh_away,
            iyms_code, ft_result, odds_opening_1, odds_first_seen_1,
            odds_mid_1, odds_closing_1, odds_x, odds_2,
            over_25, under_25, btts_yes, btts_no, data_tag
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    return conn


@st.cache_data
def load_demo_df(_conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM matches_demo ORDER BY match_date DESC, id DESC", _conn)
    df["total_goals"] = df["ft_home"] + df["ft_away"]
    df["ht_goals"] = df["ht_home"] + df["ht_away"]
    df["sh_goals"] = df["sh_home"] + df["sh_away"]
    df["btts_real"] = ((df["ft_home"] > 0) & (df["ft_away"] > 0)).map({True: "EVET", False: "HAYIR"})
    return df


conn = init_demo_database()
df_all = load_demo_df(conn)

st.markdown(
    """
    <div class="demo-banner">
        <strong>FREKANS X PRO [DEMO]</strong> — Tüm maç, oran, istatistik ve kalite kayıtları görsel/analitik simülasyon amacıyla
        <strong>[DEMO]</strong> olarak üretilmiştir. Gerçek canlı veya doğrulanmış tarihsel veri bağlantısı aktif değildir.
    </div>
    """,
    unsafe_allow_html=True,
)

st.sidebar.title("FREKANS X PRO")
st.sidebar.caption("Koyu Lacivert & Turkuaz Analiz Terminali [DEMO]")

page = st.sidebar.radio(
    "Analiz Modülü",
    [
        "Maç Analizi",
        "Benzer Oranlar",
        "Gol Oranları",
        "İY/MS Analizi",
        "Geçmiş Veriler",
        "Veri Kalite Kontrolü",
    ],
)

st.sidebar.markdown("---")
st.sidebar.markdown("**Küresel Kapsam Filtresi [DEMO]**")
selected_league = st.sidebar.selectbox("Lig", ["Tüm Ligler"] + LEAGUES, index=0)
selected_season = st.sidebar.selectbox("Sezon", ["Tüm Sezonlar"] + SEASONS, index=0)

df_scope = df_all.copy()
if selected_league != "Tüm Ligler":
    df_scope = df_scope[df_scope["league"] == selected_league]
if selected_season != "Tüm Sezonlar":
    df_scope = df_scope[df_scope["season"] == selected_season]

st.title(f"FREKANS X PRO — {page} [DEMO]")

if page == "Maç Analizi":
    if df_scope.empty:
        st.warning("VERİ YOK [DEMO]: Seçilen lig ve sezon için kayıt bulunamadı.")
    else:
        match_options = {
            f"{r['match_date']} | {r['league']} | {r['home_team']} vs {r['away_team']} ({r['season']})": int(r["id"])
            for _, r in df_scope.head(40).iterrows()
        }
        chosen_label = st.selectbox("Örnek Maç Seçin [DEMO]", list(match_options.keys()))
        m_row = df_scope[df_scope["id"] == match_options[chosen_label]].iloc[0]

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Açılış Oranı (1) [DEMO]", f"{m_row['odds_opening_1']:.2f}")
        c2.metric("İlk Görülen Oran (1) [DEMO]", f"{m_row['odds_first_seen_1']:.2f}")
        c3.metric("Ara Oran (1) [DEMO]", f"{m_row['odds_mid_1']:.2f}")
        c4.metric("Kapanış Oranı (1) [DEMO]", f"{m_row['odds_closing_1']:.2f}")

        st.markdown("### Oran Aşama Karşılaştırması [DEMO]")
        stage_df = pd.DataFrame(
            {
                "Aşama": ["Açılış", "İlk Görülen", "Ara", "Kapanış"],
                "Oran (1) [DEMO]": [
                    m_row["odds_opening_1"],
                    m_row["odds_first_seen_1"],
                    m_row["odds_mid_1"],
                    m_row["odds_closing_1"],
                ],
            }
        ).set_index("Aşama")
        st.line_chart(stage_df)

        st.markdown("### Seçili Maç Özeti [DEMO]")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Tarih": m_row["match_date"],
                        "Lig": m_row["league"],
                        "Sezon": m_row["season"],
                        "Ev Sahibi": m_row["home_team"],
                        "Deplasman": m_row["away_team"],
                        "İY Skor [DEMO]": f"{m_row['ht_home']}-{m_row['ht_away']}",
                        "2Y Gol [DEMO]": f"{m_row['sh_home']}-{m_row['sh_away']}",
                        "MS Skor [DEMO]": f"{m_row['ft_home']}-{m_row['ft_away']}",
                        "İY/MS": m_row["iyms_code"],
                        "Etiket": "DEMO",
                    }
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )

elif page == "Benzer Oranlar":
    st.markdown("Seçilen referans orana yakın geçmiş **[DEMO]** eşleşmeleri inceleyin.")
    col_a, col_b, col_c = st.columns(3)
    target_odds = col_a.number_input("Referans Oran (1) [DEMO]", min_value=1.10, max_value=10.00, value=1.85, step=0.05)
    tolerance = col_b.slider("Oran Toleransı (±)", min_value=0.05, max_value=0.80, value=0.20, step=0.05)
    sample_limit = col_c.selectbox("Örneklem Penceresi", [20, 50, 100, 500], index=1)

    sim_df = df_scope[
        (df_scope["odds_closing_1"] >= target_odds - tolerance)
        & (df_scope["odds_closing_1"] <= target_odds + tolerance)
    ].head(sample_limit)

    if sim_df.empty:
        st.warning("VERİ YOK [DEMO]: Seçilen oran aralığında eşleşen maç bulunamadı.")
    else:
        n_sim = len(sim_df)
        w1 = int((sim_df["ft_result"] == "1").sum())
        wx = int((sim_df["ft_result"] == "X").sum())
        w2 = int((sim_df["ft_result"] == "2").sum())

        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Eşleşen Maç [DEMO]", f"{n_sim}")
        k2.metric("MS 1 Gerçekleşme [DEMO]", f"{w1} ({w1 / n_sim * 100:.1f}%)")
        k3.metric("MS X Gerçekleşme [DEMO]", f"{wx} ({wx / n_sim * 100:.1f}%)")
        k4.metric("MS 2 Gerçekleşme [DEMO]", f"{w2} ({w2 / n_sim * 100:.1f}%)")

        st.markdown("### Benzer Maçlar Listesi [DEMO]")
        st.dataframe(
            sim_df[
                [
                    "match_date",
                    "league",
                    "season",
                    "home_team",
                    "away_team",
                    "odds_opening_1",
                    "odds_first_seen_1",
                    "odds_closing_1",
                    "ht_home",
                    "ht_away",
                    "sh_home",
                    "sh_away",
                    "ft_home",
                    "ft_away",
                    "iyms_code",
                    "data_tag",
                ]
            ].rename(
                columns={
                    "match_date": "Tarih",
                    "league": "Lig",
                    "season": "Sezon",
                    "home_team": "Ev Sahibi",
                    "away_team": "Deplasman",
                    "odds_opening_1": "Açılış (1)",
                    "odds_first_seen_1": "İlk Görülen (1)",
                    "odds_closing_1": "Kapanış (1)",
                    "ht_home": "İY Ev",
                    "ht_away": "İY Dep",
                    "sh_home": "2Y Ev Gol",
                    "sh_away": "2Y Dep Gol",
                    "ft_home": "MS Ev",
                    "ft_away": "MS Dep",
                    "iyms_code": "İY/MS",
                    "data_tag": "Durum",
                }
            ),
            use_container_width=True,
            hide_index=True,
        )

elif page == "Gol Oranları":
    if df_scope.empty:
        st.warning("VERİ YOK [DEMO]: Seçilen kapsamda gol oranı verisi bulunamadı.")
    else:
        n_g = len(df_scope)
        o05 = (df_scope["total_goals"] > 0).mean() * 100
        o15 = (df_scope["total_goals"] > 1).mean() * 100
        o25 = (df_scope["total_goals"] > 2).mean() * 100
        o35 = (df_scope["total_goals"] > 3).mean() * 100
        btts_pct = (df_scope["btts_real"] == "EVET").mean() * 100

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("0.5 Üst [DEMO]", f"{o05:.1f}%")
        c2.metric("1.5 Üst [DEMO]", f"{o15:.1f}%")
        c3.metric("2.5 Üst [DEMO]", f"{o25:.1f}%")
        c4.metric("3.5 Üst [DEMO]", f"{o35:.1f}%")
        c5.metric("KG Var [DEMO]", f"{btts_pct:.1f}%")

        st.markdown("### Ortalama Gol Piyasası Oranları [DEMO]")
        gol_summary = pd.DataFrame(
            {
                "Piyasa [DEMO]": [
                    "2.5 Üst",
                    "2.5 Alt",
                    "KG Var",
                    "KG Yok",
                ],
                "Ortalama Oran [DEMO]": [
                    round(float(df_scope["over_25"].mean()), 2),
                    round(float(df_scope["under_25"].mean()), 2),
                    round(float(df_scope["btts_yes"].mean()), 2),
                    round(float(df_scope["btts_no"].mean()), 2),
                ],
                "Örneklem Maç": [n_g] * 4,
            }
        )
        st.dataframe(gol_summary, use_container_width=True, hide_index=True)

        st.markdown("### Toplam Gol Dağılımı [DEMO]")
        goal_counts = df_scope["total_goals"].value_counts().sort_index()
        st.bar_chart(goal_counts)

elif page == "İY/MS Analizi":
    if df_scope.empty:
        st.warning("VERİ YOK [DEMO]: Seçilen kapsamda İY/MS verisi bulunamadı.")
    else:
        total_m = len(df_scope)
        iyms_records = []
        for code in IYMS_CODES:
            cnt = int((df_scope["iyms_code"] == code).sum())
            pct = round((cnt / total_m) * 100, 1) if total_m > 0 else 0.0
            iyms_records.append(
                {
                    "İY/MS": code,
                    "Gerçekleşme [DEMO]": cnt,
                    "Oran (%) [DEMO]": pct,
                    "Örneklem": total_m,
                    "Durum": "DEMO",
                }
            )
        iyms_df = pd.DataFrame(iyms_records)
        st.dataframe(iyms_df, use_container_width=True, hide_index=True)
        st.bar_chart(iyms_df.set_index("İY/MS")["Oran (%) [DEMO]"])

elif page == "Geçmiş Veriler":
    col_f1, col_f2 = st.columns(2)
    team_filter = col_f1.text_input("Takım Ara [DEMO]", value="")
    iyms_filter = col_f2.selectbox("İY/MS Filtresi", ["Tümü"] + IYMS_CODES, index=0)

    hist_df = df_scope.copy()
    if team_filter.strip():
        q = team_filter.strip().lower()
        hist_df = hist_df[
            hist_df["home_team"].str.lower().str.contains(q)
            | hist_df["away_team"].str.lower().str.contains(q)
        ]
    if iyms_filter != "Tümü":
        hist_df = hist_df[hist_df["iyms_code"] == iyms_filter]

    st.caption(f"Gösterilen kayıt sayısı: {len(hist_df)} [DEMO]")
    if hist_df.empty:
        st.warning("VERİ YOK [DEMO]: Filtre kriterlerine uygun geçmiş kayıt bulunamadı.")
    else:
        st.dataframe(
            hist_df[
                [
                    "match_date",
                    "league",
                    "season",
                    "home_team",
                    "away_team",
                    "ht_home",
                    "ht_away",
                    "sh_home",
                    "sh_away",
                    "ft_home",
                    "ft_away",
                    "iyms_code",
                    "odds_opening_1",
                    "odds_first_seen_1",
                    "odds_closing_1",
                    "data_tag",
                ]
            ].rename(
                columns={
                    "match_date": "Tarih",
                    "league": "Lig",
                    "season": "Sezon",
                    "home_team": "Ev Sahibi",
                    "away_team": "Deplasman",
                    "ht_home": "İY Ev",
                    "ht_away": "İY Dep",
                    "sh_home": "2Y Ev",
                    "sh_away": "2Y Dep",
                    "ft_home": "MS Ev",
                    "ft_away": "MS Dep",
                    "iyms_code": "İY/MS",
                    "odds_opening_1": "Açılış (1)",
                    "odds_first_seen_1": "İlk Görülen (1)",
                    "odds_closing_1": "Kapanış (1)",
                    "data_tag": "Etiket",
                }
            ),
            use_container_width=True,
            hide_index=True,
        )

elif page == "Veri Kalite Kontrolü":
    st.markdown("6 lig ve 10 sezon (2016/17–2025/26) için **[DEMO]** veri doluluk ve doğrulama durumu:")
    qual_rows = []
    for lg in LEAGUES:
        sub = df_all[df_all["league"] == lg]
        seasons_present = sub["season"].nunique()
        missing_opening = int(sub["odds_opening_1"].isna().sum())
        qual_rows.append(
            {
                "Lig": lg,
                "Sezon Kapsamı": f"{seasons_present}/{len(SEASONS)} Sezon [DEMO]",
                "Kayıt Adedi [DEMO]": len(sub),
                "Eksik Açılış Oranı": f"{missing_opening} (BELİRSİZ / DEMO)",
                "2. Yarı Gol Ayrımı": "Aktif [DEMO]",
                "Gerçek Veri Durumu": "VERİ YOK (DEMO)",
            }
        )
    st.dataframe(pd.DataFrame(qual_rows), use_container_width=True, hide_index=True)

st.markdown("---")
st.caption(f"FREKANS X PRO [DEMO] · Son oturum kontrolü: {datetime.now().strftime('%Y-%m-%d %H:%M')} · Tüm örnek veriler DEMO niteliğindedir.")
