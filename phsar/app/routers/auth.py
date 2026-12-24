from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_db, get_session_start
from app.core.security import create_user_access_token
from app.schemas import auth_schema
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])

@router.post("/register", response_model=auth_schema.Token)
async def register(user: auth_schema.UserCreateWithToken, db: AsyncSession = Depends(get_db)):
    new_user = await auth_service.register(user, db)
    access_token = create_user_access_token(new_user.username, new_user.role)
    return auth_schema.Token(access_token=access_token)

@router.post("/login", response_model=auth_schema.Token)
async def login(form_data: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    user = await auth_service.authenticate(form_data.username, form_data.password, db)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    access_token = create_user_access_token(user.username, user.role)
    return auth_schema.Token(access_token=access_token)

@router.get("/validate", response_model=auth_schema.TokenValidationResponse)
async def validate_token(current_user = Depends(get_current_user)):
    return auth_schema.TokenValidationResponse(is_valid=True)

@router.post("/refresh", response_model=auth_schema.Token)
async def refresh(
    current_user = Depends(get_current_user), auth_time: int = Depends(get_session_start)
):
    # Sliding re-issue: a still-valid token gets a fresh one until
    # get_session_start caps the session. An expired token can't reach here —
    # get_current_user 401s on it, exactly like /validate — so a lapsed idle
    # session stays logged out. Bare get_current_user (not
    # require_user_or_admin) so restricted/guest users keep their sessions
    # alive too. Role is re-read from the DB user, so a role change propagates
    # into the next token. No rotation: the old token stays valid until its
    # `exp`, which SessionTimeoutBanner relies on when it gives up on a refresh
    # that takes too long. Revoking the old token here would sign out a user
    # whose refresh timed out after this answered.
    access_token = create_user_access_token(current_user.username, current_user.role, auth_time)
    return auth_schema.Token(access_token=access_token)
