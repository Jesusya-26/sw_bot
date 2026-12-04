"""Bound the design data shared by the editor and the print renderer."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80, pattern=r"^[^\x00-\x1f]*$")]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2400, pattern=r"^[^\x00]*$")]
ImageId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
Section = Literal["overview", "equipment", "combat", "social", "stats", "statistics", "features"]
CoverField = Literal["village", "rank", "clan", "age"]

SECTION_ORDER = ("overview", "stats", "features", "combat", "social", "equipment", "statistics")
PRESETS = {
    "brand": {"paper": "#351817", "ink": "#fff3ef", "accent": "#ff6d60", "frame": "line", "typeface": "bold"},
    "standard": {"paper": "#f5f1e8", "ink": "#202720", "accent": "#486052", "frame": "line", "typeface": "editorial"},
    "scroll": {"paper": "#f4e5c7", "ink": "#332519", "accent": "#985136", "frame": "double", "typeface": "serif"},
    "shadow": {"paper": "#20262e", "ink": "#f1eee6", "accent": "#a4beaa", "frame": "line", "typeface": "compact"},
    "flame": {"paper": "#fbefe6", "ink": "#35231e", "accent": "#a23528", "frame": "off", "typeface": "bold"},
}


class EditorModel(BaseModel):
    """Reject undeclared fields and type coercion at the API boundary."""

    model_config = ConfigDict(extra="forbid", strict=True)


class Block(EditorModel):
    """A canonical section, a character image, or a free text block."""

    kind: Literal["section", "image", "text"]
    section: Section | None = None
    title: ShortText = ""
    body: LongText = ""
    image: ImageId | None = None
    visible: bool = True

    @model_validator(mode="after")
    def check_kind(self):
        """Keep field meanings unambiguous across the renderer and editor."""
        if (self.kind == "section") != (self.section is not None) or (self.kind != "image" and self.image is not None):
            raise ValueError("Несовместимые настройки блока.")
        return self


class Design(EditorModel):
    """A single saved version of one character's presentation."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] = "Основное"
    preset: Literal["brand", "standard", "scroll", "shadow", "flame"] = "standard"
    title: ShortText = ""
    subtitle: ShortText = ""
    quote: Annotated[str, StringConstraints(strip_whitespace=True, max_length=240, pattern=r"^[^\x00]*$")] = ""
    portrait: ImageId | None = None
    background: ImageId | None = None
    emblem: ImageId | None = None
    crop_x: int = Field(default=50, ge=0, le=100)
    crop_y: int = Field(default=50, ge=0, le=100)
    cover_fields: list[CoverField] = Field(default_factory=lambda: ["village", "rank"], max_length=4)
    paper: Color = "#f5f1e8"
    ink: Color = "#202720"
    accent: Color = "#486052"
    typeface: Literal["editorial", "serif", "bold", "compact"] = "editorial"
    frame: Literal["off", "line", "double"] = "line"
    spacing: Literal["compact", "normal", "wide"] = "normal"
    blocks: list[Block] = Field(default_factory=list, max_length=22)

    @model_validator(mode="after")
    def check_layout(self):
        """Allow a canonical dossier section or cover fact at most once."""
        sections = [block.section for block in self.blocks if block.kind == "section"]
        if len(sections) != len(set(sections)) or len(self.cover_fields) != len(set(self.cover_fields)):
            raise ValueError("Разделы и сведения обложки не должны повторяться.")
        if len(image_ids(self)) > 12:
            raise ValueError("В одном оформлении можно использовать до 12 разных изображений.")
        if any(int(value) >= 2**63 for value in image_ids(self)):
            raise ValueError("Недопустимое изображение.")
        return self


class DesignCollection(EditorModel):
    """Replace a character's designs atomically after checking the revision."""

    revision: int = Field(ge=0, lt=2**31 - 1)
    designs: list[Design] = Field(min_length=1, max_length=8)
    use_default: bool = False


def image_ids(design: Design) -> set[str]:
    """Return every stored image reference, including hidden blocks."""
    return {
        value
        for value in (design.portrait, design.background, design.emblem, *(block.image for block in design.blocks))
        if value is not None
    }


def default_design(legacy: dict) -> Design:
    """Carry the former theme and text into the initial editable version."""
    preset = legacy.get("theme", "brand")
    return Design(
        preset=preset,
        title=legacy.get("title", ""),
        quote=legacy.get("tagline", ""),
        **PRESETS[preset],
        blocks=[Block(kind="section", section=section) for section in SECTION_ORDER],
    )
