"""The Unicorn cars' package from synthetic game databases: the car list, the rows and the price rule."""
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


unicorns = load("package_fh1_unicorns", TOOLS / "package-fh1-unicorns.py")
clone = load("clone_fh1_car_for_unicorns", TOOLS / "clone-fh1-car.py")
clone_tests = load("test_clone_fh1_car_for_unicorns", Path(__file__).with_name("test_clone_fh1_car.py"))
livery = load("package_fh1_livery_for_unicorns", TOOLS / "package-fh1-livery.py")

SEVEN = {320, 326, 330, 1082, 1197, 1233, 1488}
CARS = [{"id": 320, "media_name": "HON_CRXsi_91"}, {"id": 1082, "media_name": "FOR_Fiesta_09"}]
NAMES = {100: "CR-X SiR", 101: "Fiesta Zetec S", 102: "Civic Si", 103: "250 Testa Rossa", 104: "Fiesta Zetec S"}


def name(key: int) -> str:
    return clone.string_reference(key)


def game_database() -> sqlite3.Connection:
    """Two Unicorn cars, a barn find and an Autoshow car, in Data_Car's real column order (shortened)."""
    con = sqlite3.connect(":memory:")
    con.executescript(f"""
        CREATE TABLE Data_Car (
        [Id] INTEGER PRIMARY KEY
        ,[Year] INT
        ,[MakeID] INT
        ,[DisplayName] TEXT
        ,[MediaName] TEXT
        ,[BaseCost] INT
        ,[PerformanceIndex] REAL
        ,[IsPurchased] INT
        ,[IsUnicorn] INT
        ,[IsSelectable] INT);
        INSERT INTO Data_Car VALUES
            (320, 1991, 16, '{name(100)}', 'HON_CRXsi_91', 5000, 0.537, 1, 1, 1),
            (1082, 2009, 14, '{name(101)}', 'FOR_Fiesta_09', 19000, 0.481, 1, 1, 1),
            (1154, 1957, 13, '{name(103)}', 'FER_250TestaRossa_57', 8000000, 0.576, 1, 1, 1),
            (1648, 2013, 16, '{name(102)}', 'HON_CivicSi_13', 22000, 0.551, 1, 0, 1);
    """)
    return con


def rows_of(merge: bytes, sql: str) -> list:
    con = sqlite3.connect(":memory:")
    con.deserialize(merge)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


class CarListTests(unittest.TestCase):
    def write(self, cars) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "unicorn-cars.json"
        path.write_text(json.dumps({"schema_version": 1, "cars": cars}), encoding="utf-8")
        return path

    def test_the_committed_list_is_the_seven_unicorn_cars_and_no_barn_find(self):
        cars = unicorns.load_cars()
        self.assertEqual({car["id"] for car in cars}, SEVEN)
        self.assertEqual([car["id"] for car in cars], sorted(SEVEN))
        self.assertFalse({car["id"] for car in cars} & unicorns.BARN_FINDS)
        self.assertEqual(len(unicorns.BARN_FINDS), 9)

    def test_a_barn_find_is_refused(self):
        with self.assertRaisesRegex(ValueError, "barn find"):
            unicorns.load_cars(self.write(CARS + [{"id": 1154, "media_name": "FER_250TestaRossa_57"}]))

    def test_a_repeated_or_malformed_entry_is_refused(self):
        for cars in (CARS + [CARS[0]], [{"id": "320", "media_name": "HON_CRXsi_91"}],
                     [{"id": 320}], [{"id": 320, "media_name": "..\\HON"}], []):
            with self.subTest(cars=cars), self.assertRaises(ValueError):
                unicorns.load_cars(self.write(cars))


class RowTests(unittest.TestCase):
    def setUp(self):
        self.db = game_database()
        self.addCleanup(self.db.close)

    def rows(self, cars=CARS, names=NAMES):
        return unicorns.unicorn_rows(self.db, cars, names)

    def test_only_the_flag_changes_on_exactly_the_listed_cars(self):
        merge, _ = self.rows()
        columns = [row[1] for row in self.db.execute("PRAGMA table_info(Data_Car)")]
        after = rows_of(merge, "SELECT * FROM Data_Car ORDER BY rowid")
        self.assertEqual([row[0] for row in after], [320, 1082])
        for row in after:
            before = self.db.execute("SELECT * FROM Data_Car WHERE Id=?", (row[0],)).fetchone()
            changed = {column: (a, b) for column, a, b in zip(columns, before, row) if a != b}
            self.assertEqual(changed, {"IsUnicorn": (1, 0)})

    def test_the_merge_holds_only_data_car_in_the_sources_own_definition(self):
        merge, _ = self.rows()
        source = self.db.execute("SELECT name, sql FROM sqlite_master WHERE name='Data_Car'").fetchall()
        self.assertEqual(rows_of(merge, "SELECT name, sql FROM sqlite_master"), source)

    def test_merged_into_the_game_the_cars_are_listed_and_the_barn_find_is_not(self):
        merge, _ = self.rows()
        clone.Sources._apply_merge(self.db, merge)
        self.assertEqual(self.db.execute("SELECT Id, IsUnicorn FROM Data_Car ORDER BY Id").fetchall(),
                         [(320, 0), (1082, 0), (1154, 1), (1648, 0)])
        self.assertEqual(self.db.execute("SELECT BaseCost FROM Data_Car WHERE Id=320").fetchone(), (5000,))

    def test_each_car_keeps_its_own_price_without_a_stock_version(self):
        _, report = self.rows()
        self.assertEqual(report["cars"], [
            {"id": 320, "media_name": "HON_CRXsi_91", "price": 5000, "price_source": "own"},
            {"id": 1082, "media_name": "FOR_Fiesta_09", "price": 19000, "price_source": "own"}])

    def test_a_stock_version_of_the_same_car_sets_the_price(self):
        # The same make, year and English name under another string key, listed in the Autoshow.
        self.db.execute(f"INSERT INTO Data_Car VALUES (1700, 2009, 14, '{name(104)}', 'FOR_Fiesta_DLC_09', 21000, "
                        "0.5, 1, 0, 1)")
        merge, report = self.rows()
        self.assertEqual(rows_of(merge, "SELECT Id, BaseCost FROM Data_Car ORDER BY Id"), [(320, 5000), (1082, 21000)])
        self.assertEqual(report["cars"][1], {"id": 1082, "media_name": "FOR_Fiesta_09", "price": 21000,
                                             "price_source": 1700})

    def test_two_stock_versions_at_one_price_agree(self):
        for car_id in (1700, 1701):
            self.db.execute(f"INSERT INTO Data_Car VALUES ({car_id}, 2009, 14, '{name(101)}', 'FOR_F_{car_id}', 21000, "
                            "0.5, 1, 0, 1)")
        _, report = self.rows()
        self.assertEqual((report["cars"][1]["price"], report["cars"][1]["price_source"]), (21000, 1700))

    def test_two_stock_versions_at_different_prices_are_refused(self):
        for car_id, price in ((1700, 21000), (1701, 23000)):
            self.db.execute(f"INSERT INTO Data_Car VALUES ({car_id}, 2009, 14, '{name(101)}', 'FOR_F_{car_id}', "
                            f"{price}, 0.5, 1, 0, 1)")
        with self.assertRaisesRegex(ValueError, "1700.*1701|more than one price"):
            self.rows()

    def test_cars_that_are_not_a_stock_version(self):
        rows = (
            (1702, 2010, 14, name(101), 21000, 0, 1),    # another year
            (1703, 2009, 15, name(101), 21000, 0, 1),    # another make
            (1704, 2009, 14, name(102), 21000, 0, 1),    # another name
            (1705, 2009, 14, name(101), 21000, 0, 0),    # not selectable
            (1706, 2009, 14, name(101), 21000, 1, 1),    # hidden as well
        )
        for car_id, year, make, display, price, unicorn, selectable in rows:
            self.db.execute("INSERT INTO Data_Car VALUES (?, ?, ?, ?, ?, ?, 0.5, 1, ?, ?)",
                            (car_id, year, make, display, f"FOR_F_{car_id}", price, unicorn, selectable))
        _, report = self.rows()
        self.assertEqual(report["cars"][1]["price_source"], "own")

    def test_a_missing_listed_or_renamed_car_is_refused(self):
        cases = (
            ([{"id": 330, "media_name": "LOT_ElanSprint_72"}], "not in the game database"),
            ([{"id": 1648, "media_name": "HON_CivicSi_13"}], "already listed"),
            ([{"id": 320, "media_name": "HON_Other_91"}], "HON_CRXsi_91"),
        )
        for cars, message in cases:
            with self.subTest(cars=cars), self.assertRaisesRegex(ValueError, message):
                self.rows(cars)

    def test_a_database_without_the_flag_is_refused(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE Data_Car (Id INTEGER PRIMARY KEY, Year INT, MakeID INT, DisplayName TEXT, "
                   "MediaName TEXT, BaseCost INT, IsSelectable INT)")
        with self.assertRaisesRegex(ValueError, "IsUnicorn"):
            unicorns.unicorn_rows(db, CARS, NAMES)

    def test_equal_inputs_give_equal_bytes(self):
        self.assertEqual(self.rows()[0], self.rows()[0])


def merge_database(statements) -> bytes:
    con = sqlite3.connect(":memory:")
    con.executescript(";".join(statements))
    con.commit()
    data = con.serialize()
    con.close()
    return data


class PlayerFiles:
    """An installed title update holding the synthetic database, an enabled package whose merge
    raises the CR-X's PI and whose English table names a Fiesta, and the disc's English table."""

    def __init__(self, root: Path):
        self.root, self.state, self.game = root, root / "state", root / "game"
        db = game_database()
        clone_tests.write_zip(self.state / "title-update-v4/media.zip", {"db/gamedb.slt": db.serialize()})
        schema = db.execute("SELECT sql FROM sqlite_master WHERE name='Data_Car'").fetchone()[0]
        db.close()
        self.package = self.state / clone_tests.TITLE / "00000002/PKG/Media/DLCZips"
        clone_tests.write_zip(self.package / "2800_pri_65.zip", {"media/db/patch/2800000_merge.slt": merge_database([
            schema, f"INSERT INTO Data_Car VALUES (320, 1991, 16, '{name(100)}', 'HON_CRXsi_91', 5000, 0.6, 1, 1, 1)"])})
        clone_tests.write_zip(self.package / "StringTables_pri_2950.zip",
                              {"EN/Data_Car.str": clone_tests.string_table(sorted(NAMES.items()))})
        clone_tests.write_zip(self.game / "media/StringTables/EN.zip",
                              {"Data_Car.str": clone_tests.string_table([(100, "CR-X SiR")])})
        self.schema = schema
        self.output = root / "out" / "package"

    def sources(self, exclude=frozenset()):
        return clone.Sources(self.state, self.game, Path("extractor.exe"), exclude=exclude)

    def build(self, output=None, cars=CARS):
        return unicorns.build_package(self.sources(), output or self.output, cars)

    def add_patch(self, folder: str, name: str, statements) -> None:
        clone_tests.write_zip(self.state / clone_tests.TITLE / f"00000002/{folder}/Media/DLCZips/1_pri_65.zip",
                              {f"media/db/patch/{name}": merge_database(statements)})

    def hashes(self):
        import hashlib
        return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(self.state.rglob("*"))
                + sorted(self.game.rglob("*")) if p.is_file()}


def read_zip(data: bytes) -> list:
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return [(info, archive.read(info)) for info in archive.infolist()]


class BuildPackageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.files = PlayerFiles(Path(self.temporary.name))

    def tree(self, root):
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}

    def test_the_package_has_the_shape_of_a_livery_package_with_only_the_merge(self):
        import hashlib
        report, header = self.files.build()
        tree = self.tree(self.files.output)
        self.assertEqual(sorted(tree), ["Media/3000.puboffer", "Media/DLCZips/3000_pri_65.zip"])
        self.assertEqual(tree["Media/3000.puboffer"], b" \r\n")
        members = read_zip(tree["Media/DLCZips/3000_pri_65.zip"])
        self.assertEqual([info.filename for info, _ in members], ["media/db/patch/90000000_merge.slt"])
        self.assertEqual(unicorns.PACKAGE_ID, hashlib.sha1(b"pinyon-shift/unicorn-cars").hexdigest().upper() + "4D")
        self.assertEqual(header, livery.content_header(unicorns.PACKAGE_ID, "Unicorn cars"))
        self.assertEqual(int.from_bytes(header[328:332], "little"), 1)
        self.assertEqual({k: report[k] for k in ("package_id", "header_name", "license_mask", "priority",
                                                 "pub_offering_id")},
                         {"package_id": unicorns.PACKAGE_ID, "header_name": "Unicorn cars", "license_mask": "00000001",
                          "priority": 90000000, "pub_offering_id": 3000})
        self.assertEqual(report["header_sha256"], hashlib.sha256(header).hexdigest().upper())
        self.assertEqual({entry["path"]: entry["sha256"] for entry in report["files"]},
                         {path: hashlib.sha256(data).hexdigest().upper() for path, data in tree.items()})

    def test_every_member_is_stored_with_its_data_offset(self):
        import struct
        self.files.build()
        for info, _ in read_zip(self.tree(self.files.output)["Media/DLCZips/3000_pri_65.zip"]):
            self.assertEqual(info.compress_type, 0)
            self.assertEqual(struct.unpack("<HHI", info.extra),
                             (0x1123, 4, info.header_offset + 30 + len(info.filename)))

    def test_the_rows_are_the_merged_databases_and_the_names_the_highest_priority_tables(self):
        # The package's merge raised the CR-X's PI; only the package's table names key 104 a Fiesta.
        self.files.add_patch("FIESTA", "2900000_merge.slt", [
            self.files.schema, f"INSERT INTO Data_Car VALUES (1700, 2009, 14, '{name(104)}', 'FOR_Fiesta_DLC_09', "
                               "21000, 0.5, 1, 0, 1)"])
        report, _ = self.files.build()
        merge = read_zip(self.tree(self.files.output)["Media/DLCZips/3000_pri_65.zip"])[0][1]
        self.assertEqual(rows_of(merge, "SELECT Id, PerformanceIndex, IsUnicorn, BaseCost FROM Data_Car ORDER BY Id"),
                         [(320, 0.6, 0, 5000), (1082, 0.481, 0, 21000)])
        self.assertEqual([(car["id"], car["price_source"]) for car in report["cars"]], [(320, "own"), (1082, 1700)])
        self.assertEqual(report["strings"], "PKG/StringTables_pri_2950.zip")

    def test_a_patch_at_the_packages_priority_is_refused(self):
        self.files.add_patch("OTHER", "90000000_merge.slt", [self.files.schema])
        with self.assertRaisesRegex(ValueError, "90000000.*OTHER"):
            self.files.build()

    def test_a_later_patch_that_ships_the_cars_is_refused_and_one_that_does_not_is_not(self):
        self.files.add_patch("LATER", "95000000_merge.slt", [
            self.files.schema, f"INSERT INTO Data_Car VALUES (1648, 2013, 16, '{name(102)}', 'HON_CivicSi_13', "
                               "23000, 0.551, 1, 0, 1)"])
        self.files.build()
        self.files.add_patch("LATER", "95000000_merge.slt", [
            self.files.schema, f"INSERT INTO Data_Car VALUES (1082, 2009, 14, '{name(101)}', 'FOR_Fiesta_09', "
                               "19000, 0.481, 1, 1, 1)"])
        with self.assertRaisesRegex(ValueError, "LATER.*car 1082"):
            self.files.build(self.files.output.with_name("again"))

    def test_a_later_patch_that_cannot_be_read_is_refused(self):
        clone_tests.write_zip(self.files.state / clone_tests.TITLE / "00000002/SQL/Media/DLCZips/1_pri_65.zip",
                              {"media/db/patch/95000000_execute.slt": b"UPDATE Data_Car SET IsUnicorn=1"})
        with self.assertRaisesRegex(ValueError, "cannot read"):
            self.files.build()

    def test_an_offering_already_used_by_an_offer_is_refused(self):
        self.files.add_patch("OFFER", "2950000_merge.slt", [
            "CREATE TABLE ContentOffers (OfferId INTEGER PRIMARY KEY, PubOfferingID INT)",
            "INSERT INTO ContentOffers VALUES (7, 3000)"])
        with self.assertRaisesRegex(ValueError, "offering 3000"):
            self.files.build()

    def test_equal_inputs_give_equal_packages(self):
        _, header = self.files.build()
        _, again = self.files.build(self.files.output.with_name("again"))
        self.assertEqual(self.tree(self.files.output), self.tree(self.files.output.with_name("again")))
        self.assertEqual(header, again)

    def test_the_build_changes_no_source_file(self):
        before = self.files.hashes()
        self.files.build()
        self.assertEqual(self.files.hashes(), before)

    def test_an_existing_output_or_a_failed_build_leaves_nothing_behind(self):
        self.files.output.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.files.build()
        self.files.output.rmdir()
        with self.assertRaisesRegex(ValueError, "not in the game database"):
            self.files.build(cars=CARS + [{"id": 330, "media_name": "LOT_ElanSprint_72"}])
        self.assertEqual(list(self.files.output.parent.iterdir()), [])

    def test_the_build_command_writes_the_tree_and_its_header_and_ignores_its_own_installed_copy(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        cars = self.files.root / "cars.json"
        cars.write_text(json.dumps({"schema_version": 1, "cars": CARS}), encoding="utf-8")
        args = ["build", "--state-root", self.files.state, "--game-root", self.files.game, "--extractor",
                self.files.root / "x.exe", "--cars", cars]
        out, err, folder = io.StringIO(), io.StringIO(), self.files.root / "built"
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(unicorns.main([str(arg) for arg in args + ["--output", folder]]), 0, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["package_id"], unicorns.PACKAGE_ID)
        self.assertEqual(len((folder / f"{unicorns.PACKAGE_ID}.header").read_bytes()), 332)
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            self.assertEqual(unicorns.main([str(arg) for arg in args + ["--output", folder]]), 1)
        self.assertIn("already exists", err.getvalue())
        # Installed, its own priority and rows (IsUnicorn 0) would refuse a rebuild if it were read.
        installed = self.files.state / clone_tests.TITLE / "00000002" / unicorns.PACKAGE_ID
        (folder / unicorns.PACKAGE_ID).rename(installed)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            self.assertEqual(unicorns.main([str(arg) for arg in args + ["--output", self.files.root / "rebuilt"]]), 0,
                             err.getvalue())


if __name__ == "__main__":
    unittest.main()
