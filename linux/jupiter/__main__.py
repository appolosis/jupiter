import sys

from .app import JupiterApplication


def main() -> int:
    return JupiterApplication().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
