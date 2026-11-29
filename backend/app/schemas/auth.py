import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.db.enums import UserRole


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: UserRole


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 (the OAuth2 token type, not a secret)
    expires_in: int  # seconds
    user: UserOut


class FirebaseLoginRequest(BaseModel):
    """A Firebase ID token (`await user.getIdToken()` in the browser)."""

    id_token: str = Field(min_length=20, max_length=8192)


class FirebaseWebConfig(BaseModel):
    """The public Firebase web app config the browser initialises the SDK with."""

    api_key: str
    auth_domain: str
    project_id: str
    app_id: str | None


class AuthConfig(BaseModel):
    """What the login page may offer. `firebase` null: DocAudit passwords only."""

    firebase: FirebaseWebConfig | None
