from pydantic import BaseModel, EmailStr, Field, ValidationInfo, field_validator

Password = Field(min_length=10, max_length=128)


class ConsoleCredentials(BaseModel):
    """Email + password for console sign-in (set via console setup or the CLI)."""

    email: EmailStr = Field(max_length=254)
    password: str = Password

    @field_validator("password")
    @classmethod
    def not_email(cls, v: str, info: ValidationInfo) -> str:
        if v.lower() == str(info.data.get("email", "")).lower():
            raise ValueError("Password must not be the same as your email.")
        return v


class ConsoleSetupConfirm(ConsoleCredentials):
    token: str


class ConsoleSetupLink(BaseModel):
    url: str
    expires_in_minutes: int


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class ResetRequest(BaseModel):
    email: str = Field(max_length=254)


class ResetConfirm(BaseModel):
    token: str
    password: str = Password
