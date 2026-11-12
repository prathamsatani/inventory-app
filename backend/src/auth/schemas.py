from pydantic import BaseModel, EmailStr, Field, ValidationInfo, field_validator

Password = Field(min_length=10, max_length=128)


class Register(BaseModel):
    email: EmailStr = Field(max_length=254)
    password: str = Password
    fname: str = Field(min_length=1, max_length=50)
    lname: str = Field(min_length=1, max_length=50)
    contact_number: str | None = Field(None, max_length=20)
    region: str | None = Field(None, max_length=50)

    @field_validator("password")
    @classmethod
    def not_email(cls, v: str, info: ValidationInfo) -> str:
        if v.lower() == str(info.data.get("email", "")).lower():
            raise ValueError("Password must not be the same as your email.")
        return v


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class ResetRequest(BaseModel):
    email: str = Field(max_length=254)


class ResetConfirm(BaseModel):
    token: str
    password: str = Password
