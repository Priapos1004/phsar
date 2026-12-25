import base64
import json
import logging
import zlib

from app.core.config import settings
from app.exceptions import MalformedTokenError, TokenTooLongError
from app.schemas.auth_schema import TokenPayload
from app.schemas.media_filter_schema import ExtendedMediaSearchFilters

logger = logging.getLogger(__name__)

# A real search's filters are a few KB at most, so a token holding more is a zip bomb.
MAX_UNPACKED_BYTES = 16_384


def generate_search_token(filters: ExtendedMediaSearchFilters) -> TokenPayload:
    """The filters, compressed into one word for `/search?q=`, with no dot in it: a chat app may
    end the link there.

    Not signed: a token only stands for filters its reader could send to the search anyway, so
    the guards sit where one is read (`read_search_token`) and on the filters' own types."""
    payload = {
        "ver": settings.CURRENT_SEARCH_API_VERSION,
        # Only what was set: the rest reads its default as of when the link is opened.
        "filters": filters.model_dump(mode="json", exclude_unset=True),
    }
    packed = zlib.compress(json.dumps(payload).encode())
    # A chat app may leave a trailing "-" or "_" out of the link, and base64 can only end in one
    # when the length divides by 3. The added byte follows the end of the compressed stream, so
    # unpacking ignores it.
    if len(packed) % 3 == 0:
        packed += b"\0"
    token = base64.urlsafe_b64encode(packed).rstrip(b"=").decode()

    token_length = len(token)
    logger.debug(f"Generated token length: {token_length}")
    if token_length > settings.MAX_TOKEN_LENGTH:
        raise TokenTooLongError(token_length)

    return TokenPayload(token=token)


def read_search_token(token: str) -> ExtendedMediaSearchFilters:
    """The filters a token stands for. It can come from anyone, so whatever is wrong with it
    ends in a 400."""
    try:
        packed = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        unpacker = zlib.decompressobj()
        unpacked = unpacker.decompress(packed, MAX_UNPACKED_BYTES)
        if not unpacker.eof:
            raise MalformedTokenError()
        payload = json.loads(unpacked)
        if payload["ver"] != settings.CURRENT_SEARCH_API_VERSION:
            raise MalformedTokenError()
        return ExtendedMediaSearchFilters.model_validate(payload["filters"])
    # ValueError covers base64, JSON, Unicode and Pydantic's validation.
    except (ValueError, KeyError, TypeError, RecursionError, zlib.error):
        raise MalformedTokenError() from None
