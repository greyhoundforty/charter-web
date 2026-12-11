"""Identifier patterns, shared by URL converters and by code that validates IDs from other sources."""
import re

from werkzeug.routing import BaseConverter

SLUG = r'[a-z0-9][a-z0-9-]*'
HEX32 = r'[0-9a-f]{32}'


def is_slug(value):
    return re.fullmatch(SLUG, value) is not None


def is_hex32(value):
    return re.fullmatch(HEX32, value) is not None


class SlugConverter(BaseConverter):
    regex = SLUG


class Hex32Converter(BaseConverter):
    regex = HEX32


def register(app):
    app.url_map.converters.update(slug=SlugConverter, hex32=Hex32Converter)
