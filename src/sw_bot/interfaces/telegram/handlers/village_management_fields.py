"""Russian labels and typed field choices for village administration forms."""

from sw_bot.messages import text as copy_text

SECTION_TITLES = {
    "profile": copy_text("village_management_fields.text_01"),
    "buildings": copy_text("village_view.text_04"),
    "teams": copy_text("village_view.text_02"),
    "organizations": copy_text("village_view.text_03"),
    "documents": copy_text("village_view.text_06"),
    "treasury": copy_text("village_view.text_07"),
    "awareness": copy_text("village_view.text_08"),
}
FIELDS = {
    "profile": (
        ("name", copy_text("presentation.render_request.text_07"), "text"),
        ("full_name", copy_text("village_management_fields.text_09"), "optional"),
        ("description", copy_text("village_management_fields.text_10"), "optional"),
        ("leader_name", copy_text("village_management_fields.text_11"), "optional"),
        ("base_farms", copy_text("village_management_fields.text_12"), "integer"),
        ("base_mines", copy_text("village_management_fields.text_13"), "integer"),
        ("status", copy_text("presentation.text_84"), "village_status"),
    ),
    "buildings": (
        ("name", copy_text("presentation.render_request.text_07"), "text"),
        ("description", copy_text("village_management_fields.text_10"), "optional"),
        ("building_type_id", copy_text("navigation.requests_list.text_14"), "building_type"),
        ("effect", copy_text("style.text_12"), "optional"),
        ("map_cell", copy_text("village_management_fields.text_19"), "map_cell"),
        ("status", copy_text("presentation.text_84"), "building_status"),
    ),
    "teams": (
        ("name", copy_text("presentation.render_request.text_07"), "text"),
        ("specialization", copy_text("presentation._personal_sealing.text_06"), "optional"),
        ("description", copy_text("village_management_fields.text_10"), "optional"),
        ("status", copy_text("presentation.text_84"), "team_status"),
    ),
    "documents": (
        ("title", copy_text("presentation.render_request.text_07"), "text"),
        ("body", copy_text("village_management_fields.text_10"), "optional"),
        ("kind", copy_text("village_management_fields.text_27"), "document_kind"),
        ("is_private", copy_text("village_management_fields.text_28"), "boolean"),
    ),
    "organizations": (
        ("title", copy_text("presentation.render_request.text_07"), "text"),
        ("body", copy_text("village_management_fields.text_10"), "optional"),
        ("is_private", copy_text("village_management_fields.text_28"), "boolean"),
    ),
    "treasury": (("amount_ryo", copy_text("village_management_fields.text_32"), "money"),),
    "awareness": (("value", copy_text("village_management_fields.text_33"), "integer"),),
}
ENUMS = {
    "boolean": ((copy_text("fields.choices_for.text_01"), True), (copy_text("fields.choices_for.text_03"), False)),
    "village_status": (
        (copy_text("village_management_fields.text_36"), "active"),
        (copy_text("village_management_fields.text_37"), "inactive"),
        (copy_text("presentation.text_16"), "archived"),
    ),
    "team_status": (
        (copy_text("village_management_fields.text_39"), "active"),
        (copy_text("display_values.text_61"), "disbanded"),
    ),
    "building_status": (
        (copy_text("village_management_fields.text_41"), "planned"),
        (copy_text("display_values.text_52"), "under_construction"),
        (copy_text("village_management_fields.text_39"), "active"),
        (copy_text("presentation.text_26"), "damaged"),
        (copy_text("display_values.text_53"), "closed"),
        (copy_text("presentation.text_16"), "archived"),
    ),
    "document_kind": (
        (copy_text("village_management_fields.text_47"), "document"),
        (copy_text("village_management_fields.text_48"), "note"),
    ),
}
REFERENCE_KINDS = {"building_type"}
