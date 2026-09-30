"""Demo only: play the part of suppliers and staff."""

from __future__ import annotations

import argparse
import re
import shutil
import smtplib
from email.message import EmailMessage
from pathlib import Path


def sender_for(name: str) -> str:
    match = re.match(r"stock_([a-z])_", name)
    letter = match.group(1) if match else "x"
    return f"stock@supplier-{letter}.example"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--smtp-host", required=True)
    parser.add_argument("--smtp-port", type=int, default=25)
    parser.add_argument("--to", required=True)
    args = parser.parse_args()

    for path in sorted((args.data / "extra" / "mail").glob("*")):
        message = EmailMessage()
        message["From"] = sender_for(path.name)
        message["To"] = args.to
        message["Subject"] = f"Stany magazynowe ({path.stem})"
        message.set_content("W załączniku aktualne stany magazynowe.")
        message.add_attachment(
            path.read_bytes(), maintype="text", subtype="csv", filename=path.name
        )
        with smtplib.SMTP(args.smtp_host, args.smtp_port, timeout=30) as smtp:
            smtp.send_message(message)
        print(f"mailed  {path.name} from {message['From']}")

    args.inbox.mkdir(parents=True, exist_ok=True)
    for path in sorted((args.data / "extra" / "inbox").glob("*")):
        shutil.copy2(path, args.inbox / path.name)
        print(f"dropped {path.name} into {args.inbox}")


if __name__ == "__main__":
    main()
