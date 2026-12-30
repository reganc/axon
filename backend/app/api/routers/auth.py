"""auth router — household profiles (name + PIN), and the development token.

- GET  /auth/profiles          who can sign in (names only) and whether dev tokens work
- POST /auth/profiles          add a person (the first one sets the household up)
- POST /auth/login             profile + PIN -> token
- GET/PUT /auth/alerts         whether this adult's reminders also go to their phone
- POST /auth/token             development only: any role, no check. Closes itself
                               once a profile exists, unless AXON_OPEN_TOKENS=true.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field, StringConstraints

from ...config import get_settings
from ...deps import assistant_services, auth, profiles
from ...errors import ConflictError, ForbiddenError
from ...ports import Principal, Profile, ProfileKind
from ...seams.assistant.services import ServiceError
from ...seams.identity.profiles import PHONE_TAKEN
from ..security import current_principal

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


class Alerts(BaseModel):
    on: bool


def _adult(principal: Principal = Depends(current_principal)) -> Principal:
    if principal.profile != "adult":
        raise ForbiddenError("only an adult can change this")
    return principal


@router.get("/alerts", response_model=Alerts)
async def get_alerts(me: Principal = Depends(_adult)) -> Alerts:
    return Alerts(on=await profiles().phone_alerts(me.user_id))


@router.put("/alerts", response_model=Alerts)
async def set_alerts(req: Alerts, me: Principal = Depends(_adult)) -> Alerts:
    """Turning it on sends a message first, so "on" means it has worked once and
    a failure never lets the worker take a reminder nobody would then hear."""
    if req.on:
        if not await profiles().phone_is_free(me.user_id):
            raise ConflictError(PHONE_TAKEN)
        try:
            await assistant_services().phone("Jarvis will send your reminders here.")
        except ServiceError as exc:
            raise ConflictError(f"{exc} Reminders to your phone stay off.") from exc
    await profiles().set_phone_alerts(me.user_id, req.on)
    return req
