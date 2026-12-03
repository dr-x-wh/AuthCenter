"""应用方匿名接入申请与进度查询。"""

from fastapi import APIRouter, Request
from fastapi.responses import Response

from app.api.deps import ApplyFlowDep
from app.api.forms import parse_urlencoded_form

router = APIRouter(tags=["应用接入申请"])


@router.get("/apply", summary="接入申请表")
async def apply_page(apply: ApplyFlowDep) -> Response:
    return await apply.form()


@router.post("/apply", summary="提交接入申请")
async def submit_apply(request: Request, apply: ApplyFlowDep) -> Response:
    return await apply.submit(request, await parse_urlencoded_form(request))


@router.get("/apply/status", summary="查询审核进度")
async def apply_status(request: Request, apply: ApplyFlowDep) -> Response:
    return await apply.status(request)
