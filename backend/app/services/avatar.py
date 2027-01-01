from io import BytesIO

from PIL import Image, ImageOps

MAX_AVATAR_BYTES = 2 * 1024 * 1024
MAX_AVATAR_PIXELS = 12_000_000
AVATAR_SIZE = (256, 256)


def normalize_avatar(content: bytes) -> bytes:
    try:
        with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > MAX_AVATAR_PIXELS or getattr(source, "is_animated", False):
                raise ValueError("Şəklin ölçüsü və ya formatı dəstəklənmir.")
            with ImageOps.exif_transpose(source) as rotated:
                square = ImageOps.fit(rotated, AVATAR_SIZE).convert("RGBA")
            with Image.new("RGB", AVATAR_SIZE, "white") as clean, BytesIO() as encoded:
                clean.paste(square, mask=square.getchannel("A"))
                clean.save(encoded, format="JPEG", quality=88)
                return encoded.getvalue()
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("Yalnız etibarlı JPEG, PNG və ya WebP şəkli seç.") from error
