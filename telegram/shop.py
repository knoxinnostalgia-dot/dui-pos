"""Dui Area Telegram store. Python 3.11+, SQLite, no dependencies."""
import os, json, sqlite3, time, base64, re, secrets, urllib.request, urllib.error
from decimal import Decimal, InvalidOperation
from contextlib import suppress
DB = os.getenv("SHOP_DB", "shop.sqlite3")
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN","")
OWNER = int(os.getenv("TELEGRAM_OWNER_ID","0"))
CATEGORIES = ("T-shirts", "Pants", "Outerwear", "Other clothing", "Daily essentials")
def category(p):
    explicit=p.get("shopCategory")
    if explicit in CATEGORIES: return explicit
    n=p["name"].lower()
    if p.get("category")=="Daily essentials": return "Daily essentials"
    if re.search(r"\b(pants|jeans|trousers|shorts|cargo|denim)\b", n): return "Pants"
    if re.search(r"\b(t-shirt|t shirt|tee|tshirt)\b", n): return "T-shirts"
    if re.search(r"\b(jacket|hoodie|coat|sweater|outerwear)\b", n): return "Outerwear"
    return "Other clothing"
def price_minor(price):
    try:
        d=Decimal(str(price))
        if not d.is_finite() or d<0 or d>Decimal("100000000000") or d!=d.quantize(Decimal(".01")): raise ValueError("Invalid price")
        return int(d*100)
    except (InvalidOperation,TypeError): raise ValueError("Invalid price") from None
def money(cents): return f"{cents/100:,.2f}".removesuffix(".00")+" Ks"
def button(text, data): return {"text":text,"callback_data":data}
def keyboard(rows): return {"inline_keyboard":rows}
class ApiError(Exception): pass
class Telegram:
    def __init__(self, token): self.base="https://api.telegram.org/bot"+token+"/"; self.filebase="https://api.telegram.org/file/bot"+token+"/"
    def request(self, method, data=None, photo=None):
        if photo:
            boundary=secrets.token_hex(16)
            parts=[]
            for k,v in (data or {}).items():
                value=json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else str(v)
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'.encode()+value.encode()+b"\r\n")
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="product.jpg"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()+photo+b"\r\n")
            body=b"".join(parts)+f"--{boundary}--\r\n".encode()
            content_type="multipart/form-data; boundary="+boundary
        else:
            body=json.dumps(data or {}).encode(); content_type="application/json"
        req=urllib.request.Request(self.base+method,body,{"Content-Type":content_type})
        try:
            with urllib.request.urlopen(req,timeout=55) as response: result=json.load(response)
        except urllib.error.HTTPError as e: raise ApiError("HTTP "+str(e.code)) from None
        except (OSError,ValueError): raise ApiError("Network error") from None
        if not result.get("ok"): raise ApiError("Telegram rejected request")
        return result["result"]
    def send(self, chat, text, rows=None, photo=None):
        args={"chat_id":chat}
        if rows: args["reply_markup"]=rows if isinstance(rows,dict) else keyboard(rows)
        if isinstance(rows,dict) and "keyboard" in rows:
            args["reply_markup"]={**rows,"keyboard":[[{"text":b} if isinstance(b,str) else b for b in row] for row in rows["keyboard"]]}
        if photo:
            try: return self.request("sendPhoto",{**args,"caption":text[:1000]},photo)
            except ApiError: pass
        payload={**args,"text":text[:3900],"link_preview_options":{"is_disabled":True}}
        try:
            return self.request("sendMessage",payload)
        except ApiError as e:
            if str(e)!="HTTP 400" or not isinstance(rows,list) or not any("url" in b for row in rows for b in row):raise
            payload["reply_markup"]=keyboard([row for row in rows if not any("url" in b for b in row)])
            return self.request("sendMessage",payload)
    def download(self,file_id):
        obj=self.request("getFile",{"file_id":file_id})
        path=obj["file_path"]
        try:
            with urllib.request.urlopen(self.filebase+path,timeout=55) as r: raw=r.read(10_000_001)
        except OSError: raise ApiError("File download failed") from None
        if len(raw)>10_000_000: raise ValueError("Catalog must be under 10 MB")
        return raw
class Shop:
    def __init__(self,tg,db=DB,owner=OWNER):
        self.tg=tg; self.owner=owner
        self.db=sqlite3.connect(db)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY AUTOINCREMENT,sku TEXT UNIQUE NOT NULL,name TEXT NOT NULL,category TEXT NOT NULL,price INTEGER NOT NULL,stock INTEGER NOT NULL,photo BLOB);
        CREATE TABLE IF NOT EXISTS basket(user INTEGER,product INTEGER,qty INTEGER,PRIMARY KEY(user,product));
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT,user INTEGER,status TEXT,created TEXT,total INTEGER,items TEXT);
        CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value TEXT);
        """)
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS staff(uid INTEGER PRIMARY KEY, label TEXT);
        CREATE TABLE IF NOT EXISTS details(oid INTEGER PRIMARY KEY, info TEXT, paid INTEGER DEFAULT 0);
        """)
        self.upgrade()
    def import_catalog(self, raw):
        # Imported JSON is a deliberate public catalog only, never full POS state.
        obj=json.loads(raw); items=obj.get("products") if isinstance(obj,dict) else None
        if not isinstance(items,list) or not items or len(items)>500: raise ValueError("Expected 1–500 products")
        rows=[]; seen=set()
        for p in items:
            sku=str(p["sku"]).strip(); name=str(p["name"]).strip()
            if not sku or not name or len(sku)>64 or len(name)>100 or sku.casefold() in seen: raise ValueError("Invalid or duplicate SKU/name")
            seen.add(sku.casefold()); stock=p["stock"]
            if isinstance(stock,bool) or not isinstance(stock,int) or not 0<=stock<=1000000: raise ValueError("Invalid stock")
            photo=None; img=p.get("image")
            if img:
                if not isinstance(img,str) or not re.match(r"^data:image/(jpeg|png|webp);base64,",img): raise ValueError("Only uploaded JPEG/PNG/WebP photos supported")
                photo=base64.b64decode(img.split(",",1)[1],validate=True)
                if len(photo)>2_000_000: raise ValueError("Image too large")
            rows.append((sku,name,category(p),price_minor(p["price"]),stock,photo))
        with self.db:
            if self.db.execute("SELECT 1 FROM orders WHERE status='pending'").fetchone(): raise ValueError("Resolve pending orders before replacing stock")
            self.db.execute("DELETE FROM basket")
            self.db.execute("DELETE FROM state WHERE key LIKE 'review:%' OR key LIKE 'flow:%' OR key LIKE 'pick:%'")
            self.db.execute("DELETE FROM products")
            self.db.executemany("INSERT INTO products(sku,name,category,price,stock,photo) VALUES(?,?,?,?,?,?)",rows)
        return len(rows)
    def admin_menu(self,uid):
        if not self.is_admin(uid):return
        self.clear_draft(uid)
        count=self.db.execute("SELECT count(*) FROM products").fetchone()[0]
        rows=[[button("➕ Add product","admin:add")],[button("🔄 Restock existing SKU","admin:restock")]]
        if uid==self.owner:
            rows.extend([[button("Import POS catalog","admin:import")],[button("Manage admins","team")],[button("Payment settings","wallet")]])
        self.tg.send(uid,f"Stock management · {count} products",rows+[[button("Shop","home")]])
    def draft(self,uid):
        r=self.db.execute("SELECT value FROM state WHERE key=?",(f"admin:{uid}",)).fetchone()
        return json.loads(r[0]) if r else None
    def save_draft(self,uid,d):
        with self.db:self.db.execute("INSERT OR REPLACE INTO state VALUES(?,?)",(f"admin:{uid}",json.dumps(d,ensure_ascii=False)))
    def clear_draft(self,uid):
        with self.db:self.db.execute("DELETE FROM state WHERE key=?",(f"admin:{uid}",))
    def admin_input(self,uid,m,text,d):
        cancel=[[button("Cancel","admin:menu")]]
        if d["step"]=="wallet" and uid==self.owner:
            if not re.fullmatch(r"[+0-9 ()-]{7,24}", text) or len(re.sub(r"[^0-9]","",text))<7:
                return self.tg.send(uid,"Send a valid wallet phone number.",cancel)
            self.put("wallet:"+d["method"],text)
            self.clear_draft(uid)
            return self.wallet(uid)
        if d["step"]=="import" and uid==self.owner:
            if not m.get("document"):return self.tg.send(uid,"Attach the exported catalog JSON file.",cancel)
            try:n=self.import_catalog(self.tg.download(m["document"]["file_id"]))
            except (ValueError,KeyError,TypeError,ApiError) as e:return self.tg.send(uid,"Import failed: "+str(e)[:120],cancel)
            self.clear_draft(uid)
            return self.tg.send(uid,f"Imported {n} products. Stock snapshot replaced and baskets cleared.",[[button("Manage stock","admin:menu"),button("Shop","home")]])
        step=d["step"]
        if step=="restock_sku":
            p=self.db.execute("SELECT * FROM products WHERE lower(sku)=lower(?)",(text,)).fetchone()
            if not p:return self.tg.send(uid,"SKU not found. Enter an existing SKU.",cancel)
            d.update(sku=p["sku"],step="restock_qty");prompt=f"{p['name']} · current available: {p['stock']}. Enter the number of NEW units to add."
        elif step=="restock_qty":
            if not re.fullmatch(r"\d{1,7}",text) or not 1<=int(text)<=1000000:return self.tg.send(uid,"Enter a positive whole quantity to add.",cancel)
            with self.db:
                p=self.db.execute("SELECT stock FROM products WHERE sku=?",(d["sku"],)).fetchone()
                if not p or p[0]+int(text)>1000000:return self.tg.send(uid,"SKU missing or total stock limit exceeded.",cancel)
                self.db.execute("UPDATE products SET stock=stock+? WHERE sku=?",(int(text),d["sku"]))
                self.db.execute("DELETE FROM state WHERE key=?",(f"admin:{uid}",))
            return self.tg.send(uid,f"Restocked {d['sku']}. Available: {p[0]+int(text)}",[[button("Manage stock","admin:menu"),button("Shop","home")]])
        elif step=="name":
            if not text or len(text)>100:return self.tg.send(uid,"Enter a product name (1–100 characters).",cancel)
            d.update(name=text,step="sku");prompt="Enter the SKU code."
        elif step=="sku":
            if not text or len(text)>64 or self.db.execute("SELECT 1 FROM products WHERE lower(sku)=lower(?)",(text,)).fetchone():return self.tg.send(uid,"Enter a unique SKU (1–64 characters).",cancel)
            d.update(sku=text,step="category");self.save_draft(uid,d)
            return self.tg.send(uid,"Choose the product category.",[[button(cat,f"admin:cat:{i}")] for i,cat in enumerate(CATEGORIES)]+cancel)
        elif step=="category":
            return self.tg.send(uid,"Tap a category.",[[button(cat,f"admin:cat:{i}")] for i,cat in enumerate(CATEGORIES)]+cancel)
        elif step=="price":
            try:d["price"]=price_minor(text)
            except ValueError:return self.tg.send(uid,"Enter a valid price in Myanmar kyat, e.g. 25000.",cancel)
            d["step"]="stock";prompt="Enter how many units are available."
        elif step=="stock":
            if not re.fullmatch(r"\d{1,7}",text) or int(text)>1000000:return self.tg.send(uid,"Enter a whole stock quantity from 0 to 1000000.",cancel)
            d.update(stock=int(text),step="photo");self.save_draft(uid,d)
            return self.tg.send(uid,"Send a product photo, or skip.",[[button("Skip photo","admin:skip")]]+cancel)
        elif step=="photo":
            if not m.get("photo"):return self.tg.send(uid,"Send a photo or tap Skip photo.",[[button("Skip photo","admin:skip")]]+cancel)
            try:photo=self.tg.download(m["photo"][-1]["file_id"])
            except (ValueError,ApiError):return self.tg.send(uid,"Could not download the photo. Try a smaller photo.",cancel)
            if len(photo)>2_000_000:return self.tg.send(uid,"Photo too large. Send one under 2 MB.",cancel)
            return self.finish_product(uid,d,photo)
        else:return self.admin_menu(uid)
        self.save_draft(uid,d)
        return self.tg.send(uid,prompt,cancel)
    def finish_product(self,uid,d,photo=None):
        if not self.is_admin(uid) or d.get("step")!="photo":return
        with self.db:
            if self.db.execute("SELECT 1 FROM products WHERE lower(sku)=lower(?)",(d["sku"],)).fetchone():
                self.db.execute("DELETE FROM state WHERE key=?",(f"admin:{uid}",))
                return self.tg.send(uid,"SKU already exists. No product added.",[[button("Manage stock","admin:menu")]])
            self.db.execute("INSERT INTO products(sku,name,category,price,stock,photo) VALUES(?,?,?,?,?,?)",(d["sku"],d["name"],d["category"],d["price"],d["stock"],photo))
            self.db.execute("DELETE FROM state WHERE key=?",(f"admin:{uid}",))
        self.tg.send(uid,f"Product added: {d['name']} · {d['sku']}\nAvailable: {d['stock']}",[[button("Add another product","admin:add"),button("Shop","home")]])
    def change(self,uid,pid,delta):
        with self.db:
            p=self.db.execute("SELECT stock FROM products WHERE id=?",(pid,)).fetchone()
            if not p: return False
            r=self.db.execute("SELECT qty FROM basket WHERE user=? AND product=?",(uid,pid)).fetchone()
            qty=(r[0] if r else 0)+delta
            if delta>0 and qty>p[0]: return False
            if not r and delta>0 and self.db.execute("SELECT COUNT(*) FROM basket WHERE user=?",(uid,)).fetchone()[0]>=20: return False
            self.db.execute("DELETE FROM state WHERE key=?", (f"review:{uid}",))
            if qty<=0: self.db.execute("DELETE FROM basket WHERE user=? AND product=?",(uid,pid))
            else: self.db.execute("INSERT OR REPLACE INTO basket VALUES(?,?,?)",(uid,pid,qty))
        return True
    def checkout(self,uid,info=None):
        # Single instance; transaction rechecks and reserves stock before recording order.
        try:
            self.db.execute("BEGIN IMMEDIATE")
            rows=self.db.execute("SELECT p.*,b.qty FROM basket b JOIN products p ON p.id=b.product WHERE b.user=?",(uid,)).fetchall()
            if not rows or any(p["qty"]>p["stock"] for p in rows): self.db.rollback();return None
            items=[{"sku":p["sku"],"name":p["name"],"qty":p["qty"],"price":p["price"]} for p in rows]
            total=sum(p["qty"]*p["price"] for p in rows)
            for p in rows:self.db.execute("UPDATE products SET stock=stock-? WHERE id=?",(p["qty"],p["id"]))
            id=self.db.execute("INSERT INTO orders(user,status,created,total,items) VALUES(?,'pending',datetime('now'),?,?)",(uid,total,json.dumps(items,ensure_ascii=False))).lastrowid
            if info:
                self.db.execute("INSERT INTO details(oid,info) VALUES(?,?)",(id,json.dumps(info,ensure_ascii=False)))
            self.db.execute("DELETE FROM state WHERE key=?",(f"flow:{uid}",))
            self.db.execute("DELETE FROM basket WHERE user=?",(uid,))
            self.db.commit()
        except Exception:self.db.rollback();raise
        return id,total
    def resolve(self,id,accept):
        with self.db:
            row=self.db.execute("SELECT * FROM orders WHERE id=? AND status='pending'",(id,)).fetchone()
            if not row:return None
            if not accept:
                for p in json.loads(row["items"]):self.db.execute("UPDATE products SET stock=stock+? WHERE sku=?",(p["qty"],p["sku"]))
            self.db.execute("UPDATE orders SET status=? WHERE id=?",("accepted" if accept else "cancelled",id))
        return row["user"]
    def get(self,key,default=None):
        row=self.db.execute("SELECT value FROM state WHERE key=?",(key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self,key,value):
        with self.db:
            if value is None:
                self.db.execute("DELETE FROM state WHERE key=?",(key,))
            else:
                self.db.execute("INSERT OR REPLACE INTO state VALUES(?,?)",(key,json.dumps(value,ensure_ascii=False)))

    def upgrade(self):
        # Runs only at the first schema upgrade, with explicit operator opt-in.
        if self.get("schema3"):return
        with self.db:
            counts={}
            if self.owner and os.getenv("DUI_RESET_LEGACY")=="owner-tests-v3":
                other=self.db.execute("SELECT 1 FROM orders WHERE user<>? UNION SELECT 1 FROM basket WHERE user<>?",(self.owner,self.owner)).fetchone()
                if other:
                    for r in self.db.execute("SELECT items FROM orders WHERE user=? AND status='pending'",(self.owner,)):
                        for p in json.loads(r[0]):
                            self.db.execute("UPDATE products SET stock=stock+? WHERE sku=?",(p["qty"],p["sku"]))
                else:
                    counts["products"]=self.db.execute("DELETE FROM products").rowcount
                counts["shared_activity"]=bool(other)
                counts["orders"]=self.db.execute("DELETE FROM orders WHERE user=?",(self.owner,)).rowcount
                counts["basket_lines"]=self.db.execute("DELETE FROM basket WHERE user=?",(self.owner,)).rowcount
                counts["drafts"]=self.db.execute("DELETE FROM state WHERE key IN (?,?)",(f"admin:{self.owner}",f"review:{self.owner}")).rowcount
            self.db.execute("INSERT INTO state VALUES('schema3','true')")
        if counts:print("Legacy owner test cleanup committed",json.dumps(counts),flush=True)

    def is_admin(self,uid):
        return bool(uid and (uid==self.owner or self.db.execute("SELECT 1 FROM staff WHERE uid=?",(uid,)).fetchone()))

    def admins(self):
        return ([self.owner] if self.owner else [])+[r[0] for r in self.db.execute("SELECT uid FROM staff")]

    def translator(self,uid):
        my=self.get(f"lang:{uid}")=="my"
        return lambda en,mm: mm if my else en

    def language(self,uid):
        self.tg.send(uid,"Dui Area 🖤\nChoose your language · ဘာသာစကား ရွေးပါ",[[button("English","lang:en"),button("မြန်မာ","lang:my")]])

    def keys(self,uid):
        t=self.translator(uid)
        rows=[[t("🛍 Shop","🛍 ဈေးဝယ်မယ်"),t("🛒 My basket","🛒 ဈေးခြင်း")],
              [t("📦 My orders","📦 ကျွန်ုပ်၏အမှာစာများ"),"🌐 English / မြန်မာ"],
              [t("💬 Support","💬 အကူအညီ")]]
        if self.is_admin(uid):rows.append(["📦 Manage stock","📋 Orders"])
        if uid==self.owner:rows.append(["👥 Manage admins"])
        return {"keyboard":rows,"resize_keyboard":True,"is_persistent":True}

    def quick_menu(self,uid):
        t=self.translator(uid)
        self.tg.send(uid,t("Welcome to Dui Area! 🖤","Dui Area မှ ကြိုဆိုပါတယ်။ 🖤"),self.keys(uid))
        self.menu(uid)

    def menu(self,uid,note=""):
        t=self.translator(uid)
        labels=t(CATEGORIES,("တီရှပ်","ဘောင်းဘီ","အပေါ်ထပ်","အခြားအဝတ်အစား","နေ့စဉ်သုံးပစ္စည်း"))
        counts=dict(self.db.execute("SELECT category,count(*) FROM products WHERE stock>0 GROUP BY category"))
        choices=[button(f"{labels[i]} · {counts[c]}",f"cat:{i}:0") for i,c in enumerate(CATEGORIES) if c in counts]
        rows=[choices[i:i+2] for i in range(0,len(choices),2)]
        rows.append([button(t("🛒 My basket","🛒 ဈေးခြင်း"),"basket"),button(t("My orders","အမှာစာများ"),"mine:0")])
        rows.append([button("🌐 English / မြန်မာ","lang")])
        if self.is_admin(uid):rows.append([button("📦 Manage stock","admin:menu"),button("📋 Orders","orders:0")])
        prompt=t("Choose a collection.","အမျိုးအစား ရွေးပါ။") if choices else t("No products in stock yet.","လောလောဆယ် ပစ္စည်းမရှိသေးပါ။")
        self.tg.send(uid,note+prompt,rows)

    def listing(self,uid,idx,page,note=""):
        t=self.translator(uid)
        items=self.db.execute("SELECT id,name,sku,price FROM products WHERE category=? AND stock>0 ORDER BY name,sku LIMIT 7 OFFSET ?",(CATEGORIES[idx],6*page)).fetchall()
        if not items:return self.menu(uid,note)
        rows=[[button(f"{p['name'][:32]} · {p['sku'][:16]} · {money(p['price'])}",f"view:{p['id']}:{page}")] for p in items[:6]]
        nav=[]
        if page:nav.append(button("‹",f"cat:{idx}:{page-1}"))
        if len(items)>6:nav.append(button("›",f"cat:{idx}:{page+1}"))
        if nav:rows.append(nav)
        rows.append([button(t("All categories","အမျိုးအစားအားလုံး"),"home"),button(t("🛒 Basket","🛒 ဈေးခြင်း"),"basket")])
        self.tg.send(uid,note+t("Choose an item to see its photo and details.","ဓာတ်ပုံနှင့် အသေးစိတ်ကြည့်ရန် ပစ္စည်းရွေးပါ။"),rows)

    def product(self,uid,pid,page):
        t=self.translator(uid)
        p=self.db.execute("SELECT * FROM products WHERE id=? AND stock>0",(pid,)).fetchone()
        if not p:return self.menu(uid,t("Sold out. ","ပစ္စည်းကုန်ပါပြီ။ "))
        idx=CATEGORIES.index(p["category"])
        nonce=secrets.token_hex(8)
        self.put(f"pick:{uid}",[nonce,pid,page])
        self.tg.send(uid,f"{p['name']}\nSKU · {p['sku']}\n{money(p['price'])}\n"+t("Available","လက်ကျန်")+f" · {p['stock']}\n"+
            t("Buy adds one to your basket.","ဝယ်မယ်ကို နှိပ်ရင် ဈေးခြင်းထဲ တစ်ခုထည့်ပေးပါမယ်။"),
            [[button(t("Buy","ဝယ်မယ်"),"buy:"+nonce),button(t("Back","နောက်သို့"),f"cat:{idx}:{page}")]],p["photo"])

    def lines(self,uid):
        return self.db.execute("SELECT p.id,p.name,p.sku,p.price,p.stock,b.qty FROM basket b JOIN products p ON b.product=p.id WHERE b.user=? ORDER BY p.id",(uid,)).fetchall()

    def summary(self,items):
        return "\n".join(f"{p['name'][:32]} · {p['sku']} × {p['qty']} · {money(p['price']*p['qty'])}" for p in items)

    def basket(self,uid):
        t=self.translator(uid)
        items=self.lines(uid)
        rows=[[button(t("Continue shopping","ဆက်ဝယ်မယ်"),"home")]]
        if not items:return self.tg.send(uid,t("Your basket is empty.","ဈေးခြင်းထဲမှာ ပစ္စည်းမရှိသေးပါ။"),rows)
        total=sum(p["qty"]*p["price"] for p in items)
        msg=t("Your basket","ဈေးခြင်း")+"\n"+self.summary(items)+"\n"+t("Subtotal","စုစုပေါင်း")+" · "+money(total)
        if all(p["qty"]<=p["stock"] for p in items):
            rows.insert(0,[button(t("Checkout","အော်ဒါတင်မယ်"),"review")])
        else:msg+="\n"+t("Stock changed. Remove unavailable items.","လက်ကျန်ပြောင်းသွားပါပြီ။ မရနိုင်တဲ့ ပစ္စည်းကို ဖယ်ပါ။")
        rows.extend([[button(t("Remove ","ဖယ်ရန် ")+p["sku"],f"remove:{p['id']}")] for p in items])
        self.tg.send(uid,msg,rows)

    def drop_flow(self,uid):
        self.put(f"flow:{uid}",None)

    def begin(self,uid):
        t=self.translator(uid)
        if not self.owner or not self.lines(uid):return self.basket(uid)
        self.put(f"flow:{uid}",{"step":"name","nonce":secrets.token_hex(8),"at":time.time()})
        self.tg.send(uid,t("Enter the recipient’s name. On confirmation, shop admins receive your name, phone, address and Telegram profile for delivery.",
            "လက်ခံမည့်သူအမည် ရေးပါ။ အတည်ပြုပြီးပါက ဆိုင်တာဝန်ခံများက ပို့ဆောင်ရန် သင့်အမည်၊ ဖုန်း၊ လိပ်စာနှင့် Telegram အကောင့်ကို မြင်ရပါမယ်။"),
            [[button(t("Back","နောက်သို့"),"basket")]])

    def intake(self,uid,m,text,d):
        t=self.translator(uid)
        back=[[button(t("Cancel","ပယ်ဖျက်မယ်"),"basket")]]
        if d["step"]=="name":
            if not 1<=len(text)<=80:return self.tg.send(uid,t("Enter a name up to 80 characters.","အမည်ကို စာလုံး ၈၀ အောက် ရေးပါ။"),back)
            d.update(name=" ".join(text.split()),step="phone")
            self.put(f"flow:{uid}",d)
            return self.tg.send(uid,t("Enter a phone number or share your own contact.","ဖုန်းနံပါတ် ရိုက်ထည့်ပါ သို့မဟုတ် မိမိဖုန်းနံပါတ်ကို မျှဝေပါ။"),
                {"keyboard":[[{"text":t("Share my number","ဖုန်းနံပါတ် မျှဝေမယ်"),"request_contact":True}],[t("🛒 My basket","🛒 ဈေးခြင်း")]],"resize_keyboard":True,"one_time_keyboard":True})
        if d["step"]=="phone":
            c=m.get("contact",{})
            raw=c.get("phone_number","") if c and c.get("user_id")==uid else text
            phone=re.sub(r"[ ()-]","",raw)
            if not re.fullmatch(r"\+?\d{7,15}",phone):return self.tg.send(uid,t("Enter a valid phone number.","ဖုန်းနံပါတ် မှန်ကန်စွာ ထည့်ပါ။"),back)
            d.update(phone=phone,step="address")
            self.put(f"flow:{uid}",d)
            return self.tg.send(uid,t("Enter the full delivery address, including township and city.","မြို့နယ်နှင့် မြို့အပါအဝင် ပို့ဆောင်ရမည့် လိပ်စာအပြည့်အစုံ ရေးပါ။"),self.keys(uid))
        if d["step"]=="address":
            if not 4<=len(text)<=320:return self.tg.send(uid,t("Enter an address of 4–320 characters.","လိပ်စာကို စာလုံး ၄ မှ ၃၂၀ အတွင်း ရေးပါ။"),back)
            d.update(address=" ".join(text.split()),step="pay")
            self.put(f"flow:{uid}",d)
            return self.tg.send(uid,t("Choose payment. Wallet transfers are verified manually. Never send a PIN or OTP.","ငွေပေးချေမှု ရွေးပါ။ ငွေလွှဲမှုကို ဆိုင်မှ စစ်ဆေးပါမယ်။ PIN သို့မဟုတ် OTP မပို့ပါနှင့်။"),
                [[button(k,"pay:"+k+":"+d["nonce"]) for k in ("KBZPay","WavePay")],[button(t("Cash on delivery","ပစ္စည်းရောက်မှ ငွေချေမယ်"),"pay:COD:"+d["nonce"])]]+back)
        self.tg.send(uid,t("Use the buttons above to continue.","အပေါ်က ခလုတ်များကို နှိပ်ပါ။"),back)

    def payment(self,uid,d,method):
        t=self.translator(uid)
        d.update(step="confirm",method=method)
        items=self.lines(uid)
        if not items:return self.basket(uid)
        total=sum(p["qty"]*p["price"] for p in items)
        self.put(f"flow:{uid}",d)
        msg=t("Review order","အမှာစာ စစ်ဆေးပါ")+"\n"+self.summary(items)+"\n"+t("Subtotal","စုစုပေါင်း")+" · "+money(total)
        msg+=f"\n{d['name']} · {d['phone']}\n{d['address']}\n"+self.method(uid,method)
        msg+="\n"+t("Delivery fees are separate. No payment is taken now. Wait for the shop to confirm.","ပို့ခ သီးခြားပါ။ ယခု ငွေမဖြတ်ပါ။ ဆိုင်မှ အတည်ပြုသည်အထိ စောင့်ပါ။")
        self.tg.send(uid,msg,[[button(t("Confirm order","အမှာစာ အတည်ပြုမယ်"),"checkout:"+d["nonce"])],
            [button(t("Edit details","အချက်အလက် ပြင်မယ်"),"review"),button(t("Back","နောက်သို့"),"basket")]])

    def method(self,uid,method):
        return self.translator(uid)("Cash on delivery","ပစ္စည်းရောက်မှ ငွေချေမယ်") if method=="COD" else method

    def account(self,sender):
        name=" ".join((sender.get("first_name","")+" "+sender.get("last_name","")).split())[:100]
        username=sender.get("username","")
        return f"{name} "+(f"@{username} " if username else "")+f"· ID {sender['id']}"

    def place(self,uid,d,sender):
        t=self.translator(uid)
        info={k:d[k] for k in ("name","phone","address","method")}
        info["account"]=self.account(sender)
        info["username"]=sender.get("username","")
        result=self.checkout(uid,info)
        if not result:
            self.drop_flow(uid)
            return self.tg.send(uid,t("Stock changed. Check your basket.","လက်ကျန် ပြောင်းသွားပါပြီ။ ဈေးခြင်းကို ပြန်စစ်ပါ။"),[[button(t("Basket","ဈေးခြင်း"),"basket")]])
        oid,total=result
        for admin in self.admins():
            try:self.order_card(admin,oid,True)
            except ApiError:print("Admin notification failed",flush=True)
        self.tg.send(uid,t("Thank you for shopping with Dui Area! Your order is pending.","Dui Area မှာ ဝယ်ယူအားပေးတဲ့အတွက် ကျေးဇူးတင်ပါတယ်။ အတည်ပြုရန် စောင့်နေပါတယ်။")+f"\n#{oid} · {money(total)}",
            [[button(t("Track order","အမှာစာ ကြည့်မယ်"),f"receipt:{oid}"),button(t("Shop","ဈေးဝယ်မယ်"),"home")]])

    def status(self,uid,s):
        return self.translator(uid)(dict(pending="Pending",accepted="Accepted",cancelled="Rejected",shipped="Out for delivery",delivered="Delivered"),
            dict(pending="အတည်ပြုရန် စောင့်နေဆဲ",accepted="လက်ခံပြီး",cancelled="လက်မခံပါ",shipped="ပို့ဆောင်နေပါပြီ",delivered="ပို့ဆောင်ပြီး"))[s]

    def history(self,uid,mode,page):
        if mode!="mine" and not self.is_admin(uid):return
        t=self.translator(uid)
        where={"mine":"WHERE user=?","orders":"WHERE status IN ('pending','accepted','shipped')","all":""}[mode]
        args=(uid,page*8) if mode=="mine" else (page*8,)
        records=self.db.execute("SELECT id,status,total FROM orders "+where+" ORDER BY id DESC LIMIT 9 OFFSET ?",args).fetchall()
        rows=[]
        for r in records[:8]:
            action="receipt" if mode=="mine" else "manage"
            rows.append([button(f"#{r['id']} · {self.status(uid,r['status'])} · {money(r['total'])}",f"{action}:{r['id']}")])
        nav=[]
        if page:nav.append(button("‹",f"{mode}:{page-1}"))
        if len(records)>8:nav.append(button("›",f"{mode}:{page+1}"))
        if nav:rows.append(nav)
        if mode!="mine":rows.append([button("Order history","all:0"),button("Active orders","orders:0")])
        rows.append([button(t("Shop","ဈေးဝယ်မယ်"),"home")])
        title=t("My orders","ကျွန်ုပ်၏အမှာစာများ") if mode=="mine" else ("Active orders" if mode=="orders" else "Order history")
        self.tg.send(uid,title if records else t("No orders here yet.","အမှာစာမရှိသေးပါ။"),rows)

    def order_card(self,uid,oid,staff=False):
        if staff and not self.is_admin(uid):return
        row=self.db.execute("SELECT o.*,d.info,d.paid FROM orders o LEFT JOIN details d ON d.oid=o.id WHERE o.id=?",(oid,)).fetchone()
        if not row or (not staff and row["user"]!=uid):return
        t=self.translator(uid)
        d=json.loads(row["info"] or "{}")
        s=row["status"]
        msg=f"#{oid} · {self.status(uid,s)} · {row['created']} UTC\n"+self.summary(json.loads(row["items"]))
        msg+="\n"+t("Subtotal","စုစုပေါင်း")+" · "+money(row["total"])
        rows=[]
        if d:
            msg+="\n"+self.method(uid,d["method"])+" · "+(t("Paid","ငွေရပြီး") if row["paid"] else t("Payment unconfirmed","ငွေရရှိမှု အတည်မပြုရသေး"))
            msg+=f"\n{d['name']} · {d['phone']}\n{d['address']}"
        if staff:
            msg+="\nTelegram · "+d.get("account",str(row["user"]))
            if s=="pending":rows.append([button("✅ Accept",f"accept:{oid}"),button("❌ Reject",f"reject:{oid}")])
            if s=="accepted":rows.append([button("Out for delivery",f"ship:{oid}")])
            if s=="shipped":rows.append([button("Delivered",f"deliver:{oid}")])
            if d and not row["paid"] and s in ("accepted","shipped","delivered"):
                rows.append([button("Confirm payment received",f"paid:{oid}")])
            rows.append([{"text":"Open Telegram profile","url":f"tg://user?id={row['user']}"}])
            rows.append([button("Active orders","orders:0"),button("History","all:0")])
        else:
            if d and s in ("accepted","shipped") and d["method"]!="COD" and not row["paid"]:
                number=self.get("wallet:"+d["method"])
                msg+="\n"+t("Confirm the total including delivery with the shop before transferring.","ငွေမလွှဲမီ ပို့ခအပါအဝင် စုစုပေါင်းငွေကို ဆိုင်နှင့် အတည်ပြုပါ။")
                if number:msg+=f"\n{d['method']} · {number}"
                else:msg+="\n"+t("Wait for the shop’s payment details.","ဆိုင်မှ ငွေလွှဲရန် အချက်အလက်ပေးသည်အထိ စောင့်ပါ။")
            if s=="cancelled":msg+="\n"+t("Sorry, we couldn’t accept this order.","တောင်းပန်ပါတယ်။ ဒီအမှာစာကို လက်မခံနိုင်ပါ။")
            if s=="delivered":msg+="\n"+t("Thank you for your purchase!","ဝယ်ယူအားပေးတဲ့အတွက် ကျေးဇူးတင်ပါတယ်။")
            rows.append([button(t("My orders","အမှာစာများ"),"mine:0"),button(t("Shop","ဈေးဝယ်မယ်"),"home")])
        self.tg.send(uid,msg,rows)

    def decide(self,uid,action,oid):
        if not self.is_admin(uid):return
        customer=None
        if action in ("accept","reject"):
            customer=self.resolve(oid,action=="accept")
        else:
            with self.db:
                if action=="paid":
                    changed=self.db.execute("UPDATE details SET paid=1 WHERE oid=? AND paid=0 AND EXISTS (SELECT 1 FROM orders WHERE id=? AND status IN ('accepted','shipped','delivered'))",(oid,oid))
                else:
                    before,after={"ship":("accepted","shipped"),"deliver":("shipped","delivered")}[action]
                    changed=self.db.execute("UPDATE orders SET status=? WHERE id=? AND status=?",(after,oid,before))
                if changed.rowcount:customer=self.db.execute("SELECT user FROM orders WHERE id=?",(oid,)).fetchone()[0]
        if not customer:
            self.tg.send(uid,"This action is no longer available.")
            return self.order_card(uid,oid,True)
        try:self.order_card(customer,oid)
        except ApiError:self.tg.send(uid,"Order updated. Customer notification failed.")
        for admin in self.admins():
            with suppress(ApiError):self.order_card(admin,oid,True)

    def wallet(self,uid):
        if uid!=self.owner:return
        rows=[[button(k+" · "+self.get("wallet:"+k,"Set number"),"wallet:"+k)] for k in ("KBZPay","WavePay")]
        self.tg.send(uid,"Choose a wallet to set its receiving phone number. Buyers see it after acceptance. Verify transfers yourself.",rows+[[button("Back","admin:menu")]])

    def team(self,uid):
        if uid!=self.owner:return
        rows=[[button("Invite admin","invite")]]
        for r in self.db.execute("SELECT uid,label FROM staff"):
            rows.append([button(f"Remove · {r['label'][:28]} · {r['uid']}",f"revoke:{r['uid']}")])
        self.tg.send(uid,"Admins can manage stock, view customer details and handle orders. Only you can manage admins, payment numbers and catalog imports.",rows+[[button("Back","home")]])

    def join(self,uid,sender,token):
        invite=self.get("invite",{})
        if self.is_admin(uid):return self.quick_menu(uid)
        if not token or token!=invite.get("token") or time.time()>invite.get("until",0) or "uid" in invite:
            return self.tg.send(uid,"Invitation expired or already used.")
        invite.update(uid=uid,label=self.account(sender))
        self.put("invite",invite)
        self.tg.send(self.owner,"Admin access requested\n"+invite["label"]+"\nApprove only if you recognize this account.",
            [[button("Approve admin","grant:"+token),button("Decline","deny:"+token)]])
        self.tg.send(uid,"Waiting for the owner's approval.")

    def access(self,uid,data):
        if uid!=self.owner:return
        if data=="team":return self.team(uid)
        if data=="invite":
            token=secrets.token_urlsafe(16)
            self.put("invite",dict(token=token,until=time.time()+900))
            return self.tg.send(uid,"Open this private link on the second account within 15 minutes and tap Start. Then approve that account here.\nhttps://t.me/DuiAreaBot?start=staff_"+token,[[button("Cancel invitation","withdraw")]])
        if data=="withdraw":
            self.put("invite",None)
            return self.team(uid)
        action,ref=data.split(":",1)
        if action in ("grant","deny"):
            d=self.get("invite",{})
            if ref!=d.get("token") or not d.get("uid") or time.time()>d["until"]:return self.tg.send(uid,"Invitation expired. Create another one.")
            self.put("invite",None)
            if action=="grant":
                with self.db:self.db.execute("INSERT OR REPLACE INTO staff VALUES(?,?)",(d["uid"],d["label"]))
                with suppress(ApiError):self.quick_menu(d["uid"])
            else:
                with suppress(ApiError):self.tg.send(d["uid"],"Access declined.")
            return self.team(uid)
        target=int(ref)
        if target==self.owner or not self.is_admin(target):return
        if action=="revoke":return self.tg.send(uid,f"Remove admin access for ID {target}?",[[button("Remove",f"removeadmin:{target}"),button("Cancel","team")]])
        if action=="removeadmin":
            with self.db:self.db.execute("DELETE FROM staff WHERE uid=?",(target,))
            self.clear_draft(target)
            with suppress(ApiError):self.quick_menu(target)
            self.team(uid)

    def handle(self,u):
        q=u.get("callback_query")
        m=u.get("message") or (q or {}).get("message") or {}
        sender=(q or m).get("from",{})
        uid=sender.get("id")
        if not uid or m.get("chat",{}).get("type")!="private" or m["chat"]["id"]!=uid:return
        t=self.translator(uid)
        d=self.get(f"flow:{uid}",{})
        if d and time.time()-d.get("at",0)>1800:
            self.drop_flow(uid)
            d={}
        if q:
            data=q.get("data","")
            with suppress(ApiError):self.tg.request("answerCallbackQuery",{"callback_query_id":q["id"]})
            if data.startswith("admin:"):
                if not self.is_admin(uid):return
                self.drop_flow(uid)
                if data=="admin:menu":return self.admin_menu(uid)
                if data=="admin:add":
                    self.save_draft(uid,{"step":"name"})
                    return self.tg.send(uid,"Enter the product name.",[[button("Cancel","admin:menu")]])
                if data=="admin:restock":
                    self.save_draft(uid,{"step":"restock_sku"})
                    return self.tg.send(uid,"Enter the SKU to restock.",[[button("Cancel","admin:menu")]])
                if data=="admin:import" and uid==self.owner:
                    self.save_draft(uid,{"step":"import"})
                    return self.tg.send(uid,"Attach your exported Dui POS catalog JSON. This replaces the catalog and clears baskets; pending orders must be resolved first.",[[button("Cancel","admin:menu")]])
                d=self.draft(uid)
                if d and d["step"]=="category" and re.fullmatch(r"admin:cat:[0-4]",data):
                    d.update(category=CATEGORIES[int(data[-1])],step="price");self.save_draft(uid,d)
                    return self.tg.send(uid,"Enter the price in Myanmar kyat, e.g. 25000.",[[button("Cancel","admin:menu")]])
                if d and d["step"]=="photo" and data=="admin:skip":return self.finish_product(uid,d)
                return
            if data in ("team","invite","withdraw") and uid==self.owner:
                self.clear_draft(uid)
                self.drop_flow(uid)
                return self.access(uid,data)
            if re.fullmatch(r"(grant|deny):[\w-]{22}|(revoke|removeadmin):\d{1,16}",data):
                return self.access(uid,data)
            if uid==self.owner and data=="wallet":return self.wallet(uid)
            if uid==self.owner and data in ("wallet:WavePay","wallet:KBZPay"):
                self.drop_flow(uid)
                self.save_draft(uid,dict(step="wallet",method=data.split(":")[1]))
                return self.tg.send(uid,"Enter the receiving phone number only. Never send a PIN or OTP.",[[button("Cancel","admin:menu")]])
            if re.fullmatch(r"(accept|reject|ship|deliver|paid):\d{1,12}",data):
                action,oid=data.split(":")
                return self.decide(uid,action,int(oid))
            if re.fullmatch(r"(manage|receipt):\d{1,12}",data):
                return self.order_card(uid,int(data.split(":")[1]),data.startswith("manage:"))
            if data.startswith(("pay:","checkout:")):
                if d and data.endswith(":"+d["nonce"]):
                    if d["step"]=="pay" and re.fullmatch(r"pay:(COD|KBZPay|WavePay):\w{16}",data):
                        return self.payment(uid,d,data.split(":")[1])
                    if d["step"]=="confirm" and data=="checkout:"+d["nonce"]:
                        return self.place(uid,d,sender)
                return self.tg.send(uid,t("This confirmation expired.","အတည်ပြုချိန် ကျော်သွားပါပြီ။"),[[button(t("Basket","ဈေးခြင်း"),"basket")]])
            if d:
                self.drop_flow(uid)
                if d["step"]=="phone":self.tg.send(uid,t("Checkout cancelled.","အော်ဒါတင်ခြင်းကို ပယ်ဖျက်ပါပြီ။"),self.keys(uid))
            if self.is_admin(uid):self.clear_draft(uid)
            pick=self.get(f"pick:{uid}")
            if pick:self.put(f"pick:{uid}",None)
            if data=="lang":return self.language(uid)
            if data in ("lang:en","lang:my"):
                self.put(f"lang:{uid}",data[5:])
                return self.quick_menu(uid)
            if data=="home":return self.menu(uid)
            if data=="basket":return self.basket(uid)
            if data=="review":return self.begin(uid)
            if re.fullmatch(r"(mine|all|orders):\d{1,8}",data):
                mode,page=data.split(":")
                return self.history(uid,mode,int(page))
            if re.fullmatch(r"cat:[0-4]:\d{1,6}",data):
                _,idx,page=data.split(":")
                return self.listing(uid,int(idx),int(page))
            if re.fullmatch(r"view:\d{1,12}:\d{1,6}",data):
                _,pid,page=data.split(":")
                return self.product(uid,int(pid),int(page))
            if pick and data=="buy:"+pick[0]:
                _,pid,page=pick
                p=self.db.execute("SELECT category,name FROM products WHERE id=?",(pid,)).fetchone()
                if not p:return self.menu(uid)
                note=(p["name"]+t(" added to basket."," ကို ဈေးခြင်းထဲ ထည့်ပြီးပါပြီ။")) if self.change(uid,pid,1) else t("No more available or basket full.","လက်ကျန်မရှိတော့ပါ သို့မဟုတ် ဈေးခြင်းပြည့်နေပါပြီ။")
                return self.listing(uid,CATEGORIES.index(p["category"]),page,note+"\n")
            if re.fullmatch(r"remove:\d{1,12}",data):
                with self.db:self.db.execute("DELETE FROM basket WHERE user=? AND product=?",(uid,int(data[7:])))
                return self.basket(uid)
            return self.menu(uid)

        text=m.get("text","").strip()
        if text=="/id":return self.tg.send(uid,f"Telegram ID · {uid}")
        if re.fullmatch(r"/start staff_[\w-]{22}",text):return self.join(uid,sender,text[13:])
        commands={"🛍 Shop":"/shop","🛍 ဈေးဝယ်မယ်":"/shop","🛒 My basket":"/basket","🛒 ဈေးခြင်း":"/basket",
                  "📦 My orders":"/history","📦 ကျွန်ုပ်၏အမှာစာများ":"/history","🌐 English / မြန်မာ":"/language",
                  "💬 Support":"/support","💬 အကူအညီ":"/support","📦 Manage stock":"/stock","📋 Orders":"/orders","👥 Manage admins":"/admins"}
        cmd=commands.get(text,text)
        if cmd.startswith("/start "):cmd="/start"
        if cmd in ("/start","/shop","/help","/language","/history","/basket","/support","/orders","/stock","/admins","/cancel"):
            if self.is_admin(uid):self.clear_draft(uid)
            self.drop_flow(uid)
            self.put(f"pick:{uid}",None)
            if cmd=="/language" or (cmd=="/start" and not self.get(f"lang:{uid}")):return self.language(uid)
            if cmd=="/stock" and self.is_admin(uid):return self.admin_menu(uid)
            if cmd=="/admins" and uid==self.owner:return self.team(uid)
            if cmd=="/orders" and self.is_admin(uid):return self.history(uid,"orders",0)
            if cmd=="/basket":
                if d.get("step")=="phone":self.tg.send(uid,t("Checkout cancelled.","အော်ဒါတင်ခြင်းကို ပယ်ဖျက်ပါပြီ။"),self.keys(uid))
                return self.basket(uid)
            if cmd in ("/history","/orders"):return self.history(uid,"mine",0)
            if cmd=="/support":return self.tg.send(uid,t("See My orders for delivery and payment updates. The shop will contact you using your order details.","ပို့ဆောင်မှုနှင့် ငွေပေးချေမှုကို အမှာစာများတွင် ကြည့်ပါ။ ဆိုင်က သင့်ကို ဆက်သွယ်ပါမယ်။"),[[button(t("My orders","အမှာစာများ"),"mine:0")]])
            return self.quick_menu(uid)
        if uid==self.owner and m.get("document") and m.get("caption","").strip()=="/import":
            self.drop_flow(uid)
            return self.admin_input(uid,m,text,{"step":"import"})
        if self.is_admin(uid) and self.draft(uid):return self.admin_input(uid,m,text,self.draft(uid))
        if d:return self.intake(uid,m,text,d)
        if text:return self.menu(uid)

def main():
    if not TOKEN:raise SystemExit("Configure TELEGRAM_BOT_TOKEN privately.")
    tg=Telegram(TOKEN)
    me=tg.request("getMe")
    if me["username"].lower()!="duiareabot":raise SystemExit("Wrong bot token")
    if tg.request("getWebhookInfo").get("url"):raise SystemExit("Existing webhook active. Review before switching to polling.")
    shop=Shop(tg)
    off=shop.db.execute("SELECT value FROM state WHERE key='offset'").fetchone();offset=int(off[0]) if off else 0
    print("Dui Area bilingual store started",flush=True)
    cleanup_due=0
    while True:
        try:
            if time.time()>=cleanup_due:
                with shop.db:
                    shop.db.execute("DELETE FROM state WHERE key LIKE 'flow:%' AND json_extract(value,'$.at') < ?",(time.time()-1800,))
                cleanup_due=time.time()+300
            for u in tg.request("getUpdates",{"offset":offset,"timeout":20,"allowed_updates":["message","callback_query"],"limit":25}):
                try:shop.handle(u)
                except Exception as e:print("Update error",type(e).__name__,flush=True)
                offset=u["update_id"]+1
                with shop.db:shop.db.execute("INSERT OR REPLACE INTO state VALUES('offset',?)",(str(offset),))
        except ApiError as e:
            if str(e)=="HTTP 409":raise SystemExit("Another Telegram polling instance is active.")
            time.sleep(5)
if __name__=="__main__":main()

