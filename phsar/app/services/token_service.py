import base64
import logging
import zlib

from app.core.config import settings
from app.exceptions import MalformedTokenError, TokenTooLongError
from app.schemas.auth_schema import TokenPayload
from app.schemas.media_filter_schema import (
    ExtendedMediaSearchFilters,
    SearchTokenContent,
)

logger = logging.getLogger(__name__)

# Above the largest filters their types allow at the default `MAX_ITEMS`, so that every token made
# here can be read. A token holding more is a zip bomb: one within `MAX_TOKEN_LENGTH` could still
# unpack to a megabyte, which takes many times that to parse.
MAX_UNPACKED_BYTES = 65_536


def generate_search_token(filters: ExtendedMediaSearchFilters) -> TokenPayload:
    """The filters, compressed into one word for `/search?q=`, with no dot in it: a chat app may
    end the link there.

    Not signed: a token only stands for filters its reader could send to the search anyway, so
    the guards sit where one is read (`read_search_token`) and on the filters' own types."""
    content = SearchTokenContent(ver=settings.CURRENT_SEARCH_API_VERSION, filters=filters)
    # Only what was set: the rest reads its default as of when the link is opened.
    packed = zlib.compress(content.model_dump_json(exclude_unset=True).encode())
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
    if len(token) > settings.MAX_TOKEN_LENGTH:
        raise MalformedTokenError()
    try:
        packed = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        unpacker = zlib.decompressobj()
        unpacked = unpacker.decompress(packed, MAX_UNPACKED_BYTES)
        if not unpacker.eof:
            raise MalformedTokenError()
        content = SearchTokenContent.model_validate_json(unpacked)
        if content.ver != settings.CURRENT_SEARCH_API_VERSION:
            raise MalformedTokenError()
        return content.filters
    # ValueError covers base64 and Pydantic, which parses the JSON itself.
    except (ValueError, zlib.error):
        raise MalformedTokenError() from None
