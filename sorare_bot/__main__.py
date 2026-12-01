"""Point d'entrée CLI pour sorare_bot."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path

from sorare_bot import store
from sorare_bot.bot import load_dotenv, load_settings, print_report, run
from sorare_bot.cable import stream
from sorare_bot.queries import SUBSCRIPTIONS

logger = logging.getLogger(__name__)


async def capture(count: int, out_dir: Path = Path("tests/fixtures")) -> None:
    """Capture les `count` premières trames data de chaque abonnement dans `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = {name: 0 for name in SUBSCRIPTIONS}
    api_key = os.environ.get("SORARE_API_KEY") or None

    async for name, data in stream(SUBSCRIPTIONS, api_key=api_key):
        if counts.get(name, count) < count:
            counts[name] += 1
            idx = counts[name]
            target = out_dir / f"{name}_{idx}.json"
            target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            logger.info("Capturé %s (%d/%d)", target.name, idx, count)
            if all(c >= count for c in counts.values()):
                break


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(prog="sorare_bot", description="Observateur de marché Sorare")
    subparsers = parser.add_subparsers(dest="command", required=True)

    cap_parser = subparsers.add_parser("capture", help="Capture des payloads réels en direct")
    cap_parser.add_argument("count", type=int, help="Nombre de trames par abonnement à capturer")
    subparsers.add_parser("run", help="Lance l'observateur, la page locale et les alertes")
    subparsers.add_parser("report", help="Affiche le rapport des volumes et alertes")

    args = parser.parse_args(argv)
    if args.command == "capture":
        try:
            asyncio.run(capture(args.count))
        except KeyboardInterrupt:
            pass
    elif args.command == "run":
        load_dotenv()
        settings = load_settings(os.environ)
        try:
            asyncio.run(run(settings))
        except KeyboardInterrupt:
            pass
    elif args.command == "report":
        load_dotenv()
        settings = load_settings(os.environ)
        conn = store.connect(settings.db_path)
        try:
            print_report(conn)
        finally:
            conn.close()


if __name__ == "__main__":
    main()
