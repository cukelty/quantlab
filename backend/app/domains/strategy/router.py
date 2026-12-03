"""策略 HTTP 接口。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.domains.strategy import service
from app.domains.strategy.templates import TEMPLATES

router = APIRouter(prefix="/api/strategy", tags=["策略中心"])


class CreateRequest(BaseModel):
    id: str = Field(..., description="策略 ID，小写字母/数字/下划线")
    name: str = ""
    template: str = "mom_20d"
    description: str = ""


class SaveRequest(BaseModel):
    code: str
    message: str = ""


class SchemaRequest(BaseModel):
    params_schema: dict


class InfoRequest(BaseModel):
    name: str = ""
    description: str = ""


@router.get("/templates", summary="可用策略模板")
def templates():
    return [{"id": k, "name": v["name"], "description": v["description"],
             "params_schema": v["params_schema"], "code": v["code"]} for k, v in TEMPLATES.items()]


@router.get("", summary="策略列表")
def list_all():
    return service.list_strategies()


class ForkRequest(BaseModel):
    new_id: str = Field(..., min_length=2, max_length=40)


@router.post("/{sid}/fork", summary="把策略复制到我的仓库（改内置策略的正确姿势）")
def fork(sid: str, req: ForkRequest):
    try:
        return service.fork_strategy(sid, req.new_id)
    except FileExistsError:
        raise HTTPException(400, f"策略已存在：{req.new_id}") from None
    except FileNotFoundError:
        raise HTTPException(404, "源策略不存在") from None


@router.post("", summary="新建策略")
def create(req: CreateRequest):
    try:
        return service.create_strategy(req.id, req.name, req.template, req.description)
    except FileExistsError:
        raise HTTPException(409, f"策略 {req.id} 已存在")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/{sid}", summary="策略详情（含代码与版本）")
def detail(sid: str):
    try:
        return service.get_strategy(sid)
    except FileNotFoundError:
        raise HTTPException(404, "策略不存在")
    except ValueError as exc:
        # 非法 ID 是客户端问题，不该冒成 500（冒烟测试就是这么发现的）
        raise HTTPException(400, str(exc)) from exc


@router.put("/{sid}/code", summary="保存代码（自动 git commit）")
def save_code(sid: str, req: SaveRequest):
    try:
        return service.save_code(sid, req.code, req.message)
    except SyntaxError as exc:
        raise HTTPException(422, f"语法错误: 第 {exc.lineno} 行 {exc.msg}")
    except FileNotFoundError:
        raise HTTPException(404, "策略不存在")


@router.put("/{sid}/schema", summary="更新参数 schema")
def save_schema(sid: str, req: SchemaRequest):
    return service.save_params_schema(sid, req.params_schema)


@router.put("/{sid}/info", summary="更新名称/描述")
def save_info(sid: str, req: InfoRequest):
    return service.set_params_meta(sid, req.name, req.description)


class GuideRequest(BaseModel):
    guide: dict


@router.put("/{sid}/guide", summary="更新策略说明书（逻辑/适用/失效/风险/参数说明）")
def save_guide(sid: str, req: GuideRequest):
    """自建策略的说明书入口。

    UAT-B 实测：`guide` 只能在 `meta.json` 里手写，界面补不进去，于是详情页
    永远报"缺策略说明"。校验复用 `guide.validate_guide`（参数说明必须与
    `params_schema` 一一对应），不一致直接 400。
    """
    try:
        return service.save_guide(sid, req.guide)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/{sid}/versions", summary="版本历史")
def versions(sid: str):
    try:
        return service.versions(sid)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/{sid}/diff", summary="与上一版本的差异")
def diff(sid: str):
    try:
        return {"diff": service.diff(sid)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/{sid}/file", summary="读取某个版本的代码")
def file_at(sid: str, commit: str):
    code = service.file_at(sid, commit)
    if code is None:
        raise HTTPException(404, "版本不存在")
    return {"code": code, "commit": commit}
