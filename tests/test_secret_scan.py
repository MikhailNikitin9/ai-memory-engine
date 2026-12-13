"""The secret scan against the shapes of the S5 review: fake secrets it must refuse, honest notes it must keep.

Every fake is put together from parts at run time, from a seeded generator: nothing here is a credential,
and no scanner finds one in the repository."""

from __future__ import annotations

import base64
import random
import string

import pytest

from memory_engine.errors import NoteRefused
from memory_engine.pipeline import notes, secrets

# fmt: off
R = random.Random(5)
def rnd(n: int, alpha: str = string.ascii_letters + string.digits) -> str:
    return "".join(R.choice(alpha) for _ in range(n))


def hx(n: int) -> str:
    return rnd(n, "0123456789abcdef")


low = string.ascii_lowercase + string.digits
A = "AK" + "IA" + rnd(16, string.ascii_uppercase + string.digits)
aws_secret = rnd(40, string.ascii_letters + string.digits + "+/")
ghp = "gh" + "p_" + rnd(36)
pat = "github" + "_pat_" + rnd(22) + "_" + rnd(59)
ghs = "gh" + "s_" + rnd(36)
slack = "xo" + "xb-" + rnd(12, string.digits) + "-" + rnd(12, string.digits) + "-" + rnd(24)
sk_live = "sk" + "_live_" + rnd(24)
sk_test = "sk" + "_test_" + rnd(24)
goog = "AI" + "za" + rnd(35)
def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


jwt = b64u(b'{"alg":"HS256","typ":"JWT"}') + "." + b64u(b'{"sub":"1234567890","name":"x"}') + "." + rnd(43)
pem_body = "\n".join(rnd(64, string.ascii_letters + string.digits + "+/") for _ in range(3))
pem = "-----BEGIN " + "RSA PRIVATE" + " KEY-----\n" + pem_body + "\n-----END RSA PRIVATE KEY-----"
pw = "Tr0ub" + "4dor&3x"
SECRETS = {
    "aws_access_key": f"deploy uses {A} for the bucket",
    "aws_secret_bare": f"the other half is {aws_secret}",
    "aws_secret_assign": f"aws_secret_access_key = {aws_secret}",
    "github_classic": f"push with {ghp}",
    "github_fine_grained": f"ci uses {pat}",
    "github_app": f"installation {ghs}",
    "slack_bot": f"bot {slack}",
    "slack_webhook": "https://hooks.slack" + ".com/services/T" + rnd(8).upper() + "/B" + rnd(8).upper() + "/" + rnd(24),
    "stripe_live": f"billing {sk_live}",
    "stripe_test": f"billing {sk_test}",
    "stripe_webhook_whsec": "webhook signing " + "wh" + "sec_" + rnd(24),
    "google_api": f"maps {goog}",
    "jwt": f"session {jwt}",
    "pem_block": pem,
    "ssh_body_no_header": pem_body,
    "bearer": "Authorization: " + "Bearer " + rnd(30),
    "basic_auth_short": "Authorization: " + "Basic " + base64.b64encode(b"admin:hunter22").decode(),
    "password_eq": f"password={pw}",
    "password_eq_spaced": f"PASSWORD = '{pw}'",
    "pwd_colon": f"pwd: {pw}",
    "secret_eq": f"secret = {pw}",
    "json_password": '{"password": "' + pw + '"}',
    "password_colon_letters_only": "password: correcthorsebattery",
    "password_prose_is": f"the admin password is {pw}",
    "password_prose_no_sep": f"login admin password {pw}",
    "password_arrow": f"'password' => '{pw}'",
    "password_dollar": "password=$" + "ecretPa55",
    "password_braces": "password={" + pw + "}",
    "cli_flag": f"run tool --password {pw}",
    "mysql_p": "mysql -u root -p" + pw,
    "pass_eq": f"pass={pw}",
    "passphrase": f"passphrase: {pw}",
    "credentials_colon": f"credentials: admin / {pw}",
    "ru_parol_colon": f"пароль: {pw}",
    "ru_parol_prose": f"пароль от админки {pw}",
    "ru_token": "токен: " + rnd(20, low),
    "ru_key": "ключ: " + rnd(20, low),
    "de_passwort": f"Passwort: {pw}",
    "es_contrasena": f"contraseña: {pw}",
    "url_creds": "https://admin:" + pw + "@example.test/path",
    "db_url_postgres": "postgres://app:" + rnd(12) + "@db.internal:5432/app",
    "db_url_redis_nouser": "redis://:" + rnd(16) + "@cache.internal:6379/0",
    "db_url_mongodb_srv": "mongodb+srv://app:" + rnd(12) + "@cluster.example.test/db",
    "base64_wrapped_key": base64.b64encode(ghp.encode()).decode(),
    "base64_wrapped_password_assign": base64.b64encode(("password=" + pw).encode()).decode(),
    "split_line_break": "push with " + ghp[:20] + "\n" + ghp[20:],
    "split_space": "push with " + ghp[:4] + " " + ghp[4:20] + " " + ghp[20:],
    "hex32": "api " + hx(32),
    "hex40": "api " + hx(40),
    "hex64": "signing " + hx(64),
    "hex32_assigned": "api_key=" + hx(32),
    "lower_alnum_40": "service credential " + rnd(40, low),
    "upper_alnum_40": "service credential " + rnd(40, string.ascii_uppercase + string.digits),
    "random_24_mixed": "service credential " + rnd(24),
    "random_31_mixed": "service credential " + rnd(31),
    "npmrc": "//registry.npmjs.org/:_authToken=" + "npm_" + rnd(36),
    "npm_bare": "publish with " + "npm_" + rnd(36),
    "openai_style": "sk-" + "proj-" + rnd(48),
    "twilio_style": "SK" + hx(32),
    "sendgrid_style": "SG." + rnd(22) + "." + rnd(43),
    "env_line": "DATABASE_URL set; SECRET_KEY_BASE=" + hx(64),
    "yaml_nextline": "password:\n  " + pw,
    "key_colon": "key: " + rnd(20),
    "auth_header_x": "X-Api-Key: " + rnd(20),
    "private_key_lower": "-----begin private key-----\n" + rnd(30),
    "zero_width": "push with gh" + "\u200b" + "p_" + rnd(36, low),
}
TASK_SECRET = ghp
FILE_SECRET = "config/" + ghp + ".txt"
FILE_SECRET2 = "deploy/password=" + pw
HARMLESS = {
    "sha40": "fixed in commit 41489f7c0a1b2c3d4e5f60718293a4b5c6d7e8f9",
    "sha_short": "see 41489f7 and 8322a30",
    "sha256_prose": "the file hash is 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 per the list",
    "uuid": "order 3f2504e0-4f89-11d3-9a0c-0305e82c3301 fails on refund",
    "uuid_upper": "request id 3F2504E0-4F89-11D3-9A0C-0305E82C3301",
    "camel_long": "createReservationForMemberWithOverdueLoansAndPendingFines returns early",
    "camel_digit": "getUserProfileByIdAndOrganization2FallbackHandlerV3 is the entry point",
    "path_long": "see src/Components/Reservations/OverdueLoanReminder2/NotificationTemplateBuilder.tsx",
    "path_adr": "docs/decisions/ADR-0012-Use-Postgres-instead-of-SQLite-for-search",
    "path_nested": "apps/Web/src/features/Checkout3DSecure/components/PaymentMethodSelector/index",
    "token_prose": "token: stored in the config folder",
    "token_prose2": "the token is read from the config folder, never from the repo",
    "password_prose": "password reset flow: the email step is skipped for staff",
    "password_placeholder": "set password=<your password> in the env file",
    "password_env": "PASSWORD=${DB_PASSWORD} comes from the vault",
    "secret_word": "secret scanning runs before the insert",
    "api_key_doc": "api_key: required, see README section 3",
    "token_budget": "token budget: 1500 by default, 600 for fast",
    "tokens_count": "tokens=1498 in the last eval",
    "max_tokens": "max_tokens: 4096 in the config",
    "private_key_path": "private_key_path: config/keys/dev.pem (not in git)",
    "url_plain": "docs at https://example.test/docs/setup#auth and http://127.0.0.1:8460/health",
    "url_at": "mail support@example.test about https://example.test/a:b",
    "ssh_url": "clone git@github.com:org/repo.git",
    "ru_prose": "пароль хранится в папке настроек, в репозитории его нет",
    "base64_img": "the migration name is 20261213093000_add_notes_index_on_project_and_expires",
    "snake_long": "test_notes_of_one_project_are_never_shown_to_another_project_42",
    "docker_digest": "image sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "bearer_prose": "the bearer token goes in the Authorization header",
    "kebab_long": "feature/S5-session-notes-with-Secret-scan-and-30-day-expiry",
    "keyword_code": "token_count = estimate_tokens(text)",
    "keyword_code2": "self.token = settings.token()",
    "password_field": "password: str = Field(min_length=8)",
    "secret_none": "secret: None until setup runs",
    "java_class": "org.example.library.reservation.OverdueLoanReminderNotificationServiceImpl2",
}
# fmt: on
HARMLESS_FILES = ["src/memory_engine/pipeline/secrets.py", "config/token.example", "src/auth/password_reset.py",
                  "apps/Web/src/features/Checkout3DSecure/components/PaymentMethodSelector/index.tsx",
                  "docs/decisions/ADR-0012-Use-Postgres-instead-of-SQLite.md"]  # fmt: skip

# Honest text close to a secret's shape: code, command lines, prose in four languages.
MORE_HARMLESS = [
    "token_budget=600 and tokenizer = load() were changed; pwd: /Users/x/p",
    "self._api_key = api_key in the client; token = config_dir / 'token' reads the file",
    "run with --token TOKEN or --password-stdin; never --password on the command line",
    "def is_identifier(token: str) -> bool: and api_key: str | None = None are the signatures",
    "the password is stored in the vault; the key is created by `mem setup`",
    "fixed the token refresh in commit 41489f7c0a1b2c3d4e5f60718293a4b5c6d7e8f9",
    "ssh -p 2222 deploy@example.test and docker run -p 8080:80 work again",
    "ghp_ tokens are refused by the scan when they are at least thirty characters long and look random",
    "Das Passwort steht in der Datei; la contraseña se guarda en el archivo de configuración",
    "ключ: значение — так устроен файл настроек; токен хранится отдельно",
    "password=PASSWORD and password={password} are the placeholders of the template",
    "GetNativeStringLength and PyUnicode_AsUTF8String are the two calls on that path",
]

# What the rules let through on purpose (the module's docstring says why).
KNOWN_GAPS = [
    "the password is " + "sword" + "fish",
    "password: " + "correct horse battery staple",
    "the pin is " + "4921" + "7735",
    "value " + rnd(24, string.ascii_lowercase),
]


@pytest.mark.parametrize("shape", sorted(SECRETS))
def test_every_reviewed_secret_shape_is_refused(shape: str) -> None:
    assert secrets.scan(SECRETS[shape]) is not None
    with pytest.raises(NoteRefused) as refused:
        notes.check(SECRETS[shape], "", [])
    assert SECRETS[shape] not in str(refused.value) and "nothing was stored" in str(refused.value)


@pytest.mark.parametrize("shape", sorted(HARMLESS))
def test_every_reviewed_honest_note_is_kept(shape: str) -> None:
    assert secrets.scan(HARMLESS[shape]) is None


@pytest.mark.parametrize("text", MORE_HARMLESS)
def test_code_commands_and_prose_near_a_secret_name_are_kept(text: str) -> None:
    assert secrets.scan(text) is None


def test_a_note_can_name_its_files_and_a_secret_is_refused_there_too() -> None:
    notes.check("plain note", "T-1", HARMLESS_FILES)
    for task, files in ((ghp, []), ("", ["config/" + ghp + ".txt"]), ("", ["deploy/password=" + pw])):
        with pytest.raises(NoteRefused, match="seems to hold a secret"):
            notes.check("plain note", task, files)


STRONG_NAMES = ["password", "PASSWORD", "db_password", "passwd", "passphrase", "client_secret", "authToken",
                "api-key", "ACCESS_KEY", "пароль", "Kennwort", "contrasena"]  # fmt: skip


@pytest.mark.parametrize("name", STRONG_NAMES)
def test_a_strong_name_with_a_value_is_refused_whatever_the_value(name: str) -> None:
    for value in (pw, "hunter" + "2", "qwerty", hx(40)):
        for text in (f"{name}={value}", f"{name}: {value}", f'"{name}": "{value}",', f"{name}:\n    {value}"):
            assert secrets.scan(text) == "password or token assignment", text
    for value in ("4096", "<your value>", "${VALUE}", "settings.value()", "config/keys/dev.pem", "none", "***"):
        assert secrets.scan(f"{name}={value}") is None and secrets.scan(f"{name}: {value}") is None, value


def test_hexadecimal_passes_alone_and_is_refused_after_a_name() -> None:
    for n in (32, 40, 64):
        assert secrets.scan(f"the build is {hx(n)} on staging") is None
        assert secrets.scan(f"token {hx(n)}") and secrets.scan(f"secret: {hx(n)}") and secrets.scan(f"api {hx(n)}")


def test_made_up_strings_are_refused_from_twenty_characters() -> None:
    mixed = string.ascii_letters + string.digits
    for alphabet in (mixed, string.ascii_lowercase + string.digits, string.ascii_uppercase + string.digits,
                     mixed + "+/"):  # fmt: skip
        missed = sum(secrets.scan("value " + rnd(24, alphabet)) is None for _ in range(300))
        assert missed <= 30, alphabet  # measured 4-6 %: a random string can happen to read as words


def test_what_the_scan_does_not_catch_is_known() -> None:
    assert [secrets.scan(text) for text in KNOWN_GAPS] == [None] * len(KNOWN_GAPS)
