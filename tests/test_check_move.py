from helpers import InTempRepo

SCRIPT = "skills/samesame/scripts/check_move.py"
BODY = "import os\n\n\ndef price(x):\n    return max(x, 0) * 2\n\n\ndef label(x):\n    return f'{price(x)} cents in {os.name}'\n"
TEST = "from shop.pricing import price\n\n\ndef test_price():\n    assert price(2) == 4\n    assert price(-1) == 0\n"


class CheckMove(InTempRepo):
    def setUp(self):
        super().setUp()
        self.write("shop/__init__.py", "")
        self.write("shop/pricing.py", BODY)
        self.write("shop/cart.py", "from shop.pricing import price\n\n\ndef cart(xs):\n    return sum(price(x) for x in xs)\n")
        self.write("tests/test_pricing.py", TEST)
        self.commit()

    def move(self):
        self.write("shop/rules/__init__.py", "")
        self.git("mv", "shop/pricing.py", "shop/rules/pricing.py")
        for f in ("shop/cart.py", "tests/test_pricing.py"):
            path = self.root / f
            path.write_text(path.read_text().replace("shop.pricing", "shop.rules.pricing"))
        self.git("add", "-A")

    def check(self, *extra):
        return self.run_script(SCRIPT, "HEAD", "--old", "shop.pricing", "--net", "tests/test_pricing.py", *extra)

    def test_clean_move_passes(self):
        self.move()
        run = self.check()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("shop/pricing.py -> shop/rules/pricing.py: imports only", run.stdout)

    def test_every_way_of_naming_the_old_module_is_found(self):
        leftovers = {
            "shop/a.py": "import shop.pricing\n",
            "shop/b.py": "from shop import pricing\n",
            "shop/c.py": "from . import pricing\n",
            "shop/d.py": "def f():\n    from .pricing import price\n",
            "tests/e.py": "patch('shop.pricing.price')\n",
            "docs.md": "see shop/pricing.py\n",
        }
        for path, text in leftovers.items():
            with self.subTest(path):
                self.git("reset", "-q", "--hard")
                self.move()
                self.write(path, text)
                run = self.check()
                self.assertEqual(run.returncode, 1, run.stdout)
                self.assertIn(path, run.stdout)

    def test_similar_names_are_not_reported(self):
        self.move()
        self.write("notes.md", "shop.pricing_v2, new.shop.pricing, workshop/pricing_old\n")
        self.assertEqual(self.check().returncode, 0)

    def test_shim_at_the_old_path_is_found(self):
        self.move()
        self.write("shop/pricing.py", "from shop.rules.pricing import *\n")
        run = self.check()
        self.assertEqual(run.returncode, 1)
        self.assertIn("still exists", run.stdout)

    def test_edit_hidden_in_a_move_is_found(self):
        self.move()
        moved = self.root / "shop/rules/pricing.py"
        moved.write_text(moved.read_text().replace("* 2", "* 3"))
        self.git("add", "-A")
        run = self.check()
        self.assertEqual(run.returncode, 1)
        self.assertIn("CHANGED beyond imports", run.stdout)

    def test_weakened_safety_net_is_found(self):
        self.move()
        net = self.root / "tests/test_pricing.py"
        net.write_text(net.read_text().replace("    assert price(-1) == 0\n", ""))
        self.assertEqual(self.check().returncode, 1)

    def test_edited_caller_is_listed_but_does_not_fail(self):
        self.move()
        cart = self.root / "shop/cart.py"
        cart.write_text(cart.read_text().replace("sum(", "1 + sum("))
        run = self.check()
        self.assertEqual(run.returncode, 0)
        self.assertRegex(run.stdout, r"read these[^\n]*\n(  .*\n)*  shop/cart.py")

    def test_bad_base_is_an_error_not_a_pass(self):
        self.move()
        run = self.run_script(SCRIPT, "no-such-commit", "--old", "shop.pricing")
        self.assertEqual(run.returncode, 2)

    def test_deleted_module_is_not_a_verified_move(self):
        self.move()
        (self.root / "shop/rules/pricing.py").unlink()
        self.git("add", "-A")
        run = self.check()
        self.assertEqual(run.returncode, 1, run.stdout)
        self.assertIn("not paired", run.stdout)

    def test_wrong_old_name_does_not_pass_vacuously(self):
        self.move()
        run = self.run_script(SCRIPT, "HEAD", "--old", "shop.pricign")
        self.assertEqual(run.returncode, 1, run.stdout)
        self.assertIn("not found in base", run.stdout)

    def test_move_with_most_lines_replaced_is_not_a_pass(self):
        self.move()
        self.write("shop/rules/pricing.py", "def price(x): return 0\n")
        self.git("add", "-A")
        run = self.check()
        self.assertEqual(run.returncode, 1, run.stdout)
        self.assertNotIn("OK:", run.stdout)

    def test_src_package_move_is_verified(self):
        self.write("src/extra/__init__.py", "value = 42\n")
        self.commit()
        self.git("mv", "src/extra", "src/replacement")
        run = self.run_script(SCRIPT, "HEAD", "--old", "extra")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("src/extra/__init__.py -> src/replacement/__init__.py", run.stdout)

    def test_untracked_relative_import_in_quoted_path_fails(self):
        self.move()
        self.write('shop/legacy"view.py', "from . import pricing\n")
        run = self.check()
        self.assertEqual(run.returncode, 1, run.stdout)
        self.assertIn('shop/legacy"view.py:1: imports shop.pricing', run.stdout)

    def test_untracked_python_is_listed_without_failing_the_move(self):
        self.move()
        self.write("shop/new.py", "def fee(): return 100\n")
        self.write(".gitignore", "scratch/\n")
        self.write("scratch/ignored.py", "import shop.pricing\n")
        run = self.check()
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertIn("shop/new.py (untracked)", run.stdout)
        self.assertNotIn("scratch", run.stdout)

    def test_quoted_source_directory_still_pairs_rename(self):
        self.write('lib"dir/extra.py', BODY)
        self.commit()
        self.git("mv", 'lib"dir/extra.py', 'lib"dir/replacement.py')
        run = self.run_script(SCRIPT, "HEAD", "--old", "extra")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('lib"dir/extra.py -> lib"dir/replacement.py', run.stdout)
