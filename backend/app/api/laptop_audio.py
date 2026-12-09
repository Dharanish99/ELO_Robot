"""Dashboard REST controls for explicit laptop-local voice interaction."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.laptop_audio.service import LaptopAudioError

router = APIRouter(prefix="/api/laptop-audio", tags=["laptop-audio"])


class MuteRequest(BaseModel):
    enabled: bool


def _service(request: Request):
    return request.app.state.laptop_audio


def _raise(error: LaptopAudioError):
    raise HTTPException(status_code=409, detail={"code": error.code, "message": str(error)})


@router.get("/status")
async def status(request: Request):
    return _service(request).snapshot()


@router.post("/session/start")
async def start_session(request: Request):
    try:
        return await _service(request).start_session()
    except LaptopAudioError as exc:
        _raise(exc)


@router.post("/session/end")
async def end_session(request: Request):
    return await _service(request).end_session()


@router.post("/start")
async def start_recording(request: Request):
    try:
        return await _service(request).start_recording()
    except LaptopAudioError as exc:
        _raise(exc)


@router.post("/stop")
async def stop_recording(request: Request):
    try:
        return await _service(request).stop_recording()
    except LaptopAudioError as exc:
        _raise(exc)


@router.post("/cancel")
async def cancel(request: Request):
    return await _service(request).cancel()


@router.post("/mute")
async def set_muted(body: MuteRequest, request: Request):
    return await _service(request).set_muted(body.enabled)
