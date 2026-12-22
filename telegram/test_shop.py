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
if __name__=="__main__":unittest.main()
