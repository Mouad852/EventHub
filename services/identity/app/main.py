"""Local identity provider. Rate limiting and external BaaS integration remain open."""
import os
from typing import Annotated, Literal
from uuid import UUID
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
from app.domain import Conflict, NotFound, User
from app.repository import IdentityRepository

app = FastAPI(title="EventHub Identity", version="0.1.0")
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
    user = repo.authenticate(credentials.credentials)
    if not user:
        raise HTTPException(401, "Invalid or expired session", headers={"WWW-Authenticate": "Bearer"})
    return user


def administrator(user: Annotated[User, Depends(current_user)]) -> User:
    if user.role != "administrator":
        raise HTTPException(403, "Administrator role required")
    return user


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.post("/register", status_code=201)
def register(body: RegisterRequest, repo: Annotated[IdentityRepository, Depends(repository)]):
    try:
        return repo.register(body.email, body.display_name, body.password, body.role)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/login")
def login(body: LoginRequest, response: Response, repo: Annotated[IdentityRepository, Depends(repository)]):
    token = repo.login(body.email, body.password)
    if not token:
        raise HTTPException(401, "Invalid credentials")
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer", "expires_in": repo.session_seconds}


@app.get("/me")
def me(user: Annotated[User, Depends(current_user)]):
    return user


@app.patch("/me")
def update_me(body: ProfileRequest, user: Annotated[User, Depends(current_user)], repo: Annotated[IdentityRepository, Depends(repository)]):
    return repo.update_profile(user.user_id, body.display_name)


@app.post("/logout", status_code=204)
def logout(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)], user: Annotated[User, Depends(current_user)], repo: Annotated[IdentityRepository, Depends(repository)]):
    repo.revoke(credentials.credentials)
    return Response(status_code=204)


@app.post("/admin/users/{user_id}/block")
def block(user_id: UUID, admin: Annotated[User, Depends(administrator)], repo: Annotated[IdentityRepository, Depends(repository)]):
    if admin.user_id == user_id:
        raise HTTPException(409, "Cannot block your own account")
    try:
        return repo.set_blocked(user_id, True)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/admin/users")
def list_users(admin: Annotated[User, Depends(administrator)], repo: Annotated[IdentityRepository, Depends(repository)], limit: int = 50, offset: int = 0):
    if limit < 1 or limit > 100 or offset < 0:
        raise HTTPException(422, "Invalid pagination")
    return repo.list_users(limit, offset)


@app.post("/admin/users/{user_id}/unblock")
def unblock(user_id: UUID, admin: Annotated[User, Depends(administrator)], repo: Annotated[IdentityRepository, Depends(repository)]):
    try:
        return repo.set_blocked(user_id, False)
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
