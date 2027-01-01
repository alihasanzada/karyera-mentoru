"""Request-only mentor moderation; never changes account state."""
import re
import unicodedata

from fastapi import HTTPException

# Whole words, not substring matches (e.g. a normal word containing "ass").
_WORDS = frozenset("""
axmaq axmaqsan gic gicsən gijdıllaq gijdillaq səfeh səfehsən
qəhbə qehbe sikdir siktir sikim amcıq amciq götvern daşşaq dassaq
orospu salak aptal gerizekalı amk
fuck fucking fucker shit bullshit bitch asshole motherfucker dickhead idiot moron
сука блядь блять хуй пизда мудак ебать дебил идиот
""".split())
_TRANSLATE = str.maketrans({"ı": "i", "İ": "i", "ə": "e", "ö": "o", "ü": "u", "ş": "s", "ç": "c", "ğ": "g"})


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if unicodedata.category(c) != "Cf").translate(_TRANSLATE)


_NORMALIZED_WORDS = {_normalize(word) for word in _WORDS}


def contains_abuse(text: str) -> bool:
    raw = unicodedata.normalize("NFKC", text).casefold()
    normalized = _normalize(raw)
    # Keep ambiguous Azerbaijani/Turkish spellings exact, not English "got" or "pic".
    return (any(token in {"göt", "piç"} for token in re.findall(r"[^\W_]+", raw))
            or any(token in _NORMALIZED_WORDS for token in re.findall(r"[^\W_]+", normalized)))


REJECTION_MESSAGE = "Bu mesajı cavablandıra bilmirəm. Zəhmət olmasa, təhqir və söyüş olmadan yenidən yaz."


def moderate(question: str) -> None:
    if contains_abuse(question):
        raise HTTPException(403, REJECTION_MESSAGE, headers={"Cache-Control": "no-store"})
