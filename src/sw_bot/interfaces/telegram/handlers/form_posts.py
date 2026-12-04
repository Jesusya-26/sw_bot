"""Post history and optional post-based changes share one navigation entry."""

from sw_bot.interfaces.telegram.controls import number, send
from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text

from .change_input import effect_menu


async def show_posts(message, services, telegram_id, character_id, offset=0):
    """Keep submission inside the post list and offer it only to the active owner."""
    posts = await services.posts.list_character_posts(
        telegram_id=telegram_id, character_id=character_id, offset=offset, limit=10
    )
    rows = [
        [(f"{VALUE_LABELS.get(post['post_type'], 'Пост')} · {post['url'][-55:]}", f"sw:post:{post['post_id']}")]
        for post in posts
    ]
    current = await services.character_queries.get_current(telegram_id=telegram_id)
    if current and current.character_id == character_id:
        rows.insert(0, [(copy_text("form_posts.show_posts.text_01"), f"sw:postnew:{character_id}")])
    if len(posts) == 10:
        rows.append([(copy_text("dossier_pages.dossier_page.text_02"), f"sw:posts:{character_id}:{offset + 11}")])
    if offset:
        rows.append(
            [(copy_text("dossier_pages.dossier_page.text_01"), f"sw:posts:{character_id}:{max(1, offset - 9)}")]
        )
    rows.extend(
        [
            [(copy_text("presentation.main_keyboard.text_03"), "sw:requests:0")],
            [(copy_text("application._route_callback.text_08"), f"sw:char:{character_id}")],
        ]
    )
    await send(
        message,
        card(
            copy_text("form_posts.show_posts.text_06"),
            (copy_text("form_posts.show_posts.text_07") if posts else copy_text("form_posts.show_posts.text_08")),
            icon=copy_text("icons.registration"),
        ),
        rows,
    )


async def handle_post_callback(message, services, telegram_id, action, parts):
    """Dispatch post submission and browsing callbacks."""
    if action not in {"post", "postchange"} or len(parts) != 1:
        return False
    post = await services.posts.get_post(telegram_id=telegram_id, post_id=number(parts[0]))
    if action == "postchange":
        from .form_changes import proposal_payload  # pylint: disable=import-outside-toplevel

        saved = await services.conversations.get_character_draft(
            telegram_id=telegram_id, character_id=post["character_id"], mode="proposal"
        )
        await effect_menu(
            message,
            services,
            telegram_id,
            {
                **proposal_payload(post["character_id"], saved),
                "basis_post_id": post["post_id"],
                "basis_url": post["url"],
                "_return_to": f"sw:post:{post['post_id']}",
            },
        )
        return True
    changes = await services.dossier_changes.list_post_changes(telegram_id=telegram_id, post_id=post["post_id"])
    rows = [[(copy_text("form_posts.handle_post_callback.text_01"), f"sw:postchange:{post['post_id']}")]]
    rows.extend(
        [
            (
                copy_text(
                    "form_posts.handle_post_callback.text_02",
                    request_id=request.request_id,
                    value=VALUE_LABELS.get(request.status, request.status),
                ),
                f"sw:req:{request.request_id}",
            )
        ]
        for request in changes
    )
    rows.append([(copy_text("form_posts.handle_post_callback.text_03"), f"sw:posts:{post['character_id']}:1")])
    await send(
        message,
        card(
            copy_text("form_effects.choose_change_basis.text_07"),
            f"{VALUE_LABELS.get(post['post_type'], 'Пост')}\n{post['url']}\n\n"
            + (
                copy_text("form_posts.handle_post_callback.text_05")
                if changes
                else copy_text("form_posts.handle_post_callback.text_06")
            ),
        ),
        rows,
    )
    return True
