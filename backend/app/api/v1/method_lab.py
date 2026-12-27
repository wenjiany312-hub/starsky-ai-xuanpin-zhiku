from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StrictBool

from app.core import license as license_service
from app.core.method_lab import Study
from app.service import method_lab

router = APIRouter(prefix="/method-lab", tags=["方法复核"])


class Membership(BaseModel):
    member: StrictBool


def execute(fn, *args):
    try:
        return fn(*args)
    except FileNotFoundError as exc:
        raise HTTPException(404, "任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/{task}")
def get(task: str):
    return execute(method_lab.workbench,task)


@router.post("/{task}")
def update(task: str, study: Study):
    license_service.require_active("方法复核")
    execute(method_lab.save,task,study)
    return get(task)


@router.post("/{task}/pool")
def membership(task: str, body: Membership):
    license_service.require_active("候选池")
    execute(method_lab.save,task,None,body.member)
    return {"member":body.member}
