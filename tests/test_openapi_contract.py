"""OpenAPI 契约：两条接口、状态码与数据模型都在文档里。"""

from __future__ import annotations


def _schema(client) -> dict:
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    return resp.json()


def test_paths_are_documented(client):
    """两条接口路径出现在 OpenAPI 中。"""
    paths = _schema(client)["paths"]
    assert "/api/ops/event-plans/generate" in paths
    assert "/api/ops/jobs/{job_id}" in paths


def test_generate_responses(client):
    """生成接口声明 202 / 401 / 403 / 404 / 422 / 429。"""
    operation = _schema(client)["paths"]["/api/ops/event-plans/generate"]["post"]
    codes = set(operation["responses"])
    assert {"202", "401", "403", "404", "422", "429"} <= codes
    assert operation["responses"]["202"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "GenerateAcceptedResponse"
    )


def test_job_status_responses(client):
    """查询接口声明 200 / 401 / 404。"""
    operation = _schema(client)["paths"]["/api/ops/jobs/{job_id}"]["get"]
    assert {"200", "401", "404"} <= set(operation["responses"])


def test_models_are_documented(client):
    """请求/响应模型进入 components。"""
    schemas = _schema(client)["components"]["schemas"]
    for name in (
        "EventPlanGenerateRequest",
        "ManualInputs",
        "GenerateAcceptedResponse",
        "JobStatusResponse",
        "ErrorEnvelope",
    ):
        assert name in schemas


def test_manual_inputs_contract(client):
    """manual_inputs 的枚举、上下限写入文档。"""
    manual = _schema(client)["components"]["schemas"]["ManualInputs"]
    properties = manual["properties"]
    assert properties["expected_attendees"]["minimum"] == 1
    assert properties["expected_attendees"]["maximum"] == 1000
    assert properties["event_type"]["enum"] == [
        "industry_salon",
        "investment_roadshow",
        "policy_briefing",
        "enterprise_visit",
        "annual_summit",
    ]


def test_docs_page_is_served(client):
    """Swagger UI 可直接打开。"""
    assert client.get("/docs").status_code == 200
