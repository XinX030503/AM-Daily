"""Create a local .env without entering, reading, or uploading credentials."""

import re
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]


def ask(label: str, default: str, validate) -> str:
    while True:
        value = input(f"{label} [{default}]: ").strip() or default
        if validate(value):
            return value
        print("Invalid value. Please try again.")


def is_timezone(value: str) -> bool:
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        return False
    return True


def main() -> int:
    path = ROOT / ".env"
    if path.exists():
        print(".env already exists. Edit it directly. No changes were made.")
        return 1
    try:
        region = ask(
            "Apple storefront", "jp", lambda v: bool(re.fullmatch(r"[a-zA-Z]{2}", v))
        ).lower()
        tz_default = {
            "jp": "Asia/Tokyo",
            "cn": "Asia/Shanghai",
            "us": "America/Los_Angeles",
        }.get(region, "UTC")
        zone = ask("Time zone", tz_default, is_timezone)
        def valid_id(value: str) -> bool:
            return not value or bool(re.fullmatch(r"p\.[A-Za-z0-9._-]+", value))

        today = ask("Daily playlist library ID (Enter to skip)", "", valid_id)
        history = ask(
            "Archive playlist library ID (Enter to skip)",
            "",
            lambda v: valid_id(v) and (not v or v != today),
        )
        model = ask(
            "LLM model",
            "gemini-4-helium",
            lambda v: bool(re.fullmatch(r"[A-Za-z0-9._:/-]+", v)),
        )
    except (EOFError, KeyboardInterrupt):
        print("\nCanceled. No changes were made.")
        return 1
    values = {
        "APPLE_STOREFRONT": region,
        "APP_TIMEZONE": zone,
        "TODAY_PLAYLIST_ID": today,
        "HISTORY_PLAYLIST_ID": history,
        "LLM_MODEL": model,
    }
    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    lines = []
    for line in template.splitlines():
        key = line.partition("=")[0]
        lines.append(f"{key}={values[key]}" if key in values else line)
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
    except FileExistsError:
        print(".env already exists. No changes were made.")
        return 1
    print(
        "Created ignored .env. Fill APPLE_USER_TOKEN and LLM_API_KEY privately."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
