from django import forms
from django_filters import filters
from rest_framework.schemas.openapi import AutoSchema


def _is_decimal_filter(filter_):
    """Return whether ``filter_`` should be exposed as a decimal number.

    django-filter does not ship a ``DecimalFilter``, so a project may define one
    (or a future release may add it). Such a filter is detected through
    ``filters.DecimalFilter``, through a ``DecimalFilter`` base class, or
    through a ``NumberFilter`` subclass that overrides its ``field_class`` with
    a decimal or float field. Plain ``NumberFilter`` instances stay integers
    because the existing filters describe integer IDs.
    """
    decimal_filter = getattr(filters, "DecimalFilter", None)
    if decimal_filter is not None and isinstance(filter_, decimal_filter):
        return True
    if any(base.__name__ == "DecimalFilter" for base in type(filter_).__mro__):
        return True
    if not isinstance(filter_, filters.NumberFilter) or type(filter_) is filters.NumberFilter:
        return False
    field_class = type(filter_).__dict__.get("field_class")
    return isinstance(field_class, type) and issubclass(field_class, (forms.DecimalField, forms.FloatField))


class CamelizingAutoSchema(AutoSchema):
    # Via https://github.com/vbabiy/djangorestframework-camel-case/issues/79

    @staticmethod
    def filter_schema(filter_):
        schema: dict[str, object]
        if _is_decimal_filter(filter_):
            schema = {"type": "number"}
        elif isinstance(filter_, filters.NumberFilter):
            schema = {"type": "integer"}
        elif isinstance(filter_, filters.DateFilter):
            schema = {"type": "string", "format": "date"}
        elif isinstance(filter_, filters.DateTimeFilter):
            schema = {"type": "string", "format": "date-time"}
        elif isinstance(filter_, filters.TimeFilter):
            schema = {"type": "string", "format": "time"}
        elif isinstance(filter_, filters.BooleanFilter):
            schema = {"type": "boolean"}
        else:
            schema = {"type": "string"}
        choices = filter_.extra.get("choices")
        if choices:
            schema["enum"] = [value for value, _ in choices]
        return schema

    def get_filter_parameters(self, path, method):
        # django-filter's schema generation emits every filter as a string
        # before 25 and was removed in 25, so describe the filterset fields
        # ourselves.
        if not self.allows_filters(path, method):
            return []
        parameters = []
        for filter_backend in self.view.filter_backends:
            backend = filter_backend()
            if not hasattr(backend, "get_filterset_class"):
                if hasattr(backend, "get_schema_operation_parameters"):
                    parameters += backend.get_schema_operation_parameters(self.view)
                continue
            filterset_class = backend.get_filterset_class(self.view, self.view.get_queryset())
            if filterset_class is None:
                continue
            for name, filter_ in filterset_class.base_filters.items():
                parameters.append(
                    {
                        "name": name,
                        "required": filter_.extra.get("required", False),
                        "in": "query",
                        "description": filter_.label or name,
                        "schema": self.filter_schema(filter_),
                    }
                )
        return parameters

    def map_serializer(self, serializer):
        result = super().map_serializer(serializer)
        camelized_properties = {
            self._to_camel_case(field_name): schema for field_name, schema in result["properties"].items()
        }
        new_result = {"type": "object", "properties": camelized_properties}
        new_result["required"] = list(map(self._to_camel_case, result.get("required", []))) + [
            field for field, schema in new_result["properties"].items() if schema.get("readOnly")
        ]

        return new_result

    def _get_parameters(self, path, method):
        parameters = []
        parameters += self.get_path_parameters(path, method)
        parameters += self.get_pagination_parameters(path, method)
        parameters += self.get_filter_parameters(path, method)
        return [p["name"] for p in parameters]

    def get_responses(self, path, method):
        responses = super().get_responses(path, method)
        responses["200"]["description"] = "Success"
        # Rest Framework does not include error schemas (as their exception
        # handler is a simple view, not a serializer from which a schema could
        # be inferred)
        responses["400"] = {
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            p: {"type": "array", "items": {"type": "string"}}
                            for p in self._get_parameters(path, method)
                        },
                    }
                }
            },
            "description": "Bad Request",
        }
        responses["404"] = {
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {"detail": {"type": "string"}},
                        "required": ["detail"],
                    }
                }
            },
            "description": "Not Found",
        }
        return responses
