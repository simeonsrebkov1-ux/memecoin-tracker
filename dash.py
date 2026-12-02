"""
Прави data.json за графичната страница (index.html).
Ползва същите правила като tracker.py, но не праща известия.
"""
import copy
import json
import time

import tracker as t


def main():
    st = t.jread("state.json", {})
    for k, v in (("seen", []), ("alerts", {}), ("peak", {}), ("liq0", {}), ("half", {})):
        st.setdefault(k, v)
    st = copy.deepcopy(st)          # работим с копие, за да не пипаме паметта на следача

    cards = []
    try:
        for d in t.get(t.CHAIN, t.discover()):
            s, n = t.score(d)
            act, why = t.entry_advice(d, s, n)
            b = d["baseToken"]
            cr = d.get("pairCreatedAt")
            cards.append({
                "symbol": b.get("symbol", "?"), "address": b["address"],
                "score": s, "action": act, "why": why,
                "reds": [x[5:].strip() for x in n if x.startswith("RED")],
                "price": d.get("priceUsd"),
                "liq": (d.get("liquidity") or {}).get("usd") or 0,
                "vol": (d.get("volume") or {}).get("h24") or 0,
                "h1": (d.get("priceChange") or {}).get("h1") or 0,
                "h24": (d.get("priceChange") or {}).get("h24") or 0,
                "age_h": round((time.time() * 1000 - cr) / 3.6e6, 1) if cr else None,
                "url": d.get("url"),
            })
    except Exception as ex:
        print("[!] Скенер:", ex)
    order = {"КУПИ СЕГА": 0, "ИЗЧАКАЙ КОРЕКЦИЯ": 1, "НАБЛЮДАВАЙ": 2, "ИЗБЯГВАЙ": 3}
    cards.sort(key=lambda c: (order.get(c["action"], 9), -c["score"]))

    pos = []
    for p in t.read_positions():
        r = t.get(p["chain"], [p["address"]])
        if not r:
            continue
        act, why, pnl = t.position_advice(p, r[0], st)
        pos.append({"symbol": p["symbol"], "address": p["address"], "entry": p["entry"], "usd": p["usd"],
                    "price": r[0].get("priceUsd"), "pnl": pnl, "action": act, "why": why})

    out = {"updated": int(time.time()), "chain": t.CHAIN, "scanned": len(cards),
           "cards": cards[:30], "positions": pos}
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print(f"data.json: {len(cards)} токена, {len(pos)} позиции")


if __name__ == "__main__":
    main()
