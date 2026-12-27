"""``python -m iirp.guest purge [--all]``: remove guests' expired sandboxes now, or all of them."""
import argparse

from iirp.guest.cleanup import purge


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m iirp.guest")
    parser.add_argument("action", choices=["purge"])
    parser.add_argument("--all", action="store_true",
                        help="remove every guest's saved data, unexpired too")
    args = parser.parse_args(argv)
    print(f"guest sandboxes removed: {purge(everything=args.all)}", flush=True)


if __name__ == "__main__":
    main()
