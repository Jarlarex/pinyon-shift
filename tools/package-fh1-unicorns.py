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

The package has the livery packages' shape without their car files: an offer
file (whose offering no offer row names, so its licence owns nothing) and one
archive holding only the merge, numbered after every installed patch.
tools/manage-fh1-dlc.py installs it beside the player's owned DLC.
"""
import argparse
import functools
import hashlib
import importlib.util
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAR_LIST = ROOT / "config/unicorn-cars.json"
PACKAGE_ID = hashlib.sha1(b"pinyon-shift/unicorn-cars").hexdigest().upper() + "4D"   # the shape of Turn 10's IDs
HEADER_NAME = "Unicorn cars"
OFFERING = 3000   # Media/3000.puboffer; below the livery cars' 3001-3007
# After every installed patch (Turn 10's highest is the Rockstar Shelby's 55296000), so none puts the flag back.
PRIORITY = 90_000_000
MERGE = f"media/db/patch/{PRIORITY}_merge.slt"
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


# -- package ----------------------------------------------------------------

def check_patches(sources, cars: list[dict]) -> None:
    """Refuse the installed patches that would undo the package: another patch at its priority,
    and a later patch that ships any of the cars' Data_Car rows or that cannot be read."""
    ids = sorted(car["id"] for car in cars)
    for patch in sources.patches():
        if patch.priority == PRIORITY:
            raise ValueError(f"database patch priority {PRIORITY} is already used by {patch.source}")
        if patch.priority < PRIORITY:
            continue
        con = sqlite3.connect(":memory:")
        try:
            con.deserialize(sources.member(patch.archive, patch.info))
            hit = None
            if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='Data_Car'").fetchone():
                hit = con.execute(f"SELECT Id FROM Data_Car WHERE Id IN ({','.join('?' * len(ids))}) ORDER BY Id",
                                  ids).fetchone()
        except sqlite3.DatabaseError:
            raise ValueError(f"{patch.source} holds a later database patch ({patch.priority}_{patch.mode}.slt) this "
                             f"tool cannot read; it may hide the Unicorn cars again") from None
        finally:
            con.close()
        if hit:
            raise ValueError(f"{patch.source} changes car {hit[0]} in a later database patch "
                             f"({patch.priority}_{patch.mode}.slt); it would hide the Unicorn cars again")


def english_names(sources) -> tuple[dict[int, str], str | None]:
    """The English Data_Car strings by key, from the highest-priority installed table, and where
    they came from; empty when no English table is installed."""
    tables = sources.string_tables("data_car.str")
    language = next((language for language in tables if language.upper() == "EN"), None)
    if language is None:
        return {}, None
    _, label, data = tables[language]
    return dict(_load_tool("fh1-strings").parse(data)), label


def build_package(sources, output: Path, cars: list[dict]) -> tuple[dict, bytes]:
    """Build the Unicorn cars' package into `output` (the folder installed as
    00000002/<package ID>) and return its report and content header. `sources` (car-clone's view
    of the player's files) is only read; an existing output is refused, and a failed build leaves
    no output."""
    started = time.perf_counter()
    output = Path(output)
    if output.exists():
        raise ValueError(f"{output} already exists; choose a new output folder")
    check_patches(sources, cars)
    names, strings = english_names(sources)
    db = sources.database()
    try:
        if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ContentOffers'").fetchone() and
                db.execute("SELECT 1 FROM ContentOffers WHERE PubOfferingID=?", (OFFERING,)).fetchone()):
            raise ValueError(f"offering {OFFERING} is already used by an offer; its licence would grow")
        merge, rows = unicorn_rows(db, cars, names)
    finally:
        db.close()
    livery = _load_tool("package-fh1-livery")
    files = {f"Media/{OFFERING}.puboffer": livery.PUBOFFER,
             f"Media/DLCZips/{OFFERING}_pri_65.zip": _load_tool("patch-fh1-archive").write_archive([(MERGE, merge)])}
    output.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{output.name}-", dir=output.parent))
    try:
        package = work / "package"
        for path, data in files.items():
            (package / path).parent.mkdir(parents=True, exist_ok=True)
            (package / path).write_bytes(data)
        package.rename(output)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    header = livery.content_header(PACKAGE_ID, HEADER_NAME)
    return {
        "package_id": PACKAGE_ID, "header_name": HEADER_NAME,
        "header_sha256": hashlib.sha256(header).hexdigest().upper(), "license_mask": f"{livery.LICENSE_MASK:08X}",
        "pub_offering_id": OFFERING, "priority": PRIORITY, "cars": rows["cars"], "strings": strings,
        "files": [{"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest().upper()}
                  for path, data in sorted(files.items())],
        "seconds": round(time.perf_counter() - started, 1),
    }, header


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="build the Unicorn cars' package and header into a folder, for inspection")
    build.add_argument("--state-root", type=Path, required=True, help="the installed preview state (.local/preview)")
    build.add_argument("--game-root", type=Path, required=True, help="the extracted disc (.local/game/eur-base)")
    build.add_argument("--output", type=Path, required=True,
                       help="a folder receiving <package ID>/ and <package ID>.header")
    build.add_argument("--extractor", type=Path, help="archive extractor (default: the one the build made)")
    build.add_argument("--cars", type=Path, default=CAR_LIST, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        cars = load_cars(args.cars)
        extractor = args.extractor or _load_tool("manage-fh1-dlc").default_extractor()
        # A build never sees its own installed package, so the package can be built again.
        sources = _load_tool("clone-fh1-car").Sources(args.state_root.absolute(), args.game_root.absolute(),
                                                      extractor.resolve(), exclude={PACKAGE_ID})
        header_path = args.output / f"{PACKAGE_ID}.header"
        if header_path.exists():
            raise ValueError(f"{header_path} already exists; choose a new output folder")
        report, header = build_package(sources, args.output / PACKAGE_ID, cars)
        header_path.write_bytes(header)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
