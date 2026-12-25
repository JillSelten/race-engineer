"""Turns what other drivers call themselves into something your engineer can say: xX_F4st_Lando_Xx becomes Fast Lando."""
import re
import unicodedata

# What games send when someone hides their name, in the languages of the game.
HIDDEN = {"", "unknown", "player", "driver", "jugador", "joueur", "giocatore", "jogador", "spieler", "speler"}
EXTRAS = {"x", "xx", "xxx", "ttv", "tv", "yt", "twitch", "youtube"}      # not part of someone's name
LETTER_FOR = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t"}


def is_hidden(name):
    return re.sub(r"[\d\s#_]+", "", name).lower() in HIDDEN


def shown_name(car):
    """For on the board: the name as it is, or the car number if the name is hidden."""
    name, number = (car or {}).get("name", ""), (car or {}).get("number", 0)
    return name if not is_hidden(name) else f"Number {number}" if number else ""


def say_name(name, number=0):
    """For out loud. "number 33" if there's no name that can be said, or nothing if there's no number either."""
    instead = f"number {number}" if number else ""
    if is_hidden(name):
        return instead
    name = unicodedata.normalize("NFKC", name)                                # fancy letters become normal ones
    name = re.sub(r"\[.*?\]|\(.*?\)|\{.*?\}", " ", name)                      # the tag of a team
    name = "".join(c if _latin(c) else " " for c in name)
    name = re.sub(r"^[xX]{2,3}[ _.-]*(.+?)[ _.-]*[xX]{2,3}$", r"\1", name.strip())
    # A number in the middle of a word stands for a letter, any other number is left out.
    capitals = name.isupper()
    name = re.sub(rf"(?<=[A-Za-z])[013457](?=[{'A-Z' if capitals else 'a-z'}])", lambda m: LETTER_FOR[m[0]], name)
    if capitals:
        name = name.upper()
    name = re.sub(r"(?<=[a-z])(?<!\bMc)(?<!\bMac)(?=[A-Z])", " ", name)       # FastLando is two words
    words = re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", name)
    words = [w for w in words if w.lower() not in EXTRAS] or words
    words = [_tidy(w) for w in words[:3]]
    if not any(map(_sayable, words)) or len("".join(words)) < 2:
        letters = "".join(words)
        return letters.upper() if len(words) == 1 and 2 <= len(letters) <= 4 else instead       # KDR is said as letters
    return " ".join(words)


def driver_name(car):
    """What your engineer calls the driver of this car."""
    return say_name(car.get("name", ""), car.get("number", 0)) if car else ""


def start(text):
    """The same, for at the start of a sentence."""
    return text[:1].upper() + text[1:]


def _latin(letter):
    """The voice can't read other alphabets."""
    return not letter.isalpha() or unicodedata.name(letter, "").startswith("LATIN")


def _sayable(word):
    plain = unicodedata.normalize("NFD", word.lower())
    return any(c in "aeiouyøæœı" for c in plain)


def _tidy(word):
    if len(word) > 1 and word.isupper():
        return word.title() if _sayable(word) else word
    return word[0].upper() + word[1:]
