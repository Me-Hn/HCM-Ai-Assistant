# Mock Server

Small fake HCM backend for local authentication tests.

## Run

From the project root:

```bash
uvicorn mock_server.main:app --reload --port 8001
```

`GET /me` accepts these bearer tokens:

- `employee`
- `credit-manager`
- `credit-manager:<company-id>` for any registered mock company
- `employee:<employee-id>` for any registered mock employee
- `product-owner`
- `manager` and `hr` for leave-balance scope checks

The `expired` token and every unknown token return `401`.

`POST /exports/{dataset}/count` returns only the count and column names.
`POST /exports/{dataset}/rows` returns scoped mock rows for file building.
The mock endpoints accept `X-Mock-Case: no_permission`, `zero_rows`, or
`slow_server` for failure testing. These controls are only in the mock server.
