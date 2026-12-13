"""The secret scan against shapes it was not written from: does a rule hold for the family or for one line?

Two parts. A second list of shapes, put together after the rules of the first review were written. And a
seeded generator that composes secrets from {name form x separator x value form x language} and honest
notes from {names about a secret, numbers, paths, prose, identifiers, hashes, command lines}. The bounds
asserted are measured rates with a margin, not zero: the generator's output is not special-cased in the scan.

Every fake is put together from parts at run time: nothing here is a credential."""

from __future__ import annotations

import base64
import random
import string
from collections import Counter
from collections.abc import Callable

import pytest

from memory_engine.pipeline import secrets

MIXED = string.ascii_letters + string.digits
HEX = "0123456789abcdef"


def rnd(r: random.Random, n: int, alphabet: str = MIXED) -> str:
    return "".join(r.choice(alphabet) for _ in range(n))


def made_up(r: random.Random) -> str:
    """10-16 characters with both cases and a digit: what a generated password looks like."""
    while True:
        value = rnd(r, r.randint(10, 16))
        if any(c.isdigit() for c in value) and any(c.islower() for c in value) and any(c.isupper() for c in value):
            return value


def with_slash(r: random.Random) -> str:
    value = list(rnd(r, 40))
    value[r.randint(5, 34)] = "/"
    return "".join(value)


# --- the second list ----------------------------------------------------------------------------------

S = random.Random(18)
V = made_up(S)
JWT = ".".join(base64.urlsafe_b64encode(part).decode().rstrip("=") for part in (b'{"alg":"HS256"}', b'{"sub":"12345"}'))
SECOND_SECRETS = {
    "compound_name_base64_slash": "aws_secret_access_key = " + with_slash(S),
    "curl_user": f"curl -u admin:{V} https://example.test/api",
    "sshpass": f"sshpass -p {V} ssh root@h",
    "french": f"mot de passe: {V}",
    "docker_login": f"docker login -u bot -p {V}",
    "env_line": f"DATABASE_PASSWORD={V}",
    "yaml_next_line": f"password:\n  {V}",
    "json_camel": '{"apiKey": "' + V + '"}',
    "aws_id": "the id is " + "AK" + "IA" + rnd(S, 16, string.ascii_uppercase + string.digits),
    "postgres_url": "postgres://app:" + V + "@db.internal:5432/app",
    "bearer": "Authorization: " + "Bearer " + rnd(S, 32),
    "slack": "xo" + "xb-" + rnd(S, 12, string.digits) + "-" + rnd(S, 24),
    "jwt": "session " + JWT + "." + rnd(S, 43),
    "export_openai": "export OPENAI_API_KEY=" + "sk-" + "proj-" + rnd(S, 48),
    "russian_inline": f"используй токен {V} для деплоя",
    "pem": "-----BEGIN " + "PRIVATE" + " KEY-----\n" + rnd(S, 64) + "\n-----END PRIVATE KEY-----",
    "https_user_pass": "https://deploy:" + V + "@example.test/repo.git",
    "compound_camel": f"clientSecret: {V}",
}
SECOND_HARMLESS = {
    "commit": "the regression came with commit " + rnd(S, 40, HEX) + " last week",
    "uuid": "order 7c9e6679-7425-40de-944b-e07fc1f90ae7 is stuck in review",
    "russian_prose": "пароль от базы лежит в хранилище секретов, в заметках его нет",
    "budgets": "token_budget=1500, max_tokens 4096",
    "paths": "see src/memory_engine/pipeline/notes.py and docs/decisions.md",
    "camel": "buildReservationReminderNotificationForOverdueLoans calls scheduleRetryWithBackoff",
    "auth_prose": "auth: the token is read from ~/.config/engine/token",
    "primary_key": "primary key: id bigint; cache key = project_id + path",
    "env_reference": "password is taken from $DB_PASSWORD",
    "branch": "work continues on feature/s5-notes-secret-scan",
    "migration": "migration 20261213101500_add_expires_at_to_memory_notes was applied",
    "md5": "the md5 of the archive is " + rnd(S, 32, HEX) + " as before",
    "russian_cache_key": "ключ кэша строится из project_id и пути",
    "digest": "sha256:" + rnd(S, 64, HEX),
}


@pytest.mark.parametrize("shape", sorted(SECOND_SECRETS))
def test_every_shape_of_the_second_list_is_refused(shape: str) -> None:
    assert secrets.scan(SECOND_SECRETS[shape]) is not None


@pytest.mark.parametrize("shape", sorted(SECOND_HARMLESS))
def test_every_honest_note_of_the_second_list_is_kept(shape: str) -> None:
    assert secrets.scan(SECOND_HARMLESS[shape]) is None


# --- names --------------------------------------------------------------------------------------------

STYLES: dict[str, Callable[[list[str]], str]] = {
    "snake": "_".join,
    "upper": lambda parts: "_".join(parts).upper(),
    "kebab": "-".join,
    "camel": lambda parts: parts[0] + "".join(p.capitalize() for p in parts[1:]),
    "pascal": lambda parts: "".join(p.capitalize() for p in parts),
    "dotted": lambda parts: parts[0] + "." + "_".join(parts[1:]) if len(parts) > 1 else parts[0],
    "header": lambda parts: "-".join(p.capitalize() for p in parts),
}
SECRET_WORDS = [["password"], ["passwd"], ["pwd"], ["secret"], ["token"], ["api", "key"], ["access", "key"],
                ["private", "key"], ["auth", "token"], ["client", "secret"], ["secret", "access", "key"],
                ["apikey"]]  # fmt: skip
OWNERS = [[], [], ["db"], ["aws"], ["stripe"], ["gh"], ["database"], ["smtp", "relay"], ["billing", "service"]]
ABOUT = ["path", "file", "dir", "name", "id", "type", "count", "budget", "length", "len", "size", "ttl", "expiry",
         "expires", "reset", "policy", "field", "column", "header", "hash", "url"]  # fmt: skip
STRONG_NAMES = ["aws_secret_access_key", "DATABASE_PASSWORD", "clientSecret", "stripe.api_key", "GH_TOKEN",
                "apikey", "dbpassword", "X-Auth-Token", "SMTP_RELAY_PASSWD", "PASSWORD_2", "privateKey",
                "service.credentials.secret"]  # fmt: skip
ABOUT_NAMES = ["token_budget", "private_key_path", "max_tokens", "password_reset_url", "TOKEN_TTL", "secretName",
               "api-key-header", "password_hash", "accessKeyId", "token.expiry", "SECRET_FILE"]  # fmt: skip


@pytest.mark.parametrize("name", STRONG_NAMES)
def test_a_compound_name_with_a_secret_word_is_a_secret_name(name: str) -> None:
    for value in (V, "hunter" + "2", with_slash(S)):
        for text in (f"{name}={value}", f"{name}: {value}", f'"{name}": "{value}"'):
            assert secrets.scan(text) is not None, text


@pytest.mark.parametrize("name", ABOUT_NAMES)
def test_a_name_about_a_secret_is_not_a_secret_name(name: str) -> None:
    for value in ("1500", "config/keys/dev.pem", "hunter" + "2", "bcrypt", rnd(S, 40, HEX)):
        assert secrets.scan(f"{name}={value}") is None and secrets.scan(f"{name}: {value}") is None, value


def test_a_value_is_a_path_only_when_it_reads_as_one() -> None:
    for path in ("config/keys/dev.pem", "~/.ssh/deploy_key", "/etc/app/secrets/token", "./run/token.txt"):
        assert secrets.scan(f"token: {path}") is None, path
    missed = sum(secrets.scan("secret_key = " + with_slash(S)) is None for _ in range(300))
    assert missed <= 3  # measured 0 of 300


# --- command lines ------------------------------------------------------------------------------------

COMMANDS = ["{p} -p {v} {t}", "{p} -p{v} {t}", "{p} -u {u} -p {v}", "{p} -u {u} -p{v} {t}", "{p} -u {u}:{v} {t}",
            "{p} --user {u}:{v} {t}", "{p} dump.sql {u}:{v}@db.internal:/tmp", "{p} --password {v} {t}",
            "{p} --token {v}", "{p} --secret {v} {t}", "{p} --api-key {v}", "{p} --password={v} {t}"]  # fmt: skip
PROGRAMS = ["mysql", "curl", "sshpass", "docker login", "redis-cli", "deployctl", "sync-tool", "./bin/release"]
TARGETS = ["ssh root@h", "https://example.test/api", "app", "registry.example.test", "--verbose"]
PLAIN_COMMANDS = [
    "ssh -p 2222 deploy@example.test", "docker run -p 8080:80 -u 1000:1000 image", "mkdir -p build/out/reports",
    "mysql -u root -p", "mysql -u root -p -h db.internal", "mysql -u root -p inventory", "tool -p ./config/dev",
    "virtualenv -p python3.11 .venv", "docker compose -p inventory up", "curl -u admin https://example.test",
    "tool --password-stdin < file", "tool --token $TOKEN --user deploy", "nmap -p 22,80,443 host",
    "git clone git@github.com:org/repo.git", "tool --token TOKEN --password PASSWORD", "cp -p src/a.txt dst/",
    "rsync -P big.iso host:/tmp", "mail to:support@example.test", "pip install -U package",
    "psql -U app -p 5460 -h 127.0.0.1", "tool --api-key <your key>", "curl -u $USER:$PASSWORD https://example.test",
]  # fmt: skip


@pytest.mark.parametrize("text", PLAIN_COMMANDS)
def test_a_plain_flag_value_on_a_command_line_is_kept(text: str) -> None:
    assert secrets.scan(text) is None


# --- languages ----------------------------------------------------------------------------------------

# (name, a separator-less sentence is expected to be caught)
WORDS = ["mot de passe", "jeton", "clé", "parola d'ordine", "chiave", "senha", "chave", "hasło", "пароль", "ключ",
         "токен", "şifre", "parola", "Passwort", "contraseña", "clave"]  # fmt: skip
UNSPACED = ["密码", "口令", "令牌", "密钥", "パスワード", "비밀번호"]
PROSE = [
    "le mot de passe est rangé dans le coffre de l'équipe", "la clé est créée pendant l'installation",
    "la chiave viene letta dal file di configurazione", "a senha fica no cofre, nunca no repositório",
    "hasło jest w sejfie zespołu, nie w repozytorium", "пароль зберігається у сховищі, у нотатках його немає",
    "şifre kasada duruyor, depoda yok", "密码保存在保险库中,仓库里没有", "パスワードは金庫に保管されています",
    "비밀번호는 금고에 있습니다", "密码长度至少12位", "令牌从 ~/.config/app/token 文件读取",
    "le jeton est lu dans le fichier de configuration", "a chave do cache usa project_id e o caminho",
]  # fmt: skip


@pytest.mark.parametrize("text", PROSE)
def test_prose_about_a_secret_in_other_languages_is_kept(text: str) -> None:
    assert secrets.scan(text) is None


@pytest.mark.parametrize("name", WORDS + UNSPACED)
def test_a_secret_name_in_another_language_with_a_value_is_refused(name: str) -> None:
    for text in (f"{name}: {V}", f"{name} = {V}", f"{name} {V}"):
        assert secrets.scan(text) is not None, text


def test_a_name_inside_unspaced_text_is_found() -> None:
    assert secrets.scan(f"数据库密码是{V},用于部署") and secrets.scan(f"管理员口令:{V}")
    assert secrets.scan(f"パスワードは{V}です") and secrets.scan(f"비밀번호는 {V} 입니다")


# --- the generator ------------------------------------------------------------------------------------

VALUES: dict[str, Callable[[random.Random], str]] = {
    "mixed": made_up,
    "punctuated": lambda r: rnd(r, 5) + r.choice("!@#$%^&*") + rnd(r, 4) + str(r.randint(0, 9)),
    "hex32": lambda r: rnd(r, 32, HEX),
    "hex40": lambda r: rnd(r, 40, HEX),
    "base64_slash": with_slash,
    "lower_digits": lambda r: rnd(r, 20, string.ascii_lowercase + string.digits),
    "word_digits": lambda r: r.choice(["hunter", "Summer", "dragon", "Winter"]) + str(r.randint(2, 2030)),
    "letters": lambda r: rnd(r, 12, string.ascii_letters),
}
SEPARATORS = ["{n}={v}", "{n} = {v}", "{n}: {v}", "{n}: '{v}'", '"{n}": "{v}",', "'{n}' => '{v}'", "export {n}={v}",
              "{n}:\n  {v}", "set {n}={v} before the deploy", "the {n} is {v}", "{n} {v}"]  # fmt: skip
LANGUAGE_FORMS = ["{n}: {v}", "{n} = {v}", "{n} {v}", "{n}:{v}"]


def generated_secrets(seed: int, count: int) -> list[tuple[str, str]]:
    r = random.Random(seed)
    out: list[tuple[str, str]] = []
    for _ in range(count):
        kind = r.choice(["name", "name", "name", "command", "language"])
        value_kind = r.choice(sorted(VALUES))
        value = VALUES[value_kind](r)
        if kind == "name":
            style = r.choice(sorted(STYLES))
            form = r.choice(SEPARATORS)
            name = STYLES[style](r.choice(OWNERS) + r.choice(SECRET_WORDS))
            out.append((f"name/{style}/{SEPARATORS.index(form)}/{value_kind}", form.format(n=name, v=value)))
        elif kind == "command":
            form = r.choice(COMMANDS)
            text = form.format(p=r.choice(PROGRAMS), u=r.choice(["root", "bot", "deploy"]), v=value,
                               t=r.choice(TARGETS))  # fmt: skip
            out.append((f"command/{COMMANDS.index(form)}/{value_kind}", text))
        else:
            name = r.choice(WORDS + UNSPACED)
            form = r.choice(LANGUAGE_FORMS + (["{n}是{v}"] if name in UNSPACED else []))
            out.append((f"language/{name}/{value_kind}", form.format(n=name, v=value)))
    return out


NOUNS = ["reservation", "member", "loan", "reminder", "notification", "invoice", "catalog", "shelf", "search",
         "index", "chunk", "project", "session", "handler", "builder", "report", "queue", "worker", "schema",
         "payment", "method", "selector", "retry", "backoff", "config", "service", "overdue", "pending"]  # fmt: skip
SENTENCES = [
    "the {s} is read from the config folder, never from the repository", "{s} rotation is planned for the next sprint",
    "the {s} check runs before the insert and refuses the note", "ask the owner for the {s}; it is not written here",
    "{s} handling moved from the {a} module to the {b} module", "the {s} is stored in the vault under the {a} entry",
    "each {a} gets its own {s}, created by setup", "a wrong {s} now returns 401 instead of 500",
    "{s}: see the README, section about the {a}", "{s} is taken from $APP_SECRET", "the {s} was rotated on Monday",
    "{s}: required", "{s} = settings.{a}_value()", "{s}: ${{{A}_VALUE}}", "{s}: <ask the owner>",
]  # fmt: skip
# Technical words with digits and both cases, as they stand next to a secret's name in honest notes.
TECHNICAL = ["Ed25519", "HS256", "RS256", "OAuth2", "PKCE", "v1beta2", "gpt-4o-mini", "postgres:16.4-alpine",
             "react@18.2.0", "db-replica-02.internal:5432", "2026-12-13T10:15:00Z", "RefreshTokenServiceImpl2",
             "X-Api-Key", "PasswordPolicyV2", "argon2id", "bcrypt", "AES-256-GCM", "sha256", "base64url", "K8s",
             "Model-Embedding-0.6B-Q8_0.gguf", "ops@example.test", "pgvector0.8.0", "python3.12", "TLSv1.3",
             "utf8mb4", "ISO8601", "x86_64", "S3Bucket", "Http2Client", "i18n", "E2E", "IPv6",
             "127.0.0.1:8460"]  # fmt: skip
NEAR = ["the {s} is signed with {t}", "{s} format: {t}", "{s} type {t}", "the {s} uses {t} and {u}", "{s}: {t}",
        "{s} is checked by {t}", "the {s} goes to {t}", "{s} algorithm = {t}", "{s} for {t} was rotated",
        "the {s} expires at {t}", "{s} support needs {t} or later", "{t} reads the {s}", "{s} ({t})"]  # fmt: skip
HASH_WORDS = ["commit", "revision", "md5", "checksum", "the build", "digest", "the etag", "blob", "tree"]


def generated_harmless(seed: int, count: int) -> list[tuple[str, str]]:
    r = random.Random(seed)

    def words(n: int) -> list[str]:
        return [r.choice(NOUNS) for _ in range(n)]

    def about() -> str:
        name = STYLES[r.choice(sorted(STYLES))](r.choice(OWNERS) + r.choice(SECRET_WORDS) + [r.choice(ABOUT)])
        value = r.choice([str(r.randint(1, 9000)), "config/" + "/".join(words(2)) + ".pem", r.choice(NOUNS),
                          "true", f"{r.randint(1, 90)}d", "https://example.test/" + "/".join(words(2)),
                          "~/." + r.choice(NOUNS) + "/" + r.choice(NOUNS)])  # fmt: skip
        return r.choice(["{n}={v}", "{n}: {v}", "{n} = {v}", '"{n}": "{v}"', "{n} {v}"]).format(n=name, v=value)

    def number() -> str:
        name = r.choice(["max_tokens", "token_budget", "tokens", "token budget", "password length", "key size",
                         "pass", "secret count", "TOKEN_LIMIT", "keys"])  # fmt: skip
        head = f"{name}{r.choice(['=', ': ', ' '])}{r.randint(1, 100000)}"
        return head + r.choice(["", " by default", " in the eval"])

    def path() -> str:
        parts = [r.choice([w, w.capitalize(), w + str(r.randint(2, 9))]) for w in words(r.randint(2, 6))]
        tail = r.choice([".py", ".tsx", ".md", ".sql", "", ".example"])
        return r.choice(["see ", "", "edited ", "token: ", "password_file = "]) + "/".join(parts) + tail

    def prose() -> str:
        secret = r.choice(["password", "token", "secret", "api key", "key", "private key", "access token"])
        a, b = words(2)
        return r.choice(SENTENCES).format(s=secret, a=a, b=b, A=a.upper())

    def identifier() -> str:
        parts = words(r.randint(4, 8))
        if r.random() < 0.3:
            parts.insert(r.randint(1, len(parts)), str(r.randint(2, 64)))
        if r.random() < 0.3:
            parts.insert(r.randint(0, len(parts)), r.choice(["token", "password", "secret", "key"]))
        style = r.choice(["snake", "kebab", "camel", "pascal", "dots"])
        name = ".".join(parts) if style == "dots" else STYLES[style](parts)
        return r.choice(["{} returns early", "see {}", "{}", "the test {} is flaky", "branch feature/{}"]).format(name)

    def digest() -> str:
        value = r.choice([rnd(r, 7, HEX), rnd(r, 32, HEX), rnd(r, 40, HEX), rnd(r, 64, HEX),
                          "sha256:" + rnd(r, 64, HEX), "-".join(rnd(r, n, HEX) for n in (8, 4, 4, 4, 12)),
                          rnd(r, 40, HEX).upper()])  # fmt: skip
        return f"{r.choice(HASH_WORDS)} {value} {r.choice(['', 'fails on staging', 'is the one to revert'])}".strip()

    def technical() -> str:
        secret = r.choice(["password", "token", "secret", "api key", "key", "private key", "signing key", "auth"])
        return r.choice(NEAR).format(s=secret, t=r.choice(TECHNICAL), u=r.choice(TECHNICAL))

    def command() -> str:
        return r.choice(PLAIN_COMMANDS)

    makers = {"about": about, "number": number, "path": path, "prose": prose, "identifier": identifier,
              "hash": digest, "command": command, "technical": technical}  # fmt: skip
    out: list[tuple[str, str]] = []
    for _ in range(count):
        kind = r.choice(sorted(makers))
        out.append((kind, makers[kind]()))
    return out


MISS_BOUND = 0.03
REFUSAL_BOUND = 0.025


def rates(pairs: list[tuple[str, str]], refused: bool) -> tuple[int, Counter[str]]:
    wrong = [kind for kind, text in pairs if (secrets.scan(text) is None) == refused]
    return len(wrong), Counter(kind.split("/")[0] + "/" + kind.split("/")[-1] for kind in wrong)


# Measured on seeds 1-5, 600 each: 1.0-1.7 % missed, 0.3-1.3 % refused. The bounds leave a margin over the worst.
# Rates on the author's own generator: an independent set measured the scan several times worse (see the
# docstring of the module).
def test_generated_secrets_are_refused_within_the_measured_miss_rate() -> None:
    pairs = generated_secrets(seed=1, count=600)
    missed, where = rates(pairs, refused=True)
    assert missed <= MISS_BOUND * len(pairs), where


def test_generated_honest_notes_are_kept_within_the_measured_refusal_rate() -> None:
    pairs = generated_harmless(seed=1, count=600)
    refused, where = rates(pairs, refused=False)
    assert refused <= REFUSAL_BOUND * len(pairs), where


