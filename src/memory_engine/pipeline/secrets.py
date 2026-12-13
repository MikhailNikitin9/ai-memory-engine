"""Secret scan for text an agent asks the engine to keep. Pure: no I/O, and the value found is never returned.

A safety net, not a guarantee, tuned to refuse: a wrong refusal costs the author one rewrite, a stored
secret breaks a rule of the engine. The rules, in the order they run:

1. Known formats (provider prefixes, key blocks, credentials in a URL or an Authorization header). The
   prefixed ones are also looked for with all whitespace removed, so a token split over lines is found.
2. A name that says secret with a short or plain value right after it. The name is any identifier with a
   secret word among its segments, in snake, kebab, camel, dotted or environment style
   (`aws_secret_access_key`, `clientSecret`, `GH_TOKEN`, `dbpassword`), an abbreviation (`pw`, `pwd`, `pswd`,
   `passw`, `p/w`), a name that ends in `pass` (`requirepass`, `storepass`), or the word in another language
   (`пароль`, `Passwort`, `mot de passe`, `密码`, ...). It is not one when its last segment, or the next
   word, says the name is about the secret: `token_budget`, `private_key_path`, "token budget". After `:`,
   `=`, `=>` any value counts unless it is a number, a date, a path, a call or attribute expression, a
   placeholder, a status word or prose ("token: kept in the config folder", "token: refreshAccessToken now
   checks ..."). The text is read a second time without markdown, so `**Password:** value` is the same as
   `Password: value`.
3. A password on a command line, whatever the program: `-p V`, `-pV`, `-u user:V`, `user:V@host`.
4. A pair: `user / V` or `user/V` anywhere; `user:V` on a line with a word for access (login, доступ,
   creds, admin, ...); five fields `host:port:db:user:V`. V must look made up.
5. Proximity, whatever stands between (markdown, quotes, a table, line breaks, a sentence): a word for a
   secret and a token that looks made up. No separator and no count of words.
   - Looks made up (`_looks`): 8+ characters after markdown, quotes, brackets and closing punctuation are
     stripped, cut into runs of letters and digits; at least half of what counts does not read — humps that
     are not words or abbreviations, digits scattered through a run (three groups, or two among small
     letters), one and two letters between capitals, or password punctuation (`!$^*`) between letters and
     digits. Honest by what they are made of: a number, a version, a date, a UUID, a path, a file or package
     name, an identifier, an environment NAME, a placeholder, an address without credentials, a digest
     with its algorithm before it (`sha256:...`).
   - Strong name (password, token, secret, `api_key`, ...) + made-up token of 8+: anywhere in the note
     (`REACH`: notes are at most 1 KB, so the note is one neighbourhood).
   - Weak name (`key`, `pass`, `auth`, `creds`, the words for "key" in other languages): the token must be
     12+ characters. "cache key", "primary key" stand in too many honest notes for the bar of eight.
   - Weaker signs count only within `CLOSE` = 40 characters of the word: bare hexadecimal of 13+
     characters (what identifiers are made of); 8+ small letters with five consonants in a row; and, only
     after the word, one word with a number (`Summer2024`) and hexadecimal of a hash's length (32, 40, 56,
     64, 96, 128) unless a word before it says hash (commit, sha, md5, digest, checksum, trace, ...).
6. With no name near: a prefix glued to 20+ characters (`acme_...`, `tok-...`; hexadecimal too, unless
   the prefix names a hash algorithm), and 20+ characters that mix classes and do not read as words.
7. Base64 that decodes to text caught by the rules above.

Measured (five seeds each; `tests/test_secret_scan_families.py`, `tests/test_secret_scan_proximity.py`):
- generated name x separator x value x language secrets: 1.0-1.7 % of 600 missed; honest lines of that
  generator: 0.3-1.3 % of 600 refused;
- generated everyday shapes (bold labels, tables, the value on another line or after a sentence, pairs,
  unknown prefixes): 6.5-11.7 % of 600 missed — half of them small letters, a word with a number and
  letters that read, listed below as passing; 5.9 % without those three kinds of value;
- generated honest session notes: 4.0-5.6 % of about 560 refused when the note mentions a secret word
  (as a part of a longer name too), 0 of about 240 when it does not.
These are rates on sets written by the author of the rules. An independent fresh set measured the previous,
grammar-based version at 14 % of everyday secrets stored and 3.6 % of honest notes refused when its own
generator said 1.7-2.5 % and 0.7-1.5 %: expect a fresh set to measure this version higher too.
The window, missed / refused on the two sets above: one reach of 40 characters for every sign 10.2 % /
4.9 %; 80: 9.1 % / 9.8 %; the whole note: 9.1 % / 12.3 %; the whole note for made-up tokens with 40 for the
weaker signs (chosen): 9.6 % / 5.1 %. With 60-250 characters of honest text between a strong name and a
made-up value, a reach of 80 misses 74 %, 200 misses 20 %, the whole note 10 %.

Passes by design:
- A passphrase of plain words (`password: several plain words`), a plain word after a name with no
  separator ("the password is swordfish"), a number.
- A value that reads: letters that happen to make humps with vowels, a word with a number further than 40
  characters from the name or before it, small letters without a run of five consonants.
- Under 8 characters when a sentence stands between the name and the value; under 12 near a weak name
  unless it follows `:`, `=` or "is".
- Hexadecimal of a hash's length further than 40 characters from the name, before it, or after a word
  that says hash; any bare hexadecimal with no name near (a commit, a UUID, a trace).
- `_url`, `_hash`, `_id`, `_path` and the other names about a secret: the value is not looked at.
Refused although honest:
- An address with a made-up path (an invitation link, a link with an id in it), `data:` + base64, an
  opaque id of 20+ characters (ULID, nanoid, a payment id), a test id whose file name holds a secret word
  (`tests/test_auth_token.py::test_refresh`).
- One technical word with a digit right after a strong name and a separator (`password: HS256`).
- An identifier of a thing next to a secret word: hexadecimal that is not a hash's length within 40
  characters (an object id, a span id), a name with digits scattered through it (`secp256k1`), small
  letters with five consonants in a row (`htmlspecialchars`), a version name after it (`postgres16`).
- An opaque identifier with a prefix (`req_` + 24 random characters) anywhere: it cannot be told from a
  token.
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata

_INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u2060-\u2064\ufeff]")  # soft hyphen, zero-width, marks
_SPACE = re.compile(r"\s+")

# Provider prefixes: (kind, prefix, characters of the body, least body length).
_PREFIXED: tuple[tuple[str, str, str, int], ...] = (
    ("AWS access key", r"(?:AKIA|ASIA)", r"[0-9A-Z]", 16),
    ("GitHub token", r"gh[pousr]_", r"[A-Za-z0-9]", 30),
    ("GitHub token", r"github_pat_", r"[A-Za-z0-9_]", 22),
    ("Slack token", r"xox[abeoprs]-", r"[A-Za-z0-9-]", 10),
    ("Stripe key", r"(?:[sr]k_(?:live|test)|whsec)_", r"[A-Za-z0-9]", 16),
    ("Google API key", r"AIza", r"[0-9A-Za-z_-]", 35),
    ("npm token", r"npm_", r"[A-Za-z0-9]", 30),
    ("GitLab token", r"glpat-", r"[A-Za-z0-9_-]", 20),
)
_WHOLE = tuple((kind, re.compile(rf"(?<![A-Za-z0-9]){prefix}{body}{{{n},}}")) for kind, prefix, body, n in _PREFIXED)
_SPLIT = tuple((kind, re.compile(rf"{prefix}({body}{{{n}}})")) for kind, prefix, body, n in _PREFIXED)

_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key block", re.compile(r"(?i)-----BEGIN [A-Z0-9 ]*PRIVATE KEY")),
    ("Slack token", re.compile(r"hooks\.slack\.com/services/[A-Za-z0-9/]{20,}")),
    ("JSON web token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")),
    ("SendGrid key", re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}")),
    ("Twilio key", re.compile(r"\bSK[0-9a-fA-F]{32}\b")),
    ("basic authorization", re.compile(r"(?i)\bauthorization[\"']?\s*[:=]\s*[\"']?basic\s+[A-Za-z0-9+/_-]{8,}")),
)
_BEARER = re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{16,})")
_SK = re.compile(r"(?<![A-Za-z0-9])sk-([A-Za-z0-9_-]{20,})")
_URL = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:@]*:([^\s/@]+)@")
_URL_USER = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://([^\s/:@]{16,})@")  # a key in the place of the user (a DSN)
# Credentials on a command line, whatever the program: `-p V`, `-pV`, `-u user:V`, `user:V@host`.
_P_FLAG = re.compile(r"(?<!\S)-[pP](\s+|=)?([^\s-]\S*)")
_USER_FLAG = re.compile(r"(?<!\S)(?:-u|--user|--login)")
_USER_PASS = re.compile(r"(?<!\S)(?:-u|--user)(?:\s+|=)[\"']?[^\s:\"']+:([^\s\"']+)")
_AT_HOST = re.compile(r"(?<![\w/:.@-])[\w.-]+:([^\s/:@]+)@[\w-]+(?:[.:][\w-]+)*")

# --- does a string read as words? ---------------------------------------------------------------------

_PIECE = re.compile(r"[^\W_]+")
_HUMP = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_HEX = re.compile(r"(?=[a-fA-F]*\d)(?:[0-9a-f]+|[0-9A-F]+)")
_DIGITS = re.compile(r"\d+")
_NO_VOWEL = re.compile(r"[^aeiouy]{6}")
_RUN = re.compile(r"[A-Za-z0-9+/=_-]{20,}")
MIN_RANDOM = 20


def _word(hump: str) -> bool:
    low = hump.lower()
    if len(low) < 3 or not low.isalpha():
        return False
    vowels = sum(c in "aeiouy" for c in low)
    # One vowel in six letters still reads (`string`, `length`); random letters seldom pass both tests.
    return 1 / 6 <= vowels / len(low) <= 0.8 and not _NO_VOWEL.search(low)


def _wordy(piece: str) -> int:
    """How many characters of a run of letters and digits belong to readable words."""
    # Letters of one case, or of another script: a made-up string mixes classes.
    if not piece.isascii() or (piece.isalpha() and (piece.islower() or piece.isupper())):
        return len(piece)
    return sum(len(h) for h in _HUMP.findall(piece) if _word(h))


def _made_up(text: str, least: int = MIN_RANDOM, digits_count: bool = False) -> bool:
    """True when `text` holds `least`+ characters that do not read as a name, a path or a hash."""
    wordy = counted = 0
    for piece in _PIECE.findall(text):
        # Numbers and hashes are neither words nor made up.
        if not digits_count and (piece.isdigit() or _HEX.fullmatch(piece)):
            continue
        own = _wordy(piece)
        wordy, counted = wordy + own, counted + len(piece)
        # Digits scattered through one piece: a name has a version number or two, not five.
        scattered = len(_DIGITS.findall(piece)) >= 3 and not piece.isdigit()
        if len(piece) >= least and (own * 2 < len(piece) or (scattered and own * 4 < len(piece) * 3)):
            return True
    # A few separators inside a run (base64 has `+` and `/`) do not make it shorter.
    return counted >= least - 4 and wordy * 2 < counted


# --- a value after a name -----------------------------------------------------------------------------

_NUMBER = re.compile(r"[\d.,:_-]*\d[\d.,:_-]*[A-Za-z%]{0,3}|\d{4}-\d\d-\d\d[T_]\d\d:\d\d[\d:.]*(?:Z|[+-]\d\d:?\d\d)?")
# Stands for a value: `<your token>`, `${TOKEN}`, `$TOKEN`, `{token}`, `$(command)`, `***`, `xxxx`.
_PLACEHOLDER = re.compile(
r"<[\w .,'/|-]*>|\$\{[^}]*\}|\{\{[^}]*\}\}|\$[A-Z_][A-Z0-9_]*|\$[a-z_][a-z0-9_]*"
    r"|\$\(.*|%\(\w+\)s|%s|[*.xX…•]{3,}"
)
_OPEN_PLACEHOLDER = re.compile(r"<[^<>\n]*>|\$\{[^}\n]*\}|\{\{[^}\n]*\}\}|\$\([^)\n]*\)")
_STATUS_WORDS = frozenset(
    "none null nil true false yes no on off required optional missing unset empty unknown redacted masked hidden "
    "changeme todo tbd enabled disabled valid invalid expired rotated revoked removed changed done ok unused "
    # type names: `password: str`, `token: string`
    "str string int integer bool boolean bytes float text varchar char any optional object uuid".split()
)
_BRACED = re.compile(r"\{([^{}]+)\}")
_IDENTIFIER = re.compile(r"[A-Z][A-Z_]*|[a-z]+(?:_[a-z]+)+")
_CALL = re.compile(r"[A-Za-z_][\w.]*(?:::\w+)*[(\[]")
_ATTRIBUTE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+(?:\(\))?")
_PATH = re.compile(r"[\w.~@:/-]+")
_FILE = re.compile(r"[\w.-]+\.[A-Za-z]{1,8}")
_LINK = re.compile(r"(?i)[a-z][a-z0-9+.-]*://[^\s@]+")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_EDGES = "\"'`()[]{},;"
_UUID = re.compile(r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# `1.2.3`, `v2.14.0-rc.1`, `react@18.2.0`, `@5.0.0-beta.25`, `PROJ-5894`, `#412`
_VERSION = re.compile(r"(?i)(?:@?[\w./\[\]-]*[@=])?v?\d+(?:\.\d+)+(?:[-+.~]?[a-z]+[.-]?\d*)*|[A-Za-z]+-\d+|#\d+")
_SETTING = re.compile(r"^[A-Za-z_][\w.-]*=")


def _harmless(value: str) -> bool:
    """A number, a status word, a placeholder, a path or an expression: what follows a name in honest text."""
    if _NUMBER.fullmatch(value) or value.casefold() in _STATUS_WORDS or _PLACEHOLDER.fullmatch(value):
        return True
    braced = _BRACED.fullmatch(value)  # `{password}`, `{settings.token()}` in a template
    if braced:
        return bool(re.fullmatch(r"[A-Za-z_][A-Za-z_.]*", braced[1]) or _CALL.match(braced[1]))
    # A metavariable (`--token TOKEN`), a snake_case identifier, or another name that says secret
    # (`self.token = api_token`): a reference to the value, not the value.
    if _IDENTIFIER.fullmatch(value) or (_WORDS.fullmatch(value) and not value.isalpha() and _strength(value, "", True)):
        return True
    if _LINK.fullmatch(value) or _CALL.match(value) or _ATTRIBUTE.fullmatch(value):
        return True
    if "/" in value and _PATH.fullmatch(value):
        # A path is segments that read as words; base64 with a `/` in it is not one.
        return not _made_up(value, 4) and not any(_made_up(part, 10) for part in value.split("/"))
    return bool(_FILE.fullmatch(value)) and not _made_up(value, 12)


# `PyUnicode_AsUTF8String`, `refreshAccessToken`, `SessionStore.rotate()`: two or more words in one name.
_NAMED_THING = re.compile(r"(?=\w*(?:[a-z0-9][A-Z]|_[A-Za-z]))[A-Za-z_][\w.#]*(?:\(\))?")


def _plain(word: str) -> bool:
    return word.rstrip(".,;:!?)").isalpha()


def _odd(token: str, first: bool, near: int = 0, slot: bool = False) -> bool:
    """A word that looks made up: what a value looks like where no `=` says it is one.

    `slot`: the place of a password on a command line, where both cases with a digit need less doubt."""
    # The end of a sentence is not a part of the word, and its first 48 characters say what it is.
    token = token[:48].strip(_EDGES).rstrip(".:!?").strip(_EDGES)
    token = _SETTING.sub("", token)  # `retries=3` after a name is judged by its value
    if len(token) < 6 or token.startswith("-") or _harmless(token) or _EMAIL.fullmatch(token):
        return False
    if _UUID.fullmatch(token) or _VERSION.fullmatch(token):
        return False
    if _HEX.fullmatch(token):
        return first and len(token) >= 16
    mixed = bool(re.search(r"\d", token) and re.search(r"[^\W\d_]", token))
    if mixed and (re.search(r"[!@#$%^&*~]", token) or (near and len(token) >= near)):
        return True
    if _looks(token) in (2, 3):
        return True
    if slot and mixed and len(token) >= 8 and not (token.islower() or token.isupper()):
        if sum(_wordy(p) for p in _PIECE.findall(token)) * 3 < len(token) * 2:
            return True
    return False


def _window(after: str, strong: bool, said: bool) -> bool:
    """One of the next few words looks made up ("login admin password ...").

    Right after a strong name, or after `is` / a separator, letters mixed with digits are enough."""
    sentence = re.split(r"(?<=[.;!?])\s", after, maxsplit=1)[0]
    return any(
        _odd(token, first=i == 0, near=0 if i or not (strong or said) else 6 if said else 7)
        for i, token in enumerate(sentence.split()[:4])
    )


def _assigned(after: str, sep: str) -> bool:
    """`after` starts with the value given to a strong name."""
    quote = after[:1]
    if quote and quote in "\"'`":
        inner = after[1:].split(quote, 1)[0].split("\n", 1)[0].strip()
        words = inner.split()
        prose = len(words) >= 3 and all(_plain(w) for w in words)
        return len(inner) >= 3 and not _harmless(inner) and not prose
    opened = _OPEN_PLACEHOLDER.match(after)
    line = after.split("\n", 1)[0]
    words = line.split()
    value = opened.group() if opened else (words[0] if words else "").rstrip(",;)\"'`")
    if len(value) < 3 or _harmless(value) or _harmless(value.rstrip(".")):
        return False
    if _plain(value) and sep == ":" and len(words) > 1:
        if words[1] == "=":  # `password: str = ...` — the value is what follows
            return _assigned(line.split("=", 1)[1].lstrip(), "=")
        if _plain(words[1]) or _NUMBER.fullmatch(words[1]):
            return False  # prose: "token: kept in the config folder"
    if sep == ":" and len(words) > 2 and _plain(words[1]) and _plain(words[2]):
        # prose that starts with the name of a function or a class
        return not (_NAMED_THING.fullmatch(value) and not _looks(value))
    return True


# --- names that say secret ----------------------------------------------------------------------------

_PHRASES = ("mot de passe", "parola d'ordine", "parola d’ordine", "palavra-passe", "palabra de paso", "p/w")
_WORDS = re.compile(r"\w+(?:[.-]\w+)*")
_NAME = re.compile("(?i)(?<!\\w)(?:" + "|".join(_PHRASES) + ")(?!\\w)|" + _WORDS.pattern)
# No spaces between words in these scripts: the name is looked for inside a run of characters.
_UNSPACED = re.compile("密码|密碼|口令|令牌|密钥|密鑰|パスワード|비밀번호")
_UNSPACED_VALUE = re.compile(r"[^\x21-\x7e\n。]{0,6}?(\s*[:=]\s*)?([\x21-\x7e]+)")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_STRONG = frozenset(
    "password passwords passwd passphrase passcode pwd pw psw pswd passw secret token "
    "пароль пароля паролю паролем пароле пароли паролі токен токена токену токеном токене "  # ru, uk
    "паролей паролями паролях парольчик парольчика пасс пасса пассворд пассворда токены токенов токенами "
    "секрет секрета секретом секреты секретов "
    "passwort kennwort geheimnis contraseña contrasena senha "  # de, es, pt
    "mdp jeton hasło hasła hasłem haslo şifre şifresi sifre".split()  # fr, pl, tr
)
# In one piece with a word before them: `dbpassword`, `authtoken`, `clientsecret`.
_STRONG_ENDS = ("password", "passwd", "pwd", "secret", "token")
_WEAK = frozenset(
    "key pass credential credentials cred creds auth authorization "
    "креды кредов кредами ключ ключа ключу ключом ключе ключи ключей ключик ключика "
    "identifiants credenciales credenciais masterauth clave schlüssel clé clef cle chiave chave parola parolası".split()
)
# `requirepass`, `sshpass`, `storepass`, `dbpass` are weak names; these words are not.
_NOT_PASS = frozenset("bypass compass encompass surpass trespass overpass underpass".split())
# What a key is for. After one of these a long hexadecimal string is a key with the word `key` left out
# ("api <hex>", "signing <hex>"), as it is after any name above.
_PURPOSE = frozenset("api auth signing hmac encryption webhook master license".split())
# `api_key`, `X-Api-Key`, "private key": with one of these before it, `key` is a strong name.
_KEY_OF = _PURPOSE | frozenset("access private secret ssh service account client consumer app".split())
_HEX_AFTER = re.compile(r"(?i)\b(?:" + "|".join(sorted(_PURPOSE)) + r")\s+[0-9a-f]{32,}\b")
# The name is about the secret, not the secret: `token_budget`, `private_key_path`, `password_reset`.
_ABOUT = frozenset(
    "path file dir name id count budget len length size limit type kind field header url uri ttl days expiry "
    "expires env var prefix suffix format scan check pattern regex enabled required policy reset column table "
    "store manager provider service error min max stdin prompt "
    "hash digest checksum fingerprint version endpoint timeout lifetime".split()
)
_SECOND_WORD = re.compile(r"[ \t]+([^\W\d_]+)\b")
_SEPARATOR = re.compile(r"[\"'`]?\s*(=>|:=|[:=])\s*")
_IS = re.compile(r"(?i)\s+(?:is|was|are|ist|es|est|è|é|jest|to|это|це)\s+")


# Russian names take many endings and diminutives (`паролей`, `парольчик`, `токенчик`): matched by stem.
_STRONG_STEMS = ("парол", "токен", "секрет")
_WEAK_STEMS = ("кред", "ключ")


def _strong(part: str) -> bool:
    if part in _STRONG or part.startswith(_STRONG_STEMS) or (part.endswith("key") and part[:-3] in _KEY_OF):
        return True
    return any(part.endswith(end) and len(part) >= len(end) + 2 for end in _STRONG_ENDS)


def _strength(name: str, before: str, reference: bool = False) -> int:
    """2: a name whose value is a secret; 1: a name that may be one (`key`, `pass`); 0: neither.

    Any segment of a compound name counts (`aws_secret_access_key`, `clientSecret`, `GH_TOKEN`), unless
    the last one says the name is about the secret (`token_budget`, `private_key_path`)."""
    if name.casefold() in _PHRASES:
        return 2
    parts = [p.casefold() for p in re.split(r"[\W_]+", _CAMEL.sub("_", name)) if p]
    if reference and any(p[-1].isdigit() for p in parts):
        return 0  # `password=secret99` is a value, not a reference to another name
    parts = [p for p in (p.rstrip("0123456789") for p in parts) if p]  # `PASSWORD_2`, `token1`
    if not parts or parts[-1] in _ABOUT:
        return 0
    if any(_strong(p) for p in parts):
        return 2
    if "key" in parts or "ключ" in parts:
        previous = before.split()[-1:]
        if _KEY_OF.intersection(parts) or (previous and previous[0].casefold().strip(_EDGES) in _KEY_OF):
            return 2
    return int(any(_weak(p) for p in parts))


def _weak(part: str) -> bool:
    if part in _WEAK or part.startswith(_WEAK_STEMS):
        return True
    return part.endswith("pass") and len(part) >= 6 and part not in _NOT_PASS


def _named(text: str) -> bool:
    seen = set()
    for found in _NAME.finditer(text):
        strength = _strength(found.group(), text[max(0, found.start() - 20) : found.start()])
        after = text[found.end() : found.end() + 256]  # a value starts close; the whole rest costs time
        second = _SECOND_WORD.match(after)
        if not strength or (second and second[1].casefold() in _ABOUT):  # "token budget", "password length"
            continue
        sep = _SEPARATOR.match(after)
        said = _IS.match(after)
        flag = text[: found.start()].endswith("-") and not sep
        if (strength, flag, after) in seen:  # the same name before the same text, a hundred times over
            continue
        seen.add((strength, flag, after))
        if strength == 2 and sep:
            hit = _assigned(after[sep.end() :], sep[1])
        elif strength == 2 and said and after[said.end() : said.end() + 1] in ("\"", "'", "`"):
            hit = _assigned(after[said.end() :], ":")
        elif strength == 2 and flag:  # `--password value`
            hit = _assigned(after.lstrip(), "=")
        else:
            given = sep or said
            rest = after[given.end() :] if given else after
            # After a weak name letters with a digit are not enough ("key is HS256"): the token must look made up.
            hit = _window(rest, strength == 2, bool(given) and strength == 2) or (
                bool(given) and _looks(rest.split(maxsplit=1)[0] if rest.split() else "") >= 2
            )
        if hit:
            return True
    return False


def _unspaced(text: str) -> bool:
    for found in _UNSPACED.finditer(text):
        value = _UNSPACED_VALUE.match(text, found.end())
        if not value:
            continue
        if value[1] and value.start(1) == found.end():
            if _assigned(value[2], "="):
                return True
        elif _odd(value[2], first=True, near=6):
            return True
    return False


def _command_line(text: str) -> bool:
    """A password given to a program: refused when it looks made up, kept when it is a port, a path or a word."""
    for found in _P_FLAG.finditer(text):
        value = found[2].strip(_EDGES)
        line = text[text.rfind("\n", 0, found.start()) + 1 :].split("\n", 1)[0]
        user = bool(_USER_FLAG.search(line))
        if user and found[1] is None:  # `-u root -pV`: nothing else is written this way
            if len(value) >= 3 and not _harmless(value):
                return True
        elif _odd(value, first=True, near=6 if user else 0, slot=True):
            return True
    if any(_odd(m[1], first=True, near=6) for m in _USER_PASS.finditer(text)):
        return True
    return any(_odd(m[1], first=True, slot=True) for m in _AT_HOST.finditer(text))


# --- a made-up token near a word for a secret ---------------------------------------------------------

# How far, in characters, a token may stand from the word and still be taken for its value. A token that
# looks made up: anywhere in the note (notes are at most 1 KB). Weaker signs — bare hexadecimal, which is
# what identifiers are made of, small letters that do not read, a word with a number — only close to it.
REACH = 1024
CLOSE = 40
MIN_NEAR = 8  # least length of a made-up token near a strong name
MIN_NEAR_WEAK = 12  # near a weak name (`key`, `auth`, `creds`)
_ASCII_RUN = re.compile(r"[\x21-\x7e]+")
_WRAP = "*_~`\"'()[]{}<>|,;:.!?=-"
_INNER = re.compile(r"[=:,;|\"'`()\[\]{}<>]+")
_HEX_TOKEN = re.compile(r"(?=[a-fA-F]*\d)(?=\d*[a-fA-F])(?:[0-9a-f]+|[0-9A-F]+)")
# Lengths of a commit, a digest or a short commit: hexadecimal of these lengths is a hash, not a value.
_HASH_LENGTHS = frozenset((32, 40, 56, 64, 96, 128))
_SHORT_HASH = 12
_DIGEST = re.compile(r"(?i)(?:sha-?\d*|md5|blake\w*|crc\d*)[:=-]\S+")
_DIGEST_NAME = re.compile(r"(?i)sha-?\d*|md5|blake\w*|crc\d*")
_HASH_WORD = re.compile(
    r"(?i)commit|коммит|sha-?\d*\b|md5|hash|хеш|хэш|digest|дайджест|checksum|revision|etag|fingerprint|trace"
)
_PLAIN_LINK = re.compile(r"(?i)[a-z][a-z0-9+.-]*://[^\s@]+")
_ACCESS = re.compile(
    r"(?i)(?<!\w)(?:login|логин\w*|доступ\w*|access|account|аккаунт\w*|уч[её]тк\w*|user|username|пользовател\w*"
    r"|creds?|credentials|admin|root)(?!\w)"
)
_SLASH_PAIR = re.compile(r"(?<![\w/.@-])[\w.@-]{2,32}(?:/|\s+/\s+)([^\s/]{8,})(?![^\s]*/)")
_COLON_FIELDS = re.compile(r"(?<!\S)[^\s:]+(?::[^\s:]+)+")
# An unknown provider: a short prefix glued to 20+ characters with no separator among them.
_VENDOR = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]{1,11})(?:[_-][A-Za-z]{2,8})?[_-]([A-Za-z0-9]{20,})(?![A-Za-z0-9])"
)


_WORD_DIGITS = re.compile(r"[A-Za-z][a-z]{3,}\d{2,4}")  # `Summer2024`
_PASSWORD_MARK = re.compile(r"(?<=[A-Za-z0-9])[!$^*]+(?=[A-Za-z0-9])")  # not `&`, `%`: a query has them
_UNREADABLE = re.compile(r"[^aeiouy]{5}|^[^aeiouy]+$")


def _reads(hump: str) -> bool:
    return _word(hump) or (hump.isupper() and 2 <= len(hump) <= 4)  # a word or an abbreviation


def _junk(piece: str) -> tuple[int, int, bool]:
    """Of a run of letters and digits: (characters that do not read, characters that count, small letters only)."""
    n = len(piece)
    lower, upper, digit = piece != piece.upper(), piece != piece.lower(), not piece.isalpha()
    if not (lower or upper) or (_HEX_TOKEN.fullmatch(piece) and not (lower and upper)):
        return 0, 0, False  # a number, or a hash inside a name (`main.3f9a2c1b.js`)
    if n <= 3:  # `v2`, `4o`, `S3`: too short to say, unless every class is there
        return (n, n, False) if lower and upper and digit else (0, n - sum(c.isdigit() for c in piece), False)
    if not digit and not (lower and upper):
        return (n, n, True) if n >= MIN_NEAR and lower and _UNREADABLE.search(piece) else (0, n, False)
    humps = _HUMP.findall(piece)
    runs = sum(h.isdigit() for h in humps)
    if runs >= 3 or (runs == 2 and not upper and n >= MIN_NEAR):  # digits scattered through it
        return n, n, False
    if not lower:  # capitals and digits: `HS256`, `ISO8601` read, `K3JD92KQ` does not
        name = re.fullmatch(r"\d*([A-Z]+)\d*", piece)
        return (0, n, False) if name and (len(name[1]) <= 5 or _word(name[1])) else (n, n, False)
    letters = [h for h in humps if not h.isdigit()]
    short = sum(len(h) <= 2 and not h.isupper() or len(h) == 1 for h in letters)
    if short >= 3 or (upper and n >= MIN_NEAR and sum(map(len, letters)) * 2 < len(letters) * 5):
        return n, n, False  # a name is made of words, not of one and two letters between capitals
    return sum(len(h) for h in letters if not _reads(h)), sum(len(h) for h in letters), False


def _looks(token: str) -> int:
    """How `token` looks made up. 0: it does not. 2: it does. 3: hexadecimal. 4: hexadecimal of a hash's length.
    1: small letters that do not read as a word. 5: one word and a number (`Summer2024`).

    Honest classes are 0 by what they are made of: a number, a version, a date, a UUID, a path, a file or
    package name, an identifier, an environment name split into pieces that read or that are too short to say."""
    token = token.strip(_WRAP)
    if len(token) < MIN_NEAR or _PLACEHOLDER.fullmatch(token) or _DIGEST.fullmatch(token):
        return 0
    if _HEX_TOKEN.fullmatch(token):
        return 0 if len(token) <= _SHORT_HASH else 4 if len(token) in _HASH_LENGTHS else 3
    if _PASSWORD_MARK.search(token) and any(c.isdigit() for c in token) and any(c.isalpha() for c in token):
        return 2
    junk = counted = 0
    soft = True
    for piece in _PIECE.findall(token):
        if not piece.isascii():
            return 0
        own, of, one_case = _junk(piece)
        if own and len(piece) >= MIN_NEAR and own * 2 >= of:
            return 1 if one_case else 2
        junk, counted, soft = junk + own, counted + of, soft and (one_case or not own)
    if junk >= 6 and junk * 2 > counted:  # five do not read in the name of a pod (`api-7d9f8b6c5d-x2k9p`)
        return 1 if soft else 2
    return 5 if _WORD_DIGITS.fullmatch(token) else 0


def _tokens(text: str) -> list[tuple[int, int, int, int]]:
    """(start, end, how made up, length) of every made-up-looking token."""
    out = []
    for run in _ASCII_RUN.finditer(text):
        chunk = run.group()
        if _PLAIN_LINK.fullmatch(chunk.strip(_WRAP)) or _DIGEST.fullmatch(chunk.strip(_WRAP)):
            continue  # an address without credentials, a digest with its algorithm
        for part in _INNER.split(chunk):
            level = _looks(part)
            # Of a hash's length and a word before it says hash: a commit, a digest.
            if level == 4 and _HASH_WORD.search(text, max(0, run.start() - 30), run.start()):
                continue
            if level:
                out.append((run.start(), run.end(), level, len(part.strip(_WRAP))))
    return out


def _secret_words(text: str) -> list[tuple[int, int, int, bool]]:
    """(start, end, strength, the next word says it is about the secret) of every word for a secret.

    A name about a secret in one piece (`token_budget`) is not one."""
    out = [(m.start(), m.end(), 2, False) for m in _UNSPACED.finditer(text)]
    for found in _NAME.finditer(text):
        strength = _strength(found.group(), text[max(0, found.start() - 20) : found.start()])
        second = _SECOND_WORD.match(text, found.end())
        if strength:
            out.append((found.start(), found.end(), strength, bool(second and second[1].casefold() in _ABOUT)))
    return out


def _near(text: str, reach: int, close: int) -> bool:
    """A made-up-looking token within `reach` characters of a word for a secret, whatever stands between;
    a weaker sign within `close`."""
    tokens = _tokens(text)
    if not tokens:
        return False
    for start, end, strength, about in _secret_words(text):
        for at, to, level, length in tokens:
            if about and level != 2:  # "token length 16", "key id <hex>": only a made-up token counts
                continue
            far = max(at - end, start - to)
            if far > (reach if level == 2 else close) or (at <= start and end <= to and level == 1):
                continue
            if level >= 4 and at < end:
                continue  # a value when it follows the word; before it, a commit or the name of a thing
            if (level in (2, 3, 4) and length >= MIN_NEAR_WEAK) or strength == 2:
                return True
    return False


def _pair(text: str) -> bool:
    """`user / V`, `user/V`, and after a word for access `user:V`; `host:port:db:user:V` — V made up."""
    for line in text.split("\n"):
        access = bool(_ACCESS.search(line))
        if any(_looks(m[1]) in ((2, 3, 4, 5) if access else (2, 3)) for m in _SLASH_PAIR.finditer(line)):
            return True
        for found in _COLON_FIELDS.finditer(line):
            fields = found.group().strip(_WRAP).split(":")
            if "//" in found.group() or _DIGEST.fullmatch(found.group().strip(_WRAP)):
                continue
            if not (access or len(fields) >= 5):
                continue
            if _looks(fields[-1]) in ((2, 3, 4) if access else (2, 3)):
                return True
    return False


def _vendor(text: str) -> bool:
    for found in _VENDOR.finditer(text):
        body = found[2]
        if _HEX.fullmatch(body):
            if not _DIGEST_NAME.fullmatch(found[1]):
                return True
        elif _made_up(body, 20, digits_count=True) or (body.isalpha() and not _word(body) and len(set(body)) > 4):
            return True
    return False


# --- the scan -----------------------------------------------------------------------------------------

_MARKDOWN = re.compile(r"(?<!\*)\*{1,2}(?!\*)|`")
_ENCODED = re.compile(r"[A-Za-z0-9+/_-]{16,}={0,2}")


def _decoded(text: str) -> str | None:
    for found in _ENCODED.finditer(text):
        raw = found.group().rstrip("=").replace("-", "+").replace("_", "/")
        try:
            plain = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            continue
        if plain.isprintable() and _scan(plain, decode=False):
            return "encoded secret"
    return None


def _scan(text: str, decode: bool) -> str | None:
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    for kind, pattern in _WHOLE + _KINDS:
        if pattern.search(text):
            return kind
    squeezed = _SPACE.sub("", text)
    for kind, pattern in _SPLIT:
        if any(_made_up(m[1], len(m[1]), digits_count=True) for m in pattern.finditer(squeezed)):
            return kind
    if any(_HEX.fullmatch(m[1]) or _made_up(m[1], 16) for m in _BEARER.finditer(text)):
        return "bearer token"
    if any(_made_up(m[1]) for m in _SK.finditer(text)):
        return "API key"
    if any(not _PLACEHOLDER.fullmatch(m[1]) for m in _URL.finditer(text)):
        return "URL with credentials"
    if any(_looks(m[1]) in (2, 3, 4) for m in _URL_USER.finditer(text)):
        return "URL with credentials"
    # The second look is at the text without markdown: `**Password:** value`, "token: `value`".
    bare = _MARKDOWN.sub("", text)
    if _named(text) or (bare != text and _named(bare)) or _unspaced(text) or _HEX_AFTER.search(text):
        return "password or token assignment"
    if _command_line(text):
        return "password or token assignment"
    if _pair(text):
        return "user and password pair"
    if _near(text, REACH, CLOSE):
        return "unusual string near a word for a secret"
    if _vendor(text) or any(_made_up(m.group()) for m in _RUN.finditer(text)):
        return "long random string"
    return _decoded(text) if decode else None


def scan(text: str) -> str | None:
    """The kind of secret `text` seems to hold, or None."""
    return _scan(text, decode=True)
