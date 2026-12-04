"""Generate or verify the packaged atlas release from an approved editor export."""

import argparse
from pathlib import Path

from sw_bot.modules.world_map.publish import publish
from sw_bot.modules.world_map.release import RELEASE_PATH


def main() -> None:
    """Project the editor export into the server-only atlas snapshot."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="Version 3 editor export JSON")
    parser.add_argument("--output", type=Path, default=RELEASE_PATH, help="Server snapshot path")
    parser.add_argument("--check", action="store_true", help="Verify the snapshot without writing it")
    arguments = parser.parse_args()
    try:
        revision = publish(arguments.export, arguments.output, check=arguments.check)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Atlas publication failed: {error}\n")
    print(revision)


if __name__ == "__main__":
    main()
