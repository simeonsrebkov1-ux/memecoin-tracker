"""
Memecoin следач. Пуска се сам на всеки няколко минути (виж run.yml).
Какво прави при всяко пускане:
  1. Чете твоите позиции от positions.txt и казва кога да продадеш.
  2. Търси нови токени и казва кога да купиш.
  3. Праща известие на телефона ти през ntfy.
Не търгува и не знае нищо за портфейла ти. Само съветва.
"""
import json
import os
import time
import urllib.request

# ---- Настройки (променяй свободно) ----
CHAIN = os.environ.get("CHAIN", "solana")   # мрежата, която сканираме
TP = 0.50          # +50%  -> продай всичко
PTP = 0.30         # +30%  -> продай 50%
SL = -0.25         # -25%  -> излез (stop loss)
TRAIL = 0.15       # -15% от върха (след +30%) -> излез
LIQ_DROP = 0.40    # ликвидността пада с 40% -> излез веднага
MAX_BUY_ALERTS = 3 # най-много нови сигнала КУПИ на едно пускане
# ---------------------------------------

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
REPO = os.environ.get("GITHUB_REPOSITORY", "")
API = "https://api.dexscreener.com"


def http(url, body=None):
    h = {"User-Agent": "tracker/1", "Content-Type": "application/json"}
    with urllib.request.urlopen(urllib.request.Request(url, body, h), timeout=20) as r:
        return json.loads(r.read().decode() or "null")


def get(chain, addrs):
    """Данни от DexScreener. За всеки токен взема най-ликвидната двойка."""
    best = {}
    for i in range(0, len(addrs), 30):
        try:
            pairs = http(f"{API}/tokens/v1/{chain}/{','.join(addrs[i:i + 30])}")
        except Exception as ex:
            print("[!] DexScreener:", ex)
            continue
        for p in pairs or []:
            a = p["baseToken"]["address"]
            liq = (p.get("liquidity") or {}).get("usd") or 0
            if a not in best or liq > (best[a].get("liquidity") or {}).get("usd", 0):
                best[a] = p
    return list(best.values())


def discover():
    """Нови и промотирани токени в избраната мрежа."""
    out = []
    for ep in ("token-profiles/latest/v1", "token-boosts/latest/v1"):
        try:
            out += [t["tokenAddress"] for t in http(f"{API}/{ep}") if t.get("chainId") == CHAIN]
        except Exception as ex:
            print("[!]", ep, ex)
    return list(dict.fromkeys(out))


def score(p):
    """Оценка 0-100 и списък със забележки. RED = червен флаг."""
    s, n = 50, []
    liq = (p.get("liquidity") or {}).get("usd") or 0
    vol = (p.get("volume") or {}).get("h24") or 0
    fdv = p.get("fdv") or 0
    cr = p.get("pairCreatedAt")
    age = (time.time() * 1000 - cr) / 3.6e6 if cr else None
    tx = (p.get("txns") or {}).get("h1") or {}
    b, se = tx.get("buys", 0), tx.get("sells", 0)
    c1 = (p.get("priceChange") or {}).get("h1") or 0
    c24 = (p.get("priceChange") or {}).get("h24") or 0
    if liq < 20000:
        s -= 25; n.append("RED: ниска ликвидност")
    else:
        s += 10
    if vol < 50000:
        s -= 10; n.append("RED: нисък обем")
    else:
        s += 10
    if age is not None and age < 2:
        s -= 15; n.append("RED: много нов токен")
    if liq and fdv / liq > 60:
        s -= 15; n.append("RED: прекалено надут FDV")
    if b + se >= 20:
        r = b / max(se, 1)
        if r > 1.3:
            s += 8
        elif r < 0.7:
            s -= 8; n.append("RED: повече продажби от покупки")
    else:
        s -= 5
    if c1 > 150 or c24 > 1000:
        s -= 10; n.append("RED: параболичен ход")
    if not (p.get("info") or {}).get("socials"):
        s -= 5
    return max(0, min(100, s)), n


def entry_advice(p, s, n):
    """Съвет за нов токен: (действие, обяснение)."""
    pr = float(p.get("priceUsd") or 0)
    c1 = (p.get("priceChange") or {}).get("h1") or 0
    reds = [x for x in n if x.startswith("RED")]
    if s >= 70 and len(reds) <= 1:
        if c1 > 40:
            return "ИЗЧАКАЙ КОРЕКЦИЯ", f"Вече +{c1:.0f}% за 1ч."
        return "КУПИ СЕГА", (f"Вход ~${pr:.8f}. Влез с до 2% от капитала.\n"
                            f"Продай 50% при ${pr * 1.3:.8f}, всичко при ${pr * 1.5:.8f}.\n"
                            f"Stop loss ${pr * 0.75:.8f}.")
    if s >= 50:
        return "НАБЛЮДАВАЙ", "Не купувай още."
    return "ИЗБЯГВАЙ", "; ".join(reds[:2]) or "Слаби показатели."


def position_advice(p, d, st):
    """Съвет за отворена позиция: (действие, обяснение, печалба/загуба)."""
    a = p["address"]
    price = float(d["priceUsd"])
    pnl = round(price / p["entry"] - 1, 4)
    peak = max(st["peak"].get(a, p["entry"]), price)   # най-високата цена, която сме видели
    st["peak"][a] = peak
    liq = (d.get("liquidity") or {}).get("usd") or 0
    liq0 = st["liq0"].setdefault(a, liq)                # ликвидност при първото виждане
    half = st["half"].get(a, False)
    if liq0 and liq < liq0 * (1 - LIQ_DROP):
        return "ПРОДАЙ ВСИЧКО ВЕДНАГА", "Ликвидността падна рязко. Възможен rug pull.", pnl
    if pnl <= SL:
        return "ПРОДАЙ ВСИЧКО", "Stop loss. Не чакай отскок.", pnl
    if pnl >= TP:
        return "ПРОДАЙ ВСИЧКО", "Take profit. Вземи печалбата.", pnl
    if peak / p["entry"] - 1 >= PTP and price <= peak * (1 - TRAIL):
        return "ПРОДАЙ ВСИЧКО", "Цената падна 15% от върха. Пази печалбата.", pnl
    if pnl >= PTP and not half:
        return "ПРОДАЙ 50%", "Изкарай началната сума. Остатъкът е без риск.", pnl
    return "ДЪРЖИ", "Няма причина за действие.", pnl


def notify(title, msg, click=None, prio=3):
    """Изпраща известие през ntfy. click = къде да отвори при докосване."""
    print(f"{title} | {msg}")
    if not TOPIC:
        print("[!] Няма NTFY_TOPIC, известието не е изпратено.")
        return
    body = {"topic": TOPIC, "title": title, "message": msg, "priority": prio}
    if click:
        body["click"] = click
    try:
        http("https://ntfy.sh/", json.dumps(body).encode())
    except Exception as ex:
        print("[!] ntfy:", ex)


def jread(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def read_positions():
    """positions.txt: един ред за позиция -> ИМЕ мрежа АДРЕС цена_на_вход сума"""
    out = []
    try:
        lines = open("positions.txt", encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return out
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        f = ln.split()
        try:
            out.append({"symbol": f[0], "chain": f[1], "address": f[2],
                        "entry": float(f[3].replace(",", ".")), "usd": float(f[4].replace(",", "."))})
        except (IndexError, ValueError):
            print("[!] Лош ред в positions.txt:", ln)
    return out


def main():
    st = jread("state.json", {})   # паметта на следача (върхове, вече пратени сигнали)
    for k, v in (("seen", []), ("alerts", {}), ("peak", {}), ("liq0", {}), ("half", {})):
        st.setdefault(k, v)
    edit = f"https://github.com/{REPO}/edit/main/positions.txt" if REPO else None

    if not st.get("init"):
        st["init"] = True
        notify("Следачът работи", "От сега ще получаваш сигнали КУПИ и ПРОДАЙ тук.")

    # 1) Моите позиции
    pos = read_positions()
    mine = {p["address"] for p in pos}
    for k in ("alerts", "peak", "liq0", "half"):
        st[k] = {a: v for a, v in st[k].items() if a in mine}
    for p in pos:
        r = get(p["chain"], [p["address"]])
        if not r:
            print("[!] Няма данни за", p["symbol"])
            continue
        act, why, pnl = position_advice(p, r[0], st)
        print(f"{p['symbol']}: {pnl * 100:+.1f}% -> {act}")
        last = st["alerts"].get(p["address"])
        if act == "ДЪРЖИ":
            st["alerts"].pop(p["address"], None)
        elif act != last:                         # пращаме само при ново действие
            st["alerts"][p["address"]] = act
            if act == "ПРОДАЙ 50%":
                st["half"][p["address"]] = True
            notify(f"{act}: {p['symbol']} ({pnl * 100:+.1f}%)",
                   why + "\nКогато продадеш всичко, изтрий реда на токена от positions.txt.",
                   edit, 5 if "ВЕДНАГА" in act else 4)

    # 2) Нови възможности
    new = []
    try:
        for d in get(CHAIN, discover()):
            addr = d["baseToken"]["address"]
            if addr in st["seen"] or addr in mine:
                continue
            s, n = score(d)
            act, why = entry_advice(d, s, n)
            if act == "КУПИ СЕГА":
                new.append((s, d, why))
    except Exception as ex:
        print("[!] Скенер:", ex)
    new.sort(key=lambda x: -x[0])
    for s, d, why in new[:MAX_BUY_ALERTS]:
        b = d["baseToken"]
        line = f"{b['symbol']} {CHAIN} {b['address']} {d['priceUsd']} 100"
        rug = f"\nПровери: https://rugcheck.xyz/tokens/{b['address']}" if CHAIN == "solana" else ""
        notify(f"КУПИ СЕГА: {b['symbol']} (оценка {s})",
               why + rug + "\n\nАко купиш, добави този ред в positions.txt:\n" + line, edit, 3)
        st["seen"].append(b["address"])
    st["seen"] = st["seen"][-500:]

    with open("state.json", "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
