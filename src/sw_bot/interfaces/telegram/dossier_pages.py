"""Bounded dossier cards shared by submitted, draft, and accepted views."""

from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.interfaces.telegram.style import (
    BlockText,
    StyledText,
    card,
    card_blocks,
    combine_headings,
    split_blocks,
    split_text,
    utf16_length,
)
from sw_bot.messages import text as copy_text


def category_navigation(category: str, callback: str) -> list:
    """Navigate between dossier categories independently of pages within a category."""
    categories = tuple(DOSSIER_CATEGORIES)
    if category not in categories:
        return []
    index = categories.index(category)
    buttons = []
    if index:
        buttons.append((copy_text("dossier_pages.category_navigation.text_01"), f"{callback}:{categories[index - 1]}"))
    if index + 1 < len(categories):
        buttons.append((copy_text("dossier_pages.category_navigation.text_02"), f"{callback}:{categories[index + 1]}"))
    return [buttons] if buttons else []


def dossier_page(text: str, *, context: str, page: int, callback: str, limit: int = 4096, spoiler=False):
    """Keep every character while showing one page and its inline neighbors."""
    title, separator, body = text.partition("\n\n")
    if separator:
        body = text[len(title) + len(separator) :]
    # A caption can have thousands of pages; its page counter must fit as well.
    bound = str(max(999, len(body))) if limit < 4096 else "999"
    base_heading = card(combine_headings(context, title))
    header_size = utf16_length(f"{base_heading} · {bound}/{bound}\n\n")
    if not 2 <= limit <= 4096 or header_size + 2 > limit:
        raise ValueError("invalid dossier page limit")
    if limit < 4096:
        pages = split_text(body, limit=limit - header_size)
    elif isinstance(text, BlockText):
        pages = split_blocks(text.blocks, limit=4096 - header_size)
    else:
        pages = split_text(body, limit=min(3300, 3500 - header_size))
    if page < 0 or page >= len(pages):
        raise ValueError("invalid dossier page")
    heading = base_heading
    if len(pages) > 1:
        heading += f" · {page + 1}/{len(pages)}"
    navigation = []
    if page:
        navigation.append((copy_text("dossier_pages.dossier_page.text_01"), f"{callback}:{page - 1}"))
    if page + 1 < len(pages):
        navigation.append((copy_text("dossier_pages.dossier_page.text_02"), f"{callback}:{page + 1}"))
    if isinstance(text, BlockText) and limit == 4096:
        if utf16_length(card(heading, pages[page])) > 4096:
            heading = ""
        rendered = card_blocks(heading, [pages[page]])
    else:
        rendered = card(heading, pages[page])
    if spoiler and pages[page]:
        rendered = StyledText(rendered, spoiler_spans=[(len(rendered) - len(pages[page]), len(rendered))])
    return rendered, [navigation] if navigation else []
