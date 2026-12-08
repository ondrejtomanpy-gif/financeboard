# -*- coding: utf-8 -*-
"""
FinanceBoard – Streamlit aplikace (jeden soubor app.py)
=========================================================
Osobní finance pro dva: Ondřej + manželka, společný rozpočet,
osobní kapesné pro každého, obálky a sledování splácení domu.
Věrně odpovídá schválené verzi FinanceBoardu z Muse.

Spuštění:
    pip install streamlit pandas
    streamlit run app.py

Data se ukládají do SQLite souboru financeboard.db vedle app.py.
Částky jsou v Kč (REAL). Formát Kč je český, s mezerou jako
oddělovačem tisíců.

RUČNÍ REŽIM – žádné automatické strhávání:
    Aplikace sama NIC negeneruje, nestrhává ani nezapisuje.
    Šablony v záložce Platby jsou jen podkladem pro ruční zápis –
    skutečné příjmy a výdaje zadáváte ručně, kdykoliv, v záložce
    Pohyby (nebo CSV importem). Všechna hlavní čísla se počítají
    jen ze skutečně zadaných pohybů. Bezpečně utratitelné je čistý
    součet zadaných pohybů obálky Domácnost za zvolený měsíc;
    prázdný měsíc ukazuje 0 Kč.
"""
import hashlib
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

try:
    import altair as alt
    HAS_ALTAIR = True
except Exception:
    HAS_ALTAIR = False

DB_PATH = Path(__file__).with_name("financeboard.db")

OSOBY = ["Ondřej", "Manželka", "Společné"]

# 4 obálky: název -> barva, cíl, měsíční limit
ENVELOPY = {
    "Domácnost": {"barva": "#166534", "cil": None, "limit": None},
    "Rezerva": {"barva": "#2563eb", "cil": 50000, "limit": None},
    "Byznys": {"barva": "#d97706", "cil": 100000, "limit": None},
    "AI nástroje": {"barva": "#7c3aed", "cil": None, "limit": 1400},
}
OBALKY = list(ENVELOPY.keys())
BARVY_GRAFU = ["#166534", "#2563eb", "#d97706", "#7c3aed", "#b45309"]

KATEGORIE = [
    "Mzda", "Podnikání", "Potraviny", "Bydlení", "Energie",
    "Splátka domu", "Doprava a auto", "Zdraví", "Oblečení",
    "Domácnost", "Restaurace", "Zábava", "Sport", "Vzdělávání",
    "Technika a IT", "AI nástroje", "Předplatné", "Investice – ETF",
    "Pojištění", "Cigarety a drobnosti", "Daně a poplatky", "Ostatní",
]
OBALKY_ODLOZENE = ("Rezerva", "Byznys")

MESICE_CZ = ["leden", "únor", "březen", "duben", "květen", "červen",
             "červenec", "srpen", "září", "říjen", "listopad", "prosinec"]

# 12 výchozích šablon výdajů: (název, částka, kategorie, obálka, osoba)
# Společné celkem 25 950 Kč, Ondřej navíc 3 600 Kč, manželka navíc
# 2 000 Kč, celkem pevné náklady 31 550 Kč měsíčně.
VYCHOZI_SABLONY_VYDAJU = [
    ("Splátka domu – bratrovi (bezúročná)", 15000, "Splátka domu",
     "Domácnost", "Společné"),
    ("Energie a náklady domu", 5000, "Energie", "Domácnost", "Společné"),
    ("Internet", 350, "Předplatné", "Domácnost", "Společné"),
    ("Netflix", 300, "Předplatné", "Domácnost", "Společné"),
    ("Oneplay", 300, "Předplatné", "Domácnost", "Společné"),
    ("Spoření – Effekta", 5000, "Investice – ETF", "Rezerva", "Společné"),
    ("Pojištění – Ondřej", 1800, "Pojištění", "Domácnost", "Ondřej"),
    ("SIM karta – Ondřej", 500, "Předplatné", "Domácnost", "Ondřej"),
    ("AI nástroje – hlavní model", 650, "AI nástroje", "AI nástroje",
     "Ondřej"),
    ("AI nástroje – druhý model (dle projektu)", 650, "AI nástroje",
     "AI nástroje", "Ondřej"),
    ("Pojištění – manželka", 1500, "Pojištění", "Domácnost", "Manželka"),
    ("SIM karta – manželka", 500, "Předplatné", "Domácnost", "Manželka"),
]

VYCHOZI_CIL = ("Oblečení O - nutně", 10000, 0, None)


# ---------------------------------------------------------------- DB
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _tabulka_existuje(c, nazev):
    r = c.execute("SELECT COUNT(*) FROM sqlite_master"
                  " WHERE type='table' AND name=?", (nazev,)).fetchone()
    return r[0] > 0


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS nastaveni (
            klic TEXT PRIMARY KEY, hodnota TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS pohyby (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            datum TEXT NOT NULL, typ TEXT NOT NULL,
            kategorie TEXT NOT NULL, obalka TEXT NOT NULL,
            osoba TEXT NOT NULL, castka REAL NOT NULL,
            poznamka TEXT DEFAULT '', zdroj TEXT DEFAULT 'ručně',
            hash TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS sablony_prijmu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nazev TEXT NOT NULL, osoba TEXT NOT NULL,
            kategorie TEXT NOT NULL, obvykla_castka REAL NOT NULL,
            aktivni INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS sablony_vydaju (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nazev TEXT NOT NULL, obvykla_castka REAL NOT NULL,
            kategorie TEXT NOT NULL, obalka TEXT NOT NULL,
            osoba TEXT NOT NULL, aktivni INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS uzavrene_mesice (
            rok INTEGER NOT NULL, mesic INTEGER NOT NULL,
            uzavreno_kdy TEXT NOT NULL,
            PRIMARY KEY (rok, mesic));
        CREATE TABLE IF NOT EXISTS cile (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nazev TEXT NOT NULL, cilova_castka REAL NOT NULL,
            nasporeno REAL NOT NULL DEFAULT 0,
            termin TEXT, aktivni INTEGER NOT NULL DEFAULT 1);
        """)
        vychozi = {
            "prijem_ondrej": "30500",
            "prijem_manzelka": "28500",
            "stravenky_ondrej": "4500",
            "stravenky_manzelka": "4000",
            "dum_celkem": "3700000",
            "dum_splatka": "15000",
            "dum_zaplaceno_splatek": "0",
            "dum_start": "2027-01-01",
            "dum_hodnota": "9000000",
        }
        for k, v in vychozi.items():
            c.execute("INSERT OR IGNORE INTO nastaveni VALUES (?,?)", (k, v))
        _migruj_stara_data(c)
        _nasad_sablony_a_cile(c)


def _migruj_stara_data(c):
    """Převede data z předchozích verzí do aktuálního modelu.
    Běží při každém startu, ale všechny kroky jsou idempotentní,
    takže opakované spuštění nic neduplikuje ani nepřepíše.
    Staré tabulky se nemažou a evidence pohybů zůstává."""
    # staré pravidelné platby -> šablony výdajů
    if _tabulka_existuje(c, "pravidelne"):
        if c.execute("SELECT COUNT(*) FROM sablony_vydaju").fetchone()[0] == 0:
            c.execute(
                "INSERT INTO sablony_vydaju"
                " (nazev, obvykla_castka, kategorie, obalka, osoba, aktivni)"
                " SELECT nazev, castka, kategorie, obalka, osoba, aktivni"
                " FROM pravidelne")
    # příjmy ze starého nastavení -> šablony příjmů (jen chybějící názvy)
    stare = dict(c.execute("SELECT klic, hodnota FROM nastaveni"
                           " WHERE klic IN ('prijem_ondrej','prijem_manzelka',"
                           " 'stravenky_ondrej','stravenky_manzelka')").fetchall())
    if stare and c.execute(
            "SELECT COUNT(*) FROM sablony_prijmu").fetchone()[0] == 0:
        prevod = [("Mzda – Ondřej", "Ondřej", "Výplata", "prijem_ondrej"),
                  ("Mzda – manželka", "Manželka", "Výplata", "prijem_manzelka"),
                  ("Stravenky – Ondřej", "Ondřej", "Stravenky",
                   "stravenky_ondrej"),
                  ("Stravenky – manželka", "Manželka", "Stravenky",
                   "stravenky_manzelka")]
        for nazev, osoba, kat, klic in prevod:
            if klic in stare:
                try:
                    castka = float(stare[klic])
                except (TypeError, ValueError):
                    continue
                c.execute("INSERT INTO sablony_prijmu"
                          " (nazev, osoba, kategorie, obvykla_castka)"
                          " VALUES (?,?,?,?)", (nazev, osoba, kat, castka))
    # staré obálky v pohybech -> 4 aktuální obálky
    c.execute("UPDATE pohyby SET obalka='Domácnost' WHERE obalka IN"
              " ('Osobní – Ondřej', 'Osobní – manželka', 'Ostatní')")
    c.execute("UPDATE pohyby SET obalka='Rezerva' WHERE obalka='Investice'")
    # staré kategorie v pohybech -> aktuální seznam (jen přesné shody)
    for stara, nova in [("Výplata", "Mzda"), ("Jídlo", "Potraviny"),
                        ("Investice – ETF (XTB)", "Investice – ETF"),
                        ("Ostatní příjem", "Ostatní"),
                        ("Ostatní výdaj", "Ostatní")]:
        c.execute("UPDATE pohyby SET kategorie=? WHERE kategorie=?",
                  (nova, stara))
    # staré obálky a kategorie v šablonách výdajů
    c.execute("UPDATE sablony_vydaju SET obalka='Domácnost'"
              " WHERE obalka IN ('Osobní – Ondřej', 'Osobní – manželka',"
              " 'Ostatní')")
    c.execute("UPDATE sablony_vydaju SET obalka='Rezerva'"
              " WHERE obalka='Investice'")
    for stara, nova in [("Investice – ETF (XTB)", "Investice – ETF")]:
        c.execute("UPDATE sablony_vydaju SET kategorie=? WHERE kategorie=?",
                  (nova, stara))
    # přejmenování výchozích šablon na aktuální názvy (jen přesné shody)
    for stary, novy in [
            ("Splátka domu – bratr manželky (bezúročně)",
             "Splátka domu – bratrovi (bezúročná)"),
            ("Energie – zálohy (dům)", "Energie a náklady domu"),
            ("Spoření – cenné papíry", "Spoření – Effekta"),
            ("AI nástroje – stálý model", "AI nástroje – hlavní model"),
            ("AI nástroje – rotující model dle projektu",
             "AI nástroje – druhý model (dle projektu)")]:
        c.execute("UPDATE sablony_vydaju SET nazev=? WHERE nazev=?",
                  (novy, stary))


def _nasad_sablony_a_cile(c):
    """Výchozí šablony výdajů a cíl pro prázdnou databázi."""
    if c.execute("SELECT COUNT(*) FROM sablony_vydaju").fetchone()[0] == 0:
        c.executemany(
            "INSERT INTO sablony_vydaju (nazev, obvykla_castka, kategorie,"
            " obalka, osoba) VALUES (?,?,?,?,?)", VYCHOZI_SABLONY_VYDAJU)
    if c.execute("SELECT COUNT(*) FROM cile").fetchone()[0] == 0:
        c.execute("INSERT INTO cile (nazev, cilova_castka, nasporeno,"
                  " termin) VALUES (?,?,?,?)", VYCHOZI_CIL)


def get(klic, typ=float):
    with db() as c:
        r = c.execute("SELECT hodnota FROM nastaveni WHERE klic=?",
                      (klic,)).fetchone()
    if r is None:
        return typ(0) if typ in (float, int) else ""
    try:
        return typ(r[0])
    except (TypeError, ValueError):
        return r[0]


def set_(klic, hodnota):
    with db() as c:
        c.execute("INSERT INTO nastaveni VALUES (?,?)"
                  " ON CONFLICT(klic) DO UPDATE SET hodnota=excluded.hodnota",
                  (klic, str(hodnota)))


def nacti_pohyby():
    with db() as c:
        df = pd.read_sql_query(
            "SELECT * FROM pohyby ORDER BY datum DESC, id DESC", c)
    if not df.empty:
        df["datum"] = pd.to_datetime(df["datum"]).dt.date
    return df


def _hash_pohybu(datum, typ, castka, poznamka, osoba, zdroj):
    return hashlib.sha256(
        f"{datum}|{typ}|{castka}|{poznamka}|{osoba}|{zdroj}".encode()
    ).hexdigest()


def pridej_pohyb(datum, typ, kategorie, obalka, osoba, castka,
                 poznamka="", zdroj="ručně"):
    h = _hash_pohybu(datum, typ, castka, poznamka, osoba, zdroj)
    with db() as c:
        cur = c.execute("INSERT OR IGNORE INTO pohyby"
                        " (datum,typ,kategorie,obalka,osoba,castka,poznamka,"
                        " zdroj,hash) VALUES (?,?,?,?,?,?,?,?,?)",
                        (str(datum), typ, kategorie, obalka, osoba,
                         float(castka), poznamka, zdroj, h))
        return cur.rowcount


def uprav_pohyb(pid, datum, typ, kategorie, obalka, osoba, castka,
                poznamka=""):
    h = _hash_pohybu(datum, typ, castka, poznamka, osoba, "ručně")
    with db() as c:
        c.execute("UPDATE pohyby SET datum=?, typ=?, kategorie=?,"
                  " obalka=?, osoba=?, castka=?, poznamka=?, hash=?"
                  " WHERE id=?",
                  (str(datum), typ, kategorie, obalka, osoba,
                   float(castka), poznamka, h, int(pid)))


def smaz_pohyb(pid):
    with db() as c:
        c.execute("DELETE FROM pohyby WHERE id=?", (int(pid),))


def pohyb_existuje(datum, castka, poznamka):
    with db() as c:
        r = c.execute("SELECT COUNT(*) FROM pohyby WHERE datum=?"
                      " AND castka=? AND poznamka=?",
                      (str(datum), float(castka), poznamka)).fetchone()
    return r[0] > 0


def nacti_sablony_vydaju(jen_aktivni=True):
    dotaz = "SELECT * FROM sablony_vydaju"
    if jen_aktivni:
        dotaz += " WHERE aktivni=1"
    dotaz += " ORDER BY osoba, nazev"
    with db() as c:
        return pd.read_sql_query(dotaz, c)


def nacti_cile(jen_aktivni=True):
    dotaz = "SELECT * FROM cile"
    if jen_aktivni:
        dotaz += " WHERE aktivni=1"
    dotaz += " ORDER BY id"
    with db() as c:
        return pd.read_sql_query(dotaz, c)


def kc(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "0 Kč"
    return f"{v:,.0f} Kč".replace(",", " ")


def mesic_nazev(rok, mesic):
    return f"{MESICE_CZ[int(mesic) - 1]} {rok}"


# ---------------------------------------------------------------- výpočty
def _mesicni(df, rok, mesic):
    if df.empty:
        return df
    d = pd.to_datetime(df["datum"])
    return df[(d.dt.year == int(rok)) & (d.dt.month == int(mesic))]


def mesicni_soucty(df, rok, mesic):
    """Součty POUZE ze skutečně zadaných pohybů daného měsíce.
    Bezpečně utratitelné = čistý součet pohybů obálky Domácnost
    (příjmy minus výdaje). Odloženo = výdaje do obálek Rezerva
    a Byznys (AI se nepočítá). Šablony se nikdy neodečítají
    ani nezapisují samy."""
    m = _mesicni(df, rok, mesic)
    if m.empty:
        return {"prijmy": 0.0, "vydaje": 0.0, "bezpecne": 0.0,
                "odlozeno": 0.0, "mira": None, "po_kategoriich": {}}
    prijmy = float(m.loc[m["typ"] == "Příjem", "castka"].sum())
    vydaje = float(m.loc[m["typ"] == "Výdaj", "castka"].sum())
    dom = m[m["obalka"] == "Domácnost"]
    bezpecne = (float(dom.loc[dom["typ"] == "Příjem", "castka"].sum())
                - float(dom.loc[dom["typ"] == "Výdaj", "castka"].sum()))
    odlozeno = float(m.loc[(m["typ"] == "Výdaj")
                           & (m["obalka"].isin(OBALKY_ODLOZENE)),
                           "castka"].sum())
    mira = (odlozeno / prijmy * 100) if prijmy else None
    po_kat = (m.loc[m["typ"] == "Výdaj"]
              .groupby("kategorie")["castka"].sum().to_dict())
    return {"prijmy": prijmy, "vydaje": vydaje, "bezpecne": bezpecne,
            "odlozeno": odlozeno, "mira": mira,
            "po_kategoriich": {k: float(v) for k, v in po_kat.items()}}


def obalka_zustatek(df, obalka):
    """Zůstatek obálky = součet všech jejích pohybů (příjmy minus
    výdaje), za celou dobu."""
    if df.empty:
        return 0.0
    o = df[df["obalka"] == obalka]
    return (float(o.loc[o["typ"] == "Příjem", "castka"].sum())
            - float(o.loc[o["typ"] == "Výdaj", "castka"].sum()))


def sest_mesicu(df, rok, mesic):
    """Seznam 6 měsíců končících zvoleným měsícem, každý se součty
    příjmů, výdajů, odloženého a rozdílu."""
    vysledek = []
    y, m = int(rok), int(mesic)
    for _ in range(6):
        s = mesicni_soucty(df, y, m)
        vysledek.append({"rok": y, "mesic": m,
                         "nazev": f"{MESICE_CZ[m - 1][:3]} {y}",
                         "prijmy": s["prijmy"], "vydaje": s["vydaje"],
                         "odlozeno": s["odlozeno"],
                         "rozdil": s["prijmy"] - s["vydaje"],
                         "mira": s["mira"]})
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    vysledek.reverse()
    return vysledek


def dum_info(zaplaceno_splatek=None):
    celkem = get("dum_celkem")
    splatka = get("dum_splatka")
    hodnota = get("dum_hodnota")
    start = datetime.strptime(get("dum_start", str), "%Y-%m-%d").date()
    if zaplaceno_splatek is None:
        zaplaceno_splatek = int(get("dum_zaplaceno_splatek", int))
    zaplaceno = min(zaplaceno_splatek * splatka, celkem)
    zbyva = celkem - zaplaceno
    zbyva_splatek = 0 if splatka == 0 else -(-int(zbyva) // int(splatka))
    celkem_splatek = -(-int(celkem) // int(splatka)) if splatka else 0
    idx = (start.year * 12 + start.month - 1) + max(celkem_splatek - 1, 0)
    doplaceni = date(idx // 12, idx % 12 + 1, 1)
    return {"celkem": celkem, "splatka": splatka, "hodnota": hodnota,
            "zaplaceno": zaplaceno, "zbyva": zbyva,
            "zbyva_splatek": zbyva_splatek,
            "celkem_splatek": celkem_splatek, "doplaceni": doplaceni,
            "procento": (zaplaceno / celkem * 100) if celkem else 0,
            "vlastni_podil": hodnota - celkem,
            "zaplaceno_splatek": zaplaceno_splatek}



# ---------------------------------------------------------------- UI
st.set_page_config(page_title="FinanceBoard", page_icon="💰", layout="wide")
init_db()

st.markdown("""
<style>
.stApp { background-color: #fbfcfb; }
.karta { background: #ffffff; border: 1px solid #dde7dd; border-radius: 12px;
         padding: 16px; margin-bottom: 12px; }
.hero { background: #166534; color: #ffffff; border-radius: 12px;
        padding: 20px 22px; margin-bottom: 12px; }
.hero .cislo { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
               font-size: 2.2rem; font-weight: 700; line-height: 1.1; }
.mon { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.muted { color: #5b6b5b; }
</style>
""", unsafe_allow_html=True)

st.title("💰 FinanceBoard – finance pod kontrolou pro dva")
st.caption("Ruční režim: nic se samo nestrhává ani nezapisuje. "
           "Příjmy a výdaje zadáváte ručně v záložce Pohyby, šablony "
           "v záložce Platby jsou jen podkladem pro ruční zápis.")

dnes = date.today()
if "rok" not in st.session_state:
    st.session_state["rok"] = dnes.year
    st.session_state["mesic"] = dnes.month


def _moznosti_mesicu():
    moznosti = []
    y, m = 2026, 1
    while (y, m) <= (dnes.year, dnes.month):
        moznosti.append((y, m))
        m += 1
        if m == 13:
            m, y = 1, y + 1
    return moznosti


def _mesic_index():
    moznosti = _moznosti_mesicu()
    try:
        return moznosti.index((st.session_state["rok"],
                               st.session_state["mesic"]))
    except ValueError:
        return len(moznosti) - 1


def _sync_mesic(klic):
    val = st.session_state.get(klic)
    if val:
        st.session_state["rok"], st.session_state["mesic"] = val


def prepinac_mesice(klic):
    moznosti = _moznosti_mesicu()
    c1, c2, c3 = st.columns([1, 3, 1])
    dalsi_zakazano = ((st.session_state["rok"], st.session_state["mesic"])
                      >= (dnes.year, dnes.month))
    if c1.button("◀ Předchozí", key=f"prev_{klic}"):
        y, m = st.session_state["rok"], st.session_state["mesic"]
        m -= 1
        if m == 0:
            m, y = 12, y - 1
        if (y, m) >= (2026, 1):
            st.session_state["rok"], st.session_state["mesic"] = y, m
            st.rerun()
    c2.selectbox("Měsíc", moznosti, index=_mesic_index(),
                 format_func=lambda v: mesic_nazev(v[0], v[1]),
                 key=f"vyber_{klic}", on_change=_sync_mesic,
                 args=(f"vyber_{klic}",), label_visibility="collapsed")
    if c3.button("Další ▶", key=f"next_{klic}", disabled=dalsi_zakazano):
        y, m = st.session_state["rok"], st.session_state["mesic"]
        m += 1
        if m == 13:
            m, y = 1, y + 1
        if (y, m) <= (dnes.year, dnes.month):
            st.session_state["rok"], st.session_state["mesic"] = y, m
            st.rerun()


rok = st.session_state["rok"]
mesic = st.session_state["mesic"]
prepinac_mesice("hlavni")

# Trvale viditelné tlačítko Přidat pohyb (místo plovoucího tlačítka)
if st.button("＋ Přidat pohyb", type="primary", width="stretch"):
    st.session_state["show_add"] = not st.session_state.get("show_add",
                                                            False)
    st.session_state.pop("edit_id", None)

df = nacti_pohyby()
s = mesicni_soucty(df, rok, mesic)


def karta_metric(nazev, hodnota, podtext=""):
    st.markdown(
        f'<div class="karta"><div class="muted">{nazev}</div>'
        f'<div class="mon" style="font-size:1.4rem;font-weight:700;">'
        f'{hodnota}</div>'
        f'<div class="muted">{podtext}</div></div>',
        unsafe_allow_html=True)


def formular_pohybu(prefix, edit_id=None):
    """Formulář Přidat pohyb / Upravit pohyb. Při editaci je
    k dispozici i Smazat pohyb."""
    radek = None
    if edit_id is not None:
        with db() as c:
            r = c.execute("SELECT * FROM pohyby WHERE id=?",
                          (int(edit_id),)).fetchone()
        if r is not None:
            radek = dict(r)
    if radek is None:
        st.subheader("Přidat pohyb")
        vychozi = {"typ": "Výdaj", "datum": dnes, "kategorie": "Potraviny",
                   "obalka": "Domácnost", "osoba": "Společné",
                   "castka": 0.0, "poznamka": ""}
    else:
        st.subheader(f"Upravit pohyb #{edit_id}")
        vychozi = {"typ": radek["typ"],
                   "datum": datetime.strptime(radek["datum"],
                                              "%Y-%m-%d").date(),
                   "kategorie": radek["kategorie"],
                   "obalka": radek["obalka"], "osoba": radek["osoba"],
                   "castka": float(radek["castka"]),
                   "poznamka": radek["poznamka"] or ""}
    kat_moznosti = list(KATEGORIE)
    if vychozi["kategorie"] not in kat_moznosti:
        kat_moznosti = [vychozi["kategorie"]] + kat_moznosti
    with st.form(f"form_pohyb_{prefix}", clear_on_submit=(radek is None)):
        typ = st.radio("Typ", ["Výdaj", "Příjem"],
                       index=0 if vychozi["typ"] == "Výdaj" else 1,
                       horizontal=True)
        f1, f2 = st.columns(2)
        castka = f1.number_input("Částka (Kč)", min_value=0.0, step=100.0,
                                 value=float(vychozi["castka"]))
        datum = f2.date_input("Datum", value=vychozi["datum"])
        kategorie = st.selectbox("Kategorie", kat_moznosti,
                                 index=kat_moznosti.index(
                                     vychozi["kategorie"]))
        f3, f4 = st.columns(2)
        obalka = f3.selectbox("Obálka", OBALKY,
                              index=OBALKY.index(vychozi["obalka"])
                              if vychozi["obalka"] in OBALKY else 0)
        osoba = f4.selectbox("Osoba", OSOBY,
                             index=OSOBY.index(vychozi["osoba"])
                             if vychozi["osoba"] in OSOBY else 2)
        poznamka = st.text_input("Poznámka", value=vychozi["poznamka"],
                                 max_chars=200)
        odeslat = st.form_submit_button(
            "Uložit změny" if radek is not None else "Uložit pohyb",
            type="primary")
        if odeslat:
            if castka <= 0:
                st.error("Částka musí být větší než 0 Kč.")
            elif radek is not None:
                uprav_pohyb(edit_id, datum, typ, kategorie, obalka,
                            osoba, castka, poznamka.strip())
                st.success("Pohyb upraven.")
                st.session_state.pop("edit_id", None)
                st.rerun()
            else:
                pridej_pohyb(datum, typ, kategorie, obalka, osoba,
                             castka, poznamka.strip())
                st.success("Pohyb uložen.")
                st.session_state["show_add"] = False
                st.rerun()
    if radek is not None:
        if st.button("🗑️ Smazat pohyb", key=f"smazat_{prefix}"):
            smaz_pohyb(edit_id)
            st.success("Pohyb smazán.")
            st.session_state.pop("edit_id", None)
            st.rerun()
        if st.button("Zrušit úpravu", key=f"zrusit_{prefix}"):
            st.session_state.pop("edit_id", None)
            st.rerun()


if st.session_state.get("show_add"):
    formular_pohybu("horni")

tab_prehled, tab_pohyby, tab_platby, tab_cile, tab_domacnost, tab_grafy = \
    st.tabs(["Přehled", "Pohyby", "Platby", "Cíle", "Domácnost", "Grafy"])

with tab_prehled:
    # Zelená hero karta Bezpečně utratitelné
    st.markdown(
        f'<div class="hero"><div>Bezpečně utratitelné</div>'
        f'<div class="cislo">{kc(s["bezpecne"])}</div>'
        f'<div>jen ze skutečně zadaných pohybů v obálce Domácnost'
        f' za {mesic_nazev(rok, mesic)}</div></div>',
        unsafe_allow_html=True)
    k1, k2 = st.columns(2)
    with k1:
        karta_metric("Odloženo tento měsíc", kc(s["odlozeno"]),
                     "Rezerva + Byznys")
    with k2:
        karta_metric("Míra úspor",
                     "–" if s["mira"] is None else f"{s['mira']:.1f} %",
                     "odloženo / příjmy")
    k3, k4 = st.columns(2)
    with k3:
        karta_metric("Příjmy", kc(s["prijmy"]))
    with k4:
        karta_metric("Výdaje", kc(s["vydaje"]))

    if s["prijmy"] == 0 and s["vydaje"] == 0:
        st.markdown('<div class="karta"><b>Začni prvním pohybem</b><br>'
                    '<span class="muted">Pro tento měsíc zatím nejsou '
                    'zadané žádné pohyby. Hlavní čísla se počítají jen '
                    'ze zadaných pohybů, takže zatím ukazují 0 Kč.'
                    '</span></div>', unsafe_allow_html=True)
        b1, b2 = st.columns(2)
        if b1.button("＋ Přidat první pohyb", type="primary",
                     key="prvni_pohyb"):
            st.session_state["show_add"] = True
            st.rerun()
        if b2.button("Importovat CSV", key="import_csv_prazdny"):
            st.session_state["show_add"] = False
            st.session_state["jit_na_csv"] = True
            st.info("CSV import najdeš v záložce Pohyby níže na stránce.")

    st.subheader("Obálky")
    for nazev in OBALKY:
        meta = ENVELOPY[nazev]
        zustatek = obalka_zustatek(df, nazev)
        m_mes = _mesicni(df, rok, mesic)
        vydano_mes = 0.0
        if not m_mes.empty:
            vydano_mes = float(m_mes.loc[(m_mes["obalka"] == nazev)
                                         & (m_mes["typ"] == "Výdaj"),
                                         "castka"].sum())
        st.markdown(
            f'<div class="karta"><span style="color:{meta["barva"]}">●</span>'
            f' <b>{nazev}</b> &nbsp; <span class="mon">{kc(zustatek)}</span>'
            f'<br><span class="muted">Tento měsíc odešlo: {kc(vydano_mes)}'
            + (f' &nbsp;•&nbsp; měsíční limit: {kc(meta["limit"])}'
               if meta["limit"] else '')
            + (f' &nbsp;•&nbsp; cíl: {kc(meta["cil"])}'
               if meta["cil"] else '')
            + '</span></div>', unsafe_allow_html=True)
        if meta["cil"]:
            st.progress(min(max(zustatek / meta["cil"], 0.0), 1.0))
        if meta["limit"] and vydano_mes:
            st.progress(min(vydano_mes / meta["limit"], 1.0))

    sest = sest_mesicu(df, rok, mesic)
    if any(r["prijmy"] or r["vydaje"] for r in sest):
        st.subheader("Posledních 6 měsíců")
        graf_df = pd.DataFrame([
            {"Měsíc": r["nazev"], "Příjmy": r["prijmy"],
             "Výdaje": r["vydaje"]} for r in sest])
        st.bar_chart(graf_df.set_index("Měsíc"), width="stretch")

    if s["po_kategoriich"]:
        st.subheader("Kam peníze mizí")
        top8 = sorted(s["po_kategoriich"].items(), key=lambda kv: -kv[1])[:8]
        kat_df = pd.DataFrame(
            [{"Kategorie": k, "Částka": v} for k, v in top8])
        if HAS_ALTAIR:
            graf = alt.Chart(kat_df).mark_bar(color="#166534").encode(
                x=alt.X("Částka:Q"), y=alt.Y("Kategorie:N", sort="-x"))
            st.altair_chart(graf, width="stretch")
        else:
            st.bar_chart(kat_df.set_index("Kategorie"), width="stretch")

    if not df.empty:
        st.subheader("Poslední pohyby")
        for r in df.head(6).itertuples():
            znam = "+" if r.typ == "Příjem" else "−"
            st.write(f"{r.datum} • {r.typ} • {r.kategorie} • "
                     f"{r.obalka} • **{znam}{kc(r.castka)}**"
                     + (f" • {r.poznamka}" if r.poznamka else ""))

with tab_pohyby:
    st.subheader("Pohyby")
    if st.session_state.get("edit_id") is not None:
        formular_pohybu("uprava", edit_id=st.session_state["edit_id"])
    else:
        formular_pohybu("pridat")

    st.subheader("Evidence pohybů")
    hledat = st.text_input("Vyhledávání", value="",
                           placeholder="Hledat v poznámce nebo kategorii")
    f1, f2 = st.columns(2)
    filtr_obalka = f1.selectbox("Obálka", ["Vše"] + OBALKY)
    kat_v_datech = sorted(set(df["kategorie"])) if not df.empty else []
    filtr_kat = f2.selectbox("Kategorie", ["Vše"] + kat_v_datech)
    zobrazeno = df
    if not zobrazeno.empty:
        if filtr_obalka != "Vše":
            zobrazeno = zobrazeno[zobrazeno["obalka"] == filtr_obalka]
        if filtr_kat != "Vše":
            zobrazeno = zobrazeno[zobrazeno["kategorie"] == filtr_kat]
        if hledat.strip():
            h = hledat.strip().lower()
            zobrazeno = zobrazeno[
                zobrazeno["poznamka"].fillna("").str.lower().str.contains(h)
                | zobrazeno["kategorie"].str.lower().str.contains(h)]
    if zobrazeno.empty:
        st.info("Žádné pohyby k zobrazení. Přidej první pohyb výše, "
                "nebo importuj CSV.")
    else:
        st.write(f"Zobrazeno pohybů: {len(zobrazeno)}")
        for d in sorted(set(zobrazeno["datum"]), reverse=True):
            st.markdown(f"**{d.day}. {d.month}. {d.year}**")
            den = zobrazeno[zobrazeno["datum"] == d].sort_values(
                "id", ascending=False)
            for r in den.itertuples():
                znam = "+" if r.typ == "Příjem" else "−"
                c_info, c_upr, c_smaz = st.columns([5, 1, 1])
                c_info.write(f"{r.typ} • {r.kategorie} • {r.obalka} • "
                             f"**{znam}{kc(r.castka)}**"
                             + (f" • {r.poznamka}" if r.poznamka else ""))
                if c_upr.button("✏️", key=f"upr_{r.id}"):
                    st.session_state["edit_id"] = int(r.id)
                    st.rerun()
                if c_smaz.button("🗑️", key=f"smaz_{r.id}"):
                    smaz_pohyb(int(r.id))
                    st.rerun()
        st.download_button("Stáhnout evidenci jako CSV",
                           zobrazeno.to_csv(index=False).encode("utf-8"),
                           "financeboard_pohyby.csv", "text/csv")

    with st.expander("Importovat CSV", expanded=bool(
            st.session_state.get("jit_na_csv"))):
        st.write("Nahraj CSV výpis z české banky (Fio, Air Bank, ČSOB, "
                 "Česká spořitelna, Raiffeisen…). Soubor se nikam "
                 "neposílá, zpracuje se jen lokálně. Duplicity se poznají "
                 "podle data + částky + poznámky a přeskočí se. "
                 "Najednou se importuje nejvýš 500 řádků.")
        soubor = st.file_uploader("CSV soubor", type=["csv"],
                                  key="csv_soubor")
        if soubor is not None:
            raw = soubor.read()
            text = None
            for enc in ("utf-8-sig", "windows-1250", "cp1250"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                st.error("Soubor se nepodařilo přečíst. "
                         "Zkus ho uložit jako UTF-8.")
            else:
                prvni = text.splitlines()[0] if text.splitlines() else ""
                sep = ";" if prvni.count(";") >= prvni.count(",") else ","
                imp = pd.read_csv(pd.io.common.StringIO(text), sep=sep,
                                  dtype=str)
                if len(imp) > 500:
                    st.warning("Soubor má víc než 500 řádků – importuje "
                               "se prvních 500.")
                    imp = imp.head(500)
                st.write("Náhled (prvních 20 řádků):")
                st.dataframe(imp.head(20), width="stretch")
                sloupce = list(imp.columns)

                def odhad(klice):
                    for s_ in sloupce:
                        if any(k in s_.lower() for k in klice):
                            return sloupce.index(s_)
                    return 0

                g1, g2, g3 = st.columns(3)
                s_datum = g1.selectbox("Sloupec: datum", sloupce,
                                       index=odhad(["datum", "date"]))
                s_castka = g2.selectbox("Sloupec: částka", sloupce,
                                        index=odhad(["částka", "castka",
                                                     "amount", "objem"]))
                s_popis = g3.selectbox("Sloupec: popis / poznámka", sloupce,
                                       index=odhad(["popis", "poznámk",
                                                    "zpráva", "protiúčet",
                                                    "název"]))
                obalka_i = st.selectbox("Obálka pro importované pohyby",
                                        OBALKY)
                osoba_i = st.selectbox("Osoba pro importované pohyby",
                                       OSOBY)
                if st.button("Importovat pohyby"):
                    ok, preskoceno = 0, 0
                    for _, r in imp.iterrows():
                        try:
                            txt = str(r[s_castka]).replace("\xa0", "") \
                                .replace(" ", "").replace(",", ".")
                            castka_i = float(txt)
                            datum_i = pd.to_datetime(r[s_datum],
                                                     dayfirst=True).date()
                        except Exception:
                            preskoceno += 1
                            continue
                        typ_i = "Příjem" if castka_i >= 0 else "Výdaj"
                        poznamka_i = (str(r[s_popis])
                                      if pd.notna(r[s_popis]) else "")
                        if pohyb_existuje(datum_i, abs(castka_i),
                                          poznamka_i):
                            preskoceno += 1
                            continue
                        pridej_pohyb(datum_i, typ_i,
                                     "Mzda" if typ_i == "Příjem"
                                     else "Ostatní",
                                     obalka_i, osoba_i, abs(castka_i),
                                     poznamka_i, zdroj=f"CSV {soubor.name}")
                        ok += 1
                    st.success(f"Importováno: {ok}, přeskočeno "
                               f"(duplicity / nečitelné řádky): "
                               f"{preskoceno}.")
                    st.session_state["jit_na_csv"] = False
                    st.rerun()

with tab_platby:
    st.subheader("Platby – šablony pevných nákladů")
    st.write("Šablony jsou jen podkladem pro ruční zápis. Samy nic "
             "negenerují, nestrhávají ani se neopakují. Tlačítkem "
             "„Zapsat“ zapíšeš šablonu jako pohyb s dnešním datem, "
             "nebo ji zadáš ručně v záložce Pohyby.")
    sab = nacti_sablony_vydaju(jen_aktivni=False)
    if not sab.empty:
        akt = sab[sab["aktivni"] == 1]
        celkem = float(akt["obvykla_castka"].sum())
        spol = float(akt.loc[akt["osoba"] == "Společné",
                            "obvykla_castka"].sum())
        ond = float(akt.loc[akt["osoba"] == "Ondřej",
                            "obvykla_castka"].sum())
        man = float(akt.loc[akt["osoba"] == "Manželka",
                            "obvykla_castka"].sum())
        m1, m2, m3 = st.columns(3)
        m1.metric("Pevné náklady celkem", kc(celkem))
        m2.metric("Společné (polovina)", kc(spol / 2))
        m3.metric("Ondřej navíc / manželka navíc",
                  f"{kc(ond)} / {kc(man)}")
        st.caption(f"Společné šablony: {kc(spol)} měsíčně, každý "
                   f"platí polovinu {kc(spol / 2)}.")
    else:
        st.info("Žádné šablony – přidej je formulářem níže.")

    if st.session_state.get("edit_bill_id") is not None:
        bid = int(st.session_state["edit_bill_id"])
        with db() as c:
            br = c.execute("SELECT * FROM sablony_vydaju WHERE id=?",
                           (bid,)).fetchone()
        if br is not None:
            br = dict(br)
            st.subheader(f"Upravit šablonu #{bid}")
            with st.form("uprav_sablonu"):
                nazev_u = st.text_input("Název", value=br["nazev"])
                castka_u = st.number_input("Částka (Kč)", min_value=0.0,
                                           step=100.0,
                                           value=float(br["obvykla_castka"]))
                kat_u = st.selectbox("Kategorie", KATEGORIE,
                                     index=KATEGORIE.index(br["kategorie"])
                                     if br["kategorie"] in KATEGORIE else 0)
                oba_u = st.selectbox("Obálka", OBALKY,
                                     index=OBALKY.index(br["obalka"])
                                     if br["obalka"] in OBALKY else 0)
                oso_u = st.selectbox("Osoba", OSOBY,
                                     index=OSOBY.index(br["osoba"])
                                     if br["osoba"] in OSOBY else 2)
                if st.form_submit_button("Uložit úpravu", type="primary"):
                    with db() as c:
                        c.execute("UPDATE sablony_vydaju SET nazev=?,"
                                  " obvykla_castka=?, kategorie=?,"
                                  " obalka=?, osoba=? WHERE id=?",
                                  (nazev_u.strip(), castka_u, kat_u,
                                   oba_u, oso_u, bid))
                    st.session_state.pop("edit_bill_id", None)
                    st.rerun()
            if st.button("Zrušit úpravu šablony"):
                st.session_state.pop("edit_bill_id", None)
                st.rerun()

    for r in sab.itertuples():
        stav = "" if r.aktivni == 1 else " (pozastavená)"
        c_info, c_zap, c_upr, c_poz, c_smaz = st.columns([4, 1, 1, 1, 1])
        c_info.write(f"**{r.nazev}**{stav} • {kc(r.obvykla_castka)} • "
                     f"{r.kategorie} • {r.obalka} • {r.osoba}")
        if c_zap.button("Zapsat", key=f"zap_{r.id}",
                        disabled=(r.aktivni != 1)):
            pridej_pohyb(dnes, "Výdaj", r.kategorie, r.obalka, r.osoba,
                         float(r.obvykla_castka), r.nazev, zdroj="šablona")
            st.success(f"Zapsáno: {r.nazev} – {kc(r.obvykla_castka)}.")
            st.rerun()
        if c_upr.button("✏️", key=f"bupr_{r.id}"):
            st.session_state["edit_bill_id"] = int(r.id)
            st.rerun()
        if c_poz.button("⏸️" if r.aktivni == 1 else "▶️",
                        key=f"bpoz_{r.id}"):
            with db() as c:
                c.execute("UPDATE sablony_vydaju SET aktivni=? WHERE id=?",
                          (0 if r.aktivni == 1 else 1, int(r.id)))
            st.rerun()
        if c_smaz.button("🗑️", key=f"bsmaz_{r.id}"):
            with db() as c:
                c.execute("DELETE FROM sablony_vydaju WHERE id=?",
                          (int(r.id),))
            st.rerun()

    st.subheader("Přidat šablonu")
    with st.form("nova_sablona", clear_on_submit=True):
        n1, n2 = st.columns(2)
        nazev_n = n1.text_input("Název šablony")
        castka_n = n2.number_input("Částka (Kč)", min_value=0.0,
                                   step=100.0)
        kat_n = n1.selectbox("Kategorie", KATEGORIE)
        oba_n = n2.selectbox("Obálka", OBALKY)
        oso_n = n1.selectbox("Osoba", OSOBY, index=2)
        if st.form_submit_button("Přidat šablonu", type="primary") \
                and nazev_n.strip() and castka_n > 0:
            with db() as c:
                c.execute("INSERT INTO sablony_vydaju (nazev,"
                          " obvykla_castka, kategorie, obalka, osoba)"
                          " VALUES (?,?,?,?,?)",
                          (nazev_n.strip(), castka_n, kat_n, oba_n, oso_n))
            st.success("Šablona přidána.")
            st.rerun()

with tab_cile:
    st.subheader("Cíle")
    cile = nacti_cile(jen_aktivni=False)
    if cile.empty:
        st.info("Žádné cíle – přidej první níže.")
    for r in cile.itertuples():
        stav = "" if r.aktivni == 1 else " (pozastavený)"
        pokrok = (float(r.nasporeno) / float(r.cilova_castka)
                  if float(r.cilova_castka) else 0.0)
        st.markdown(
            f'<div class="karta"><b>{r.nazev}</b>{stav}<br>'
            f'<span class="mon">{kc(r.nasporeno)} z {kc(r.cilova_castka)}'
            f'</span> &nbsp;•&nbsp; {pokrok * 100:.0f} %'
            + (f' &nbsp;•&nbsp; termín: {r.termin}' if r.termin else '')
            + '</div>', unsafe_allow_html=True)
        st.progress(min(max(pokrok, 0.0), 1.0))
        c_u, c_s = st.columns(2)
        if c_u.button("✏️ Upravit cíl", key=f"cupr_{r.id}"):
            st.session_state["edit_goal_id"] = int(r.id)
        if c_s.button("🗑️ Smazat cíl", key=f"csmaz_{r.id}"):
            with db() as c:
                c.execute("DELETE FROM cile WHERE id=?", (int(r.id),))
            st.rerun()
    if st.session_state.get("edit_goal_id") is not None:
        gid = int(st.session_state["edit_goal_id"])
        with db() as c:
            gr = c.execute("SELECT * FROM cile WHERE id=?",
                           (gid,)).fetchone()
        if gr is not None:
            gr = dict(gr)
            st.subheader(f"Upravit cíl #{gid}")
            with st.form("uprav_cil"):
                nazev_g = st.text_input("Název cíle", value=gr["nazev"])
                cil_g = st.number_input("Cílová částka (Kč)",
                                        min_value=0.0, step=100.0,
                                        value=float(gr["cilova_castka"]))
                nasp_g = st.number_input("Už naspořeno (Kč)",
                                         min_value=0.0, step=100.0,
                                         value=float(gr["nasporeno"]))
                termin_g = st.text_input(
                    "Termín (nepovinný, např. 2027-06-30)",
                    value=gr["termin"] or "")
                if st.form_submit_button("Uložit úpravu cíle",
                                         type="primary"):
                    with db() as c:
                        c.execute("UPDATE cile SET nazev=?,"
                                  " cilova_castka=?, nasporeno=?,"
                                  " termin=? WHERE id=?",
                                  (nazev_g.strip(), cil_g, nasp_g,
                                   termin_g.strip() or None, gid))
                    st.session_state.pop("edit_goal_id", None)
                    st.rerun()
            if st.button("Zrušit úpravu cíle"):
                st.session_state.pop("edit_goal_id", None)
                st.rerun()
    st.subheader("Přidat cíl")
    with st.form("novy_cil", clear_on_submit=True):
        nazev_c = st.text_input("Název cíle")
        cil_c = st.number_input("Cílová částka (Kč)", min_value=0.0,
                                step=100.0)
        nasp_c = st.number_input("Už naspořeno (Kč)", min_value=0.0,
                                 step=100.0)
        termin_c = st.text_input("Termín (nepovinný, např. 2027-06-30)")
        if st.form_submit_button("Přidat cíl", type="primary") \
                and nazev_c.strip() and cil_c > 0:
            with db() as c:
                c.execute("INSERT INTO cile (nazev, cilova_castka,"
                          " nasporeno, termin) VALUES (?,?,?,?)",
                          (nazev_c.strip(), cil_c, nasp_c,
                           termin_c.strip() or None))
            st.success("Cíl přidán.")
            st.rerun()

with tab_domacnost:
    st.subheader("Domácnost – dva příjmy, společné platby napůl")
    st.write("Částky níže jsou šablony pro přehled. Skutečné příjmy "
             "a výdaje se zadávají v záložce Pohyby – tyhle částky "
             "se samy nikam nezapisují.")
    with st.form("domacnost_prijmy"):
        h1, h2 = st.columns(2)
        p_o = h1.number_input("Ondřej – čistý příjem (Kč/měs.)",
                              min_value=0.0, step=500.0,
                              value=float(get("prijem_ondrej")))
        p_m = h2.number_input("Manželka – čistý příjem (Kč/měs.)",
                              min_value=0.0, step=500.0,
                              value=float(get("prijem_manzelka")))
        s_o = h1.number_input("Ondřej – stravenky (Kč/měs.)",
                              min_value=0.0, step=100.0,
                              value=float(get("stravenky_ondrej")))
        s_m = h2.number_input("Manželka – stravenky (Kč/měs.)",
                              min_value=0.0, step=100.0,
                              value=float(get("stravenky_manzelka")))
        if st.form_submit_button("Uložit příjmy a stravenky"):
            set_("prijem_ondrej", p_o)
            set_("prijem_manzelka", p_m)
            set_("stravenky_ondrej", s_o)
            set_("stravenky_manzelka", s_m)
            st.success("Uloženo.")
            st.rerun()
    sab_v = nacti_sablony_vydaju()
    spol = float(sab_v.loc[sab_v["osoba"] == "Společné",
                           "obvykla_castka"].sum()) if not sab_v.empty else 0.0
    vlastni_o = float(sab_v.loc[sab_v["osoba"] == "Ondřej",
                                "obvykla_castka"].sum()) \
        if not sab_v.empty else 0.0
    vlastni_m = float(sab_v.loc[sab_v["osoba"] == "Manželka",
                                "obvykla_castka"].sum()) \
        if not sab_v.empty else 0.0
    polovina = spol / 2
    for jmeno, prijem, strav, vlastni in [
            ("Ondřej", get("prijem_ondrej"), get("stravenky_ondrej"),
             vlastni_o),
            ("Manželka", get("prijem_manzelka"),
             get("stravenky_manzelka"), vlastni_m)]:
        zbyva = prijem - polovina - vlastni
        st.markdown(
            f'<div class="karta"><b>{jmeno}</b><br>'
            f'Čistý příjem: <span class="mon">{kc(prijem)}</span><br>'
            f'Stravenky zvlášť (nepočítají se do čistého příjmu): '
            f'<span class="mon">{kc(strav)}</span><br>'
            f'Polovina společných plateb: '
            f'<span class="mon">−{kc(polovina)}</span><br>'
            f'Vlastní platby: <span class="mon">−{kc(vlastni)}</span><br>'
            f'<b>Zbývá pro sebe: <span class="mon">{kc(zbyva)}</span></b>'
            f'</div>', unsafe_allow_html=True)
    st.caption("Kontrola s výchozími šablonami: Ondřej 13 925 Kč, "
               "manželka 13 525 Kč. Stravenky jsou jen na jídlo a do "
               "„zbývá pro sebe“ se nepočítají.")

    st.subheader("Dům – splácení bez úroků")
    info = dum_info()
    with st.form("dum_parametry"):
        d1, d2 = st.columns(2)
        hod = d1.number_input("Hodnota nemovitosti (Kč)", min_value=0.0,
                              step=10000.0, value=float(info["hodnota"]))
        cel = d2.number_input("Celkem ke splacení (Kč)", min_value=0.0,
                              step=10000.0, value=float(info["celkem"]))
        spl = d1.number_input("Měsíční splátka (Kč)", min_value=0.0,
                              step=500.0, value=float(info["splatka"]))
        if st.form_submit_button("Uložit parametry domu"):
            set_("dum_hodnota", hod)
            set_("dum_celkem", cel)
            set_("dum_splatka", spl)
            st.success("Uloženo.")
            st.rerun()
    h1, h2, h3 = st.columns(3)
    h1.metric("Už zaplaceno", kc(info["zaplaceno"]))
    h2.metric("Zbývá splatit", kc(info["zbyva"]))
    h3.metric("Zbývá splátek",
              f"{info['zbyva_splatek']} z {info['celkem_splatek']}")
    st.progress(info["procento"] / 100)
    st.write(f"Splaceno {info['procento']:.1f} %. Vlastní podíl: "
             f"**{kc(info['vlastni_podil'])}**. Při splátce "
             f"{kc(info['splatka'])} měsíčně bez úroků vychází "
             f"doplacení na **{mesic_nazev(info['doplaceni'].year, info['doplaceni'].month)}**.")
    if st.button(f"✅ Zaznamenat splátku {kc(info['splatka'])}",
                 type="primary"):
        novy = int(get("dum_zaplaceno_splatek", int)) + 1
        set_("dum_zaplaceno_splatek", novy)
        st.success(f"Zaznamenána splátka {kc(info['splatka'])}. "
                   "Tuhle akci nejde vrátit – jen přičítá k splacené "
                   "částce, do evidence pohybů se nic nezapisuje.")
        st.rerun()
    st.caption("Splátka domu je zároveň šablonou v záložce Platby. "
               "Když ji zapíšeš jako pohyb tam, nezaznamenávej ji ještě "
               "tady, ať se splacená částka nepočítá dvakrát.")

with tab_grafy:
    st.subheader("Grafy")
    st.write("Grafy jsou jen ze skutečně zadaných pohybů.")
    prepinac_mesice("grafy")
    rok_g, mesic_g = st.session_state["rok"], st.session_state["mesic"]
    sest_g = sest_mesicu(df, rok_g, mesic_g)
    celk_p = sum(r["prijmy"] for r in sest_g)
    celk_v = sum(r["vydaje"] for r in sest_g)
    celk_o = sum(r["odlozeno"] for r in sest_g)
    if celk_p == 0 and celk_v == 0:
        st.info("Zatím tu nejsou data pro grafy. Přidej první pohyb "
                "v záložce Pohyby.")
    else:
        g1, g2, g3, g4 = st.columns(4)
        g1.metric("Příjmy (6 měsíců)", kc(celk_p))
        g2.metric("Výdaje (6 měsíců)", kc(celk_v))
        g3.metric("Odloženo (6 měsíců)", kc(celk_o))
        g4.metric("Rozdíl (6 měsíců)", kc(celk_p - celk_v))

        st.subheader("Příjmy, výdaje a odložené za 6 měsíců")
        graf6 = pd.DataFrame([
            {"Měsíc": r["nazev"], "Příjmy": r["prijmy"],
             "Výdaje": r["vydaje"], "Odloženo": r["odlozeno"]}
            for r in sest_g])
        if HAS_ALTAIR:
            dlouhy = graf6.melt("Měsíc", var_name="Položka",
                                value_name="Částka")
            graf = alt.Chart(dlouhy).mark_bar().encode(
                x=alt.X("Měsíc:N", sort=None),
                y=alt.Y("Částka:Q"),
                color=alt.Color("Položka:N", scale=alt.Scale(
                    domain=["Příjmy", "Výdaje", "Odloženo"],
                    range=["#166534", "#b45309", "#2563eb"])))
            st.altair_chart(graf, width="stretch")
        else:
            st.bar_chart(graf6.set_index("Měsíc"), width="stretch")

        st.subheader("Kumulativně odložené a měsíční rozdíl")
        kum = []
        soucet = 0.0
        for r in sest_g:
            soucet += r["odlozeno"]
            kum.append({"Měsíc": r["nazev"],
                        "Kumulativně odložené": soucet,
                        "Měsíční rozdíl": r["rozdil"]})
        kum_df = pd.DataFrame(kum)
        if HAS_ALTAIR:
            plocha = alt.Chart(kum_df).mark_area(
                color="#2563eb", opacity=0.35).encode(
                x=alt.X("Měsíc:N", sort=None),
                y=alt.Y("Kumulativně odložené:Q"))
            cara = alt.Chart(kum_df).mark_line(color="#166534").encode(
                x=alt.X("Měsíc:N", sort=None),
                y=alt.Y("Měsíční rozdíl:Q"))
            st.altair_chart(plocha + cara, width="stretch")
        else:
            st.area_chart(kum_df.set_index("Měsíc")
                          [["Kumulativně odložené"]], width="stretch")
            st.line_chart(kum_df.set_index("Měsíc")[["Měsíční rozdíl"]],
                          width="stretch")

        sg = mesicni_soucty(df, rok_g, mesic_g)
        if sg["po_kategoriich"]:
            st.subheader(f"Výdaje podle kategorií – "
                         f"{mesic_nazev(rok_g, mesic_g)}")
            serazene = sorted(sg["po_kategoriich"].items(),
                              key=lambda kv: -kv[1])
            top6 = serazene[:6]
            zbytek = sum(v for _, v in serazene[6:])
            if zbytek:
                top6 = top6 + [("Ostatní", zbytek)]
            donut_df = pd.DataFrame(
                [{"Kategorie": k, "Částka": v} for k, v in top6])
            if HAS_ALTAIR:
                donut = alt.Chart(donut_df).mark_arc(innerRadius=60).encode(
                    theta=alt.Theta("Částka:Q"),
                    color=alt.Color("Kategorie:N", scale=alt.Scale(
                        range=BARVY_GRAFU)))
                st.altair_chart(donut, width="stretch")
            else:
                st.bar_chart(donut_df.set_index("Kategorie"),
                             width="stretch")

        st.subheader("Zůstatky obálek")
        for nazev in OBALKY:
            meta = ENVELOPY[nazev]
            zustatek = obalka_zustatek(df, nazev)
            st.markdown(
                f'<div class="karta"><span style="color:{meta["barva"]}">●'
                f'</span> <b>{nazev}</b> &nbsp; <span class="mon">'
                f'{kc(zustatek)}</span>'
                + (f' &nbsp;•&nbsp; cíl: {kc(meta["cil"])}'
                   if meta["cil"] else '')
                + (f' &nbsp;•&nbsp; měsíční limit: {kc(meta["limit"])}'
                   if meta["limit"] else '')
                + '</div>', unsafe_allow_html=True)

        st.subheader("Pohyby v obálkách – zvolený měsíc")
        m_g = _mesicni(df, rok_g, mesic_g)
        for nazev in OBALKY:
            if m_g.empty:
                prislo = odeslo = 0.0
            else:
                o = m_g[m_g["obalka"] == nazev]
                prislo = float(o.loc[o["typ"] == "Příjem",
                                    "castka"].sum())
                odeslo = float(o.loc[o["typ"] == "Výdaj",
                                     "castka"].sum())
            st.write(f"**{nazev}:** přišlo {kc(prislo)} • "
                     f"odešlo {kc(odeslo)}")

        st.subheader("Míra úspor za 6 měsíců")
        mira6 = (celk_o / celk_p * 100) if celk_p else None
        st.metric("Míra úspor (6 měsíců)",
                  "–" if mira6 is None else f"{mira6:.1f} %")
        mira_df = pd.DataFrame([
            {"Měsíc": r["nazev"],
             "Míra úspor %": (r["mira"] if r["mira"] is not None else 0.0)}
            for r in sest_g])
        st.bar_chart(mira_df.set_index("Měsíc"), width="stretch")

st.divider()
st.caption("Záloha: zkopíruj si soubor financeboard.db vedle app.py. "
           "Smazáním financeboard.db začne aplikace znovu s výchozími "
           "šablonami a cílem (evidence se ztratí). Starší databáze "
           "se převezme automaticky – evidence pohybů zůstane a staré "
           "obálky a kategorie se převedou na aktuální.")
