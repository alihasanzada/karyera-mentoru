import io
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

MAX_INPUT_CHARS = 60_000
MAX_DOCUMENT_XML_BYTES = 2 * 1024 * 1024
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class CVTextError(ValueError):
    pass


def validate_text(value: str) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text or "\x00" in text:
        raise CVTextError("CV-də oxuna bilən mətn tapılmadı.")
    if len(text) > MAX_INPUT_CHARS:
        raise CVTextError("CV mətni maksimum 60 000 simvol ola bilər.")
    return text


def extract_docx(content: bytes) -> str:
    if not content.startswith(b"PK\x03\x04"):
        raise CVTextError("Bu fayl həqiqi DOCX deyil.")
    try:
        with ZipFile(io.BytesIO(content)) as package:
            names = package.namelist()
            if (names.count("word/document.xml") != 1 or "[Content_Types].xml" not in names
                    or any(name.lower().endswith("/vbaproject.bin") for name in names)):
                raise CVTextError("Bu fayl dəstəklənən DOCX sənədi deyil.")
            with package.open("word/document.xml") as source:
                raw = source.read(MAX_DOCUMENT_XML_BYTES + 1)
        if len(raw) > MAX_DOCUMENT_XML_BYTES:
            raise CVTextError("DOCX sənədinin mətn hissəsi çox böyükdür.")
        xml = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
            raise CVTextError("Bu fayl dəstəklənən DOCX sənədi deyil.")
        root = ElementTree.fromstring(xml)
    except (BadZipFile, ElementTree.ParseError, UnicodeError, RuntimeError, NotImplementedError, OSError, KeyError) as error:
        raise CVTextError("DOCX sənədini oxumaq mümkün olmadı.") from error
    if root.tag != WORD + "document":
        raise CVTextError("Bu fayl dəstəklənən DOCX sənədi deyil.")
    body = root.find(WORD + "body")
    if body is None:
        raise CVTextError("CV-də oxuna bilən mətn tapılmadı.")
    lines = []
    for paragraph in body.iter(WORD + "p"):
        parts = []
        for element in paragraph.iter():
            if element.tag == WORD + "t":
                parts.append(element.text or "")
            elif element.tag == WORD + "tab":
                parts.append("\t")
            elif element.tag in {WORD + "br", WORD + "cr"}:
                parts.append("\n")
        lines.append("".join(parts))
    return validate_text("\n".join(lines))
