import importlib.util, os, subprocess, sys, tempfile, unittest
S = os.path.join(os.path.dirname(__file__), "..", "realtor-ads-kit", "scripts", "read_export.py")
spec = importlib.util.spec_from_file_location("r", S); r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
H = "Reporting starts,Reporting ends,Ad name,Ad set name,Result indicator,Results,Amount spent (CAD),Impressions,Link clicks\n"
def row(n, res, sp, kind="actions:lead", s="A"): return f'2026-12-01,2026-12-14,"{n}",{s},{kind},{res},{sp},1000,20\n'
def run(text, *a, enc="utf-8", ext=".csv"):
    with tempfile.NamedTemporaryFile("wb", suffix=ext, delete=False) as f: f.write(text.encode(enc))
    p = subprocess.run([sys.executable, S, f.name, *a], capture_output=True, text=True); os.unlink(f.name); return p.stdout + p.stderr
def verdict(out, name): return next(l for l in out.splitlines() if l.endswith(name))[:10].strip()
class T(unittest.TestCase):
    def test_winner_and_loser(self):
        o = run(H + row("Good", 14, 200) + row("Bad", 1, 200) + row("New", 0, 15) + row("Mid", 7, 200))
        self.assertEqual([verdict(o, n) for n in ("Good", "Bad", "New", "Mid")], ["KEEP", "STOP", "TOO EARLY", "OKAY"]); self.assertIn("CAD", o)
    def test_small_account_is_not_judged(self):
        o = run(H + row("A1", 2, 80) + row("B1", 0, 40)); self.assertEqual([verdict(o, n) for n in ("A1", "B1")], ["TOO EARLY"] * 2)
    def test_total_row_ignored(self):
        self.assertIn("Total: 300.00 spent, 10 leads", run(H + ',,,,,10,300,,\n' + row("A1", 6, 100) + row("B1", 4, 200)))
    def test_clicks_are_not_leads(self):
        o = run(H + row("Lead", 5, 100) + row("Traffic", 400, 50, "actions:link_click")); self.assertIn("5 leads", o); self.assertIn("Left out 50.00", o)
    def test_one_ad_needs_target(self):
        self.assertIn("Only one ad", run(H + row("A1", 5, 100))); self.assertEqual(verdict(run(H + row("A1", 0, 150), "--target", "30"), "A1"), "STOP")
    def test_no_leads(self): self.assertIn("No leads yet", run(H + row("A1", "", 100) + row("B1", "", 50)))
    def test_daily_rows_add_up(self): self.assertIn("30.00", run(H + row("A1", 1, 10) + row("A1", "", 20) + row("B1", 3, 10)))
    def test_same_name_two_ad_sets(self): self.assertIn("X [B]", run(H + row("X", 1, 10) + row("X", 1, 10, s="B")))
    def test_european_utf16(self):
        o = run("Ad name;Amount spent (EUR);Results\nÉté;1.234,50;12\nB;100,5;9\n", enc="utf-16"); self.assertIn("1,335.00", o); self.assertIn("Été", o); self.assertIn("Confirm they are leads", o)
    def test_wrong_file(self): self.assertIn("no 'Amount spent' column", run("a,b\n1,2\n")); self.assertNotIn("Traceback", run(""))
    def test_numbers(self): self.assertEqual([r.number(x) for x in ("$1,234.56", "1.234,56", "1,234", "12,5", "—", None, 3)], [1234.56, 1234.56, 1234, 12.5, 0, 0, 3])
    def test_xlsx(self):
        try: import openpyxl
        except ImportError: self.skipTest("openpyxl missing")
        w = openpyxl.Workbook(); [w.active.append(x) for x in (["Ad name", "Amount spent (USD)", "Leads"], ["A1", 100, 9], ["B1", 100, 1])]
        f = os.path.join(tempfile.mkdtemp(), "e.xlsx"); w.save(f); o = subprocess.run([sys.executable, S, f], capture_output=True, text=True).stdout; self.assertIn("10 leads", o)
unittest.main()
