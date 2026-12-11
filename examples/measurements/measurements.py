"""Read a small synthetic measurement series using the standard library."""

import csv
from pathlib import Path


def read_values(path: Path) -> list[int]:
    with path.open(encoding="utf-8", newline="") as source:
        rows = csv.DictReader(source)
        if rows.fieldnames != ["label", "value"]:
            raise ValueError("Expected label,value columns.")
        values = [int(row["value"]) for row in rows]
    if not values:
        raise ValueError("Expected at least one measurement.")
    return values


if __name__ == "__main__":
    values = read_values(Path(__file__).with_name("readings.csv"))
    print(f"{len(values)} measurements; sum={sum(values)}")
