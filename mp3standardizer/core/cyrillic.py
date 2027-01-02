# -*- coding: utf-8 -*-
"""Russian names: broken encodings and transliteration.

  * fix_text(text)      - "Êèíî" -> "Кино": Windows-1251, UTF-8 or UTF-16 text that was read
    in a wrong encoding. Old MP3 files often have such tags. Other text is returned as it is;
  * looks_translit(...) - may this title be Russian written in Latin letters?
  * same_name(a, b)     - "Gruppa krovi" and "Группа крови" are one name;
  * to_cyrillic(text)   - a guess for searching. It is never used as the final name,
    because Latin letters do not say where "ь", "ы" or "э" have to be.
"""
import re

_LETTERS = re.compile(r'[^\W\d_]', re.UNICODE)
_CYRILLIC = re.compile(r'[а-яё]', re.IGNORECASE)
# Letters of cp1251 as Latin-1 shows them: А-я, Ё, ё. "×" and "÷" are "Ч" and "ч".
_HIGH = 'À-ÿ¨¸Ÿ'
_MOJIBAKE_WORD = re.compile(f"[A-Za-z{_HIGH}]+")
_UTF8_AS_LATIN = re.compile(r'(?:[ÐÑ][\x80-\xbf]){2}')
_UTF8_AS_CP1251 = re.compile(r'(?:[РС][\u0080-\u00bfЂЃ‚ѓ„…†‡€‰Љ‹ЊЌЋЏђ‘’“”•–—™љ›њќћџЎўЈ¤Ґ¦§Ё©Є«¬®Ї°±Ііґµ¶·ё№є»јЅѕї]){3}')


def has_cyrillic(text):
    return bool(_CYRILLIC.search(text or ''))


def _reencode(text, wrong, right):
    try:
        return text.encode(wrong).decode(right)
    except UnicodeError:
        return ''


def _tidy_case(text):
    """"НочЬ" -> "Ночь": earlier versions changed the case of the broken text."""
    def word(match):
        found = match.group(0)
        return found if found.isupper() or found.islower() or found[1:].islower() else found.capitalize()
    return re.sub(r'[А-Яа-яЁё]{2,}', word, text)


def _cp1251_as_latin(text):
    """Russian words consist of such letters only, while "Beyoncé" or "Mötley" have one or two."""
    words = [w for w in _MOJIBAKE_WORD.findall(text) if re.search(f'[{_HIGH}]', w)]
    # "Я" at the start of a word became "Ss" when an earlier version changed the case of "ß"
    whole = [w for w in words if re.fullmatch(f'(?:Ss)?[{_HIGH}]+', w)]
    return bool(words) and len(whole) == len(words) and max(len(w) for w in whole) >= 3


def _swap_bytes(text):
    """UTF-16 with the two bytes of every letter swapped looks like Chinese: "N" is "\u4e00".

    Spaces may have been replaced by ordinary ones already, so the text is repaired letter by letter.
    """
    out, swapped = [], 0
    for ch in text:
        code = ord(ch)
        if code < 0x80:
            out.append(ch)
            continue
        turned = (code & 0xFF) << 8 | code >> 8
        if code > 0xFFFF or turned >= 0x0530 or not chr(turned).isprintable():
            return ''
        out.append(chr(turned))
        swapped += 1
    return ''.join(out) if swapped >= 3 else ''


def fix_text(text):
    """Repair Russian text that was read in a wrong encoding."""
    if not text or text.isascii():
        return text
    if max(text) >= '\u0530':
        return _swap_bytes(text) or text
    fixed = ''
    if _UTF8_AS_LATIN.search(text):
        fixed = _reencode(text, 'latin-1', 'utf-8') or _reencode(text, 'cp1252', 'utf-8')
    elif _UTF8_AS_CP1251.search(text):
        fixed = _reencode(text, 'cp1251', 'utf-8')
    elif not has_cyrillic(text) and _cp1251_as_latin(text):
        restored = re.sub(f'(?<![A-Za-z{_HIGH}])Ss(?![A-Za-z])', 'ß', text).replace('Ÿ', 'ß')
        fixed = _reencode(restored, 'latin-1', 'cp1251')
    return _tidy_case(fixed) if has_cyrillic(fixed) else text


# --------------------------------------------------------------------------- transliteration

# Both spellings are brought to one key. Letters that are written in many ways are merged.
_FROM_CYRILLIC = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e', 'ж': 'Z', 'з': 'z', 'и': 'i', 'й': 'i',
    'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f',
    'х': 'h', 'ц': 'c', 'ч': 'C', 'ш': 'S', 'щ': 'S', 'ъ': '', 'ы': 'i', 'ь': '', 'э': 'e', 'ю': 'u', 'я': 'a',
}
_FROM_LATIN = (
    ('shch', 'S'), ('sch', 'S'), ('sh', 'S'), ('zh', 'Z'), ('kh', 'h'), ('ch', 'C'), ('ts', 'c'), ('tz', 'c'),
    ('ks', 'ks'), ('x', 'ks'), ('w', 'v'), ('ye', 'e'), ('je', 'e'), ('yo', 'e'), ('jo', 'e'), ('yu', 'u'),
    ('ju', 'u'), ('ya', 'a'), ('ja', 'a'), ('y', 'i'), ('j', 'i'),
)
_TO_CYRILLIC = (
    ('shch', 'щ'), ('sch', 'щ'), ('sh', 'ш'), ('zh', 'ж'), ('kh', 'х'), ('ch', 'ч'), ('ts', 'ц'), ('tz', 'ц'),
    ('yo', 'ё'), ('jo', 'ё'), ('yu', 'ю'), ('ju', 'ю'), ('ya', 'я'), ('ja', 'я'), ('ye', 'е'), ('je', 'е'),
    ('ia', 'ия'), ("'", 'ь'), ('x', 'кс'), ('a', 'а'), ('b', 'б'), ('c', 'к'), ('d', 'д'), ('e', 'е'), ('f', 'ф'),
    ('g', 'г'), ('h', 'х'), ('i', 'и'), ('j', 'й'), ('k', 'к'), ('l', 'л'), ('m', 'м'), ('n', 'н'), ('o', 'о'),
    ('p', 'п'), ('r', 'р'), ('s', 'с'), ('t', 'т'), ('u', 'у'), ('v', 'в'), ('w', 'в'), ('z', 'з'),
)
# Words and letter groups of other languages, mostly English
_FOREIGN_WORDS = frozenset((
    'mr mrs vain vs remix edit mix a about after again ain all alone always am an and another are around at away babe baby back bad be beat because '
    'been before best better big black blue body boy break bring burn by call can cause come could cry crazy dance day '
    'days dead deep did dirty do dont down dream drive everybody everything eyes face fall feat feel fire first fly '
    'for forever free from get girl give go god gone gonna good got gotta hard has have he heart hello her here hey '
    'high him his hit hold home hot house how i if im in into is it its jump just keep kill kiss know lady last '
    'leave let lets life light like little live lonely long look lose lost love lover made make man maybe me mind mix '
    'moment money more move much music my need never new night no nobody not nothing now of off oh old on one only '
    'original or our out over party play please power put radio rain ready real red remix ride right rock run sad say '
    'sex sexy she show sing sky slow so some somebody something song sorry soul sound star stay still stop story '
    'strong sugar summer sun super sweet take tell than that the their them then there these they thing think this '
    'time to together tonight too touch tree true try turn two under up us version very wait wake walk wanna want was '
    'way we were what when where white who why wild will wind with without woman wonder work world would yeah yes you '
    'young your amor corazon de del el la las los mi que te tu un una ich und der die das nicht je ne pas le les').split())
_FOREIGN_LETTERS = re.compile(r"[qw]|th|ck|gh|ph|ee|oo|ea|ou|ay\b|ing\b|tion|ss\b|ll\b|'(?:s|m|t|re|ll|ve|d)\b")


def split_title(title):
    """("Krasavchik", " (DJ Remix)"): the version in brackets is not a part of the name."""
    match = re.match(r'^(.*?)(\s*[(\[].*)$', title)
    return (match.group(1), match.group(2)) if match and match.group(1).strip() else (title, '')


def name_key(text):
    """One key for a Russian name in Cyrillic and in any usual transliteration."""
    text = (text or '').lower().replace('’', "'")
    if has_cyrillic(text):
        text = ''.join(_FROM_CYRILLIC.get(ch, ch) for ch in text)
    else:
        text = re.sub(r"(?<=[a-z])4|4(?=[a-z])", 'ch', text)
        for latin, letter in _FROM_LATIN:
            text = text.replace(latin, letter)
    text = re.sub(r'[^A-Za-z0-9]', '', text).replace('sC', 'S')      # "счастье" and "schastje"
    text = re.sub(r'i(?=[aeou])', '', text)
    return re.sub(r'(.)\1+', r'\1', text)


def same_name(latin, cyrillic):
    """True if `cyrillic` is the Russian spelling of `latin`."""
    key = name_key(latin)
    return has_cyrillic(cyrillic) and len(key) >= 2 and key == name_key(cyrillic)


def looks_translit(title, artist=''):
    """May the title be Russian in Latin letters? Only such names are looked up."""
    base = split_title(title or '')[0].lower().replace('’', "'")
    if not base.isascii() or len(_LETTERS.findall(base)) < 3 or has_cyrillic(artist) and not base:
        return False
    words = re.findall(r"[a-z']+", base)
    if any(w.replace("'", '') in _FOREIGN_WORDS for w in words if len(w) > 1):
        return False
    return not _FOREIGN_LETTERS.search(base)


def to_cyrillic(text):
    """A guess for the search."""
    out, low, i = [], (text or '').lower().replace('’', "'"), 0
    low = re.sub(r"(?<=[a-z])4|4(?=[a-z])", 'ch', low)
    low = re.sub(r'[iy][yj]\b', 'ий', low)
    while i < len(low):
        if low[i] == 'y':
            after_vowel = i and low[i - 1] in 'aeiouy'
            out.append('й' if after_vowel else 'ы')
            i += 1
            continue
        for latin, letter in _TO_CYRILLIC:
            if low.startswith(latin, i):
                out.append(letter)
                i += len(latin)
                break
        else:
            out.append(low[i])
            i += 1
    return ''.join(out)


_RUSSIAN_SIGNS = re.compile(r"zh|shch|kh|yy|iy\b|ij\b|ya\b|ye\b|yu|[aeo]y[kn]|ka\b|ov\b|nost|[a-z]'[a-z]?\b")


def surely_translit(title):
    """The title has signs of Russian, not only no signs of another language."""
    return looks_translit(title) and bool(_RUSSIAN_SIGNS.search(split_title(title)[0].lower()))


def respell(artist, title, known_artists, lookup=None):
    """Russian spelling of a transliterated track.

    `known_artists`: {name_key: Cyrillic name} of the user's own music. `lookup(artist, title)`
    asks the catalogs and returns (artist, title) or None. Returns (artist, title, unsure):
    `unsure` is a guess for the user if the title looks Russian but was not found.
    """
    base, suffix = split_title(title)
    latin_title = looks_translit(title)
    if not latin_title and not has_cyrillic(title):
        return artist, title, ''
    known = '' if has_cyrillic(artist) else known_artists.get(name_key(artist), '')
    found = lookup(artist, base) if latin_title and lookup else None
    new_title = found[1] + suffix if found else title
    new_artist = found[0] if found and has_cyrillic(found[0]) else known or artist
    unsure = ''
    if latin_title and not found and (known or has_cyrillic(artist) or surely_translit(title)):
        unsure = f'{new_artist if has_cyrillic(new_artist) else to_cyrillic(artist)} - {to_cyrillic(base)}{suffix}'
    return new_artist, new_title, unsure
