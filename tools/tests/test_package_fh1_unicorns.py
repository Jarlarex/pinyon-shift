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


if __name__ == "__main__":
    unittest.main()
