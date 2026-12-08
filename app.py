# -*- coding: utf-8 -*-
"""
FinanceBoard – Streamlit aplikace (jeden soubor app.py)
=========================================================
Osobní finance pro dva: Ondřej + manželka, společný rozpočet,
osobní kapesné pro každého, obálky a sledování splácení domu.

Spuštění:
    pip install streamlit pandas
    streamlit run app.py

Data se ukládají do SQLite souboru financeboard.db vedle app.py.

RUČNÍ REŽIM – žádné automatické strhávání:
    Aplikace sama NIC negeneruje ani nestrhává. Jediné automatické
    jsou šablony příjmů a výdajů (obvyklé částky), které slouží jen
    jako předvyplnění. Skutečnost zadáváte ručně vždy 17. v měsíci
    v záložce „17. den": naklikáte skutečné příjmy (mzdy i stravenky,
    částky se měsíc od měsíce liší) a skutečné výdaje, které ten den
    odcházejí z účtu. Teprve uložený záznam 17. dne vytváří pohyby
    a z nich se počítají všechna hlavní čísla.

Stravenky se vedou jako samostatné řádky příjmu a v přehledu
„zbývá pro sebe" se do čisté mzdy nepočítají – jsou zvlášť na jídlo.
Všechny šablony i cíle jdou změnit v záložkách Šablony a Nastavení.
"""
import hashlib
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

DB_PATH = Path(__file__).with_name("financeboard.db")
ZDROJ_17 = "záznam 17. dne"

OSOBY = ["Ondřej", "Manželka", "Společné"]
OBALKY = ["Domácnost", "Rezerva", "Byznys", "AI nástroje",
          "Osobní – Ondřej", "Osobní – manželka", "Investice", "Ostatní"]
KATEGORIE_PRIJEM = ["Výplata", "Stravenky", "Podnikání", "Ostatní příjem"]
KATEGORIE_VYDAJ = ["Bydlení", "Energie", "Splátka domu", "Jídlo", "Doprava",
                   "Pojištění", "Předplatné", "AI nástroje", "Spoření",
                   "Investice – ETF (XTB)", "Byznys fond", "Rezerva",
                   "Cigarety a drobnosti", "Zábava", "Ostatní výdaj"]
KATEGORIE_ODLOZENE = ["Spoření", "Investice – ETF (XTB)",
                      "Byznys fond", "Rezerva"]
# dodatečné plánované odložení nad rámec evidence (spoření 5 000 sem
# NEpatří – je to šablona výdaje a odečte se, až když je evidované)
CILE_NAVIC = [("Investice – ETF (XTB)", "cil_xtb"),
              ("Byznys fond", "cil_byznys"),
              ("Rezerva", "cil_rezerva")]

VYCHOZI_SABLONY_PRIJMU = [
    # (název, osoba, kategorie, obvyklá částka)
    ("Mzda – Ondřej", "Ondřej", "Výplata", 30500),
    ("Mzda – manželka", "Manželka", "Výplata", 28500),
    ("Stravenky – Ondřej", "Ondřej", "Stravenky", 4500),
    ("Stravenky – manželka", "Manželka", "Stravenky", 4000),
]
VYCHOZI_SABLONY_VYDAJU = [
    # (název, částka, kategorie, obálka, osoba)
    ("Splátka domu – bratr manželky (bezúročně)", 15000,
     "Splátka domu", "Domácnost", "Společné"),
    ("Energie – zálohy (dům)", 5000, "Energie", "Domácnost", "Společné"),
    ("Internet", 350, "Předplatné", "Domácnost", "Společné"),
    ("Netflix", 300, "Předplatné", "Domácnost", "Společné"),
    ("Oneplay", 300, "Předplatné", "Domácnost", "Společné"),
    ("Spoření – cenné papíry", 5000, "Spoření", "Investice", "Společné"),
    ("Pojištění – Ondřej", 1800, "Pojištění", "Osobní – Ondřej", "Ondřej"),
    ("SIM karta – Ondřej", 500, "Předplatné", "Osobní – Ondřej", "Ondřej"),
    ("AI nástroje – stálý model", 650, "AI nástroje", "AI nástroje", "Ondřej"),
    ("AI nástroje – rotující model dle projektu", 650,
     "AI nástroje", "AI nástroje", "Ondřej"),
    ("Pojištění – manželka", 1500, "Pojištění",
     "Osobní – manželka", "Manželka"),
    ("SIM karta – manželka", 500, "Předplatné",
     "Osobní – manželka", "Manželka"),
]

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
        """)
        vychozi = {
            "cil_sporeni": "5000",   # cenné papíry – je i šablonou výdaje
            "cil_xtb": "2000",       # návrh na start, lze změnit
            "cil_byznys": "3000",    # návrh na start, lze změnit
            "cil_rezerva": "2000",   # návrh na start, lze změnit
            "dum_celkem": "3700000",
            "dum_splatka": "15000",
            "dum_zaplaceno_splatek": "0",
            "dum_start": "2027-01-01",
            "limit_cigarety": "1500",
        }
        for k, v in vychozi.items():
            c.execute("INSERT OR IGNORE INTO nastaveni VALUES (?,?)", (k, v))
        _migruj_stara_data(c)
        _nasad_sablony(c)


def _migruj_stara_data(c):
    """Převede data z předchozí verze (tabulka pravidelne a nastavení
    příjmů) do nových šablon. Běží jen jednou – cílové tabulky se
    plní přes INSERT OR IGNORE / kontrolu počtu, takže opakované
    spuštění nic neduplikuje. Stará tabulka se nemaže."""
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


def _nasad_sablony(c):
    """Výchozí šablony pro prázdnou databázi (první spuštění)."""
    if c.execute("SELECT COUNT(*) FROM sablony_prijmu").fetchone()[0] == 0:
        c.executemany(
            "INSERT INTO sablony_prijmu (nazev, osoba, kategorie,"
            " obvykla_castka) VALUES (?,?,?,?)", VYCHOZI_SABLONY_PRIJMU)
    if c.execute("SELECT COUNT(*) FROM sablony_vydaju").fetchone()[0] == 0:
        c.executemany(
            "INSERT INTO sablony_vydaju (nazev, obvykla_castka, kategorie,"
            " obalka, osoba) VALUES (?,?,?,?,?)", VYCHOZI_SABLONY_VYDAJU)


def get(klic, typ=float):
    with db() as c:
        r = c.execute("SELECT hodnota FROM nastaveni WHERE klic=?",
                      (klic,)).fetchone()
    if r is None:
        return typ(0)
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
        c.execute("INSERT OR IGNORE INTO pohyby"
                  " (datum,typ,kategorie,obalka,osoba,castka,poznamka,"
                  " zdroj,hash) VALUES (?,?,?,?,?,?,?,?,?)",
                  (str(datum), typ, kategorie, obalka, osoba,
                   float(castka), poznamka, zdroj, h))
    return True


def nacti_sablony_prijmu(jen_aktivni=True):
    dotaz = "SELECT * FROM sablony_prijmu"
    if jen_aktivni:
        dotaz += " WHERE aktivni=1"
    dotaz += " ORDER BY osoba, nazev"
    with db() as c:
        return pd.read_sql_query(dotaz, c)


def nacti_sablony_vydaju(jen_aktivni=True):
    dotaz = "SELECT * FROM sablony_vydaju"
    if jen_aktivni:
        dotaz += " WHERE aktivni=1"
    dotaz += " ORDER BY osoba, nazev"
    with db() as c:
        return pd.read_sql_query(dotaz, c)


def pohyby_17(df, rok, mesic):
    """Pohyby uložené záznamem 17. dne pro daný měsíc (datum = 17.)."""
    if df.empty:
        return df
    cil = date(int(rok), int(mesic), 17)
    return df[(df["datum"] == cil) & (df["zdroj"] == ZDROJ_17)]


def uloz_zaznam_17(rok, mesic, radky):
    """Uloží záznam 17. dne: nejdřív smaže předchozí pohyby tohoto
    záznamu pro daný měsíc, pak vloží aktuálně zaškrtnuté řádky.
    Opakované uložení tedy nikdy nevytvoří duplicity a úpravy se
    projeví. Jiné pohyby (ruční, CSV, splátka domu) zůstávají."""
    datum = date(int(rok), int(mesic), 17)
    with db() as c:
        c.execute("DELETE FROM pohyby WHERE datum=? AND zdroj=?",
                  (str(datum), ZDROJ_17))
        for r in radky:
            h = _hash_pohybu(datum, r["typ"], r["castka"], r["poznamka"],
                             r["osoba"], ZDROJ_17)
            c.execute("INSERT OR IGNORE INTO pohyby"
                      " (datum,typ,kategorie,obalka,osoba,castka,poznamka,"
                      " zdroj,hash) VALUES (?,?,?,?,?,?,?,?,?)",
                      (str(datum), r["typ"], r["kategorie"], r["obalka"],
                       r["osoba"], float(r["castka"]), r["poznamka"],
                       ZDROJ_17, h))
    return len(radky)


def je_uzavren(rok, mesic):
    with db() as c:
        r = c.execute("SELECT COUNT(*) FROM uzavrene_mesice"
                      " WHERE rok=? AND mesic=?",
                      (int(rok), int(mesic))).fetchone()
    return r[0] > 0


def uzavri_mesic(rok, mesic):
    with db() as c:
        c.execute("INSERT OR IGNORE INTO uzavrene_mesice"
                  " (rok, mesic, uzavreno_kdy) VALUES (?,?,?)",
                  (int(rok), int(mesic), datetime.now().isoformat(" ",
                                                                  "seconds")))


def otevri_mesic(rok, mesic):
    with db() as c:
        c.execute("DELETE FROM uzavrene_mesice WHERE rok=? AND mesic=?",
                  (int(rok), int(mesic)))


def kc(x):
    return f"{x:,.0f} Kč".replace(",", " ")


# ---------------------------------------------------------------- výpočty
def _mesicni(df, rok, mesic):
    if df.empty:
        return df
    return df[(pd.to_datetime(df["datum"]).dt.year == int(rok))
              & (pd.to_datetime(df["datum"]).dt.month == int(mesic))]


def mesicni_soucty(df, rok, mesic):
    """Součty POUZE ze skutečně evidovaných pohybů daného měsíce.
    Žádné dopočítávání z plánu ani ze šablon."""
    m = _mesicni(df, rok, mesic)
    if m.empty:
        return {"prijmy": 0.0, "vydaje": 0.0, "odlozeno": 0.0,
                "po_kategoriich": {}}
    prijmy = float(m.loc[m["typ"] == "Příjem", "castka"].sum())
    vydaje = float(m.loc[m["typ"] == "Výdaj", "castka"].sum())
    odlozeno = float(m.loc[(m["typ"] == "Výdaj")
                           & (m["kategorie"].isin(KATEGORIE_ODLOZENE)),
                           "castka"].sum())
    po_kat = (m.loc[m["typ"] == "Výdaj"]
              .groupby("kategorie")["castka"].sum().to_dict())
    return {"prijmy": prijmy, "vydaje": vydaje, "odlozeno": odlozeno,
            "po_kategoriich": {k: float(v) for k, v in po_kat.items()}}


def plan_odlozeno_navic(po_kategoriich):
    """Cíle XTB / byznys / rezerva, které ještě NEJSOU evidované jako
    výdaj v daných kategoriích (za každou kategorii min. 0).
    Spoření 5 000 (cenné papíry) sem nepatří – je to šablona výdaje
    a odečte se teprve, když je skutečně evidované."""
    soucet = 0.0
    for kategorie, klic_cile in CILE_NAVIC:
        evidovano = po_kategoriich.get(kategorie, 0.0)
        soucet += max(get(klic_cile) - evidovano, 0.0)
    return soucet


def dum_info(zaplaceno_splatek=None):
    celkem = get("dum_celkem")
    splatka = get("dum_splatka")
    start = datetime.strptime(get("dum_start", str), "%Y-%m-%d").date()
    if zaplaceno_splatek is None:
        zaplaceno_splatek = int(get("dum_zaplaceno_splatek", int))
    zaplaceno = min(zaplaceno_splatek * splatka, celkem)
    zbyva = celkem - zaplaceno
    zbyva_splatek = 0 if splatka == 0 else -(-int(zbyva) // int(splatka))
    celkem_splatek = -(-int(celkem) // int(splatka)) if splatka else 0
    idx = (start.year * 12 + start.month - 1) + max(celkem_splatek - 1, 0)
    doplaceni = date(idx // 12, idx % 12 + 1, 1)
    return {"celkem": celkem, "splatka": splatka, "zaplaceno": zaplaceno,
            "zbyva": zbyva, "zbyva_splatek": zbyva_splatek,
            "celkem_splatek": celkem_splatek, "doplaceni": doplaceni,
            "procento": (zaplaceno / celkem * 100) if celkem else 0}


# ---------------------------------------------------------------- UI
st.set_page_config(page_title="FinanceBoard", page_icon="💰", layout="wide")
init_db()
st.title("💰 FinanceBoard – finance pod kontrolou pro dva")
st.caption("Ruční režim: nic se samo nestrhává. Skutečné příjmy a výdaje "
           "zadáváte vždy 17. v měsíci v záložce „17. den“ – částky se "
           "měsíc od měsíce liší. Šablony jsou jen předvyplnění.")

dnes = date.today()
c1, c2 = st.columns(2)
rok = int(c1.number_input("Rok", 2020, 2100, dnes.year, step=1))
mesic = int(c2.number_input("Měsíc", 1, 12, dnes.month, step=1))
uzavren = je_uzavren(rok, mesic)
if uzavren:
    st.warning(f"🔒 Měsíc {mesic}/{rok} je uzavřený – záznam 17. dne už "
               "nejde měnit. Znovu ho otevřeš v záložce „17. den“.")

df = nacti_pohyby()
s = mesicni_soucty(df, rok, mesic)
navic = plan_odlozeno_navic(s["po_kategoriich"])
# Bezpečně utratitelné = jen skutečně evidované pohyby měsíce
# mínus dodatečné plánované odložení, které ještě evidované není.
bezpecne = s["prijmy"] - s["vydaje"] - navic
mira = (s["odlozeno"] / s["prijmy"] * 100) if s["prijmy"] else 0.0

st.subheader("Tři hlavní čísla (jen ze skutečně zadaných pohybů)")
a, b, cc = st.columns(3)
a.metric("Bezpečně utratitelné", kc(bezpecne),
         help="Evidované příjmy − evidované výdaje − plánované odložení "
              "(XTB / byznys / rezerva), které ještě není evidované.")
b.metric("Odloženo tento měsíc", kc(s["odlozeno"]),
         help="Skutečně zaevidované spoření / ETF / byznys / rezerva.")
cc.metric("Míra úspor", f"{mira:.1f} %")
if s["prijmy"] == 0 and s["vydaje"] == 0:
    st.info("Pro tento měsíc zatím nejsou zadané žádné pohyby. "
            "Naklikej je v záložce „17. den“ – do té doby hlavní čísla "
            "nic neukazují, protože aplikace nic sama nedopočítává.")
with st.expander("Jak se Bezpečně utratitelné počítá"):
    st.write(f"Evidované příjmy: {kc(s['prijmy'])}  •  Evidované výdaje: "
             f"{kc(s['vydaje'])}  •  Další plánované odložení, které ještě "
             f"není evidované (XTB + byznys + rezerva): {kc(navic)}")
    st.write("Spoření 5 000 Kč do cenných papírů se přičte teprve, když "
             "ho zadáš jako skutečný výdaj (je to šablona výdaje v "
             "záznamu 17. dne) – nestrhává se samo ani dvakrát.")

tab17, tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
    ["17. den", "Přehled", "Příjmy a výdaje", "CSV import",
     "Šablony příjmů a výdajů", "Dům", "Nastavení"])

with tab1:
    st.subheader("Skutečně zadáno – kolik každému reálně zbývá")
    m = _mesicni(df, rok, mesic)
    sab_p = nacti_sablony_prijmu()
    sab_v = nacti_sablony_vydaju()

    if m.empty:
        st.info("Pro vybraný měsíc zatím nejsou evidované žádné pohyby – "
                "zadej je v záložce „17. den“. Níže je aspoň odhad "
                "ze šablon.")
    for jmeno in ["Ondřej", "Manželka"]:
        if m.empty:
            mzda = strav = spol = vlas = 0.0
        else:
            mzda = float(m.loc[(m["typ"] == "Příjem")
                               & (m["osoba"] == jmeno)
                               & (m["kategorie"] == "Výplata"),
                               "castka"].sum())
            strav = float(m.loc[(m["typ"] == "Příjem")
                                & (m["osoba"] == jmeno)
                                & (m["kategorie"] == "Stravenky"),
                                "castka"].sum())
            spol = float(m.loc[(m["typ"] == "Výdaj")
                               & (m["osoba"] == "Společné"),
                               "castka"].sum()) / 2
            vlas = float(m.loc[(m["typ"] == "Výdaj")
                               & (m["osoba"] == jmeno), "castka"].sum())
        st.write(f"**{jmeno}:** skutečná mzda {kc(mzda)} − polovina "
                 f"skutečných společných výdajů {kc(spol)} − vlastní "
                 f"skutečné výdaje {kc(vlas)} = **zbývá {kc(mzda - spol - vlas)}**"
                 f"  •  stravenky zvlášť: {kc(strav)}")
    st.caption("Stravenky se do „zbývá“ nepočítají – jsou zvlášť na jídlo, "
               "stejně jako se nepočítají do čisté mzdy.")

    st.subheader("Odhad ze šablon (jen orientační, nic se nestrhává)")
    if not sab_v.empty:
        spol_sab = float(sab_v.loc[sab_v["osoba"] == "Společné",
                                   "obvykla_castka"].sum())
    else:
        spol_sab = 0.0
    st.write(f"Společné šablony výdajů celkem: **{kc(spol_sab)}** "
             f"(polovina {kc(spol_sab / 2)} na každého).")
    for jmeno in ["Ondřej", "Manželka"]:
        if not sab_p.empty:
            mzda_s = float(sab_p.loc[(sab_p["osoba"] == jmeno)
                                     & (sab_p["kategorie"] == "Výplata"),
                                     "obvykla_castka"].sum())
        else:
            mzda_s = 0.0
        if not sab_v.empty:
            vlas_s = float(sab_v.loc[sab_v["osoba"] == jmeno,
                                     "obvykla_castka"].sum())
        else:
            vlas_s = 0.0
        st.write(f"**{jmeno}:** obvyklá mzda {kc(mzda_s)} − polovina "
                 f"společných {kc(spol_sab / 2)} − vlastní šablony "
                 f"{kc(vlas_s)} = **odhad zbývá {kc(mzda_s - spol_sab / 2 - vlas_s)}**")
    st.caption("Kontrola s výchozími šablonami: Ondřej 13 925 Kč, "
               "manželka 13 525 Kč. Skutečnost se může měsíc od měsíce "
               "lišit – rozhoduje sekce „Skutečně zadáno“ výše.")

    st.subheader("Obálky – plán ze šablon vs. skutečně utraceno")
    if not sab_v.empty:
        plan_obalky = sab_v.groupby("obalka")["obvykla_castka"].sum().to_dict()
    else:
        plan_obalky = {}
    for nazev in OBALKY:
        plan = float(plan_obalky.get(nazev, 0.0))
        if m.empty:
            utraceno = 0.0
        else:
            utraceno = float(m.loc[(m["obalka"] == nazev)
                                   & (m["typ"] == "Výdaj"), "castka"].sum())
        if plan == 0 and utraceno == 0:
            continue
        st.write(f"**{nazev}:** skutečně {kc(utraceno)} z plánu {kc(plan)}")
        if plan:
            st.progress(min(utraceno / plan, 1.0))

    if not m.empty:
        mv = m[m["typ"] == "Výdaj"]
        if not mv.empty:
            st.subheader("Výdaje podle kategorií (vybraný měsíc)")
            st.bar_chart(mv.groupby("kategorie")["castka"].sum())
            cig = float(mv.loc[mv["kategorie"] == "Cigarety a drobnosti",
                               "castka"].sum())
            st.metric("Cigarety a drobnosti tento měsíc", kc(cig),
                      delta=f"strop {kc(get('limit_cigarety'))}",
                      delta_color="inverse"
                      if cig > get("limit_cigarety") else "normal")

with tab17:
    st.subheader(f"Záznam 17. dne – {mesic}/{rok}")
    st.write("Jednou měsíčně, 17. dne, tu ručně naklikej skutečnost: "
             "příjmy, které opravdu přišly (mzdy i stravenky – částky se "
             "každý měsíc liší), a výdaje, které ten den opravdu odešly "
             "z účtu. Šablony řádky jen předvyplní obvyklou částkou – "
             "každou částku můžeš přepsat a řádek, který ten měsíc "
             "neproběhl, odškrtneš. Nic se neuloží samo.")
    exist = pohyby_17(df, rok, mesic)
    exist_rows = [] if exist.empty else exist.to_dict("records")
    if exist_rows:
        soucet_p = sum(r["castka"] for r in exist_rows
                       if r["typ"] == "Příjem")
        soucet_v = sum(r["castka"] for r in exist_rows
                       if r["typ"] == "Výdaj")
        st.success(f"Tento měsíc už má uložený záznam 17. dne: "
                   f"{len(exist_rows)} pohybů, příjmy {kc(soucet_p)}, "
                   f"výdaje {kc(soucet_v)}. Hodnoty níže jsou předvyplněné "
                   "z něj – úpravou a uložením se záznam přepíše, "
                   "duplicity nevzniknou.")
    sab_p17 = nacti_sablony_prijmu()
    sab_v17 = nacti_sablony_vydaju()
    nazvy_sablon = set(sab_p17["nazev"]) if not sab_p17.empty else set()
    if not sab_v17.empty:
        nazvy_sablon |= set(sab_v17["nazev"])

    def _existujici(typ, nazev):
        for r in exist_rows:
            if r["typ"] == typ and r["poznamka"] == nazev:
                return r
        return None

    vybrane = []  # řádky k uložení: (checked, castka, dict pohybu)

    st.markdown("#### Příjmy – co skutečně přišlo")
    if sab_p17.empty:
        st.info("Žádné aktivní šablony příjmů – přidej je v záložce "
                "„Šablony příjmů a výdajů“.")
    for r in sab_p17.itertuples():
        ex = _existujici("Příjem", r.nazev)
        ma_zaznam = len(exist_rows) > 0
        klic = f"{rok}_{mesic}_{r.id}"
        col_a, col_b = st.columns([3, 1])
        chk = col_a.checkbox(
            f"{r.nazev} ({r.osoba}, {r.kategorie})",
            value=(ex is not None) if ma_zaznam else True,
            key=f"p17c_{klic}", disabled=uzavren)
        amt = col_b.number_input(
            "Skutečná částka (Kč)", min_value=0.0, step=100.0,
            value=float(ex["castka"]) if ex is not None
            else float(r.obvykla_castka),
            key=f"p17a_{klic}", disabled=uzavren)
        vybrane.append((chk, amt, {
            "typ": "Příjem", "kategorie": r.kategorie,
            "obalka": "Ostatní",
            "osoba": r.osoba, "poznamka": r.nazev}))

    st.markdown("#### Výdaje – co skutečně odešlo z účtu")
    if sab_v17.empty:
        st.info("Žádné aktivní šablony výdajů – přidej je v záložce "
                "„Šablony příjmů a výdajů“.")
    for r in sab_v17.itertuples():
        ex = _existujici("Výdaj", r.nazev)
        ma_zaznam = len(exist_rows) > 0
        klic = f"{rok}_{mesic}_{r.id}"
        col_a, col_b = st.columns([3, 1])
        chk = col_a.checkbox(
            f"{r.nazev} ({r.osoba}, {r.kategorie})",
            value=(ex is not None) if ma_zaznam else True,
            key=f"v17c_{klic}", disabled=uzavren)
        amt = col_b.number_input(
            "Skutečná částka (Kč)", min_value=0.0, step=100.0,
            value=float(ex["castka"]) if ex is not None
            else float(r.obvykla_castka),
            key=f"v17a_{klic}", disabled=uzavren)
        vybrane.append((chk, amt, {
            "typ": "Výdaj", "kategorie": r.kategorie, "obalka": r.obalka,
            "osoba": r.osoba, "poznamka": r.nazev}))

    st.markdown("#### Další jednorázové platby tento měsíc")
    st.write("Cokoliv mimo šablony – třeba servis auta nebo dárek. "
             "Přidej řádek, vyplň ho a nech zaškrtnutý.")
    klic_extra = f"extra17_{rok}_{mesic}"
    if klic_extra not in st.session_state:
        start_extra = []
        for r in exist_rows:
            if r["typ"] == "Výdaj" and r["poznamka"] not in nazvy_sablon:
                start_extra.append({
                    "nazev": r["poznamka"], "castka": float(r["castka"]),
                    "kategorie": r["kategorie"], "obalka": r["obalka"],
                    "osoba": r["osoba"]})
        st.session_state[klic_extra] = start_extra
    extra_radky = st.session_state[klic_extra]
    for i, e in enumerate(extra_radky):
        ek = f"{rok}_{mesic}_{i}"
        col_a, col_b = st.columns([3, 1])
        chk = col_a.checkbox(f"Zahrnout platbu č. {i + 1}", value=True,
                             key=f"e17c_{ek}", disabled=uzavren)
        nazev_e = col_a.text_input("Název platby", value=e.get("nazev", ""),
                                   key=f"e17n_{ek}", disabled=uzavren)
        amt = col_b.number_input("Částka (Kč)", min_value=0.0, step=100.0,
                                 value=float(e.get("castka", 0.0)),
                                 key=f"e17a_{ek}", disabled=uzavren)
        col_c, col_d, col_e = st.columns(3)
        kat_e = col_c.selectbox(
            "Kategorie", KATEGORIE_VYDAJ, key=f"e17k_{ek}",
            index=KATEGORIE_VYDAJ.index(e["kategorie"])
            if e.get("kategorie") in KATEGORIE_VYDAJ else 0,
            disabled=uzavren)
        oba_e = col_d.selectbox(
            "Obálka", OBALKY, key=f"e17o_{ek}",
            index=OBALKY.index(e["obalka"])
            if e.get("obalka") in OBALKY else 0, disabled=uzavren)
        oso_e = col_e.selectbox(
            "Osoba", OSOBY, key=f"e17s_{ek}",
            index=OSOBY.index(e["osoba"])
            if e.get("osoba") in OSOBY else 2, disabled=uzavren)
        if nazev_e.strip():
            vybrane.append((chk, amt, {
                "typ": "Výdaj", "kategorie": kat_e, "obalka": oba_e,
                "osoba": oso_e, "poznamka": nazev_e.strip()}))
    if st.button("➕ Přidat další jednorázovou platbu", disabled=uzavren):
        extra_radky.append({"nazev": "", "castka": 0.0,
                            "kategorie": "Ostatní výdaj",
                            "obalka": "Ostatní", "osoba": "Společné"})
        st.session_state[klic_extra] = extra_radky
        st.rerun()

    st.divider()
    if uzavren:
        st.warning("Tento měsíc je uzavřený – záznam nejde měnit.")
        if st.button("🔓 Znovu otevřít měsíc"):
            otevri_mesic(rok, mesic)
            st.session_state.pop(klic_extra, None)
            st.rerun()
    else:
        uzavrit_po = st.checkbox(
            "Po uložení měsíc uzavřít (záznam pak nepůjde měnit, "
            "jen znovu otevřít)", value=False, key=f"uzavrit_{rok}_{mesic}")
        if st.button("💾 Uložit záznam 17. dne", type="primary"):
            radky = []
            for chk, amt, pohyb in vybrane:
                if chk and amt and float(amt) > 0:
                    pohyb = dict(pohyb)
                    pohyb["castka"] = float(amt)
                    radky.append(pohyb)
            pocet = uloz_zaznam_17(rok, mesic, radky)
            if uzavrit_po:
                uzavri_mesic(rok, mesic)
            st.success(f"Uloženo {pocet} pohybů s datem "
                       f"17.{mesic}. {rok} (zdroj: {ZDROJ_17}).")
            st.rerun()
    st.caption("Uložení přepíše předchozí záznam 17. dne pro tento měsíc "
               "(staré pohyby tohoto záznamu se nejdřív smažou), takže "
               "duplicity nevznikají. Ručně přidané pohyby, CSV import "
               "ani splátky domu tím nejsou dotčené.")

with tab2:
    st.subheader("Přidat pohyb ručně (kdykoliv, nejen 17. dne)")
    with st.form("novy_pohyb", clear_on_submit=True):
        f1, f2, f3 = st.columns(3)
        datum = f1.date_input("Datum", dnes)
        typ = f2.selectbox("Typ", ["Výdaj", "Příjem"])
        castka = f3.number_input("Částka (Kč)", min_value=0.0, step=100.0)
        kat = st.selectbox("Kategorie", KATEGORIE_VYDAJ + KATEGORIE_PRIJEM)
        obalka = st.selectbox("Obálka", OBALKY)
        osoba = st.selectbox("Osoba", OSOBY)
        poznamka = st.text_input("Poznámka")
        if st.form_submit_button("Uložit pohyb") and castka > 0:
            pridej_pohyb(datum, typ, kat, obalka, osoba, castka, poznamka)
            st.success("Uloženo.")
            st.rerun()
    st.subheader("Evidence pohybů")
    st.dataframe(df, width="stretch")
    if not df.empty and st.button("Smazat poslední pohyb"):
        with db() as c:
            c.execute("DELETE FROM pohyby WHERE id=(SELECT MAX(id) FROM pohyby)")
        st.rerun()
    if not df.empty:
        st.download_button("Stáhnout evidenci jako CSV",
                           df.to_csv(index=False).encode("utf-8"),
                           "financeboard_pohyby.csv", "text/csv")

with tab3:
    st.subheader("CSV import z české banky")
    st.write("Nahraj CSV výpis (Fio, Air Bank, ČSOB, Česká spořitelna, "
             "Raiffeisen…). Soubor se nikam neposílá, zpracuje se jen "
             "lokálně. Duplicity se poznají podle data + částky + "
             "poznámky a přeskočí se.")
    soubor = st.file_uploader("CSV soubor", type=["csv"])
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
            st.error("Soubor se nepodařilo přečíst. Zkus ho uložit jako UTF-8.")
        else:
            prvni = text.splitlines()[0] if text.splitlines() else ""
            sep = ";" if prvni.count(";") >= prvni.count(",") else ","
            imp = pd.read_csv(pd.io.common.StringIO(text), sep=sep, dtype=str)
            st.dataframe(imp.head(20), width="stretch")
            sloupce = list(imp.columns)

            def odhad(klice):
                for s_ in sloupce:
                    if any(k in s_.lower() for k in klice):
                        return sloupce.index(s_)
                return 0

            g1, g2, g3 = st.columns(3)
            s_datum = g1.selectbox("Sloupec: datum", sloupce,
                                   index=odhad(["datum", "date", "splatnost"]))
            s_castka = g2.selectbox("Sloupec: částka", sloupce,
                                    index=odhad(["částka", "castka",
                                                 "amount", "objem"]))
            s_popis = g3.selectbox("Sloupec: popis / poznámka", sloupce,
                                   index=odhad(["popis", "poznámk", "zpráva",
                                                "protiúčet", "název"]))
            obalka_i = st.selectbox("Obálka pro importované pohyby", OBALKY)
            osoba_i = st.selectbox("Osoba pro importované pohyby", OSOBY)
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
                    pridej_pohyb(datum_i, typ_i,
                                 "Ostatní příjem" if typ_i == "Příjem"
                                 else "Ostatní výdaj",
                                 obalka_i, osoba_i, abs(castka_i),
                                 str(r[s_popis]) if pd.notna(r[s_popis]) else "",
                                 zdroj=f"CSV {soubor.name}")
                    ok += 1
                st.success(f"Zpracováno řádků: {ok}, přeskočeno: "
                           f"{preskoceno}. Kategorie u importu pak "
                           "případně uprav v evidenci.")
                st.rerun()

with tab4:
    st.subheader("Šablony příjmů a výdajů")
    st.write("Šablony jsou jen předvyplnění pro záznam 17. dne a pro "
             "odhad v Přehledu. **Samy nic negenerují, nestrhávají ani "
             "se neopakují** – skutečnost vždy zadáváš ručně 17. dne "
             "a částky pro daný měsíc přepisuješ tam.")
    st.markdown("#### Šablony příjmů")
    sab_p_all = nacti_sablony_prijmu(jen_aktivni=False)
    st.dataframe(sab_p_all, width="stretch")
    if not sab_p_all.empty:
        aktivni_p = sab_p_all[sab_p_all["aktivni"] == 1]
        st.write("**Součet aktivních šablon příjmů: "
                 f"{kc(float(aktivni_p['obvykla_castka'].sum()))} / měsíc** "
                 "(mzdy + stravenky; stravenky se vedou zvlášť)")
    with st.form("nova_sablona_prijmu", clear_on_submit=True):
        p1, p2 = st.columns(2)
        nazev_np = p1.text_input("Název šablony příjmu")
        castka_np = p2.number_input("Obvyklá částka (Kč)", min_value=0.0,
                                    step=100.0, key="castka_np")
        osoba_np = p1.selectbox("Osoba (příjem)", OSOBY, key="osoba_np")
        kat_np = p2.selectbox("Kategorie (příjem)", KATEGORIE_PRIJEM,
                              key="kat_np")
        if st.form_submit_button("Přidat šablonu příjmu") \
                and nazev_np and castka_np > 0:
            with db() as c:
                c.execute("INSERT INTO sablony_prijmu (nazev, osoba,"
                          " kategorie, obvykla_castka) VALUES (?,?,?,?)",
                          (nazev_np, osoba_np, kat_np, castka_np))
            st.rerun()
    with st.form("uprav_sablonu_prijmu"):
        u1, u2 = st.columns(2)
        id_up = u1.number_input("ID šablony příjmu k úpravě", min_value=0,
                                step=1, key="id_up")
        castka_up = u2.number_input("Nová obvyklá částka (Kč)",
                                    min_value=0.0, step=100.0, key="castka_up")
        nazev_up = st.text_input("Nový název (nech prázdné = beze změny)",
                                 key="nazev_up")
        if st.form_submit_button("Uložit úpravu šablony příjmu") and id_up:
            with db() as c:
                if nazev_up.strip():
                    c.execute("UPDATE sablony_prijmu SET obvykla_castka=?,"
                              " nazev=? WHERE id=?",
                              (castka_up, nazev_up.strip(), int(id_up)))
                else:
                    c.execute("UPDATE sablony_prijmu SET obvykla_castka=?"
                              " WHERE id=?", (castka_up, int(id_up)))
            st.rerun()
    id_dp = st.number_input("ID šablony příjmu k deaktivaci", min_value=0,
                            step=1, key="id_dp")
    if id_dp and st.button("Deaktivovat šablonu příjmu s tímto ID"):
        with db() as c:
            c.execute("UPDATE sablony_prijmu SET aktivni=0 WHERE id=?",
                      (int(id_dp),))
        st.rerun()

    st.markdown("#### Šablony výdajů")
    sab_v_all = nacti_sablony_vydaju(jen_aktivni=False)
    st.dataframe(sab_v_all, width="stretch")
    if not sab_v_all.empty:
        aktivni_v = sab_v_all[sab_v_all["aktivni"] == 1]
        st.write("**Součet aktivních šablon výdajů: "
                 f"{kc(float(aktivni_v['obvykla_castka'].sum()))} / měsíc**")
    with st.form("nova_sablona_vydaje", clear_on_submit=True):
        n1, n2 = st.columns(2)
        nazev_nv = n1.text_input("Název šablony výdaje")
        castka_nv = n2.number_input("Obvyklá částka (Kč)", min_value=0.0,
                                    step=100.0, key="castka_nv")
        kat_nv = n1.selectbox("Kategorie (výdaj)", KATEGORIE_VYDAJ,
                              key="kat_nv")
        obalka_nv = n2.selectbox("Obálka (výdaj)", OBALKY, key="obalka_nv")
        osoba_nv = n1.selectbox("Osoba (výdaj)", OSOBY, key="osoba_nv")
        if st.form_submit_button("Přidat šablonu výdaje") \
                and nazev_nv and castka_nv > 0:
            with db() as c:
                c.execute("INSERT INTO sablony_vydaju (nazev,"
                          " obvykla_castka, kategorie, obalka, osoba)"
                          " VALUES (?,?,?,?,?)",
                          (nazev_nv, castka_nv, kat_nv, obalka_nv, osoba_nv))
            st.rerun()
    with st.form("uprav_sablonu_vydaje"):
        w1, w2 = st.columns(2)
        id_uv = w1.number_input("ID šablony výdaje k úpravě", min_value=0,
                                step=1, key="id_uv")
        castka_uv = w2.number_input("Nová obvyklá částka (Kč)",
                                    min_value=0.0, step=100.0,
                                    key="castka_uv")
        nazev_uv = st.text_input("Nový název (nech prázdné = beze změny)",
                                 key="nazev_uv")
        if st.form_submit_button("Uložit úpravu šablony výdaje") and id_uv:
            with db() as c:
                if nazev_uv.strip():
                    c.execute("UPDATE sablony_vydaju SET obvykla_castka=?,"
                              " nazev=? WHERE id=?",
                              (castka_uv, nazev_uv.strip(), int(id_uv)))
                else:
                    c.execute("UPDATE sablony_vydaju SET obvykla_castka=?"
                              " WHERE id=?", (castka_uv, int(id_uv)))
            st.rerun()
    id_dv = st.number_input("ID šablony výdaje k deaktivaci", min_value=0,
                            step=1, key="id_dv")
    if id_dv and st.button("Deaktivovat šablonu výdaje s tímto ID"):
        with db() as c:
            c.execute("UPDATE sablony_vydaju SET aktivni=0 WHERE id=?",
                      (int(id_dv),))
        st.rerun()

with tab5:
    st.subheader("Splácení domu – bezúročně bratrovi manželky")
    info = dum_info()
    st.write(f"Celkem k splacení: **{kc(info['celkem'])}** • splátka "
             f"**{kc(info['splatka'])} / měsíc** • start: "
             f"{get('dum_start', str)} • bez hypotéky a bez úroků. "
             "Nemovitost má hodnotu cca 9 000 000 Kč.")
    d1, d2, d3 = st.columns(3)
    d1.metric("Už zaplaceno", kc(info["zaplaceno"]))
    d2.metric("Zbývá", kc(info["zbyva"]))
    d3.metric("Zbývá splátek", f"{info['zbyva_splatek']} z {info['celkem_splatek']}")
    st.progress(info["procento"] / 100)
    st.write(f"Splaceno {info['procento']:.1f} %. Při splátce "
             f"{kc(info['splatka'])} měsíčně vychází poslední splátka na "
             f"**{info['doplaceni'].strftime('%B %Y')}** "
             "(při startu leden 2027: červenec 2047).")
    pocet = st.number_input("Počet již uhrazených splátek", 0,
                            int(info["celkem_splatek"]),
                            int(get("dum_zaplaceno_splatek", int)))
    if st.button("Uložit počet uhrazených splátek"):
        set_("dum_zaplaceno_splatek", int(pocet))
        st.rerun()
    if st.button("✅ Zaznamenat další splátku (+1) a zapsat ji do evidence"):
        novy = int(get("dum_zaplaceno_splatek", int)) + 1
        set_("dum_zaplaceno_splatek", novy)
        pridej_pohyb(dnes, "Výdaj", "Splátka domu", "Domácnost", "Společné",
                     info["splatka"], "Splátka domu – bratr manželky")
        st.rerun()
    st.caption("Splátka domu je zároveň šablonou výdaje v záznamu 17. dne. "
               "Pokud ji zadáš tam, nezaznamenávej ji ještě tady tlačítkem, "
               "ať není v evidenci dvakrát – tlačítko je pro měsíce, kdy "
               "záznam 17. dne neděláš.")

with tab6:
    st.subheader("Nastavení cílů a domu")
    st.write("Příjmy a výdaje se tu nenastavují – jejich obvyklé částky "
             "jsou v záložce „Šablony příjmů a výdajů“ a skutečné částky "
             "zadáváš každý měsíc v záznamu 17. dne. Tady se nastavují "
             "jen cíle odkládání, strop cigaret a parametry domu.")
    with st.form("nastaveni"):
        h1, h2 = st.columns(2)
        v = {}
        v["cil_sporeni"] = h1.number_input(
            "Cíl: spoření – cenné papíry (Kč/měs., jen přehled – je to "
            "šablona výdaje)", 0.0, 200000.0, get("cil_sporeni"), 500.0)
        v["cil_xtb"] = h2.number_input(
            "Cíl: XTB ETF, držení 20 let (Kč/měs.)", 0.0, 200000.0,
            get("cil_xtb"), 500.0)
        v["cil_byznys"] = h1.number_input(
            "Cíl: byznys fond (Kč/měs.)", 0.0, 200000.0,
            get("cil_byznys"), 500.0)
        v["cil_rezerva"] = h2.number_input(
            "Cíl: rezerva (Kč/měs.)", 0.0, 200000.0, get("cil_rezerva"),
            500.0)
        v["limit_cigarety"] = h1.number_input(
            "Měsíční strop: cigarety a drobnosti (Kč)", 0.0, 50000.0,
            get("limit_cigarety"), 100.0)
        v["dum_celkem"] = h2.number_input(
            "Dům: celkem k splacení (Kč)", 0.0, 20000000.0,
            get("dum_celkem"), 10000.0)
        v["dum_splatka"] = h1.number_input(
            "Dům: měsíční splátka (Kč)", 0.0, 200000.0, get("dum_splatka"),
            500.0)
        if st.form_submit_button("Uložit nastavení"):
            for klic, hodnota in v.items():
                set_(klic, hodnota)
            st.success("Uloženo.")
            st.rerun()
    st.divider()
    st.write("**Analýza konkurence (proč aplikace vypadá takhle):** Wallet "
             "a Spendee umí evidenci a české banky, ale neřeší byznys fond. "
             "YNAB učí obálkám, je ale placený a anglicky. Actual Budget / "
             "Firefly III jsou zdarma a open-source, ale složitější na "
             "rozjezd. FinanceBoard proto bere obálky a tři hlavní čísla, "
             "běží lokálně zdarma ve Streamlitu + SQLite a přidává obálku "
             "Byznys, AI nástroje, splácení domu na míru a ruční záznam "
             "17. dne, protože vaše částky se měsíc od měsíce liší.")
    st.caption("Záloha: zkopíruj si soubor financeboard.db. Smazáním "
               "financeboard.db začne aplikace znovu s výchozími "
               "šablonami (evidence se ztratí). Starší databáze z "
               "předchozí verze se převezme automaticky – šablony se "
               "naplní z dřívějších pravidelných plateb a nastavení "
               "příjmů a evidence pohybů zůstane.")
