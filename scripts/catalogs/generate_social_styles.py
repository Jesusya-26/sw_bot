"""Rebuild packaged presentation ranges from validated source nodes."""

from pathlib import Path
from pprint import pformat

import black

from sw_bot.modules.catalogs.social_source_bundle import build_social_source_styles

ROOT = Path(__file__).resolve().parents[2]


def generate_source() -> str:
    """Render the pinned registry without changing the packaged output."""
    source = (
        '"""Generated source style ranges; rebuild with build_social_source_styles()."""\n\n'
        + "SOCIAL_SOURCE_STYLES = "
        + pformat(build_social_source_styles(ROOT), sort_dicts=False, width=110)
        + "\n"
    )
    return black.format_str(source, mode=black.Mode(line_length=120))


def main() -> None:
    """Rebuild packaged presentation ranges from the local catalog sources."""
    output = ROOT / "src/sw_bot/modules/catalogs/social_source_styles.py"
    output.write_text(generate_source(), encoding="utf-8")
    print("Generated verified social style ranges.")


if __name__ == "__main__":
    main()
