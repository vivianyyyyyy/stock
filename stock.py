"""读取 Google 表单回复表，生成备货清单网页 docs/index.html。

表格 ID 从环境变量读取：SHEET_ED95、SHEET_K2、SHEET_UNIT。
网页里只放汇总数字，不放顾客邮箱、昵称和备注。
"""
import csv
import io
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

FORMS = [("ed95", "SHEET_ED95"), ("k2", "SHEET_K2"), ("unit", "SHEET_UNIT")]
CATS = ["ミニスローガンキーホルダー", "ミニうちわキーホルダー", "スローガン", "うちわ"]
SHARED_CAT = "ミニキーホルダー"
DATE_COL = "受取可能の日程PICK-UP DATE"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "index.html")
MENU_OUT = os.path.join(os.path.dirname(OUT), "menu.html")
ADMIN_OUT = os.path.join(os.path.dirname(OUT), "admin.html")


def sheet_id(s):
    """secret 里多复制了空格、表格边线，或者贴的是整个链接：只取出表格 ID。"""
    m = re.search(r"/d/([A-Za-z0-9_-]{20,})", s) or re.search(r"[A-Za-z0-9_-]{20,}", s)
    return m.group(1 if "/d/" in m.group(0) else 0) if m else ""


def fetch_csv(sheet_id):
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv"
    with urllib.request.urlopen(url, timeout=60) as r:
        text = r.read().decode("utf-8-sig")
    if text.lstrip().startswith("<"):
        raise RuntimeError("拿到的是登录页，表格可能没有设成「知道链接的任何人可查看」")
    return list(csv.reader(io.StringIO(text)))


def as_cat(s):
    s = re.sub(r"\s+", "", s).replace("キーホルダ", "キーホルダー").replace("ーー", "ー")
    if "/" in s and "キーホルダー" in s:
        return SHARED_CAT
    return s if s in CATS else None


def split_item(text):
    """'black スローガン' -> ('black', 'スローガン')"""
    text = text.strip()
    for c in CATS:
        if re.sub(r"\s+", "", text).endswith(c) and text != c:
            head = re.sub(r"[\s　]*" + "".join(ch + r"\s*" for ch in c[:-1]) + c[-1] + r"$", "", text)
            return head.strip(), c
    return None


def header_price(h):
    """表头里的单价，例如「Aura 2,500円」-> 2500；没写就返回 None。"""
    m = re.search(r"([\d,]+)\s*円", re.sub(r"\s+", " ", h))
    return int(m.group(1).replace(",", "")) if m and m.group(1).replace(",", "") else None


def parse_header(h):
    h = re.sub(r"\s+", " ", h)  # 表头里有全角空格、窄空格等，统一成普通空格
    h = re.sub(r"\s*[\d,]+\s*円", "", h).strip()
    # 澳门场改过的表头：「Aura - 100CNY / 120MOP / HKD」「SLOGAN - 100CNY / … KEYRING - 50CNY / … [black SLOGAN]」
    h = re.sub(r"\d[\d,.]*\s*(CNY|RMB|MOP|HKD|TWD|NTD)(\s*/\s*(\d[\d,.]*\s*)?(CNY|RMB|MOP|HKD|TWD|NTD))*", "", h, flags=re.I)
    h = re.sub(r"\[[\s/]*(個数)?\s*\]", "", h)  # 价格写在方括号里时会剩下空的「[]」
    h = re.sub(r"\s+", " ", h).strip()
    m = re.match(r"^(.*?)\s*(\[.*\])?$", h)
    head = re.sub(r"\b(SLOGAN|UCHIWA|KEYRING)\b|-", "", m.group(1), flags=re.I).strip()
    if not head:  # 方括号前只剩「SLOGAN - KEYRING -」这类说明
        h = (m.group(2) or "").strip()
    h = re.sub(r"[\s\-–—:：/|()（）]+$", "", h)  # 「Aura -」
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1].strip()
    en = re.match(r"^(.*\S)\s+(SLOGAN|UCHIWA|KEYRING)$", h, re.I)
    if en and "[" not in h:
        cat = {"SLOGAN": "スローガン", "UCHIWA": "うちわ"}.get(en.group(2).upper(), "其他")
        return en.group(1).strip(), cat
    m = re.match(r"^(.*?)\s*\[(.*)\]\s*$", h)
    outside, inside = (m.group(1).strip(), m.group(2).strip()) if m else (h, "")
    if inside == "個数":
        inside = ""
    if " - " in outside and not inside:
        item, cat = outside.rsplit(" - ", 1)
        return item.strip(), as_cat(cat) or cat.strip()
    if outside and inside:
        if as_cat(outside):
            return inside, as_cat(outside)
        if as_cat(inside):
            return outside, as_cat(inside)
        return f"{outside} {inside}", "其他"
    text = outside or inside
    return split_item(text) or (text, "其他")


MINI_SLOGAN, MINI_UCHIWA = "ミニスローガンキーホルダー", "ミニうちわキーホルダー"


def parse_header_mo(h):
    """澳门场表头 -> (款式, 日文类别 或 None)。认得的写法：
    「PIGGY - SLOGAN - 100CNY / 120MOP / HKD」「MINI NOT PERSONAL - KEYRING - 50CNY / …」
    「MINI SLOGAN - KEYRING - 50CNY / … [HEARTBEAT]」「SLOGAN - … KEYRING - … [mini black KEYRING]」
    「Daydream UCHIWA - … KEYRING - … [UCHIWA]」「SAMILE - 100CNY / … [個数]」「Wonderland 100CNY / …」
    微店/小红书表：「PIGGY - SLOGAN」「元気 - UCHIWA」「JUNGLE - MINI SLOGAN」「MOCHI - MINI UCHIWA」
    台湾场：「🆕 NOIR - 550 TWD [個数]」（🆕 这类表情符号会去掉）"""
    h = re.sub(r"[^\w\s\-\[\]/*.,:()（）&'+!?♡]", "", h)
    h = re.sub(r"\s+", " ", h).strip()
    h = re.sub(r"\d[\d,.]*\s*(CNY|RMB|MOP|HKD|TWD|NTD)(\s*/\s*(\d[\d,.]*\s*)?(CNY|RMB|MOP|HKD|TWD|NTD))*", "", h, flags=re.I)
    h = re.sub(r"\[\s*個数\s*\]", "", h).strip()
    m = re.match(r"^(.*?)\s*\[(.*)\]\s*$", h)
    outside, inside = (m.group(1), m.group(2).strip()) if m else (h, "")
    up = outside.upper()

    def keyring():  # 方括号外面写了哪种钥匙链
        s, u = "SLOGAN" in up, "UCHIWA" in up
        return SHARED_CAT if s and u else MINI_UCHIWA if u else MINI_SLOGAN

    word = {"SLOGAN": "スローガン", "UCHIWA": "うちわ"}
    if inside:
        last = inside.split(" ")[-1].upper()
        if last in ("SLOGAN", "UCHIWA", "KEYRING"):
            item = inside[: -len(last)].strip() or re.split(r"\s+(SLOGAN|UCHIWA|KEYRING)\b|\s*-", outside, flags=re.I)[0].strip()
            return item, word.get(last) or keyring()
        return inside, keyring()
    parts = [p.strip() for p in outside.split("-")]
    parts = [p for p in parts if p]
    if len(parts) >= 2:
        item, cat = parts[0], parts[1].upper()
        if cat == "MINI SLOGAN":
            return item, MINI_SLOGAN
        if cat == "MINI UCHIWA":
            return item, MINI_UCHIWA
        if cat == "KEYRING":
            return re.sub(r"^MINI\s+", "", item, flags=re.I), MINI_SLOGAN
        if cat in word:
            return item, word[cat]
    return (parts[0] if parts else outside.strip()), None


def norm_date(s):
    m = re.search(r"(\d+)月(\d+)日\s*[\(（]?([^\)）]*)", s)
    if m:
        wd = f"（{m.group(3).strip()}）" if m.group(3).strip() else ""
        return f"{int(m.group(1))}/{int(m.group(2))}{wd}"
    return s.strip() or "未填"


CAT_ZH = {
    "スローガン": "手幅",
    "うちわ": "团扇",
    "ミニスローガンキーホルダー": "小手幅",
    "ミニうちわキーホルダー": "团扇钥匙链",
    SHARED_CAT: "小手幅/团扇钥匙链",
}


def load_products():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "products.json")
    try:
        return json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        return {}


def find_date_col(hdr):
    """取货日期那一栏。题目名字改过也尽量认出来。"""
    if DATE_COL in hdr:
        return hdr.index(DATE_COL)
    for i, h in enumerate(hdr):
        if re.search(r"PICK.?UP|日程|受取|取貨|取货|領取日|领取日", h, re.I):
            return i
    raise RuntimeError(f"表单里找不到取货日期那一栏（原来叫「{DATE_COL}」），可能是题目改了名字或被删了")


def parse_form(name, rows, products):
    hdr = rows[0]
    di = find_date_col(hdr)
    fix = products.get("category", {})
    cols = []
    for i, h in enumerate(hdr):
        if 1 < i < di:
            it, c = parse_header(h)
            cols.append((i, it, fix.get(f"{name}|{it}", c), header_price(h)))
    items = {}
    for _, it, c, price in cols:
        items.setdefault((c, it), {"form": name, "category": c, "item": it, "by_date": {}, "price": None})
        if price:
            items[(c, it)]["price"] = price
    orders, notes = 0, []
    for r in rows[1:]:
        if not any(x.strip() for x in r):
            continue
        orders += 1
        d = norm_date(r[di]) if di < len(r) else "未填"
        for i, it, c, _ in cols:
            v = r[i].strip() if i < len(r) else ""
            nums = [int(float(x)) for x in re.findall(r"\d+(?:\.\d+)?", v)]
            q = max(nums) if nums else 0
            if len(nums) > 1 or (v and not nums):
                notes.append(f"表格第 {rows.index(r) + 1} 行（{r[0]} 提交）的「{c} {it}」填的是「{v}」，现在按 {q} 件算。确认后可以直接在表格里改成正确数字")
            if q:
                bd = items[(c, it)]["by_date"]
                bd[d] = bd.get(d, 0) + q
    imgs = products.get("images", {})
    prices = products.get("prices", {})
    for (c, it), v in items.items():
        v["price"] = (prices.get(f"{name}|{c}|{it}") or prices.get(f"{name}|{it}") or v["price"]
                      or prices.get(f"{name}|{c}") or prices.get(f"{name}|{CAT_ZH.get(c, c)}"))
        v["category"] = CAT_ZH.get(c, c)
        v["img"] = imgs.get(f"{name}|{c}|{it}") or imgs.get(f"{name}|{it}")
    for i, n in enumerate(notes):
        for jp, zh in CAT_ZH.items():
            n = n.replace(f"「{jp} ", f"「{zh} ")
        notes[i] = n
    return {"form": name, "orders": orders, "items": list(items.values()), "notes": notes}


# ---------- 澳门场 ----------
# 三张表单回复表 + 一张手工整理的微店/小红书订单表（都已付款，商品都是 k2 的，合并进 k2 一起算）
MO_SHOP = ("k2", "SHEET_MO_SHOP")
SHOP_INFO = re.compile(r"平台|收件人|昵称|手机|电话|领取时间|日期|备注|remark", re.I)


def mo_item(name, raw, products, region="macau"):
    """表头 -> (日文类别, 统一后的款式名)；认不出来返回 None。"""
    mo = products.get(region, {})
    it, c = parse_header_mo(raw)
    alias = mo.get("alias", {})  # 键可以精确到分类：「表单|日文类别|写法」
    it = alias.get(f"{name}|{c}|{it}") or alias.get(f"{name}|{it}", it)
    # 没写分类、或者只写了「KEYRING」（分不出是小手幅还是团扇钥匙链）时，按设置里的分类
    pm = re.search(r"(\d[\d,]*)\s*(TWD|NTD)", raw, re.I)
    if pm and c is None:  # 台湾场：「PIGGY - 550 TWD」「MINI JUNGLE - 250 TWD」只写了价格，按价格分大小
        small = int(pm.group(1).replace(",", "")) < 400 or bool(re.match(r"MINI\s+", it, re.I))
        it = re.sub(r"^MINI\s+", "", it, flags=re.I)
        it = alias.get(f"{name}|{it}", it)
        ok = (MINI_SLOGAN, MINI_UCHIWA) if small else ("スローガン", "うちわ")
        for k in ([f"{name}|mini|{it}"] if small else []) + [f"{name}|{it}"]:
            for m in (mo.get("category", {}), products.get("category", {})):
                if m.get(k) in ok:
                    return m[k], it
        return ok[0], it  # 没设置的：大的算手幅，小的算小手幅
    if c not in ("スローガン", "うちわ"):
        mini = c in (MINI_SLOGAN, MINI_UCHIWA, SHARED_CAT)  # 已知是钥匙链时，设置里的大手幅/团扇不算
        for m in (mo.get("category", {}), products.get("category", {})):
            v = m.get(f"{name}|{it}")
            if v and not (mini and v not in (MINI_SLOGAN, MINI_UCHIWA)):
                c = v
                break
    return (c, it) if c in CATS else None


def mo_count(rows, di, cols, items, notes, label):
    orders = 0
    for n, r in enumerate(rows[1:], start=2):
        if not any(x.strip() for x in r):
            continue
        d = norm_date(r[di]) if di < len(r) else "未填"
        got = 0
        for i, key in cols:
            v = r[i].strip() if i < len(r) else ""
            nums = [int(float(x)) for x in re.findall(r"\d+(?:\.\d+)?", v)]
            q = max(nums) if nums else 0
            if len(nums) > 1 or (v and not nums):
                notes.append(f"{label}第 {n} 行的「{CAT_ZH.get(key[0], key[0])} {key[1]}」填的是「{v}」，现在按 {q} 件算")
            if q:
                got += q
                bd = items[key]["by_date"]
                bd[d] = bd.get(d, 0) + q
        orders += 1 if got else 0
    return orders


def parse_mo(name, rows, products, items=None, shop=False, region="macau"):
    """澳门场一张表 -> 往 items 里加数量，返回 (订单数, 提醒)。shop=True 是微店/小红书表。"""
    hdr = rows[0]
    if shop:
        di = next((i for i, h in enumerate(hdr) if re.search(r"领取|日期|date", h, re.I)), None)
        if di is None:
            raise RuntimeError("微店/小红书表里找不到「领取时间」那一栏")
        idx = [i for i, h in enumerate(hdr) if h.strip() and not SHOP_INFO.search(h)]
    else:
        di = find_date_col(hdr)
        idx = range(2, di)
    cols, notes = [], []
    for i in idx:
        if not shop and len(hdr[i]) > 60 and not re.search(r"\d\s*(TWD|NTD|CNY|RMB|MOP|HKD|円)|\[", hdr[i]):
            continue  # 表单里的说明文字（例如台湾场 k2 的无料说明），不是款式
        key = mo_item(name, hdr[i], products, region)
        if key and region != "macau" and any(k == key for _, k in cols):
            # 同一个款式名出现两次（台湾场 k2 的两个「PIGGY - 550 TWD」）：第二个算另一种
            other = {"スローガン": "うちわ", "うちわ": "スローガン", MINI_SLOGAN: MINI_UCHIWA, MINI_UCHIWA: MINI_SLOGAN}
            key = (other[key[0]], key[1])
        if not key:
            notes.append(f"{'微店/小红书表' if shop else ''}没认出来的列「{hdr[i][:30]}」，没有算进去")
            continue
        items.setdefault(key, {"form": name, "category": key[0], "item": key[1], "by_date": {}})
        cols.append((i, key))
    return mo_count(rows, di, cols, items, notes, "微店/小红书表" if shop else "表格"), notes


# 各地场次的备货清单：澳门、台湾。表格 ID 都放在 GitHub secrets 里
REGIONS = [
    {"key": "macau", "id": "mo", "label": "澳门场", "out": "stock-mo.html",
     "forms": [("ed95", "SHEET_MO_ED95"), ("k2", "SHEET_MO_K2"), ("unit", "SHEET_MO_UNIT")], "shop": MO_SHOP},
    {"key": "taiwan", "id": "tw", "label": "台湾场", "out": "stock-tw.html",
     "forms": [("ed95", "SHEET_TW_ED95"), ("k2", "SHEET_TW_K2"), ("unit", "SHEET_TW_UNIT")], "shop": None},
]


def region_stock(products, rg):
    """生成某个场次的备货清单（例如 docs/stock-tw.html）。没设置这个场次的表格就跳过。"""
    shop_ = rg["shop"]
    envs = [e for _, e in rg["forms"]] + ([shop_[1]] if shop_ else [])
    ids = {e: sheet_id(os.environ.get(e, "")) for e in envs}
    if not any(ids.values()):
        print(f"没有设置{rg['label']}表格（{'、'.join(envs)}），跳过{rg['label']}备货清单")
        return
    cfg = products.get(rg["key"], {})
    prices, imgs = cfg.get("prices", {}), products.get("images", {})
    # 新款图片：本场设置的优先，没有就用澳门场的（台湾场很多款和澳门一样）
    extra_img = {(x["form"], x["category"], x["item"]): x.get("img")
                 for x in products.get("macau", {}).get("extra", []) + cfg.get("extra", [])}
    forms, errors = [], []
    for name, env in rg["forms"]:
        items, notes, orders = {}, [], 0
        srcs = [(env, False)] + ([(shop_[1], True)] if shop_ and name == shop_[0] else [])
        for e, shop in srcs:
            if not ids[e]:
                if not shop and rg["key"] == "macau":  # 台湾场有的团可能没开单，不算错
                    errors.append(f"{name}：没有设置 {e}")
                continue
            try:
                rows = fetch_csv(ids[e])
                n, ns = parse_mo(name, rows, products, items, shop, rg["key"])
            except Exception as ex:
                errors.append(f"{name}{'（微店/小红书）' if shop else ''}：{ex}")
                continue
            orders += n
            notes += ns
            if any("没认出来的列" in x for x in ns):  # 运行记录里留下表头（只有题目，没有客人信息）
                print(f"{rg['label']} {name} 的表头：", json.dumps(rows[0], ensure_ascii=False), file=sys.stderr)
            if shop:
                notes.insert(0, f"包括微店/小红书的 {n} 单（已付款）")
        if not items:
            continue
        out = []
        for (c, it), v in items.items():
            zh = CAT_ZH.get(c, c)
            v.update(category=zh, price=prices.get(zh),
                     img=imgs.get(f"{name}|{c}|{it}") or imgs.get(f"{name}|{it}") or extra_img.get((name, zh, it)))
            out.append(v)
        forms.append({"form": name, "orders": orders, "items": out, "notes": notes})
    if not forms:
        print(f"{rg['label']}表格都没读到：" + "；".join(errors), file=sys.stderr)
        return
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    title = rg["label"] + "备货清单"
    data = {"updated": now, "forms": forms, "errors": errors, "title": title, "key": "-" + rg["id"],
            "currency": cfg.get("currency", "MOP ").strip() + " "}
    path = os.path.join(os.path.dirname(OUT), rg["out"])
    if write_if_changed(path, build(data).replace("<title>周边备货清单</title>", f"<title>{title}</title>")):
        print(f"已生成 {path}（{now}）")
    for e in errors:
        print(f"警告（{rg['label']}）：" + e, file=sys.stderr)


def build(data, tpl_name="template.html", slot="/*__DATA__*/null"):
    tpl = open(os.path.join(os.path.dirname(OUT), "..", tpl_name), encoding="utf-8").read()
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return tpl.replace(slot, payload)


MACAU_OUT = os.path.join(os.path.dirname(OUT), "menu-mo.html")


def menu_data(forms, products, event=None):
    """给客人看的菜单：只有款式、分类、价格、图片，没有订单数。
    event 是 products.json 里某一场（如 macau）的设置：语言、货币、价格、新款、没货文件。"""
    cfg = products.get("menu", {})
    ev = event or {}
    names, hide = cfg.get("names", {}), set(cfg.get("hide", [])) | set(ev.get("hide", []))
    prices = ev.get("prices")  # 按分类定价；没写就用日本场的日元价
    prices2 = ev.get("prices2", {})  # 第二种货币（澳门场的人民币）
    items, form_ids = [], [f["form"] for f in forms]
    for f in forms:
        for it in f["items"]:
            k = f"{f['form']}|{it['category']}|{it['item']}"
            if k in hide:
                continue
            price = it.get("price") if prices is None else prices.get(it["category"])
            items.append({"form": f["form"], "category": it["category"], "item": it["item"],
                          "name": names.get(k, it["item"]), "price": price, "price2": prices2.get(it["category"]),
                          "img": it.get("img")})
    for x in ev.get("extra", []):  # 这一场才有的新款
        if x["form"] not in form_ids:
            form_ids.append(x["form"])
        items.append({"form": x["form"], "category": x["category"], "item": x["item"], "name": x.get("name", x["item"]),
                      "price": x.get("price", (prices or {}).get(x["category"])),
                      "price2": x.get("price2", prices2.get(x["category"])), "img": x.get("img"), "new": True})
    return {"id": ev.get("id", ""), "lang": ev.get("lang", "ja"), "currency": ev.get("currency", "¥"), "currency2": ev.get("currency2", ""),
            "soldout": ev.get("soldout", "soldout.json"), "forms": form_ids,
            "form_names": {**cfg.get("form_names", {}), **ev.get("form_names", {})}, "items": items}


def write_if_changed(path, html):
    if unchanged(html, path):
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return True


def unchanged(html, path=OUT):
    """和上次生成的网页比，除了更新时间以外是否完全一样（数据和模板都算）。"""
    try:
        old = open(path, encoding="utf-8").read()
    except FileNotFoundError:
        return False
    strip = lambda t: re.sub(r'"updated": "[^"]*"', "", t)
    return strip(old) == strip(html)


def main():
    forms, errors = [], []
    products = load_products()
    for rg in REGIONS:  # 澳门场、台湾场各一页，日本场出错也照样生成
        region_stock(products, rg)
    for name, env in FORMS:
        sid = sheet_id(os.environ.get(env, ""))
        if not sid:
            errors.append(f"{name}：没有设置 {env}")
            continue
        try:
            forms.append(parse_form(name, fetch_csv(sid), products))
        except Exception as e:  # 一张表出错不影响其它表
            errors.append(f"{name}：{e}")
            try:  # 运行记录里留下表头（只有题目名称，没有客人信息），方便查原因
                print(f"{name} 的表头：", json.dumps(fetch_csv(sid)[0], ensure_ascii=False), file=sys.stderr)
            except Exception:
                pass
    if not forms:
        sys.exit("三张表都没读到：" + "；".join(errors))
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    data = {"updated": now, "forms": forms, "errors": errors}
    # 有表格没读到时不动菜单，免得菜单里少了款式
    if not errors:
        menu = menu_data(forms, products)
        macau = menu_data(forms, products, products.get("macau"))
        events = [{"id": "jp", "label": "日本场", "page": "menu.html", "file": "docs/soldout.json", "menu": menu},
                  {"id": "mo", "label": "澳门场", "page": "menu-mo.html", "file": "docs/" + macau["soldout"], "menu": macau}]
        for data_, tpl, out in ((menu, "menu_template.html", MENU_OUT), (macau, "menu_template.html", MACAU_OUT),
                                (events, "admin_template.html", ADMIN_OUT)):
            html = build(data_, tpl, "/*__MENU__*/null")
            if out == MACAU_OUT:  # 网页标题、语言在 JS 跑之前也要是繁体
                html = html.replace('<html lang="ja">', '<html lang="zh-Hant-MO">').replace("<title>グッズメニュー</title>", "<title>周邊菜單</title>")
            if write_if_changed(out, html):
                print(f"已生成 {out}")
    if not write_if_changed(OUT, build(data)):
        print("数据和模板都没有变化，不改网页")
        return
    for e in errors:
        print("警告：" + e, file=sys.stderr)
    print(f"已生成 {OUT}（{now}）")


if __name__ == "__main__":
    main()
