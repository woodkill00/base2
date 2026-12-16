import importlib.util, json, pathlib, unittest

def tool():
    p=pathlib.Path(__file__).with_name("contact-journeys-report.py")
    spec=importlib.util.spec_from_file_location("report",p)
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

class Fixture(unittest.TestCase):
    def test_projection_modes(self):
        m=tool()
        row={"schemaVersion":1,"state":"offline","online":False,"fixtureCalls":1,"firstContactStatus":404}
        def packet(obj): return {"text":"contact-retry-safe-first "+json.dumps(obj)+"\n"}
        self.assertEqual(m.contact_observation([{"text":"unrelated private output\n"},packet(row)]),
                         {"status":"observed","alertState":"offline","online":False,"fixtureCalls":1,"firstContactStatus":404})
        self.assertEqual(m.contact_observation([packet(row),packet(row)]),{"status":"ambiguous"})
        self.assertEqual(m.contact_observation([packet(dict(row,raw="private text"))]),{"status":"invalid"})
        self.assertEqual(m.contact_observation([packet(dict(row,firstContactStatus=True))]),{"status":"invalid"})
        self.assertEqual(m.contact_observation([packet(dict(row,fixtureCalls=123))]),{"status":"invalid"})
        self.assertEqual(m.contact_observation([{"text":"x"*8193}]),{"status":"unavailable"})
        self.assertEqual(m.contact_observation([]),{"status":"not-observed"})
        self.assertEqual(m.contact_observation([packet({"schemaVersion":1,"state":"unavailable"})]),{"status":"unavailable"})

if __name__=="__main__":
    unittest.main()

