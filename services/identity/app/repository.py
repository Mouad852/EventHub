import hashlib
import secrets
from uuid import UUID, uuid4
import psycopg
from psycopg.rows import dict_row
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError, VerificationError
from app.domain import Conflict, NotFound, User

HASHER = PasswordHasher()
DUMMY_HASH = HASHER.hash("not-an-account-password")


class IdentityRepository:
    def __init__(self, url: str, session_seconds: int = 3600):
        self.url = url
        self.session_seconds = session_seconds
        self.hasher = HASHER

    @staticmethod
    def _user(row) -> User:
        return User(**{k: row[k] for k in ("user_id", "email", "display_name", "role", "blocked")})

    def register(self, email: str, display_name: str, password: str, role: str) -> User:
        email = email.strip().lower()
        password_hash = self.hasher.hash(password)
        try:
            with psycopg.connect(self.url, row_factory=dict_row) as conn:
                row = conn.execute("""INSERT INTO identity_users(user_id,email,display_name,password_hash,role)
                    VALUES (%s,%s,%s,%s,%s) RETURNING *""", (uuid4(),email,display_name,password_hash,role)).fetchone()
                return self._user(row)
        except psycopg.errors.UniqueViolation as exc:
            raise Conflict("Email is already registered") from exc

    def login(self, email: str, password: str) -> str | None:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT * FROM identity_users WHERE email=%s FOR UPDATE", (email.strip().lower(),)).fetchone()
            try:
                valid = self.hasher.verify(row["password_hash"] if row else DUMMY_HASH, password)
            except (VerifyMismatchError, InvalidHashError, VerificationError):
                return None
            if not row or row["blocked"] or not valid:
                return None
            token = secrets.token_urlsafe(32)
            digest = hashlib.sha256(token.encode()).hexdigest()
            conn.execute("INSERT INTO identity_sessions(token_hash,user_id,expires_at) VALUES (%s,%s,clock_timestamp()+make_interval(secs => %s))", (digest,row["user_id"],self.session_seconds))
            return token

    def authenticate(self, token: str) -> User | None:
        digest = hashlib.sha256(token.encode()).hexdigest()
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("""SELECT u.* FROM identity_users u JOIN identity_sessions s ON s.user_id=u.user_id
                WHERE s.token_hash=%s AND s.expires_at > clock_timestamp() AND NOT u.blocked""", (digest,)).fetchone()
            return self._user(row) if row else None

    def revoke(self, token: str) -> None:
        with psycopg.connect(self.url) as conn:
            conn.execute("DELETE FROM identity_sessions WHERE token_hash=%s", (hashlib.sha256(token.encode()).hexdigest(),))

    def set_blocked(self, user_id: UUID, blocked: bool) -> User:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("UPDATE identity_users SET blocked=%s WHERE user_id=%s RETURNING *", (blocked,user_id)).fetchone()
            if not row:
                raise NotFound("User not found")
            if blocked:
                conn.execute("DELETE FROM identity_sessions WHERE user_id=%s", (user_id,))
            return self._user(row)

    def update_profile(self, user_id: UUID, display_name: str) -> User:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("UPDATE identity_users SET display_name=%s WHERE user_id=%s AND NOT blocked RETURNING *", (display_name,user_id)).fetchone()
            if not row:
                raise NotFound("User not found")
            return self._user(row)

    def list_users(self, limit: int, offset: int) -> list[User]:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            rows = conn.execute("SELECT * FROM identity_users ORDER BY created_at,user_id LIMIT %s OFFSET %s", (limit, offset)).fetchall()
        return [self._user(row) for row in rows]

    def get_user(self, user_id: UUID) -> User | None:
        with psycopg.connect(self.url, row_factory=dict_row) as conn:
            row = conn.execute("SELECT * FROM identity_users WHERE user_id=%s", (user_id,)).fetchone()
            return self._user(row) if row else None
