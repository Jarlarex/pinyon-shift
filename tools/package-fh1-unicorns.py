#!/usr/bin/env python3
"""Package FH1's Unicorn cars for the Autoshow, from the player's own game database.

Turn 10 gave the seven Unicorn cars away online. Their models, sounds, names and
thumbnails are on every disc; only Data_Car.IsUnicorn keeps them out of the
Autoshow, whose car list filters IsUnicorn=0. This tool writes a merge database
holding copies of their Data_Car rows that differ only in IsUnicorn 0 (and in
BaseCost when the Autoshow sells a stock version of the same car). The title
applies the <priority>_merge.slt files of every mounted package in priority
order with INSERT OR REPLACE, so the copies replace the stock rows. The barn
finds, IsUnicorn 1 as well, are left for the player to find.
"""
import functools
import importlib.util
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAR_LIST = ROOT / "config/unicorn-cars.json"
# The barn finds share IsUnicorn 1 with the Unicorn cars; they stay hidden until the player finds them.
BARN_FINDS = frozenset({251, 1040, 1105, 1154, 1155, 1219, 1277, 1301, 1386})
NEEDED = ("Id", "Year", "MakeID", "DisplayName", "MediaName", "BaseCost", "IsUnicorn", "IsSelectable")


@functools.cache
def _load_tool(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_cars(path: Path = CAR_LIST) -> list[dict]:
    """The cars to list, from config/unicorn-cars.json, in ID order. A barn find, a repeated ID and
    an entry without an ID or a plain media name are refused."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    cars = data.get("cars") if isinstance(data, dict) else None
    if not isinstance(cars, list) or not cars:
        raise ValueError(f"{path}: no cars listed")
    seen = set()
    for car in cars:
        if (not isinstance(car, dict) or type(car.get("id")) is not int or car["id"] <= 0 or
                not isinstance(car.get("media_name"), str) or not re.fullmatch(r"\w+", car["media_name"], re.ASCII)):
            raise ValueError(f"{path}: each car needs an ID and a media name, not {car!r}")
        if car["id"] in BARN_FINDS:
            raise ValueError(f"car {car['id']} is a barn find; barn finds stay hidden until the player finds them")
        if car["id"] in seen:
            raise ValueError(f"car {car['id']} is listed twice")
        seen.add(car["id"])
    return sorted((dict(car) for car in cars), key=lambda car: car["id"])


def _columns(db: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in db.execute(f"PRAGMA table_info([{table}])")]


def _english(reference, names: dict[int, str]):
    """A car's English name from its `_&<id>` Data_Car string reference; the reference itself when
    the table has no such key (or the value is plain text)."""
    key = _load_tool("clone-fh1-car").string_key(reference)
    return names.get(key, reference) if key is not None else reference


def stock_version(db: sqlite3.Connection, car: dict, listed: set[int], names: dict[int, str]) -> tuple[int, int] | None:
    """(price, ID) of the Autoshow's stock version of `car` (a Data_Car row as a dict): another
    listed car (IsUnicorn 0, IsSelectable 1) of the same make and year with the same English name.
    None when there is none; versions at different prices are refused."""
    english = _english(car["DisplayName"], names)
    matches = sorted((car_id, price) for car_id, display, price in db.execute(
        f"SELECT Id, DisplayName, BaseCost FROM Data_Car WHERE MakeID=? AND Year=? AND IsUnicorn=0 AND IsSelectable=1 "
        f"AND Id NOT IN ({','.join('?' * len(listed))})", (car["MakeID"], car["Year"], *sorted(listed)))
        if _english(display, names) == english)
    if len({price for _, price in matches}) > 1:
        versions = ", ".join(f"{car_id} at {price}" for car_id, price in matches)
        raise ValueError(f"the Autoshow sells {english} at more than one price ({versions}); "
                         f"car {car['Id']} cannot take one")
    return (matches[0][1], matches[0][0]) if matches else None


def unicorn_rows(db: sqlite3.Connection, cars: list[dict], names: dict[int, str]) -> tuple[bytes, dict]:
    """The package's merge database: the Data_Car rows of `cars` from `db` (the merged game
    database, only read) with IsUnicorn 0, each priced as the Autoshow's stock version of the same
    car where there is one, else at its own BaseCost. `names` are the English Data_Car strings by
    key. The table is created with `db`'s own statement, because the title's merge inserts
    `SELECT * FROM` the merge's table by column position. A car missing from `db`, not hidden, or
    named otherwise there is refused."""
    schema = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='Data_Car'").fetchone()
    if schema is None:
        raise ValueError("the game database has no Data_Car table")
    columns = _columns(db, "Data_Car")
    missing = [column for column in NEEDED if column not in columns]
    if missing:
        raise ValueError(f"the game database's Data_Car has no {missing[0]} column")
    listed = {car["id"] for car in cars}
    rows, report = [], []
    for car in sorted(cars, key=lambda car: car["id"]):
        found = db.execute("SELECT * FROM Data_Car WHERE Id=?", (car["id"],)).fetchall()
        if len(found) != 1:
            raise ValueError(f"car {car['id']} ({car['media_name']}) is not in the game database")
        values = dict(zip(columns, found[0]))
        if values["MediaName"] != car["media_name"]:
            raise ValueError(f"car {car['id']} is {values['MediaName']} in the game database, not {car['media_name']}")
        if values["IsUnicorn"] != 1:
            raise ValueError(f"car {car['id']} ({car['media_name']}) is already listed in the Autoshow "
                             f"(IsUnicorn {values['IsUnicorn']}); another package may list it")
        price, source = values["BaseCost"], "own"
        version = stock_version(db, values, listed, names)
        if version:
            price, source = version
        values |= {"IsUnicorn": 0, "BaseCost": price}
        rows.append(tuple(values[column] for column in columns))
        report.append({"id": car["id"], "media_name": car["media_name"], "price": price, "price_source": source})
    con = sqlite3.connect(":memory:")
    try:
        con.execute(schema[0])
        con.executemany(f"INSERT INTO [Data_Car] VALUES ({','.join('?' * len(columns))})", rows)
        # Uncommitted rows are invisible to serialize().
        con.commit()
        database = con.serialize()
    finally:
        con.close()
    return database, {"cars": report}
