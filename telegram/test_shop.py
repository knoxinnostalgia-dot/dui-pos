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
        self.assertIn("keyboard",self.s.tg.sent[-2][2])
        self.assertNotIn("📦 Manage stock",str(self.s.tg.sent[-2:]))
        self.msg(99,"/start")
        self.assertIn("📦 Manage stock",str(self.s.tg.sent[-2:]))
if __name__=="__main__":unittest.main()
