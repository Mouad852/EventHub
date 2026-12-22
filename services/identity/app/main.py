"""Local identity provider. Rate limiting and external BaaS integration remain open."""
import os
from typing import Annotated, Literal
from uuid import UUID
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
from app.domain import AccessDenied, Conflict, NotFound, User, validate_administrator
from app.application import accounts
from app.repository import IdentityRepository
from app.security import require_internal
from app.tracing import configure

app = FastAPI(title="EventHub Identity", version="0.1.0")
configure("eventhub-identity", app)
bearer = HTTPBearer(auto_error=False)


def repository():
    url = os.getenv("IDENTITY_DATABASE_URL")
    if not url:
        raise HTTPException(503, "Identity database is not configured")
    return IdentityRepository(url)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=12, max_length=256)
    role: Literal["attendee", "organizer"] = "attendee"

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if value.count("@") != 1 or any(c.isspace() for c in value) or not all(value.split("@")):
            raise ValueError("Invalid email")
        return value

    @field_validator("display_name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Display name cannot be blank")
        return value.strip()


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class ProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)

    @field_validator("display_name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Display name cannot be blank")
        return value.strip()


def current_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)], repo: Annotated[IdentityRepository, Depends(repository)]) -> User:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    user = accounts.authenticate(repo, credentials.credentials)
    if not user:
        raise HTTPException(401, "Invalid or expired session", headers={"WWW-Authenticate": "Bearer"})
    return user


def administrator(user: Annotated[User, Depends(current_user)]) -> User:
    try:
        validate_administrator(user)
    except AccessDenied as exc:
        raise HTTPException(403, str(exc)) from exc
    return user


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.get("/internal/users/{user_id}", dependencies=[Depends(require_internal)])
def internal_user(user_id: UUID, repo: Annotated[IdentityRepository, Depends(repository)]):
    user = repo.get_user(user_id)
    if not user:
        raise HTTPException(404, "User not found")
    return user


@app.post("/register", status_code=201)
def register(body: RegisterRequest, repo: Annotated[IdentityRepository, Depends(repository)]):
    try:
        return accounts.register(repo, body.email, body.display_name, body.password, body.role)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/login")
def login(body: LoginRequest, response: Response, repo: Annotated[IdentityRepository, Depends(repository)]):
    token = accounts.login(repo, body.email, body.password)
    if not token:
        raise HTTPException(401, "Invalid credentials")
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer", "expires_in": repo.session_seconds}


@app.get("/me")
def me(user: Annotated[User, Depends(current_user)]):
    return user


@app.patch("/me")
def update_me(body: ProfileRequest, user: Annotated[User, Depends(current_user)], repo: Annotated[IdentityRepository, Depends(repository)]):
    return accounts.update_profile(repo, user, body.display_name)


@app.post("/logout", status_code=204)
def logout(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)], user: Annotated[User, Depends(current_user)], repo: Annotated[IdentityRepository, Depends(repository)]):
    accounts.logout(repo, credentials.credentials)
    return Response(status_code=204)


@app.post("/admin/users/{user_id}/block")
def block(user_id: UUID, admin: Annotated[User, Depends(administrator)], repo: Annotated[IdentityRepository, Depends(repository)]):
    try:
        return accounts.set_blocked(repo, admin, user_id, True)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/admin/users")
def list_users(admin: Annotated[User, Depends(administrator)], repo: Annotated[IdentityRepository, Depends(repository)], limit: int = 50, offset: int = 0):
    try:
        return accounts.list_users(repo, admin, limit, offset)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/admin/users/{user_id}/unblock")
def unblock(user_id: UUID, admin: Annotated[User, Depends(administrator)], repo: Annotated[IdentityRepository, Depends(repository)]):
    try:
        return accounts.set_blocked(repo, admin, user_id, False)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
