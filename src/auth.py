import secrets

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth
from firebase_admin.exceptions import FirebaseError

from src.config import init_firebase, settings

# auto_error=False lets us return our own clear 401 when credentials are missing.
bearer_scheme = HTTPBearer(auto_error=False)
device_key_header = APIKeyHeader(name="X-Device-Key", auto_error=False)


def get_current_user_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    """Verify the Firebase ID token and return the user's UID.

    Use as a dependency: user_id: str = Depends(get_current_user_id)
    """
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Missing authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    init_firebase()
    try:
        # clock_skew_seconds tolerates small clock differences on your laptop.
        decoded = auth.verify_id_token(credentials.credentials, clock_skew_seconds=10)
    except (ValueError, FirebaseError):
        # Don't reveal details about why the token failed.
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return decoded["uid"]


def require_admin(user_id: str = Depends(get_current_user_id)) -> str:
    """Allow only the Firebase accounts listed in ADMIN_UIDS (a simple allowlist)."""
    admin_ids = {uid.strip() for uid in settings.admin_uids.split(",") if uid.strip()}
    if user_id not in admin_ids:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user_id


def require_device_key(api_key: str | None = Depends(device_key_header)) -> None:
    """Allow the request only if it carries the correct X-Device-Key header."""
    if not settings.device_api_key:
        # Fail closed: without a configured key, nobody gets in.
        raise HTTPException(status_code=500, detail="Server is missing DEVICE_API_KEY configuration")
    # compare_digest avoids leaking information through response timing.
    if api_key is None or not secrets.compare_digest(
        api_key.encode(), settings.device_api_key.encode()
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing device key")