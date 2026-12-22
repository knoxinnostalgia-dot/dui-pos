import unittest,json
from shop import Shop, category
class Fake:
    def __init__(self):self.sent=[]
    def send(self,*args):self.sent.append(args)
    def request(self,*args):pass
class TestShop(unittest.TestCase):
    def setUp(self):
        self.s=Shop(Fake(),":memory:",99)
        self.s.import_catalog(json.dumps({"products":[{"name":"Black tee","sku":"T1","price":10000,"stock":2},{"name":"Cargo pants","sku":"P1","price":20000,"stock":1}]}))
    def test_categories(self):
        self.assertEqual(category({"name":"Black tee"}),"T-shirts")
        self.assertEqual(category({"name":"Cargo pants"}),"Pants")
    def test_stock_limit(self):
        self.assertTrue(self.s.change(1,1,1));self.assertTrue(self.s.change(1,1,1));self.assertFalse(self.s.change(1,1,1))
    def test_checkout_reservation_isolation(self):
        self.s.change(1,1,2);self.s.change(2,1,1)
        order,total=self.s.checkout(1);self.assertEqual(total,2000000);self.assertIsNone(self.s.checkout(1));self.assertIsNone(self.s.checkout(2))
        self.assertEqual(self.s.resolve(order,False),1);self.assertIsNotNone(self.s.checkout(2))
    def test_basket_kept_between_categories(self):
        self.s.change(1,1,1);self.s.change(1,2,1)
        self.assertEqual(self.s.checkout(1)[1],3000000)
    def test_empty_order(self):self.assertIsNone(self.s.checkout(1))
    def test_import_requires_pending_resolution(self):
        self.s.change(1,1,1);self.s.checkout(1)
        with self.assertRaises(ValueError):self.s.import_catalog(json.dumps({"products":[{"name":"A","sku":"A","price":1,"stock":1}]}))
    def msg(self,uid,text):
        self.s.handle({"message":{"chat":{"type":"private","id":uid},"from":{"id":uid},"text":text}})
    def tap(self,uid,data):
        self.s.handle({"callback_query":{"id":"x","data":data,"from":{"id":uid},"message":{"chat":{"type":"private","id":uid}}}})
    def test_admin_wizard(self):
        self.tap(1,"admin:add");self.assertIsNone(self.s.draft(1))
        self.tap(99,"admin:add")
        for text in ["New tee","NEW1"]:self.msg(99,text)
        self.tap(99,"admin:cat:0")
        for text in ["15000","3"]:self.msg(99,text)
        self.tap(99,"admin:skip")
        p=self.s.db.execute("SELECT * FROM products WHERE sku='NEW1'").fetchone()
        self.assertEqual((p["stock"],p["price"],p["category"]),(3,1500000,"T-shirts"))
        self.assertIsNone(self.s.draft(99))
        self.tap(99,"admin:restock")
        self.msg(99,"NEW1");self.msg(99,"2")
        self.assertEqual(self.s.db.execute("SELECT stock FROM products WHERE sku='NEW1'").fetchone()[0],5)
    def test_clickable_start(self):
        self.msg(1,"/start shop")
        self.assertIn("မြန်မာ",str(self.s.tg.sent[-1]))
        self.tap(1,"lang:en")
        self.assertIn("keyboard",self.s.tg.sent[-2][2])
        self.assertNotIn("📦 Manage stock",str(self.s.tg.sent[-2:]))
        self.msg(99,"/start")
        self.tap(99,"lang:en")
        self.assertIn("📦 Manage stock",str(self.s.tg.sent[-2:]))

    def test_buy_and_back(self):
        self.tap(1,"cat:0:0")
        self.tap(1,"view:1:0")
        self.assertEqual([b['text'] for b in self.s.tg.sent[-1][2][0]],["Buy","Back"])
        self.tap(1,"cat:0:0")
        self.assertFalse(self.s.lines(1))
        self.tap(1,"view:1:0")
        buy=self.s.tg.sent[-1][2][0][0]["callback_data"]
        self.tap(1,buy)
        self.assertIn("view:1:0",str(self.s.tg.sent[-1]))
        self.tap(1,buy)
        self.assertEqual(self.s.lines(1)[0]['qty'],1)
        self.tap(1,"remove:1")
        self.assertFalse(self.s.lines(1))

    def invite(self):
        self.tap(99,"invite")
        token=self.s.get("invite")["token"]
        self.msg(77,"/start staff_"+token)
        self.tap(77,"grant:"+token)
        self.assertFalse(self.s.is_admin(77))
        self.tap(99,"grant:"+token)
        self.assertTrue(self.s.is_admin(77))
        self.msg(78,"/start staff_"+token)
        self.tap(99,"grant:"+token)
        self.assertFalse(self.s.is_admin(78))

    def test_admin_permissions(self):
        self.invite()
        self.tap(77,"admin:import")
        self.assertIsNone(self.s.draft(77))
        self.tap(77,"admin:add")
        self.assertEqual(self.s.draft(77)["step"],"name")
        self.tap(99,"removeadmin:77")
        self.assertFalse(self.s.is_admin(77))
        self.assertIsNone(self.s.draft(77))
        self.tap(77,"admin:add")
        self.assertIsNone(self.s.draft(77))

    def order(self,method):
        self.s.change(1,1,1)
        self.tap(1,"review")
        for v in ["Shopper","09123456789","Delivery address"]:self.msg(1,v)
        nonce=self.s.get("flow:1")["nonce"]
        self.tap(1,"pay:"+method+":"+nonce)
        self.assertFalse(self.s.db.execute("SELECT count(*) FROM orders").fetchone()[0])
        self.s.handle({"callback_query":{"id":"q","from":{"id":1,"first_name":"Buyer","username":"buyer_test"},"message":{"chat":{"type":"private","id":1}},"data":"checkout:"+nonce}})
        self.tap(1,"checkout:"+nonce)
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM orders").fetchone()[0],1)
        self.assertIsNone(self.s.get("flow:1"))
        self.assertFalse(self.s.lines(1))

    def test_order_actions(self):
        self.invite()
        self.order("COD")
        for admin in (77,99):
            sent=str([m for m in self.s.tg.sent if m[0]==admin])
            for s in ["accept:1","reject:1","Buyer @buyer_test","tg://user?id=1","Delivery address","09123456789","T1"]:
                self.assertIn(s,sent)
        self.tap(2,"manage:1")
        self.tap(2,"receipt:1")
        self.tap(2,"accept:1")
        self.assertFalse([m for m in self.s.tg.sent if m[0]==2])
        self.tap(77,"reject:1")
        self.tap(99,"accept:1")
        self.tap(77,"reject:1")
        self.assertEqual(self.s.db.execute("SELECT stock FROM products WHERE id=1").fetchone()[0],2)
        self.assertEqual(self.s.db.execute("SELECT status FROM orders").fetchone()[0],"cancelled")

    def test_delivery(self):
        self.tap(99,"wallet:KBZPay")
        self.msg(99,"09000000000")
        self.order("KBZPay")
        self.tap(99,"accept:1")
        self.assertIn("09000000000",str(self.s.tg.sent[-2]))
        for action in ("paid","ship","deliver"):self.tap(99,action+":1")
        self.tap(1,"mine:0")
        self.assertIn("Delivered",str(self.s.tg.sent[-1]))
        self.tap(1,"receipt:1")
        self.assertIn("Paid",str(self.s.tg.sent[-1]))
        self.tap(99,"reject:1")
        self.assertEqual(self.s.db.execute("SELECT stock FROM products WHERE id=1").fetchone()[0],1)

    def test_myanmar(self):
        self.tap(1,"lang:my")
        self.assertIn("တီရှပ်",str(self.s.tg.sent[-1]))
        self.order("WavePay")
        self.tap(99,"accept:1")
        self.tap(1,"receipt:1")
        self.assertIn("လက်ခံပြီး",str(self.s.tg.sent[-1]))
        self.assertIn("WavePay",str(self.s.tg.sent[-1]))

    def test_legacy_cleanup(self):
        import os
        from unittest.mock import patch
        self.s.put("schema3",None)
        self.s.put("offset",56)
        self.s.change(99,1,1)
        self.s.checkout(99)
        self.s.change(99,2,1)
        self.s.save_draft(99,{"step":"price"})
        with patch.dict(os.environ,DUI_RESET_LEGACY="owner-tests-v3"):
            self.s.upgrade()
            for table in ("products","basket","orders"):
                self.assertEqual(self.s.db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
            self.assertIsNone(self.s.draft(99))
            self.assertEqual(self.s.get("offset"),56)
            self.s.import_catalog(json.dumps({"products":[{"name":"X","sku":"X","stock":1,"price":2}]}))
            self.s.upgrade()
            self.assertEqual(self.s.db.execute("SELECT count(*) FROM products").fetchone()[0],1)

    def test_other_customer_preserved(self):
        import os
        from unittest.mock import patch
        self.s.put("schema3",None)
        self.s.change(1,1,1)
        self.s.change(99,1,1)
        self.s.checkout(99)
        with patch.dict(os.environ,DUI_RESET_LEGACY="owner-tests-v3"):self.s.upgrade()
        self.assertEqual(self.s.lines(1)[0]["stock"],2)

if __name__=="__main__":unittest.main()
