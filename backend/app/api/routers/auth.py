"""auth router — household profiles (name + PIN), and the development token.

- GET  /auth/profiles          who can sign in (names only) and whether dev tokens work
- POST /auth/profiles          add a person (the first one sets the household up)
- POST /auth/login             profile + PIN -> token
- POST /auth/token             development only: any role, no check. Closes itself
                               once a profile exists, unless AXON_OPEN_TOKENS=true.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field, StringConstraints

from ...config import get_settings
from ...deps import auth, profiles
from ...errors import ConflictError, ForbiddenError
from ...ports import Principal, Profile, ProfileKind

router = APIRouter(prefix="/auth", tags=["auth"])

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
]
Pin = Annotated[str, StringConstraints(pattern=r"^\d{4,12}$")]
ADULT_PIN_MIN = 6

_ROLE_FOR = {"adult": "author", "child": "learner"}


class TokenReq(BaseModel):
    user_id: str
    role: str = "learner"


class NewProfile(BaseModel):
    name: Name
    kind: ProfileKind
    pin: Pin


class LoginReq(BaseModel):
    profile_id: UUID
    pin: str = Field(max_length=12)


class ProfilesResp(BaseModel):
    profiles: list[Profile]
    open_tokens: bool


class LoginResp(BaseModel):
    token: str
    role: str
    profile: Profile


def _login(profile: Profile) -> LoginResp:
    role = _ROLE_FOR[profile.kind]
    token = auth().issue_token(profile.id, role, profile=profile.kind)
    return LoginResp(token=token, role=role, profile=profile)


async def _tokens_open() -> bool:
    return get_settings().open_tokens or not await profiles().list_all()


@router.post("/token")
async def issue(req: TokenReq):
    if not await _tokens_open():
        raise ForbiddenError("sign in with your profile and PIN")
    return {"token": auth().issue_token(req.user_id, req.role)}


@router.get("/profiles", response_model=ProfilesResp)
async def list_profiles() -> ProfilesResp:
    people = await profiles().list_all()
    return ProfilesResp(
        profiles=people, open_tokens=get_settings().open_tokens or not people
    )


@router.post("/profiles", response_model=LoginResp, status_code=201)
async def create_profile(
    req: NewProfile, authorization: str | None = Header(default=None)
) -> LoginResp:
    if req.kind == "adult" and len(req.pin) < ADULT_PIN_MIN:
        raise ConflictError(f"an adult's PIN needs at least {ADULT_PIN_MIN} digits")
    by: Principal | None = None
    if authorization and authorization.lower().startswith("bearer "):
        by = auth().verify(authorization.split(" ", 1)[1].strip())
    return _login(await profiles().create(req.name, req.kind, req.pin, by=by))


@router.post("/login", response_model=LoginResp)
async def login(req: LoginReq) -> LoginResp:
    return _login(await profiles().verify(req.profile_id, req.pin))
