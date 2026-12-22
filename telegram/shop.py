"""Dui Area Telegram store. Python 3.11+, SQLite, no dependencies."""
import os, json, sqlite3, time, base64, re, secrets, urllib.request, urllib.error
from decimal import Decimal, InvalidOperation
from pathlib import Path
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
def money(cents): return f"Ks {cents/100:,.2f}"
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
        if rows: args["reply_markup"]=keyboard(rows)
        if photo:
            try: return self.request("sendPhoto",{**args,"caption":text[:1000]},photo)
            except ApiError: pass
        return self.request("sendMessage",{**args,"text":text[:3900]})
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
    def import_catalog(self, raw):
        # Imported JSON is a deliberate public catalog only, never full POS state.
        obj=json.loads(raw); items=obj.get("products")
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
            self.db.execute("DELETE FROM state WHERE key LIKE 'review:%'")
            self.db.execute("DELETE FROM products")
            self.db.executemany("INSERT INTO products(sku,name,category,price,stock,photo) VALUES(?,?,?,?,?,?)",rows)
        return len(rows)
    def menu(self,uid):
        rows=[[button(c,f"cat:{i}:0") for i,c in enumerate(CATEGORIES) if self.db.execute("SELECT 1 FROM products WHERE category=? AND stock>0",(c,)).fetchone()]]
        rows=[rows[0][i:i+2] for i in range(0,len(rows[0]),2)] if rows and rows[0] else []
        rows.append([button("🛒 My basket","basket")])
        self.tg.send(uid,"Welcome to Dui Area! 🖤\nChoose a collection." if len(rows)>1 else "Welcome to Dui Area! 🖤\nOur collection is being updated. Check back soon.",rows)
    def show_category(self,uid,idx,page):
        cat=CATEGORIES[idx]; p=self.db.execute("SELECT * FROM products WHERE category=? AND stock>0 ORDER BY name,sku LIMIT 1 OFFSET ?",(cat,page)).fetchone()
        count=self.db.execute("SELECT COUNT(*) FROM products WHERE category=? AND stock>0",(cat,)).fetchone()[0]
        if not p: return self.tg.send(uid,"No products available in this collection.",[[button("Back","home"),button("Basket","basket")]])
        rows=[[button("Add to basket",f"add:{p['id']}")]]
        nav=[]
        if page: nav.append(button("Previous",f"cat:{idx}:{page-1}"))
        if page+1<count: nav.append(button("Next",f"cat:{idx}:{page+1}"))
        if nav: rows.append(nav)
        rows.append([button("All collections","home"),button("Basket","basket")])
        self.tg.send(uid,f"{p['name']}\nSKU: {p['sku']}\n{money(p['price'])}\nAvailable: {p['stock']}\n{page+1} of {count} — {cat}"+("\nPhoto unavailable" if not p["photo"] else ""),rows,p["photo"])
    def basket(self,uid):
        items=self.db.execute("SELECT p.*,b.qty FROM basket b JOIN products p ON p.id=b.product WHERE b.user=? ORDER BY p.name",(uid,)).fetchall()
        if not items: return self.tg.send(uid,"Your basket is empty.",[[button("Continue shopping","home")]])
        total=sum(p["qty"]*p["price"] for p in items)
        msg="Your basket 🛒\n"+"\n".join(f"{p['name']} · {p['sku']} × {p['qty']} — {money(p['price']*p['qty'])}" for p in items)+f"\nSubtotal: {money(total)}\nDelivery/payment confirmed by staff."
        rows=[[button(f"− {p['sku']}",f"minus:{p['id']}"),button(f"+ {p['sku']}",f"add:{p['id']}")] for p in items]
        rows.extend([[button("Continue shopping","home")],[button("Review order","review")]])
        self.tg.send(uid,msg,rows)
    def change(self,uid,pid,delta):
        with self.db:
            p=self.db.execute("SELECT stock FROM products WHERE id=?",(pid,)).fetchone()
            if not p: return False
            r=self.db.execute("SELECT qty FROM basket WHERE user=? AND product=?",(uid,pid)).fetchone()
            qty=(r[0] if r else 0)+delta
            if qty>p[0]: return False
            if not r and delta>0 and self.db.execute("SELECT COUNT(*) FROM basket WHERE user=?",(uid,)).fetchone()[0]>=20: return False
            self.db.execute("DELETE FROM state WHERE key=?", (f"review:{uid}",))
            if qty<=0: self.db.execute("DELETE FROM basket WHERE user=? AND product=?",(uid,pid))
            else: self.db.execute("INSERT OR REPLACE INTO basket VALUES(?,?,?)",(uid,pid,qty))
        return True
    def checkout(self,uid):
        # Single instance; transaction rechecks and reserves stock before recording order.
        try:
            self.db.execute("BEGIN IMMEDIATE")
            rows=self.db.execute("SELECT p.*,b.qty FROM basket b JOIN products p ON p.id=b.product WHERE b.user=?",(uid,)).fetchall()
            if not rows or any(p["qty"]>p["stock"] for p in rows): self.db.rollback();return None
            items=[{"sku":p["sku"],"name":p["name"],"qty":p["qty"],"price":p["price"]} for p in rows]
            total=sum(p["qty"]*p["price"] for p in rows)
            for p in rows:self.db.execute("UPDATE products SET stock=stock-? WHERE id=?",(p["qty"],p["id"]))
            id=self.db.execute("INSERT INTO orders(user,status,created,total,items) VALUES(?,'pending',datetime('now'),?,?)",(uid,total,json.dumps(items,ensure_ascii=False))).lastrowid
            self.db.execute("DELETE FROM basket WHERE user=?",(uid,));self.db.commit()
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
    def handle(self,u):
        q=u.get("callback_query"); m=u.get("message") or (q or {}).get("message") or {}
        sender=(q or m).get("from",{}); uid=sender.get("id")
        if not uid or m.get("chat",{}).get("type")!="private" or m["chat"]["id"]!=uid:return
        if q:
            data=q.get("data","");self.tg.request("answerCallbackQuery",{"callback_query_id":q["id"]})
            if data=="home":return self.menu(uid)
            if data=="basket":return self.basket(uid)
            if data=="review":
                if not self.owner:return self.tg.send(uid,"Ordering is not yet enabled. Staff setup is pending.")
                items=self.db.execute("SELECT p.*,b.qty FROM basket b JOIN products p ON p.id=b.product WHERE b.user=?",(uid,)).fetchall()
                if not items or any(p["qty"]>p["stock"] for p in items):return self.basket(uid)
                nonce=secrets.token_hex(12)
                with self.db:self.db.execute("INSERT OR REPLACE INTO state VALUES(?,?)",(f"review:{uid}",nonce))
                order_text="\n".join(f"{p['sku']} × {p['qty']} — {money(p['price']*p['qty'])}" for p in items)
                total=sum(p["qty"]*p["price"] for p in items)
                return self.tg.send(uid,"Review your order:\n"+order_text+"\nSubtotal: "+money(total)+"\nStock will be reserved; staff will confirm payment and delivery. No payment is collected here.",[[button("Confirm order","checkout:"+nonce),button("Back","basket")]])
            if data.startswith("checkout:"):
                check=self.db.execute("SELECT value FROM state WHERE key=?",(f"review:{uid}",)).fetchone()
                if not self.owner or not check or data!="checkout:"+check[0]:return self.tg.send(uid,"That confirmation is no longer valid. Review your basket again.",[[button("Basket","basket")]])
                with self.db:self.db.execute("DELETE FROM state WHERE key=?",(f"review:{uid}",))
                order=self.checkout(uid)
                if not order:return self.tg.send(uid,"Basket empty or stock changed. Please review your basket.",[[button("Basket","basket")]])
                id,total=order
                self.tg.send(uid,f"Thank you for shopping Dui Area! 🤍\nOrder #{id} received. Subtotal: {money(total)}. Awaiting staff confirmation.",[[button("Continue shopping","home")]])
                if self.owner:
                    try:self.tg.send(self.owner,f"New order #{id} · {money(total)}\nUse /orders to review.")
                    except ApiError:pass
                return
            if re.fullmatch(r"cat:[0-4]:\d{1,4}",data):
                _,idx,page=data.split(":");return self.show_category(uid,int(idx),int(page))
            if re.fullmatch(r"(add|minus):\d{1,10}",data):
                action,pid=data.split(":")
                if not self.change(uid,int(pid),1 if action=="add" else -1):
                    return self.tg.send(uid,"Not enough stock or item no longer available.",[[button("Back","home"),button("Basket","basket")]])
                return self.basket(uid)
            return
        text=m.get("text","").strip()
        if text=="/id":return self.tg.send(uid,f"Your Telegram ID: {uid}")
        if uid==self.owner and m.get("document") and m.get("caption","").strip()=="/import":
            try:n=self.import_catalog(self.tg.download(m["document"]["file_id"]))
            except (ValueError,KeyError,TypeError,ApiError) as e:return self.tg.send(uid,"Catalog import failed. "+str(e)[:120])
            return self.tg.send(uid,f"Imported {n} products. Existing baskets cleared; stock snapshot updated.")
        if uid==self.owner and text=="/orders":
            rows=self.db.execute("SELECT * FROM orders WHERE status='pending' ORDER BY id LIMIT 8").fetchall()
            for r in rows:
                lines="\n".join(f"{p['name']} ({p['sku']}) × {p['qty']}" for p in json.loads(r["items"]))
                self.tg.send(uid,f"Order #{r['id']} · {money(r['total'])}\n{lines}\nCustomer ID: {r['user']}\n/accept {r['id']} or /cancel {r['id']}")
            if not rows:self.tg.send(uid,"No pending orders.")
            return
        if uid==self.owner and re.fullmatch(r"/(accept|cancel) \d+",text):
            cmd,id=text.split();customer=self.resolve(int(id),cmd=="/accept")
            if customer is None:return self.tg.send(uid,"Order not pending.")
            self.tg.send(uid,"Order updated.")
            try:self.tg.send(customer,f"Your order #{id} has been "+("accepted. Staff will arrange payment and delivery." if cmd=="/accept" else "cancelled. Please contact staff for assistance."))
            except ApiError:pass
            return
        if text in ("/start","/shop","/help"):return self.menu(uid)
        if text=="/basket":return self.basket(uid)
        if text=="/support":return self.tg.send(uid,"For order assistance, please contact Dui Area staff directly.")
        if text:return self.tg.send(uid,"Use /shop to browse our collections, or /basket to review your items.",[[button("Shop","home"),button("Basket","basket")]])
def main():
    if not TOKEN:raise SystemExit("Configure TELEGRAM_BOT_TOKEN privately.")
    tg=Telegram(TOKEN)
    me=tg.request("getMe")
    if me["username"].lower()!="duiareabot":raise SystemExit("Wrong bot token")
    if tg.request("getWebhookInfo").get("url"):raise SystemExit("Existing webhook active. Review before switching to polling.")
    shop=Shop(tg)
    off=shop.db.execute("SELECT value FROM state WHERE key='offset'").fetchone();offset=int(off[0]) if off else 0
    print("Dui Area store started",flush=True)
    while True:
        try:
            for u in tg.request("getUpdates",{"offset":offset,"timeout":20,"allowed_updates":["message","callback_query"],"limit":25}):
                try:shop.handle(u)
                except (ValueError,KeyError,TypeError,ApiError,sqlite3.Error):print("Update error; inspect configuration",flush=True)
                offset=u["update_id"]+1
                with shop.db:shop.db.execute("INSERT OR REPLACE INTO state VALUES('offset',?)",(str(offset),))
        except ApiError as e:
            if str(e)=="HTTP 409":raise SystemExit("Another Telegram polling instance is active.")
            time.sleep(5)
if __name__=="__main__":main()
