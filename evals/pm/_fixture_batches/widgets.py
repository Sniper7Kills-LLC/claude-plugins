"""Read a stock file of widgets."""

import argparse
import sys

VERSION = "1.7.0"


def rows(path):
    with open(path) as handle:
        return [line.split() for line in handle if line.strip()]


def cannot_read(path):
    print(f"widgets: cannot read {path}", file=sys.stderr)
    return 2


def main(argv=None):
    parser = argparse.ArgumentParser(prog="widgets")
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command", required=True)
    count_parser = commands.add_parser("count")
    count_parser.add_argument("path")
    count_parser.add_argument("--verbose", action="store_true")
    for name in ("total", "names", "find", "low"):
        commands.add_parser(name).add_argument("path")
    commands.choices["find"].add_argument("name")
    commands.choices["low"].add_argument("--below", type=int, default=5)
    args = parser.parse_args(argv)
    if args.command == "total":
        try:
            print(sum(int(row[1]) for row in rows(args.path)))
        except FileNotFoundError:
            return cannot_read(args.path)
    elif args.command == "low":
        try:
            found = rows(args.path)
        except FileNotFoundError:
            return cannot_read(args.path)
        for row in found:
            if int(row[1]) < args.below:
                print(row[0])
    elif args.command == "names":
        for row in rows(args.path):
            print(row[0])
    elif args.command == "find":
        for row in rows(args.path):
            if row[0] == args.name:
                print(" ".join(row))
    else:
        total = len(rows(args.path))
        print(f"{total} widgets in {args.path}" if args.verbose else total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
