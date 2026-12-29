"""Only wording around the native code-list validator; its rules stay in core."""

import logging

import httpx
from openg2p_fastapi_common.context import component_registry
from openg2p_registry_core.errors import G2PRegistryErrorCodes, G2PRegistryException
from openg2p_registry_core.services.g2p_attribute_value_validator import (
    G2PAttributeValueValidator,
)

from .upstream_messages import MDS_UNAVAILABLE, reword

_logger = logging.getLogger("oan-coded-values")


async def _messages():
    from . import _load

    return (await _load())[2]


class AttributeValueValidator(G2PAttributeValueValidator):
    async def validate_records(self, records, *, field_map=None):
        try:
            return await super().validate_records(records, field_map=field_map)
        except (G2PRegistryException, httpx.HTTPError, RuntimeError) as error:
            code, said = G2PRegistryErrorCodes.REQUEST_VALIDATION_ERROR.value[1], getattr(error, "message", None) or ""
            if not isinstance(error, G2PRegistryException):  # transport or configuration: fails closed too
                said = f"Master Data API request failed: {error!r}"
            elif error.code != code:
                raise
            if reword(said) == MDS_UNAVAILABLE:  # a refused value is not logged: it may be personal
                _logger.warning("Code lists could not be checked: %s", said)
            raise G2PRegistryException(code=code, message=reword(said, await _messages())) from error


def install_attribute_messages():
    core = G2PAttributeValueValidator.get_component()
    if isinstance(core, AttributeValueValidator):
        return core
    service = AttributeValueValidator()
    component_registry.remove(service)
    first = next(
        (
            i
            for i, component in enumerate(component_registry)
            if isinstance(component, G2PAttributeValueValidator)
        ),
        len(component_registry),
    )
    component_registry.insert(first, service)
    return service
