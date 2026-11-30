"""Retired entry point: do not import or load the unverified local engine."""


def main() -> int:
    print("[X] Local voice is disabled. See SECURITY.md for runtime and weight verification.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
