"""Validate the self-contained GLB subset accepted by the in-app viewer."""

import json
from struct import Struct

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.ports.documents import MAX_MODEL_BYTES, normalize_filename

HEADER = Struct("<4sII")
CHUNK = Struct("<I4s")
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_DECODED_BYTES = 96 * 1024 * 1024
MESHOPT = "EXT_meshopt_compression"
# These extensions need neither a separate asset nor a decoder retrieved at runtime.
VIEWER_EXTENSIONS = frozenset(
    {
        "EXT_mesh_gpu_instancing",
        "EXT_texture_webp",
        MESHOPT,
        "KHR_materials_anisotropy",
        "KHR_materials_clearcoat",
        "KHR_materials_dispersion",
        "KHR_materials_emissive_strength",
        "KHR_materials_ior",
        "KHR_materials_iridescence",
        "KHR_materials_sheen",
        "KHR_materials_specular",
        "KHR_materials_transmission",
        "KHR_materials_unlit",
        "KHR_materials_volume",
        "KHR_mesh_quantization",
        "KHR_texture_transform",
    }
)
INVALID = "Файл не похож на самодостаточную модель GLB 2.0 с геометрией."


def _chunks(content):
    """Accept one padded JSON chunk and one bounded binary chunk."""
    if len(content) < HEADER.size + CHUNK.size * 2:
        raise ApplicationValidationError(INVALID)
    if HEADER.unpack_from(content) != (b"glTF", 2, len(content)):
        raise ApplicationValidationError(INVALID)
    size, kind = CHUNK.unpack_from(content, HEADER.size)
    start = HEADER.size + CHUNK.size
    end = start + size
    if kind != b"JSON" or not 0 < size <= MAX_JSON_BYTES or size % 4 or end + CHUNK.size > len(content):
        raise ApplicationValidationError(INVALID)
    bin_size, bin_kind = CHUNK.unpack_from(content, end)
    if bin_kind != b"BIN\0" or bin_size == 0 or bin_size % 4 or end + CHUNK.size + bin_size != len(content):
        raise ApplicationValidationError(INVALID)
    try:
        document = json.loads(content[start:end].decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise ApplicationValidationError(INVALID) from error
    return document, bin_size


def _int(value):
    """Distinguish index and length values from JSON booleans."""
    return isinstance(value, int) and not isinstance(value, bool)


def _buffer_sizes(buffers, bin_size):
    """Accept the embedded buffer and an optional virtual Meshopt target buffer."""
    if not isinstance(buffers, list) or not 1 <= len(buffers) <= 2:
        return []
    if any(not isinstance(buffer, dict) or "uri" in buffer for buffer in buffers):
        return []
    sizes = [buffer.get("byteLength") for buffer in buffers]
    if not all(_int(size) and 0 < size <= MAX_DECODED_BYTES for size in sizes) or not 0 <= bin_size - sizes[0] <= 3:
        return []
    if len(buffers) == 2 and buffers[1].get("extensions") != {MESHOPT: {"fallback": True}}:
        return []
    return sizes


def _view_bounds(view, sizes):
    """Check that a byte view stays within the declared buffer."""
    if not isinstance(view, dict):
        return False
    index, start, length = view.get("buffer"), view.get("byteOffset", 0), view.get("byteLength")
    return (
        all(_int(value) for value in (index, start, length))
        and 0 <= index < len(sizes)
        and start >= 0
        and length > 0
        and start + length <= sizes[index]
    )


def _decode_size(view, sizes):
    """Return a bounded Meshopt byte count or reject a missing compressed source."""
    extensions = view.get("extensions", {})
    if not isinstance(extensions, dict):
        raise ApplicationValidationError(INVALID)
    compressed = extensions.get(MESHOPT)
    if compressed is None and view["buffer"] == 0:
        return 0
    if not _view_bounds(compressed, sizes[:1]):
        raise ApplicationValidationError(INVALID)
    count, stride = compressed.get("count"), compressed.get("byteStride")
    if not (_int(count) and _int(stride) and 0 < count and 0 < stride <= 256):
        raise ApplicationValidationError(INVALID)
    size = count * stride
    if size != view["byteLength"]:
        raise ApplicationValidationError(INVALID)
    return size


def _has_geometry(document, bin_size):
    """Check that geometry and textures can load without external data."""
    if not isinstance(document, dict) or not isinstance(document.get("asset"), dict):
        return False
    if document["asset"].get("version") != "2.0":
        return False
    sizes = _buffer_sizes(document.get("buffers"), bin_size)
    views = document.get("bufferViews")
    if not sizes or not isinstance(views, list) or not views or not all(_view_bounds(view, sizes) for view in views):
        return False
    if sum(_decode_size(view, sizes) for view in views) > MAX_DECODED_BYTES:
        return False
    images = document.get("images", [])
    if not isinstance(images, list) or any(
        not isinstance(img, dict) or "uri" in img or "bufferView" not in img for img in images
    ):
        return False
    return all(isinstance(document.get(key), list) and document[key] for key in ("scenes", "nodes", "meshes"))


def model_filename(filename):
    """Normalize the name of a supported model upload."""
    try:
        name = normalize_filename(filename)
    except ValueError as error:
        raise ApplicationValidationError("В имени файла есть недопустимые символы.") from error
    if not name.casefold().endswith(".glb"):
        raise ApplicationValidationError("Загрузи файл .glb. В Blender выбери экспорт glTF 2.0 и формат GLB.")
    return name


def validate_model(content, filename):
    """Bound the payload and exclude references to files fetched by the viewer."""
    name = model_filename(filename)
    if not 0 < len(content) <= MAX_MODEL_BYTES:
        raise ApplicationValidationError(f"Размер модели должен быть до {MAX_MODEL_BYTES // 1024**2} МиБ.")
    document, bin_size = _chunks(content)
    if not _has_geometry(document, bin_size):
        raise ApplicationValidationError(INVALID)
    for key in ("extensionsUsed", "extensionsRequired"):
        values = document.get(key, [])
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ApplicationValidationError(INVALID)
        if set(values) - VIEWER_EXTENSIONS:
            raise ApplicationValidationError("Экспортируй GLB со встроенными текстурами без Draco и KTX2.")
    return name
