import argparse
import json
from pathlib import Path

from scryer.config import Settings
from scryer.main import create_app


def export_openapi(output_path: Path | None = None) -> str:
    app = create_app(Settings(enable_market_workers=False))
    schema = app.openapi()
    serialized = json.dumps(schema, indent=2) + "\n"
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(serialized, encoding="utf-8")
    return serialized


def main() -> None:
    parser = argparse.ArgumentParser(description="Export Scryer OpenAPI schema as JSON.")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional file path to write the OpenAPI JSON schema.",
    )
    args = parser.parse_args()
    serialized = export_openapi(args.output)
    if args.output is None:
        print(serialized, end="")


if __name__ == "__main__":
    main()
