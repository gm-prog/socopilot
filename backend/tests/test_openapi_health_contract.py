from fastapi.routing import APIRoute

from app.main import app


HEALTH_PATHS = (
    "/api/v1/health",
    "/api/v1/ready",
)


def test_health_endpoints_have_one_typed_route_each():
    for path in HEALTH_PATHS:
        routes = [
            route
            for route in app.routes
            if isinstance(route, APIRoute)
            and route.path == path
            and "GET" in route.methods
        ]

        assert len(routes) == 1, (
            f"{path} should have exactly one GET route; "
            f"found {len(routes)}"
        )
        assert routes[0].response_model is not None
        assert routes[0].response_model.__name__ == "SubsystemHealthResponse"


def test_health_openapi_responses_reference_subsystem_health_response():
    schema = app.openapi()

    for path in HEALTH_PATHS:
        response_schema = (
            schema["paths"][path]["get"]["responses"]["200"]
            ["content"]["application/json"]["schema"]
        )

        assert response_schema == {
            "$ref": "#/components/schemas/SubsystemHealthResponse"
        }

        unavailable_schema = (
            schema["paths"][path]["get"]["responses"]["503"]
            ["content"]["application/json"]["schema"]
        )

        assert unavailable_schema == {
            "$ref": "#/components/schemas/SubsystemHealthResponse"
        }


def test_openapi_operation_ids_are_unique():
    schema = app.openapi()

    operation_ids = [
        operation["operationId"]
        for path_item in schema["paths"].values()
        for method, operation in path_item.items()
        if method in {
            "get", "post", "put", "patch", "delete",
            "options", "head", "trace",
        }
        and "operationId" in operation
    ]

    assert len(operation_ids) == len(set(operation_ids))
