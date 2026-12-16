"""Private review of original platform screenshots. A file is not trade verification."""
import base64
import binascii
from io import BytesIO

from PIL import Image, ImageOps

MAX_BYTES=3*1024*1024
MAX_PIXELS=6_000_000


def decode_capture(encoded):
    if not isinstance(encoded,str) or not encoded or len(encoded)>4*((MAX_BYTES+2)//3):
        raise ValueError("Снимок должен быть PNG или JPEG до 3 МБ.")
    try:
        raw=base64.b64decode(encoded,validate=True)
        if len(raw)>MAX_BYTES:
            raise ValueError("Снимок больше 3 МБ.")
        with Image.open(BytesIO(raw)) as im:
            if im.format not in ("PNG","JPEG") or getattr(im,"n_frames",1)!=1:
                raise ValueError("Нужен статический PNG или JPEG.")
            if not 1<=im.width*im.height<=MAX_PIXELS or max(im.size)>4096 or min(im.size)<100:
                raise ValueError("Недопустимый размер снимка.")
            # Keep visible pixels and orientation, remove embedded metadata and active content.
            normalized=ImageOps.exif_transpose(im).convert("RGB")
            buf=BytesIO()
            normalized.save(buf,format="PNG")
            result=buf.getvalue()
            if len(result)>8*1024*1024:
                raise ValueError("Слишком большой снимок.")
            return result
    except (OSError,binascii.Error,Image.DecompressionBombError) as exc:
        raise ValueError("Не удалось прочитать снимок.") from exc


CAPTIONS=[
    "Снимок интерфейса, предоставленный владельцем. Источник и результаты не проверены независимо. Только личный просмотр.",
    "Оригинальный визуал интерфейса без изменения чисел. Загруженный снимок не подтверждает доходность. Только личный просмотр.",
]
