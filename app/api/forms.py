"""零依赖的 urlencoded 表单解析。

Starlette 1.10 的 ``Request.form()`` 即便解析 urlencoded 也要求安装
python-multipart；页面表单与 OAuth token 端点只用
``application/x-www-form-urlencoded``，这里自行解析，既避免新增依赖，
也便于限制请求体大小。
"""

from urllib.parse import parse_qsl

from fastapi import HTTPException, Request, status

MAX_FORM_BYTES = 64 * 1024
_URLENCODED = "application/x-www-form-urlencoded"


async def parse_urlencoded_form(request: Request) -> dict[str, str]:
    """读取并解析 urlencoded 请求体。

    Args:
        request: 当前请求。

    Returns:
        表单字段字典；Content-Type 不匹配时返回空字典。

    Raises:
        HTTPException: 请求体过大或不是 UTF-8 编码。
    """
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != _URLENCODED:
        return {}
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        msg = "表单内容过大"
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=msg)
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        msg = "表单编码必须为 UTF-8"
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg) from exc
    return dict(parse_qsl(text, keep_blank_values=True))
