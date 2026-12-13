"""The proximity rule of the secret scan: a made-up-looking token anywhere near a word for a secret.

Three parts. Shapes whose grammar between the name and the value is not a separator (bold labels, tables,
the value on another line, a sentence between them). A seeded generator of such secrets. And a seeded
generator of honest notes of the kind an agent writes at the end of a coding session, in English and
Russian: one half mentions token / password / key / secret / auth next to versions, hashes, commits, paths,
identifiers, environment names and error messages; the other half mentions none of them. The bounds asserted
are measured rates with a margin: nothing the generators write is special-cased in the scan.

Every fake is put together from parts at run time: nothing here is a credential."""

from __future__ import annotations

import random
import re
import string
import time
from collections.abc import Callable

import pytest

from memory_engine.errors import NoteRefused
from memory_engine.pipeline import notes, secrets

MIXED = string.ascii_letters + string.digits
LOWER = string.ascii_lowercase + string.digits
HEX = "0123456789abcdef"


def rnd(r: random.Random, n: int, alphabet: str = MIXED) -> str:
    return "".join(r.choice(alphabet) for _ in range(n))


def mixed(r: random.Random, low: int = 10, high: int = 16) -> str:
    """Both cases and a digit: what a generated password looks like."""
    while True:
        value = rnd(r, r.randint(low, high))
        if any(c.isdigit() for c in value) and any(c.islower() for c in value) and any(c.isupper() for c in value):
            return value


def hexadecimal(r: random.Random, n: int) -> str:
    while True:
        value = rnd(r, n, HEX)
        if n < 6 or (any(c.isdigit() for c in value) and any(c.isalpha() for c in value)):
            return value


# --- shapes -------------------------------------------------------------------------------------------

S = random.Random(31)
V = mixed(S, 12, 12)
SHAPES = {
    "bold_colon_inside": f"**Password:** {V}",
    "bold_colon_outside": f"**Password**: {V}",
    "bold_value": f"Password: **{V}**",
    "code_value": f"- token: `{V}`",
    "abbreviation_pw": f"pw {V}",
    "abbreviation_pswd": f"pswd - {V}",
    "abbreviation_passw": f"passw. {V}",
    "abbreviation_creds": f"creds for staging: deploy / {V}",
    "sentence_between": f"the password for the billing admin account on staging is {V}",
    "value_first": f"{V} is the token for the staging API",
    "next_line": f"admin password\n{V}",
    "next_line_blank": f"Token for CI:\n\n{V}",
    "table_row": f"| password | {V} |",
    "table_header": f"| user | password |\n|------|----------|\n| admin | {V} |",
    "config_block": f"[staging]\nuser = admin\nhost = db.internal\npassword = {V}",
    "name_and_value_lines": f"- name: DB_PASSWORD\n  value: {V}",
    "key_value_lines": f"key: api_token\nvalue: {V}",
    "parenthesis": f"password (staging, read-only user): {V}",
    "arrow": f"token → {V}",
    "dash": f"secret — {V}",
    "russian_sentence": f"пароль от тестовой базы на стенде — {V}",
    "russian_value_first": f"{V} — это токен для деплоя",
    "russian_login": f"логин admin, пароль {V}",
    "access_pair_russian": f"доступ к базе: app / {V}",
    "access_pair": f"creds: admin / {V}",
    "bare_pair": f"admin/{V} works on staging",
    "login_colon_pair": f"login: admin:{V}",
    "pgpass": f"db.internal:5432:app:app:{V}",
    "unknown_vendor_underscore": "deploy with " + "acme" + "_" + rnd(S, 24),
    "unknown_vendor_hyphen_hex": "deploy with " + "acme" + "-" + hexadecimal(S, 32),
    "unknown_vendor_live": "tok" + "_live_" + rnd(S, 24, LOWER),
    "quoted_json_lines": '{\n  "user": "admin",\n  "pass": "' + V + '"\n}',
    "use_as": f"use {V} as the api key",
}
V8 = mixed(S, 8, 8)
SHORT_SHAPES = {
    "bold_colon_inside": f"**Password:** {V8}",
    "sentence_between": f"the password for the billing admin account on staging is {V8}",
    "table_header": f"| user | password |\n|------|----------|\n| admin | {V8} |",
    "access_pair": f"creds: admin / {V8}",
    "bare_pair": f"admin/{V8} works on staging",
    "markdown_word": "**Password:** " + "hunter" + "2",
    "markdown_word_outside": "**Password**: " + "hunter" + "2",
}
HONEST_SHAPES = [
    "**Password:** stored in the vault, ask the owner",
    "| name | type |\n|------|------|\n| password_hash | varchar(72) |",
    "token refresh fixed in commit " + hexadecimal(S, 40) + "; see src/auth/refresh.py",
    "the password check moved to PasswordPolicyV2; tests in tests/test_password_policy.py",
    "auth: bearer token in the Authorization header; the token lives 3600 s",
    "the secret is read from $APP_SECRET and STRIPE_SECRET_KEY is set in CI only",
    "primary key is a UUID now: 7c9e6679-7425-40de-944b-e07fc1f90ae7",
    "пароль не хранится: логин через SSO, токен живёт 15 минут",
    "the key insight: react@18.2.0 batches updates, see docs/decisions.md",
    "api key rotation: release v2.14.0-rc.1 on 2026-12-13T10:15:00Z, image postgres:16.4-alpine",
    "password reset mail uses the colour #1a2b3c and the template reset_password_v2.html",
    "token count 1498 of 1500, md5 " + hexadecimal(S, 32),
    "login as ops@example.test on https://staging.example.test/login?next=/admin and check the token page",
    "org/repo and feature/s5-notes are the two places; admin/settings is the route",
]


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_made_up_value_near_a_secret_word_is_refused_whatever_stands_between(shape: str) -> None:
    assert secrets.scan(SHAPES[shape]) is not None


@pytest.mark.parametrize("shape", sorted(SHORT_SHAPES))
def test_a_value_of_eight_characters_is_refused_too(shape: str) -> None:
    assert secrets.scan(SHORT_SHAPES[shape]) is not None


@pytest.mark.parametrize("text", HONEST_SHAPES)
def test_honest_text_with_a_secret_word_and_technical_strings_is_kept(text: str) -> None:
    assert secrets.scan(text) is None


def test_the_refusal_helps_an_honest_author_and_never_repeats_the_value() -> None:
    with pytest.raises(NoteRefused) as refused:
        notes.check(SHAPES["sentence_between"], "", [])
    message = str(refused.value)
    assert V not in message and "nothing was stored" in message
    assert "if this is not a secret, rewrite the note without the unusual string" in message


# --- generated secrets --------------------------------------------------------------------------------

NAMES = ["password", "Password", "PASSWORD", "pw", "PW", "pwd", "pswd", "passw", "passphrase", "token", "Token",
         "access token", "api key", "API key", "secret", "client secret", "пароль", "Пароль", "токен",
         "секрет"]  # fmt: skip
WEAK_NAMES = ["key", "pass", "creds", "credentials", "auth", "ключ", "cred"]
PLACES = ["staging", "the billing service", "prod-db", "CI", "the admin panel", "стенда", "grafana"]
WRAPPERS = [
    "**{n}:** {v}", "**{n}**: {v}", "{n}: **{v}**", "- {n}: `{v}`", "* **{n}** — `{v}`", "{n} for {p} is {v}",
    "the {n} for the read-only account on {p} is {v}", "{v} is the {n} for {p}", "use {v} as the {n}",
    "{n}\n{v}", "{n} for {p}:\n\n{v}", "| {n} | {v} |", "| user | {n} |\n|---|---|\n| admin | {v} |",
    "[{p}]\nuser = admin\nhost = db.internal\n{n} = {v}", "- name: {n}\n  value: {v}", "{n} ({p}): {v}",
    "{n} → {v}", "{n} — {v}", "{n} - {v}", "{n}: \"{v}\"", "{n} от {p} — {v}", "{v} — это {n} от {p}",
    "логин admin, {n} {v}", "{n}: admin / {v}", "{n} for {p}: admin/{v}", "user admin and {n} «{v}» on {p}",
    "{n} was rotated yesterday; the new one is {v}", "rotated the {n} on {p}.\nNew value: {v}",
    "### {n}\n\n```\n{v}\n```", "> {n}: {v}", "{n}={v}", "{n}: {v}",
]  # fmt: skip
BARE = [
    "доступ к базе: app / {v}", "admin/{v} works on {p}", "admin / {v} on {p}", "login: admin:{v}",
    "db.internal:5432:app:app:{v}", "логин: admin / {v}", "access to {p}: deploy / {v}",
]
PREFIXES = ["acme", "tok", "key", "svc", "app", "pat", "live", "zk"]
VALUES: dict[str, Callable[[random.Random], str]] = {
    "mixed": mixed,
    "mixed8": lambda r: mixed(r, 8, 9),
    "punctuated": lambda r: rnd(r, 5) + r.choice("!@#$%^&*") + rnd(r, 4) + str(r.randint(0, 9)),
    "lower_digits12": lambda r: rnd(r, 12, LOWER),
    "lower_digits20": lambda r: rnd(r, 20, LOWER),
    "upper_digits12": lambda r: rnd(r, 12, string.ascii_uppercase + string.digits),
    "hex16": lambda r: hexadecimal(r, 16),
    "hex24": lambda r: hexadecimal(r, 24),
    "hex32": lambda r: hexadecimal(r, 32),
    "base62_24": lambda r: rnd(r, 24),
    "letters12": lambda r: rnd(r, 12, string.ascii_letters),
    "grouped": lambda r: "-".join(mixed(r, 4, 4) for _ in range(3)),
    "word_digits": lambda r: r.choice(["hunter", "Summer", "dragon", "Winter"]) + str(r.randint(2, 2030)),
    "lower_letters10": lambda r: rnd(r, 10, string.ascii_lowercase),
}


def generated_secrets(seed: int, count: int) -> list[tuple[str, str]]:
    r = random.Random(seed)
    out: list[tuple[str, str]] = []
    for _ in range(count):
        kind = r.choice(["strong"] * 6 + ["weak"] * 2 + ["bare", "vendor"])
        value_kind = r.choice(sorted(VALUES))
        value = VALUES[value_kind](r)
        place = r.choice(PLACES)
        if kind in ("strong", "weak"):
            form = r.choice(WRAPPERS)
            name = r.choice(NAMES if kind == "strong" else WEAK_NAMES)
            out.append((f"{kind}/{WRAPPERS.index(form)}/{value_kind}", form.format(n=name, v=value, p=place)))
        elif kind == "bare":
            form = r.choice(BARE)
            out.append((f"bare/{BARE.index(form)}/{value_kind}", form.format(v=value, p=place)))
        else:
            body = r.choice([rnd(r, 24), rnd(r, 32, LOWER), hexadecimal(r, 32), hexadecimal(r, 40), rnd(r, 20)])
            text = r.choice(["deploy with {}", "{}", "CI uses {} for uploads", "новый {} для стенда"])
            out.append(("vendor/0/prefixed", text.format(r.choice(PREFIXES) + r.choice("_-") + body)))
    return out


# --- generated honest notes ---------------------------------------------------------------------------

WORDS = ["reservation", "member", "loan", "reminder", "invoice", "catalog", "search", "index", "session", "handler",
         "report", "queue", "worker", "schema", "payment", "retry", "config", "profile", "upload",
         "billing"]  # fmt: skip
ALGORITHMS = ["HS256", "RS256", "ES256", "Ed25519", "argon2id", "bcrypt", "PBKDF2", "AES-256-GCM", "SHA-256", "PKCE",
              "OAuth2", "TOTP", "WebAuthn", "scrypt", "secp256k1", "HMAC-SHA256", "X25519", "TLSv1.3"]  # fmt: skip
ENVIRONMENT = ["JWT_SECRET", "STRIPE_SECRET_KEY", "DATABASE_URL", "NEXTAUTH_SECRET", "S3_BUCKET", "GH_TOKEN",
               "ACCESS_TOKEN_TTL_SECONDS", "API_KEY", "DB_PASSWORD", "SESSION_SECRET", "OPENAI_API_KEY",
               "REDIS_URL", "SENTRY_DSN", "APP_ENV", "AWS_S3_BUCKET_2", "MEMORY_ENGINE_PORT"]  # fmt: skip
IDENTIFIERS = ["refreshAccessToken", "TokenBucketLimiter", "verify_password_hash", "PasswordResetController#update",
               "AuthMiddleware.handle", "users.password_digest", "buildReservationReminder", "SessionStore.rotate()",
               "parse_bearer_header", "getUserProfileById", "OverdueLoanReminder2", "Checkout3DSecure",
               "estimate_tokens", "KeyRing.load", "useAuthToken()", "PyUnicode_AsUTF8String", "decodeJwtPayload",
               "validate_api_key", "CsrfTokenFilter", "password_reset_tokens", "i18nConfig", "Http2Client",
               "e2eLoginSpec", "S3Uploader", "oauth2_callback", "XMLHttpRequest", "htmlspecialchars"]  # fmt: skip
ERRORS = ["401 Unauthorized", "403 Forbidden", "invalid_grant", "JsonWebTokenError: jwt malformed",
          "TokenExpiredError: jwt expired", "ERR_JWT_EXPIRED", "SQLSTATE[23505]", "ECONNREFUSED 127.0.0.1:5432",
          "KeyError: 'access_token'", "PG::UniqueViolation", "E11000 duplicate key error", "TS2345", "HTTP 429",
          "ERR_OSSL_EVP_UNSUPPORTED", "psycopg.errors.UndefinedColumn", "ValueError: Invalid salt",
          "TypeError: Cannot read properties of undefined (reading 'token')", "invalid_client",
          "FATAL: password authentication failed for user \"app\"", "CSRF token mismatch", "ENOENT",
          "AccessDenied", "SignatureDoesNotMatch", "x509: certificate signed by unknown authority",
          "error TS2322", "E0308", "NullPointerException", "SIGSEGV", "exit code 137"]  # fmt: skip
PACKAGES = ["react@18.2.0", "@types/node@20.11.5", "fastapi==0.115.2", "pydantic>=2.7", "psycopg[binary]==3.2.1",
            "jsonwebtoken@9.0.2", "next-auth@5.0.0-beta.25", "bcrypt@5.1.1", "PyJWT 2.9.0", "django 5.1.3",
            "pgvector 0.8.0", "node 22.11.0", "python3.12", "ruby 3.3.5", "go1.23.4", "typescript@5.6.3"]  # fmt: skip
MODELS = ["gpt-4o-mini", "text-embedding-3-small", "Qwen3-Embedding-0.6B-Q8_0.gguf", "all-MiniLM-L6-v2", "bge-m3",
          "llama3.1:8b", "e5-large-v2", "claude-3-5-sonnet-20241022"]  # fmt: skip
IMAGES = ["postgres:16.4-alpine", "node:22-bookworm-slim", "redis:7.4", "pgvector/pgvector:pg17", "nginx:1.27"]
HOSTS = ["db-replica-02.internal:5432", "127.0.0.1:8460", "staging.example.test", "localhost:3000",
         "https://example.test/docs/auth#tokens", "http://127.0.0.1:8460/health", "cache-01.internal"]  # fmt: skip
HEADERS = ["X-Api-Key", "Authorization", "X-CSRF-Token", "X-Request-Id", "Set-Cookie", "WWW-Authenticate"]


def fillers(r: random.Random) -> dict[str, str]:
    a, b, c = (r.choice(WORDS) for _ in range(3))
    stamp = f"2026{r.randint(1, 12):02d}{r.randint(1, 28):02d}{r.randint(0, 23):02d}{r.randint(0, 59):02d}00"
    return {
        "a": a, "b": b, "c": c,
        "commit": hexadecimal(r, r.choice([7, 7, 8, 10, 12, 40, 40])),
        "sha": hexadecimal(r, 40), "sha256": hexadecimal(r, 64), "md5": hexadecimal(r, 32),
        "uuid": "-".join(rnd(r, n, HEX) for n in (8, 4, 4, 4, 12)),
        "version": r.choice([f"{r.randint(0, 9)}.{r.randint(0, 30)}.{r.randint(0, 20)}",
                             f"v{r.randint(1, 9)}.{r.randint(0, 30)}",
                             f"v{r.randint(1, 4)}.{r.randint(0, 9)}.0-rc.{r.randint(1, 5)}",
                             f"{r.randint(10, 20)}.{r.randint(0, 9)}"]),
        "path": r.choice([f"src/auth/{a}_service.py", f"apps/web/src/lib/{a}.ts",
                          f"src/{a}/{b}_{c}.py:{r.randint(5, 900)}",
                          f"app/Http/Controllers/{a.capitalize()}Controller.php", f"internal/{a}/{b}.go",
                          f"docs/decisions/ADR-00{r.randint(10, 99)}-{a}-{b}.md", f"config/{a}.example.toml",
                          f"~/.config/{a}/token", "config/keys/dev.pem", f"packages/{a}-{b}/src/index.tsx"]),
        "test": r.choice([f"tests/test_{a}_{b}.py::test_{c}_is_refused", f"spec/{a}/{b}_spec.rb:{r.randint(5, 300)}",
                          f"{a.capitalize()}{b.capitalize()}Test.php", f"e2e/{a}-{b}.spec.ts"]),
        "ident": r.choice(IDENTIFIERS), "ident2": r.choice(IDENTIFIERS), "env": r.choice(ENVIRONMENT),
        "env2": r.choice(ENVIRONMENT), "error": r.choice(ERRORS), "alg": r.choice(ALGORITHMS),
        "alg2": r.choice(ALGORITHMS), "pkg": r.choice(PACKAGES), "pkg2": r.choice(PACKAGES), "model": r.choice(MODELS),
        "image": r.choice(IMAGES), "host": r.choice(HOSTS), "header": r.choice(HEADERS),
        "n": str(r.randint(2, 9000)), "n2": str(r.randint(2, 900)), "n3": str(r.randint(2, 90)),
        "ticket": r.choice([f"PROJ-{r.randint(100, 9999)}", f"#{r.randint(10, 999)}", f"PR #{r.randint(10, 999)}",
                            f"OPS-{r.randint(1, 99)}"]),
        "date": r.choice(["2026-12-13", "2026-12-13T10:15:00Z", "13.12.2026", "10:15", "Dec 13"]),
        "migration": f"{stamp}_add_{a}_{b}_index", "branch": f"feature/{a}-{b}-{r.randint(1, 99)}",
        "route": r.choice([f"/api/v{r.randint(1, 3)}/{a}s/:id/{b}", f"POST /{a}/{b}", f"/admin/{a}"]),
        "table": f"{a}_{b}s",
        # identifiers of things, random by nature and honest
        "pod": f"{a}-{rnd(r, 10, HEX)}-{rnd(r, 5, LOWER)}", "asset": f"main.{rnd(r, 8, HEX)}.js",
        "trace": hexadecimal(r, 32), "span": hexadecimal(r, 16), "object_id": hexadecimal(r, 24),
        "request": r.choice([str(r.randint(10**8, 10**10)), f"run {r.randint(10**9, 10**10)}",
                             f"job #{r.randint(100, 99999)}"]),
        "colour": "#" + rnd(r, 6, HEX),
    }  # fmt: skip


WITH_WORD = [
    "Fixed token refresh: {ident} now checks the expiry before calling the API; the regression came with commit "
    "{commit}.",
    "Password reset flow moved to {path}; the email step is skipped for staff. Tests: {test}.",
    "JWT signing switched from {alg} to {alg2}; the secret is read from {env}, never hard-coded.",
    "Auth middleware returned {error} because the token header was lower-cased by the proxy; fix in {path}.",
    "Rotated the API key in the vault (not stored here). Deploy {version} picks it up from {env}.",
    "Token budget for the answer is {n}; max_tokens {n2}; the fast preset uses {n3}.",
    "{alg} cost raised in {path}; password hashes are rehashed on next login. See {ticket}.",
    "The secret scan refused my note twice: it took {ident} for a value. Rewrote without it.",
    "Primary key of {table} is a UUID now ({uuid}); the foreign key is updated by migration {migration}.",
    "Cache key now includes {ident} and the locale; stale entries expire after {n} s.",
    "Upgraded to {pkg}; the token parser there needs {pkg2}. Lockfile hash {sha256}.",
    "Login fails with {error} on {host}; the password is correct, the cause is clock skew.",
    "OAuth callback: the state token is compared in constant time now ({path}, commit {commit}).",
    "Key decision: keep sessions in Postgres, not Redis. See {path}.",
    "API key header is {header}; the gateway strips it before the upstream. Trace {trace}.",
    "Password policy: min length {n3}, checked in {ident}; error code {error}.",
    "Secrets are loaded by {ident} from {path}; {env} overrides it in CI.",
    "CSRF token mismatch on {route} was caused by the SameSite change in {version}.",
    "The refresh token table got an index: {migration}. Query time {n} ms -> {n2} ms.",
    "Auth tests: {n} passed, {n3} skipped; {test} is flaky on CI {request}.",
    "pod {pod} restarted {n3} times: token validation timed out against {host}.",
    "Docker image {image} built from {commit}; the secret is mounted at /run/secrets/{a}_{b}.",
    "TODO: {ident} still logs the token length; remove before release {version} ({ticket}).",
    "The API key check lives in {ident}; {ident2} only reads {env} and {env2}.",
    "Tokenizer change: {model} counts {n} tokens for the fixture, the budget is {n2}.",
    "Password hashing uses {alg}; the column {table}.password_digest is {n2} chars. Migration {migration}.",
    "{error} when the token is missing: expected, covered by {test}.",
    "Auth: session cookie replaced the bearer token for the web app; mobile keeps {alg}. Branch {branch}.",
    "Do not put the token in the URL: {route} logged it. Fixed in {commit}, deployed {date}.",
    "The SSH key for deploys is in the CI settings; nothing in the repo. Host {host}, image {image}.",
    "Secret rotation runbook: {path}. Last rotation {date}, next in {n3} days.",
    "Found why login is slow: {alg} with {n} rounds on {image}; span {span} shows {n2} ms.",
    "Signed URLs: the signing key id is in {env}; expiry {n} s; object {object_id} was the failing one.",
    "Asset {asset} was cached with the old CSRF token meta tag; purge after deploy {version}.",
    "Stripe webhook secret is read from {env}; event {request} was replayed fine after the fix in {path}.",
    "password_hash and password_reset_tokens migrated; {n} rows, {n3} s. Commit {commit} on {branch}.",
    "key={a}_id, value={b} count: the map in {ident} was inverted. See {path}.",
    "The embedding model {model} truncates at {n} tokens; chunk size stays {n2}. Checksum {md5}.",
    "auth.{a}.enabled=true in {path}; the feature flag gates the new token endpoint {route}.",
    "Access token TTL {n} s, refresh token TTL {n3} d ({env}); tested with {pkg}.",
    "Colour of the password strength bar changed to {colour}; component in {path}.",
    "CI secret names changed: {env} -> {env2}. Workflow file {path}, run {request}.",
    "Исправил обновление токена: {ident} теперь проверяет срок действия; регрессия пришла с коммитом {commit}.",
    "Сброс пароля переехал в {path}; тесты: {test}. Пароль нигде не логируется.",
    "Подпись JWT переведена с {alg} на {alg2}; секрет читается из {env}, в коде его нет.",
    "Авторизация возвращала {error}: прокси менял регистр заголовка с токеном. Исправлено в {path}.",
    "Ключ API заменён в хранилище (здесь его нет). Деплой {version} берёт его из {env}.",
    "Бюджет токенов ответа {n}; модель {model} считает {n2} токенов на тестовом документе.",
    "Первичный ключ таблицы {table} теперь UUID ({uuid}); миграция {migration}.",
    "Вход падает с {error} на {host}; пароль верный, причина в рассинхроне часов.",
    "Решение: токен обновления храним в Postgres. См. {path}, задача {ticket}.",
    "Секреты загружает {ident} из {path}; в CI их переопределяет {env}.",
    "Проверка пароля: {alg}, минимум {n3} символов; ошибка {error} покрыта тестом {test}.",
    "Под {pod} перезапускался {n3} раз: проверка токена упиралась в таймаут {host}.",
    "Ключ кэша строится из {ident} и локали; коммит {commit}, ветка {branch}.",
    "Токен в адресе больше не передаём: {route} писал его в лог. Коммит {commit}, выкатка {date}.",
    "Образ {image} собран из {commit}; секрет монтируется в /run/secrets/{a}_{b}.",
    "Авторизация: тесты {n} прошли, {n3} пропущено; {test} нестабилен, прогон {request}.",
    "Обновил {pkg}; разбор токена там требует {pkg2}. Хеш lock-файла {sha256}.",
    "Срок жизни токена доступа {n} с, токена обновления {n3} д ({env}).",
]
PLAIN = [
    "Fixed the {a} pagination: {ident} returned one row too many; the regression came with commit {commit}.",
    "Moved the {a} handler to {path}; tests: {test}. {n} passed.",
    "Upgraded to {pkg}; {pkg2} is the next one. Lockfile hash {sha256}.",
    "{error} on {host} was caused by a stale connection pool; fix in {path}.",
    "Migration {migration} adds an index on {table}; query time {n} ms -> {n2} ms.",
    "Decision: keep the {a} queue in Postgres, not Redis. See {path} ({ticket}).",
    "pod {pod} restarted {n3} times; out of memory at {n} MB. Image {image}.",
    "Docker image {image} built from {commit} on {date}; digest sha256:{sha256}.",
    "TODO: {ident} still ignores the locale; remove the workaround before release {version}.",
    "Branch {branch}: {n3} files changed; {test} is flaky on CI {request}.",
    "The {a} report is slow: span {span} of trace {trace} shows {n} ms in {ident}.",
    "Asset {asset} was cached by the CDN; purge after deploy {version}.",
    "Order {uuid} is stuck in review; object {object_id} is the failing one.",
    "Embedding model {model} needs {n} MB; chunk size stays {n2}. Checksum {md5}.",
    "{env} must be set before {ident} runs; {env2} is optional.",
    "Route {route} now returns 404 instead of 500 for a missing {a}. Commit {commit}.",
    "Colour of the {a} badge changed to {colour}; component in {path}.",
    "Refactored {ident} and {ident2}; no behaviour change. Review in {ticket}.",
    "The build of {version} fails with {error}; pin {pkg} until it is fixed upstream.",
    "Header {header} is forwarded by the proxy now; checked on {host}.",
    "Flaky test {test}: passes alone, fails after {ident}. Seed {n}.",
    "Schema change: {table}.{a}_id is nullable; backfill ran {n3} s on {n} rows.",
    "Webhook event {request} was replayed after the fix in {path}.",
    "Compared {model} with the previous model on {n2} questions: {n3} better, the rest equal.",
    "Поправил пагинацию {a}: {ident} возвращал лишнюю строку; регрессия пришла с коммитом {commit}.",
    "Перенёс обработчик {a} в {path}; тесты: {test}. Прошло {n}.",
    "Обновил {pkg}; следующий на очереди {pkg2}. Хеш lock-файла {sha256}.",
    "{error} на {host} из-за устаревшего пула соединений; исправлено в {path}.",
    "Миграция {migration} добавляет индекс на {table}; запрос {n} мс -> {n2} мс.",
    "Решение: очередь {a} держим в Postgres. См. {path} ({ticket}).",
    "Под {pod} перезапускался {n3} раз; не хватало памяти, {n} МБ. Образ {image}.",
    "Образ {image} собран из {commit} {date}; дайджест sha256:{sha256}.",
    "Ветка {branch}: изменено файлов — {n3}; {test} нестабилен, прогон {request}.",
    "Отчёт {a} медленный: спан {span} трассы {trace} показывает {n} мс в {ident}.",
    "Заказ {uuid} завис на проверке; объект {object_id} — тот самый.",
    "Перед запуском {ident} нужен {env}; {env2} необязателен.",
    "Сборка {version} падает с {error}; закрепил {pkg} до исправления.",
    "Цвет метки {a} изменён на {colour}; компонент в {path}.",
]


# Any mention, as a part of a longer name too: the split below does not depend on what the scan takes for a name.
MENTION = re.compile(r"(?i)token|passw|secret|key|auth|credential|пароль|парол|токен|секрет|ключ|авториз")


def generated_notes(seed: int, count: int) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Notes of one to three sentences: (those that mention a secret word, those that do not).

    `count` notes are written from each list of sentences; the kind is the first sentence."""
    r = random.Random(seed)
    with_word: list[tuple[str, str]] = []
    without: list[tuple[str, str]] = []
    for name, templates in (("word", WITH_WORD), ("plain", PLAIN)):
        for _ in range(count):
            first = r.randrange(len(templates))
            chosen = [first] + [r.randrange(len(templates)) for _ in range(r.choice([0, 0, 1, 1, 2]))]
            text = " ".join(templates[i].format(**fillers(r)) for i in chosen)
            (with_word if MENTION.search(text) else without).append((f"{name}/{first}", text))
    return with_word, without


# An identifier of a thing with a provider-like prefix cannot be told from a token: refused by design.
def test_an_opaque_identifier_with_a_prefix_is_refused_by_design() -> None:
    r = random.Random(11)
    for prefix, n in (("req", 24), ("evt", 24), ("cus", 20), ("run", 32)):
        assert secrets.scan(f"webhook event {prefix}_{rnd(r, n)} was replayed after the fix") is not None


def wrong(pairs: list[tuple[str, str]], refused: bool) -> list[tuple[str, str]]:
    return [(kind, text) for kind, text in pairs if (secrets.scan(text) is None) == refused]


# Measured on seeds 1-5: 6.5-11.7 % of 600 secrets missed (word with a number, small letters, letters that
# read, hexadecimal of a hash's length: the values the module's docstring lists as passing); 4.0-5.6 % of
# the notes that mention a secret word refused; none of those that do not.
MISS_BOUND = 0.15
REFUSAL_BOUND_WITH_WORD = 0.08
REFUSAL_BOUND_PLAIN = 0.01


def test_generated_everyday_secrets_are_refused_within_the_measured_miss_rate() -> None:
    pairs = generated_secrets(seed=1, count=600)
    missed = wrong(pairs, refused=True)
    assert len(missed) <= MISS_BOUND * len(pairs), sorted({kind for kind, _ in missed})


def test_honest_notes_that_mention_a_secret_word_are_kept_within_the_measured_refusal_rate() -> None:
    pairs, _ = generated_notes(seed=1, count=400)
    refused = wrong(pairs, refused=False)
    assert len(refused) <= REFUSAL_BOUND_WITH_WORD * len(pairs), [text for _, text in refused]


def test_honest_notes_without_a_secret_word_are_kept() -> None:
    _, pairs = generated_notes(seed=1, count=400)
    refused = wrong(pairs, refused=False)
    assert len(refused) <= REFUSAL_BOUND_PLAIN * len(pairs), [text for _, text in refused]


def test_a_note_of_one_kilobyte_is_scanned_quickly() -> None:
    r = random.Random(7)
    worst = 0.0
    for text in ("password " * 113, " ".join(mixed(r) for _ in range(70)), ("token " + mixed(r) + "\n") * 40,
                 " ".join(t for _, t in generated_notes(7, 6)[0]), "| key | " + "a/b:c=d " * 120):  # fmt: skip
        text = text[:1024]
        started = time.perf_counter()
        secrets.scan(text)
        worst = max(worst, time.perf_counter() - started)
    assert worst < 0.1  # measured under 10 ms; the bound leaves room for a loaded machine
