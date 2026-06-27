from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

if __package__ in {None, ""}:
    sys.path.append(str(Path(__file__).resolve().parent.parent))
    from pipeline.config import Settings
    from pipeline.logging_config import configure_logging
    from pipeline.orchestrator import MultiAgentNL2SQLSystem
else:
    from .config import Settings
    from .logging_config import configure_logging
    from .orchestrator import MultiAgentNL2SQLSystem

load_dotenv()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Multi-agent multilingual NL2SQL pipeline with caching, optimization, and profiling."
    )
    parser.add_argument(
        "--query",
        type=str,
        required=True,
        help="Raw multilingual query text.",
    )
    parser.add_argument(
        "--dialect",
        type=str,
        default="postgres",
        help="SQL dialect for generation and validation.",
    )
    return parser.parse_args()


def main() -> None:
    configure_logging()
    args = parse_args()
    settings = Settings.from_env()

    system = MultiAgentNL2SQLSystem(settings=settings)
    output = system.run(raw_query=args.query, dialect=args.dialect)
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
