"""Package the sample's first-stage plan without starting a run."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    example = Path(__file__).resolve().parent
    with ZipFile(args.output, "x", ZIP_DEFLATED) as bundle:
        bundle.write(example / "PLAN_STAGE_1.md", "PLAN.md")
        bundle.writestr("PROJECT_BACKGROUND.md", "An invented CSV series with a standard-library reader.\n")


if __name__ == "__main__":
    main()
